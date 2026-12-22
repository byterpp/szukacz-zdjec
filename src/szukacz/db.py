"""The index: one SQLite file with descriptions of pictures as vectors, text found on them, dates and thumbnails."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable
from pathlib import Path

import numpy as np

from .models import DIM
from .sources import Entry
from .text import searchable

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, spec TEXT NOT NULL, secret BLOB);
CREATE TABLE IF NOT EXISTS photos(  -- ids are never reused: browsers cache thumbnails by id
    id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    path TEXT NOT NULL, size INTEGER NOT NULL, modified REAL NOT NULL, remote_id TEXT NOT NULL, remote_taken REAL,
    taken TEXT, taken_from TEXT, width INTEGER, height INTEGER, vector BLOB, ocr TEXT, error TEXT,
    UNIQUE(source_id, path));
CREATE INDEX IF NOT EXISTS photos_taken ON photos(taken);
CREATE TABLE IF NOT EXISTS thumbs(photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE, data BLOB);
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(path, body, tokenize='unicode61');
CREATE TRIGGER IF NOT EXISTS photos_gone AFTER DELETE ON photos BEGIN DELETE FROM words WHERE rowid = old.id; END;
"""


class Index:
    def __init__(self, path: Path | str):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self._vectors: tuple[np.ndarray, np.ndarray] | None = None
        with self.lock, self.db:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA secure_delete=ON")  # text from removed pictures must not linger in the file
            self.db.executescript(_SCHEMA)
            if sqlite3.sqlite_version_info >= (3, 42):  # the full-text index has its own setting for the same
                self.db.execute("INSERT INTO words(words, rank) VALUES ('secure-delete', 1)")

    def close(self) -> None:
        with self.lock:
            self.db.close()

    def rows(self, sql: str, args: Iterable = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute(sql, tuple(args)).fetchall()

    def row(self, sql: str, args: Iterable = ()) -> sqlite3.Row | None:
        return next(iter(self.rows(sql, args)), None)

    # --- sources

    def add_source(self, kind: str, name: str, spec: dict, secret: bytes | None = None) -> int:
        with self.lock, self.db:
            return self.db.execute("INSERT INTO sources(kind, name, spec, secret) VALUES (?, ?, ?, ?)",
                                   (kind, name, json.dumps(spec), secret)).lastrowid

    def remove_source(self, source_id: int) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM sources WHERE id = ?", (source_id,))
            self._vectors = None

    # --- indexing

    def sync(self, source_id: int, entries: list[Entry]) -> tuple[int, int]:
        """Makes the index match a complete listing of the source. Returns (new or changed, removed)."""
        with self.lock, self.db:
            if not self.db.execute("SELECT 1 FROM sources WHERE id = ?", (source_id,)).fetchone():
                return 0, 0  # removed by the user during the scan
            known = {r["path"]: r for r in self.db.execute(
                "SELECT id, path, size, modified FROM photos WHERE source_id = ?", (source_id,))}
            changed = 0
            for e in entries:
                old = known.pop(e.path, None)
                if old and old["size"] == e.size and abs(old["modified"] - e.modified) < 1:
                    continue
                changed += 1
                if old:
                    self.db.execute("DELETE FROM photos WHERE id = ?", (old["id"],))
                new = self.db.execute(
                    "INSERT INTO photos(source_id, path, size, modified, remote_id, remote_taken) VALUES (?,?,?,?,?,?)",
                    (source_id, e.path, e.size, e.modified, e.remote_id, e.taken)).lastrowid
                self.db.execute("INSERT INTO words(rowid, path, body) VALUES (?, ?, '')", (new, searchable(e.path)))
            self.db.executemany("DELETE FROM photos WHERE id = ?", [(r["id"],) for r in known.values()])
            if changed or known:
                self._vectors = None
            return changed, len(known)

    def pending(self, source_id: int, column: str) -> list[sqlite3.Row]:
        """Photos still without a vector or without OCR, newest first."""
        extra = {"vector": "", "ocr": "AND vector IS NOT NULL"}[column]
        return self.rows(f"SELECT id, path, modified, remote_id, remote_taken FROM photos WHERE source_id = ? "
                         f"AND {column} IS NULL AND error IS NULL {extra} ORDER BY modified DESC", (source_id,))

    def save_picture(self, photo_id: int, vector: np.ndarray, thumb: bytes, width: int, height: int,
                     taken: str, taken_from: str) -> None:
        with self.lock, self.db:
            done = self.db.execute(
                "UPDATE photos SET vector=?, width=?, height=?, taken=?, taken_from=? WHERE id=?",
                (vector.astype(np.float16).tobytes(), width, height, taken, taken_from, photo_id)).rowcount
            if done:  # the source may have been removed in the meantime
                self.db.execute("INSERT OR REPLACE INTO thumbs VALUES (?, ?)", (photo_id, thumb))
                self._vectors = None

    def save_text(self, photo_id: int, text: str) -> None:
        with self.lock, self.db:
            if self.db.execute("UPDATE photos SET ocr=? WHERE id=?", (text, photo_id)).rowcount:
                self.db.execute("UPDATE words SET body=? WHERE rowid=?", (searchable(text), photo_id))

    def save_error(self, photo_id: int, message: str) -> None:
        with self.lock, self.db:
            self.db.execute("UPDATE photos SET error=? WHERE id=?", (message[:300], photo_id))

    # --- reading

    def vectors(self) -> tuple[np.ndarray, np.ndarray]:
        """(photo ids, one unit vector per row), kept in memory until something changes."""
        with self.lock:
            if self._vectors is None:
                rows = self.db.execute("SELECT id, vector FROM photos WHERE vector IS NOT NULL ORDER BY id").fetchall()
                data = np.frombuffer(b"".join(r["vector"] for r in rows), np.float16).reshape(-1, DIM)
                self._vectors = np.array([r["id"] for r in rows], np.int64), data.astype(np.float32)
            return self._vectors

    def ids_with_word(self, prefix: str) -> list[int]:
        quoted = '"' + prefix.replace('"', "") + '"'
        return [r[0] for r in self.rows("SELECT rowid FROM words WHERE words MATCH ?", (quoted + "*",))]

    def counts(self) -> dict[int, dict]:
        return {r["source_id"]: dict(r) for r in self.rows(
            "SELECT source_id, count(*) AS total, count(vector) AS seen, count(ocr) AS read, count(error) AS errors "
            "FROM photos GROUP BY source_id")}
