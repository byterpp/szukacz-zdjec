"""Where pictures come from: folders on this computer and folders on a Nextcloud server. Sources are only read."""

from __future__ import annotations

import os
import threading
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import httpx

from .images import EXTENSIONS

SKIP_DIRS = {"node_modules", "__pycache__", "appdata", "$recycle.bin", "system volume information"}
ONLINE_ONLY = 0x1000 | 0x400000  # OneDrive files that are only in the cloud: reading one would download it


class Unavailable(Exception):
    """The source can't be read now (server off, disk unplugged). The index must stay as it is."""


@dataclass(frozen=True)
class Entry:
    path: str  # relative to the source, with '/'
    size: int
    modified: float
    remote_id: str = ""
    taken: float | None = None


def _wanted(name: str) -> bool:
    return not name.startswith(".") and os.path.splitext(name)[1].lower() in EXTENSIONS


def _is_junction(item: os.DirEntry) -> bool:
    """Windows links between folders, such as the hidden 'Moje obrazy' in Documents. They could lead in circles."""
    return getattr(item.stat(follow_symlinks=False), "st_reparse_tag", 0) == 0xA0000003


class LocalFolder:
    kind = "folder"

    def __init__(self, root: str):
        self.root = Path(root)

    def scan(self) -> Iterator[Entry]:
        if not self.root.is_dir():
            raise Unavailable(f"nie ma folderu {self.root}")
        yield from self._walk(self.root)

    def _walk(self, folder: Path) -> Iterator[Entry]:
        try:
            with os.scandir(folder) as it:
                items = sorted(it, key=lambda e: e.name)
        except OSError as e:
            if folder == self.root or not isinstance(e, PermissionError):
                raise Unavailable(f"nie mogę odczytać {folder}: {e.strerror}") from e
            return  # a folder we have no rights to
        for item in items:
            if item.is_dir(follow_symlinks=False):
                if not item.name.startswith(".") and item.name.lower() not in SKIP_DIRS and not _is_junction(item):
                    yield from self._walk(Path(item.path))
            elif item.is_file() and _wanted(item.name):
                info = item.stat()
                if getattr(info, "st_file_attributes", 0) & ONLINE_ONLY:
                    continue
                yield Entry(Path(item.path).relative_to(self.root).as_posix(), info.st_size, info.st_mtime)

    def read(self, entry_path: str, remote_id: str = "", preview: int | None = None) -> bytes:
        return (self.root / entry_path).read_bytes()

    def close(self) -> None:
        pass


_PROPS = b"""<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"
 xmlns:nc="http://nextcloud.org/ns"><d:prop><d:resourcetype/><d:getcontentlength/><d:getlastmodified/><oc:fileid/>
<nc:metadata-photos-original_date_time/></d:prop></d:propfind>"""
_DAV, _OC, _NC = "{DAV:}", "{http://owncloud.org/ns}", "{http://nextcloud.org/ns}"


class Nextcloud:
    """Pictures are indexed from previews that the server makes, so 5 MB photos aren't downloaded whole."""

    kind = "nextcloud"

    def __init__(self, url: str, user: str, password: str, folder: str = "",
                 transport: httpx.BaseTransport | None = None):
        parts = urlsplit(url)
        if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1"):
            raise ValueError("adres serwera musi zaczynać się od https://, inaczej hasło poszłoby otwartym tekstem")
        self.url, self.folder = url.rstrip("/"), folder.strip("/")
        self.dav = f"{self.url}/remote.php/dav/files/{quote(user, safe='')}"
        # Redirects are not followed: the password must never travel to another address.
        self.http = httpx.Client(auth=(user, password), timeout=60, follow_redirects=False, transport=transport)
        self._lock = threading.Lock()

    def _request(self, method: str, url: str, **kwargs) -> httpx.Response:
        try:
            r = self.http.request(method, url, **kwargs)
        except httpx.HTTPError as e:
            raise Unavailable(f"serwer nie odpowiada ({type(e).__name__})") from e
        if r.status_code == 401:
            raise Unavailable("serwer odrzucił login lub hasło aplikacji")
        if r.status_code in (429, 502, 503, 504):
            raise Unavailable(f"serwer jest zajęty lub w trakcie przerwy ({r.status_code})")
        return r

    def scan(self) -> Iterator[Entry]:
        base = unquote(urlsplit(self.dav).path).rstrip("/") + "/"
        root = f"{self.folder}/" if self.folder else ""
        todo = [root]
        while todo:
            folder = todo.pop()
            r = self._request("PROPFIND", f"{self.dav}/{quote(folder)}", headers={"Depth": "1"}, content=_PROPS)
            if r.status_code != 207:
                raise Unavailable(f"nie mogę odczytać folderu {folder or '/'} (kod {r.status_code})")
            try:
                tree = ET.fromstring(r.content)
            except ET.ParseError as e:
                raise Unavailable("serwer odpowiedział czymś, co nie jest listą plików") from e
            for item in tree.iter(f"{_DAV}response"):
                href = unquote(urlsplit(item.findtext(f"{_DAV}href", "")).path)
                if not href.startswith(base):
                    continue
                path = href[len(base):]
                if item.find(f".//{_DAV}collection") is not None:
                    name = path.rstrip("/").rpartition("/")[2]
                    if path.rstrip("/") != folder.rstrip("/") and not name.startswith("."):
                        todo.append(path.rstrip("/") + "/")
                elif _wanted(path.rpartition("/")[2]):
                    yield Entry(path[len(root):], int(item.findtext(f".//{_DAV}getcontentlength") or 0),
                                _http_date(item.findtext(f".//{_DAV}getlastmodified")),
                                item.findtext(f".//{_OC}fileid") or "",
                                _number(item.findtext(f".//{_NC}metadata-photos-original_date_time")))

    def read(self, entry_path: str, remote_id: str = "", preview: int | None = None) -> bytes:
        if preview and remote_id:
            r = self._request("GET", f"{self.url}/index.php/core/preview", params={
                "fileId": remote_id, "x": preview, "y": preview, "a": 1, "forceIcon": 0})
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/"):
                return r.content
        path = f"{self.folder}/{entry_path}" if self.folder else entry_path
        r = self._request("GET", f"{self.dav}/{quote(path)}")
        if r.status_code != 200:
            raise FileNotFoundError(f"{entry_path} (kod {r.status_code})")
        return r.content

    def web_link(self, remote_id: str) -> str:
        return f"{self.url}/index.php/f/{remote_id}"

    def close(self) -> None:
        self.http.close()


def _http_date(text: str | None) -> float:
    try:
        return parsedate_to_datetime(text or "").timestamp()
    except ValueError:
        return 0.0


def _number(text: str | None) -> float | None:
    try:
        return float(text) if text and datetime.fromtimestamp(float(text)).year >= 1990 else None
    except (ValueError, OSError, OverflowError):
        return None
