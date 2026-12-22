"""Local web server: JSON for the page in static/index.html. Listens on this computer only."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from . import images, secret
from .db import Index
from .indexer import Indexer, open_source
from .search import search, similar, snippet
from .sources import Nextcloud, Unavailable

PAGE = 80
HOSTS = {"127.0.0.1", "localhost"}
CSP = "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:"


class Guard:
    """Other websites open in the browser must not reach the photos: neither directly nor by DNS rebinding."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        host = request.headers.get("host", "").rsplit(":", 1)[0]
        site = request.headers.get("sec-fetch-site", "none")
        writes = request.method not in ("GET", "HEAD")
        if host not in HOSTS or (site not in ("same-origin", "none") and scope["path"] != "/") or (
                writes and request.headers.get("content-type") != "application/json"):
            return await JSONResponse({"error": "niedozwolone żądanie"}, 403)(scope, receive, send)
        await self.app(scope, receive, send)


class Problem(Exception):
    """Something the user can fix. The text is shown on the page."""


def pick_folder() -> str:
    """The system's folder dialog. A separate process, because Tk has to run in a main thread."""
    code = ("import tkinter as t, tkinter.filedialog as f; r=t.Tk(); r.withdraw(); r.attributes('-topmost', 1); "
            "print(f.askdirectory(parent=r, title='Wybierz folder ze zdjęciami'), end='')")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, encoding="utf-8",
                          creationflags=flags, timeout=600)
    return done.stdout.strip()


def show_in_explorer(path: Path) -> None:
    """Opens the folder with the file selected. `explorer /select` only opened the folder on Windows 11."""
    shell, ole = ctypes.windll.shell32, ctypes.windll.ole32
    shell.ILCreateFromPathW.argtypes, shell.ILCreateFromPathW.restype = [ctypes.c_wchar_p], ctypes.c_void_p
    shell.SHOpenFolderAndSelectItems.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_ulong]
    shell.ILFree.argtypes = [ctypes.c_void_p]
    started = ole.CoInitialize(None) >= 0
    try:
        item = shell.ILCreateFromPathW(str(path))
        if not item:
            raise Problem("Windows nie może znaleźć tego pliku")
        failed = shell.SHOpenFolderAndSelectItems(item, 0, None, 0)
        shell.ILFree(item)
        if failed:
            raise Problem("nie udało się otworzyć folderu")
    finally:
        if started:
            ole.CoUninitialize()


