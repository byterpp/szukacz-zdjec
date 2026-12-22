import os
from datetime import date

import pytest
from fakes import FakeOcr, FakeSiglip, jpeg

from szukacz import images
from szukacz.db import Index
from szukacz.indexer import Indexer
from szukacz.search import search, similar, snippet
from szukacz.sources import Entry, LocalFolder, Unavailable
from szukacz.text import fold, searchable, stem

TODAY = date(2026, 12, 22)


@pytest.fixture
def album(tmp_path):
    root = tmp_path / "zdjęcia"
    (root / "Wakacje Chorwacja").mkdir(parents=True)
    (root / "a.jpg").write_bytes(jpeg("czerwony", exif_date="2024:07:12 10:00:00"))
    (root / "Wakacje Chorwacja" / "IMG_20230805_101010.jpg").write_bytes(jpeg("zielony"))
    (root / "wifi.png").write_bytes(jpeg("niebieski", size=(90, 50), fmt="PNG"))
    index = Index(tmp_path / "i.sqlite")
    source = index.add_source("folder", str(root), {"path": str(root)})
    worker = Indexer(index, FakeSiglip(), FakeOcr({(90, 50): "Sieć: Dom\nHasło do Wi-Fi: Żółw_42"}))
    worker.run_once()
    yield root, index, worker, source
    index.close()


def names(index, result, sure_only=True):
    paths = {r["id"]: r["path"].rpartition("/")[2] for r in index.rows("SELECT id, path FROM photos")}
    return [paths[h.id] for h in result.hits if h.sure or not sure_only]


def ask(index, q):
    return search(index, FakeSiglip().query, q, TODAY)


def test_finds_by_picture_text_folder_and_date(album):
    _, index, _, _ = album
    assert names(index, ask(index, "czerwony"))[0] == "a.jpg"
    for q in ("hasło do wifi", "HASLO WI-FI", "żółw", "hasła wifi"):
        assert names(index, ask(index, q)) == ["wifi.png"], q
    assert names(index, ask(index, "chorwacji")) == ["IMG_20230805_101010.jpg"]
    assert names(index, ask(index, "lipiec 2024")) == ["a.jpg"]
    assert names(index, ask(index, "czerwony w sierpniu 2023"), sure_only=False) == ["IMG_20230805_101010.jpg"]
    assert names(index, ask(index, ""))[1:] == ["a.jpg", "IMG_20230805_101010.jpg"]  # newest first
    assert ask(index, "czerwony 2011").hits == []


def test_text_badge_and_snippet(album):
    _, index, _, _ = album
    assert ask(index, "hasło wifi").hits[0].by_text and not ask(index, "czerwony").hits[0].by_text
    assert snippet("Sieć: Dom\nHasło do Wi-Fi: Żółw_42", "żółw haslo") == "Hasło do Wi-Fi: Żółw_42"
    assert snippet("x" * 50 + " kot " + "y" * 90, "kot").endswith("…")


@pytest.mark.parametrize("q", ['"', "' OR 1", "kot*", "NEAR(", "a:b", "-", "%", "do w na", "🙂", "\0"])
def test_strange_queries_do_not_break(album, q):
    ask(album[1], q)


def test_nothing_is_done_twice(album):
    _, _, worker, _ = album
    seen, read = worker.siglip.seen, worker.ocr.calls
    worker.run_once()
    assert (seen, read) == (3, 3) == (worker.siglip.seen, worker.ocr.calls)


def test_changed_and_deleted_files(album):
    root, index, worker, _ = album
    (root / "wifi.png").unlink()
    (root / "a.jpg").write_bytes(jpeg("niebieski", size=(300, 200)))
    worker.run_once()
    assert names(index, ask(index, "hasło wifi")) == [] and names(index, ask(index, "niebieski"))[0] == "a.jpg"
    assert index.row("SELECT count(*) FROM thumbs")[0] == index.row("SELECT count(*) FROM words")[0] == 2
    assert worker.siglip.seen == 4


def test_unplugged_disk_keeps_the_index(album):
    root, index, worker, source = album
    root.rename(root.with_name("odłączony"))
    worker.run_once()
    assert "nie ma folderu" in worker.problems[source] and len(ask(index, "czerwony").hits) == 3
    root.with_name("odłączony").rename(root)
    worker.run_once()
    assert not worker.problems and worker.siglip.seen == 3


