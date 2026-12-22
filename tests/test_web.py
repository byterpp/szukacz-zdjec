import json

import httpx
import pytest
from fakes import FakeOcr, FakeSiglip, jpeg
from starlette.testclient import TestClient

from szukacz import secret
from szukacz.db import Index
from szukacz.indexer import Indexer
from szukacz.sources import Nextcloud, Unavailable
from szukacz.web import create_app

BASE = "http://127.0.0.1:8765"


class App:
    def __init__(self, tmp_path):
        self.root = tmp_path / "foto"
        self.root.mkdir()
        (self.root / "czerwone, z przecinkiem.jpg").write_bytes(jpeg("czerwony"))
        (self.root / "telefon.heic").write_bytes(jpeg("zielony", size=(90, 64), fmt="HEIF"))
        self.shown, self.connected = [], []
        self.index = Index(tmp_path / "i.sqlite")
        self.worker = Indexer(self.index, FakeSiglip(), FakeOcr({(90, 64): "Bilet do Gdańska"}))
        self.http = TestClient(create_app(self.index, self.worker, pick=lambda: str(self.root),
                                          show=self.shown.append, connect=self.connect), base_url=BASE)

    def connect(self, *args):
        self.connected.append(args)
        return Nextcloud(*args, transport=httpx.MockTransport(cloud))

    def add(self):
        r = self.http.post("/api/sources", json={"path": str(self.root)})
        self.worker.run_once()
        return r


@pytest.fixture
def app(tmp_path):
    app = App(tmp_path)
    yield app
    app.index.close()


def test_whole_path(app):
    assert app.http.get("/api/state").json()["sources"] == []
    assert app.http.post("/api/pick", json={}).json() == {"path": str(app.root)}
    assert app.add().status_code == 200
    state = app.http.get("/api/state").json()
    assert (state["sources"][0]["seen"], state["sources"][0]["read"], state["stage"]) == (2, 2, "read")
    found = app.http.get("/api/search", params={"q": "bilet Gdańsk"}).json()
    assert (found["photos"][0]["name"], found["photos"][0]["line"], found["sure"]) == (
        "telefon.heic", "Bilet do Gdańska", 1)
    photo = found["photos"][0]["id"]
    assert app.http.get(f"/thumb/{photo}").headers["content-type"] == "image/webp"
    assert app.http.get(f"/photo/{photo}").content[:3] == b"\xff\xd8\xff"  # HEIC shown as JPEG
    assert app.http.get(f"/api/photo/{photo}").json()["ocr"] == "Bilet do Gdańska"
    assert app.http.get("/api/search", params={"like": photo}).json()["photos"][0]["id"] == photo
    red = app.http.get("/api/search", params={"q": "czerwony"}).json()["photos"][0]["id"]
    assert app.http.post(f"/api/photo/{red}/show", json={}).status_code == 200
    assert app.shown == [(app.root / "czerwone, z przecinkiem.jpg").resolve()]
    source = state["sources"][0]["id"]
    assert app.http.request("DELETE", f"/api/sources/{source}", headers={"content-type": "application/json"}
                            ).status_code == 200
    assert app.http.get("/api/search").json()["total"] == 0 and app.http.get(f"/thumb/{photo}").status_code == 404
    assert len(list(app.root.iterdir())) == 2  # the photos themselves are never touched


def test_paging(app):
    for i in range(100):
        (app.root / f"{i}.jpg").write_bytes(jpeg("niebieski"))
    app.add()
    first = app.http.get("/api/search", params={"q": "niebieski"}).json()
    second = app.http.get("/api/search", params={"q": "niebieski", "offset": first["next"]}).json()
    assert (len(first["photos"]), len(second["photos"]), second["next"]) == (80, 22, 102)
    assert not {p["id"] for p in first["photos"]} & {p["id"] for p in second["photos"]}


def test_errors_are_readable(app):
    app.add()
    for path in (str(app.root), str(app.root).upper(), str(app.root.parent), str(app.root / "nie ma"), "wzgledna", ""):
        r = app.http.post("/api/sources", json={"path": path})
        assert r.status_code == 400 and r.json()["error"], path
    photo = app.http.get("/api/search").json()["photos"][0]
    (app.root / photo["name"]).unlink()
    assert app.http.get(f"/photo/{photo['id']}").status_code == 400
    assert app.http.post(f"/api/photo/{photo['id']}/show", json={}).status_code == 400 and not app.shown
    assert app.http.get("/api/photo/999").status_code == 400
    assert app.http.get("/api/search", params={"like": "x"}).status_code == 400
    assert app.http.post("/api/sources", content="{", headers={"content-type": "application/json"}).status_code == 400


def test_other_websites_are_locked_out(app):
    app.add()
    photo = app.http.get("/api/search").json()["photos"][0]["id"]
    for headers in ({"host": "zla-strona.pl"}, {"host": "127.0.0.1.zla.pl:8765"}, {"sec-fetch-site": "cross-site"},
                    {"sec-fetch-site": "same-site"}):
        for path in ("/api/search", f"/thumb/{photo}", f"/photo/{photo}"):
            assert app.http.get(path, headers=headers).status_code == 403, (headers, path)
    assert app.http.post("/api/quit", content="{}", headers={"content-type": "text/plain"}).status_code == 403
    assert app.http.get("/", headers={"sec-fetch-site": "cross-site"}).status_code == 200  # a link to the page itself
    assert app.http.get("/", headers={"host": "zla-strona.pl"}).status_code == 403