def create_app(index: Index, indexer: Indexer, on_quit=lambda: None, pick=pick_folder, show=show_in_explorer,
               connect=Nextcloud) -> Starlette:
    embed = indexer.siglip.query

    def photo_row(request: Request):
        row = index.row("SELECT p.*, s.kind, s.name AS source_name, s.spec, s.secret FROM photos p "
                        "JOIN sources s ON s.id = p.source_id WHERE p.id = ?", (request.path_params["id"],))
        if row is None:
            raise Problem("tego zdjęcia nie ma już w indeksie")
        return row

    def source_of(row):
        return open_source({"kind": row["kind"], "spec": row["spec"], "secret": row["secret"]})

    def home(request):
        return FileResponse(Path(__file__).parent / "static" / "index.html",
                            headers={"Content-Security-Policy": CSP, "Cache-Control": "no-cache"})

    def state(request):
        counts = index.counts()
        empty = {"total": 0, "seen": 0, "read": 0, "errors": 0}
        sources = [{"id": s["id"], "kind": s["kind"], "name": s["name"], "problem": indexer.problems.get(s["id"], ""),
                    **{k: counts.get(s["id"], empty)[k] for k in empty}}
                   for s in index.rows("SELECT id, kind, name FROM sources ORDER BY id")]
        suggestions = [str(p) for p in (Path.home() / "Pictures", Path.home() / "Downloads") if p.is_dir()]
        return JSONResponse({"sources": sources, "stage": indexer.stage, "done": indexer.done, "todo": indexer.todo,
                             "problem": indexer.problems.get(0, ""),
                             "suggestions": [p for p in suggestions if not _overlap(index, p)]})

    def find(request):
        q, like = request.query_params.get("q", "")[:300], request.query_params.get("like")
        try:
            offset = max(0, int(request.query_params.get("offset", 0)))
            result = similar(index, int(like)) if like else search(index, embed, q)
        except ValueError as e:
            raise Problem("błędne zapytanie") from e
        page = result.hits[offset:offset + PAGE]
        marks = ",".join("?" * len(page))
        rows = {r["id"]: r for r in index.rows(
            f"SELECT id, path, taken, taken_from, width, height, ocr FROM photos WHERE id IN ({marks})",
            [h.id for h in page])}
        found = [{"id": h.id, "name": r["path"].rpartition("/")[2], "taken": r["taken"], "from": r["taken_from"],
                  "w": r["width"], "h": r["height"], "sure": h.sure,
                  "line": snippet(r["ocr"] or "", result.text) if h.by_text else ""}
                 for h in page if (r := rows.get(h.id))]
        return JSONResponse({"photos": found, "total": len(result.hits), "sure": sum(h.sure for h in result.hits),
                             "text": result.text, "date": result.date_label, "next": offset + len(page)})

    def details(request):
        r = photo_row(request)
        link = source_of(r).web_link(r["remote_id"]) if r["kind"] == "nextcloud" and r["remote_id"] else ""
        return JSONResponse({"id": r["id"], "path": r["path"], "source": r["source_name"], "taken": r["taken"],
                             "from": r["taken_from"], "w": r["width"], "h": r["height"], "size": r["size"],
                             "ocr": r["ocr"], "local": r["kind"] == "folder", "link": link})

    def thumb(request):
        row = index.row("SELECT data FROM thumbs WHERE photo_id = ?", (request.path_params["id"],))
        if row is None:
            return Response(status_code=404)
        return Response(row["data"], media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})

    def original(request):
        """The picture itself. Formats that browsers don't show (HEIC, TIFF) are converted to JPEG."""
        r = photo_row(request)
        source = source_of(r)
        try:
            data = source.read(r["path"], r["remote_id"], 2400)
            picture = images.open_picture(data, 2400)
        except Exception as e:
            raise Problem("nie mogę otworzyć tego zdjęcia (plik zniknął albo serwer nie odpowiada)") from e
        finally:
            source.close()
        return Response(images.encode(picture.image, "JPEG", quality=90), media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600"})

    def reveal(request):
        r = photo_row(request)
        if r["kind"] != "folder":
            raise Problem("to zdjęcie jest na serwerze")
        path = source_of(r).root / r["path"]
        if not path.is_file():
            raise Problem("tego pliku już nie ma na dysku")
        show(path.resolve())
        return JSONResponse({})

    def add_source(body):
        if body.get("kind") == "nextcloud":
            url, user = str(body.get("url", "")).strip(), str(body.get("user", "")).strip()
            password, folder = str(body.get("password", "")).strip(), str(body.get("folder", "")).strip().strip("/")
            if not (url and user and password):
                raise Problem("podaj adres, login i hasło aplikacji")
            try:
                cloud = connect(url if "://" in url else "https://" + url, user, password, folder)
                next(cloud.scan(), None)  # is the password right, does the folder exist
            except (Unavailable, ValueError) as e:
                raise Problem(str(e)) from e
            spec = {"url": cloud.url, "user": user, "folder": folder}
            cloud.close()
            new = index.add_source("nextcloud", f"Nextcloud: {folder or 'wszystkie pliki'}", spec,
                                   secret.protect(password))
        else:
            path = Path(str(body.get("path", "")).strip().strip('"'))
            if not path.is_absolute() or not path.is_dir():
                raise Problem("nie ma takiego folderu")
            path = path.resolve()
            if other := _overlap(index, str(path)):
                raise Problem(f"te zdjęcia są już w bibliotece (folder {other})")
            new = index.add_source("folder", str(path), {"path": str(path)})
        indexer.wake()
        return {"id": new}

    def post(action):
        async def handler(request):
            try:
                body = await request.json()
            except ValueError as e:
                raise Problem("błędne żądanie") from e
            return JSONResponse(await run_in_threadpool(action, body) or {})
        return handler

    def delete_source(request):
        index.remove_source(request.path_params["id"])
        return JSONResponse({})

    async def problem(request, error):
        return JSONResponse({"error": str(error)}, 400)

    app = Starlette(exception_handlers={Problem: problem}, routes=[
        Route("/", home),
        Route("/api/state", state),
        Route("/api/search", find),
        Route("/api/photo/{id:int}", details),
        Route("/api/photo/{id:int}/show", reveal, methods=["POST"]),
        Route("/api/sources", post(add_source), methods=["POST"]),
        Route("/api/sources/{id:int}", delete_source, methods=["DELETE"]),
        Route("/api/pick", post(lambda body: {"path": pick()}), methods=["POST"]),
        Route("/api/scan", post(lambda body: indexer.wake()), methods=["POST"]),
        Route("/api/quit", post(lambda body: threading.Timer(0.3, on_quit).start()), methods=["POST"]),
        Route("/thumb/{id:int}", thumb),
        Route("/photo/{id:int}", original),
    ])
    app.add_middleware(Guard)
    return app


def _overlap(index: Index, path: str) -> str:
    """The already added folder that contains this one or lies inside it. Otherwise photos would show up twice."""
    new = os.path.normcase(os.path.join(path, ""))
    for row in index.rows("SELECT name FROM sources WHERE kind = 'folder'"):
        old = os.path.normcase(os.path.join(row["name"], ""))
        if new.startswith(old) or old.startswith(new):
            return row["name"]
    return ""
