"""Background worker: lists the sources, then looks at new pictures, then reads the text on them."""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from . import dates, images, secret
from .db import Index
from .models import Ocr, Siglip, pixels
from .sources import LocalFolder, Nextcloud, Unavailable

log = logging.getLogger("szukacz")
BATCH = 32
SEE_SIDE, READ_SIDE = 512, 2000  # picture sizes for the two models
EVERY = 600  # seconds between automatic scans


def open_source(row):
    spec = json.loads(row["spec"])
    if row["kind"] == "folder":
        return LocalFolder(spec["path"])
    return Nextcloud(spec["url"], spec["user"], secret.reveal(row["secret"]), spec["folder"])


def when_taken(picture: images.Picture, path: str, remote_taken: float | None, modified: float) -> tuple[str, str]:
    """The camera's date is best. A file date is often only the day of download, so it comes last."""
    if picture.taken:
        return picture.taken.isoformat(timespec="seconds"), "exif"
    if day := dates.from_filename(path.rpartition("/")[2]):
        return day.isoformat(), "name"
    if remote_taken:
        return datetime.fromtimestamp(remote_taken).isoformat(timespec="seconds"), "exif"
    return datetime.fromtimestamp(modified).isoformat(timespec="seconds"), "file"


class Indexer:
    def __init__(self, index: Index, siglip: Siglip, ocr: Ocr, opener=open_source):
        self.index, self.siglip, self.ocr, self.opener = index, siglip, ocr, opener
        self.stage, self.done, self.todo = "", 0, 0  # for the progress bar
        self.problems: dict[int, str] = {}  # source id -> why it can't be read now
        self._wake, self._stop = threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._loop, name="indexer", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(timeout=20)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                self.run_once()
            except Exception:
                log.exception("indexing failed")
                self.problems[0] = "Indeksowanie przerwał błąd. Spróbuję ponownie za kilka minut (szczegóły: log.txt)."
            else:
                self.problems.pop(0, None)
            self.stage = ""
            self._wake.wait(EVERY)

    def run_once(self) -> None:
        opened = []
        try:
            for row in self.index.rows("SELECT * FROM sources ORDER BY id"):
                self.stage = "scan"
                try:
                    source = self.opener(row)
                    opened.append((row["id"], source))
                    # The whole listing first: an interrupted one would look like deleted photos.
                    entries = list(source.scan())
                except (Unavailable, OSError, ValueError) as e:
                    self.problems[row["id"]] = str(e)
                    continue
                self.problems.pop(row["id"], None)
                self.index.sync(row["id"], entries)
            usable = [(i, s) for i, s in opened if i not in self.problems]
            self._phase("see", "vector", usable, SEE_SIDE, BATCH, self._see)
            self.siglip.release_vision()
            self._phase("read", "ocr", usable, READ_SIDE, 4, self._read)
            self.ocr.release()
        finally:
            for _, source in opened:
                source.close()

    def _phase(self, stage, column, sources, side, size, handle) -> None:
        work = [(sid, source, self.index.pending(sid, column)) for sid, source in sources]
        self.stage, self.done, self.todo = stage, 0, sum(len(p) for _, _, p in work)
        with ThreadPoolExecutor(6, thread_name_prefix="decode") as pool:
            for sid, source, photos in work:
                for start in range(0, len(photos), size):
                    if self._stop.is_set():
                        return
                    batch = photos[start:start + size]
                    loaded = list(pool.map(lambda r, s=source: self._load(s, r, side), batch))
                    lost = next((x for x in loaded if isinstance(x, Unavailable)), None)
                    good = [(r, p) for r, p in zip(batch, loaded, strict=True) if isinstance(p, images.Picture)]
                    if good:
                        handle(good)
                    self.done += len(batch)
                    if lost:
                        self.problems[sid] = str(lost)
                        break

    def _load(self, source, row, side):
        try:
            data = source.read(row["path"], row["remote_id"], side)
        except Unavailable as e:
            return e
        except OSError:
            return None  # locked or just deleted: the next scan will tell
        try:
            return images.open_picture(data, side)
        except Exception as e:  # damaged files fail in many ways; one must not stop the rest
            self.index.save_error(row["id"], f"{type(e).__name__}: {e}")
            return None

    def _see(self, batch) -> None:
        vectors = self.siglip.images([pixels(p.image) for _, p in batch])
        for (row, picture), vector in zip(batch, vectors, strict=True):
            taken, taken_from = when_taken(picture, row["path"], row["remote_taken"], row["modified"])
            self.index.save_picture(row["id"], vector, images.thumbnail(picture.image), picture.width, picture.height,
                                    taken, taken_from)

    def _read(self, batch) -> None:
        for row, picture in batch:
            self.index.save_text(row["id"], self.ocr.read(picture.image))