def test_listing_broken_halfway_deletes_nothing(album):
    _, index, _, source = album

    class Broken:
        def scan(self):
            yield Entry("a.jpg", 1, 1)
            raise Unavailable("przerwa")

        def close(self):
            pass

    worker = Indexer(index, FakeSiglip(), FakeOcr(), opener=lambda row: Broken())
    worker.run_once()
    assert worker.problems == {source: "przerwa"} and index.counts()[source]["total"] == 3


def test_damaged_file_does_not_stop_the_rest(album):
    root, index, worker, source = album
    (root / "zepsute.jpg").write_bytes(jpeg()[:200])
    (root / "nieobraz.png").write_bytes(b"to nie jest obraz")
    (root / "nowe.jpg").write_bytes(jpeg("zielony"))
    worker.run_once()
    counts = index.counts()[source]
    assert (counts["total"], counts["seen"], counts["errors"]) == (6, 4, 2)


def test_removed_source_leaves_nothing_behind(album, tmp_path):
    _, index, _, source = album
    index.remove_source(source)
    assert all(index.row(f"SELECT count(*) FROM {t}")[0] == 0 for t in ("photos", "thumbs", "words"))
    assert ask(index, "czerwony").hits == []
    index.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert b"zolw" not in (tmp_path / "i.sqlite").read_bytes()


def test_source_removed_while_indexing(album):
    _, index, worker, source = album
    photo = index.row("SELECT id FROM photos")[0]
    index.remove_source(source)
    index.save_picture(photo, worker.siglip.query("czerwony"), b"x", 1, 1, "2024", "exif")
    index.save_text(photo, "tekst")
    assert index.sync(source, [Entry("a.jpg", 1, 1)]) == (0, 0)
    assert index.row("SELECT count(*) FROM thumbs")[0] == index.row("SELECT count(*) FROM words")[0] == 0


def test_similar(album):
    root, index, worker, _ = album
    (root / "b.jpg").write_bytes(jpeg((200, 40, 40)))
    worker.run_once()
    first = index.row("SELECT id FROM photos WHERE path='a.jpg'")[0]
    assert names(index, similar(index, first), sure_only=False)[:2] == ["a.jpg", "b.jpg"]
    assert similar(index, 999).hits == []


def test_scan_skips_what_it_should(tmp_path):
    for name in ("x.jpg", ".ukryte.jpg", "film.mp4", ".cache/y.jpg", "node_modules/z.png", "OK/w.HEIC"):
        f = tmp_path / name
        f.parent.mkdir(exist_ok=True)
        f.write_bytes(b"1")
    assert [e.path for e in LocalFolder(str(tmp_path)).scan()] == ["OK/w.HEIC", "x.jpg"]


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_cloud_only_files_are_not_downloaded(tmp_path):
    import ctypes
    f = tmp_path / "x.jpg"
    f.write_bytes(b"1")
    assert ctypes.windll.kernel32.SetFileAttributesW(str(f), 0x1000)  # what OneDrive sets, among others
    assert list(LocalFolder(str(tmp_path)).scan()) == []


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_folder_linked_to_itself(tmp_path):
    import _winapi
    (tmp_path / "x.jpg").write_bytes(b"1")
    _winapi.CreateJunction(str(tmp_path), str(tmp_path / "w kółko"))
    assert [e.path for e in LocalFolder(str(tmp_path)).scan()] == ["x.jpg"]


def test_open_picture():
    p = images.open_picture(jpeg(size=(4000, 3000), orientation=6, exif_date="2024:07:12 10:00:00"), 500)
    assert (p.width, p.height) == (3000, 4000) and p.image.size == (375, 500) and p.taken.year == 2024
    assert images.open_picture(jpeg(exif_date="0000:00:00 00:00:00")).taken is None
    assert images.open_picture(jpeg(size=(64, 64), fmt="HEIF"), 500).image.size == (64, 64)
    from PIL import Image
    clear = images.encode(Image.new("RGBA", (10, 10), (0, 0, 0, 0)), "PNG")
    assert images.open_picture(clear).image.getpixel((5, 5)) == (255, 255, 255)


def test_text_helpers():
    assert fold("ŻÓŁĆ Straße İ") == "zolc strase i"
    assert searchable("Wi-Fi: Żółw_42") == "wi-fi: zolw 42 wifi"
    assert stem("faktury") == stem("fakturę") == "faktur" and stem("kot") == "kot" and stem("2024") == "2024"