# --- Nextcloud

def _item(path, body):
    return f"<d:response><d:href>/nc/remote.php/dav/files/jan%20k/{path}</d:href><d:propstat><d:prop>{body}</d:prop>" \
           "</d:propstat></d:response>"


FOLDER = "<d:resourcetype><d:collection/></d:resourcetype>"
FILE = ("<d:resourcetype/><d:getcontentlength>5000000</d:getcontentlength><oc:fileid>{}</oc:fileid>"
        "<d:getlastmodified>Mon, 05 Aug 2024 10:00:00 GMT</d:getlastmodified>{}")
TREE = {
    "Kopia%20telefonu/": [_item("Kopia%20telefonu/", FOLDER), _item("Kopia%20telefonu/pla%C5%BCa/", FOLDER),
                          _item("Kopia%20telefonu/kot%20%231.jpg", FILE.format(
                              7, "<nc:metadata-photos-original_date_time>1700000000"
                                 "</nc:metadata-photos-original_date_time>")),
                          _item("Kopia%20telefonu/notatka.txt", FILE.format(8, ""))],
    "Kopia%20telefonu/pla%C5%BCa/": [_item("Kopia%20telefonu/pla%C5%BCa/", FOLDER),
                                     _item("Kopia%20telefonu/pla%C5%BCa/bez_podgladu.png", FILE.format(9, ""))],
}
log: list[str] = []


def cloud(request: httpx.Request) -> httpx.Response:
    log.append(f"{request.method} {request.url.raw_path.decode()}")
    if request.headers["authorization"] != httpx.BasicAuth("jan k", "dobre")._auth_header:
        return httpx.Response(401)
    path = request.url.raw_path.decode()
    if request.method == "PROPFIND":
        items = TREE.get(path.removeprefix("/nc/remote.php/dav/files/jan%20k/"))
        if items is None:
            return httpx.Response(404)
        return httpx.Response(207, text='<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:nc="http://nextcloud'
                              '.org/ns" xmlns:oc="http://owncloud.org/ns">' + "".join(items) + "</d:multistatus>")
    if "/core/preview" in path and "fileId=7&" in path:
        return httpx.Response(200, content=jpeg("czerwony"), headers={"content-type": "image/jpeg"})
    if path.endswith("bez_podgladu.png"):
        return httpx.Response(200, content=jpeg("zielony", fmt="PNG"), headers={"content-type": "image/png"})
    return httpx.Response(404)


def test_nextcloud_from_form_to_search(app):
    log.clear()
    form = {"kind": "nextcloud", "url": "chmura.example/nc/", "user": "jan k", "password": "dobre",
            "folder": "/Kopia telefonu/"}
    bad = app.http.post("/api/sources", json={**form, "password": "złe"})
    assert "odrzucił" in bad.json()["error"] and not app.index.rows("SELECT * FROM sources")
    assert "kod 404" in app.http.post("/api/sources", json={**form, "folder": "nie ma"}).json()["error"]
    assert "https" in app.http.post("/api/sources", json={**form, "url": "http://chmura.example"}).json()["error"]
    assert app.http.post("/api/sources", json=form).status_code == 200
    row = app.index.row("SELECT * FROM sources")
    assert b"dobre" not in row["secret"] and "dobre" not in row["spec"] and secret.reveal(row["secret"]) == "dobre"

    def opener(r):
        spec = json.loads(r["spec"])
        return app.connect(spec["url"], spec["user"], secret.reveal(r["secret"]), spec["folder"])

    app.worker.opener = opener
    app.worker.run_once()
    photos = {r["path"]: r for r in app.index.rows("SELECT * FROM photos")}
    assert set(photos) == {"kot #1.jpg", "plaża/bez_podgladu.png"} and all(p["vector"] for p in photos.values())
    assert photos["kot #1.jpg"]["taken"].startswith("2023-11-1") and photos["kot #1.jpg"]["taken_from"] == "exif"
    assert not any("kot" in line for line in log)  # the preview was enough, the original wasn't downloaded
    assert {line.split()[0] for line in log} == {"PROPFIND", "GET"}  # only reading
    link = app.http.get(f"/api/photo/{photos['kot #1.jpg']['id']}").json()["link"]
    assert link == "https://chmura.example/nc/index.php/f/7"


def test_nextcloud_off_line_keeps_photos():
    def down(request):
        raise httpx.ConnectError("x")

    with pytest.raises(Unavailable, match="nie odpowiada"):
        list(Nextcloud("https://a.b", "u", "p", transport=httpx.MockTransport(down)).scan())


def test_nextcloud_login_page_is_not_an_empty_folder():
    """A captive portal or a proxy answers 200 or a redirect. Treating it as an empty listing would drop the index."""
    for answer in (httpx.Response(200, text="<html>Zaloguj</html>"), httpx.Response(302, headers={"location": "http://x"}),
                   httpx.Response(207, text="<html><br></html>")):
        with pytest.raises(Unavailable):
            list(Nextcloud("https://a.b", "u", "p", transport=httpx.MockTransport(lambda r, a=answer: a)).scan())
