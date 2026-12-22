"""Ranking: how well the picture matches the description, plus words found on the picture or in its path."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import numpy as np

from . import dates
from .db import Index
from .text import fold, stem, words

TEXT_WEIGHT = 0.2  # chosen with scripts/evaluate.py
SURE = 0.055  # score above which a picture usually does show what was asked for (scripts/evaluate.py)
STOP = set("a aby albo ale bez by co czy dla do gdzie i ich jak jest już k ku lub ma mi mnie moja moje mój na nad nie "
           "o od oraz po pod przed przez przy są się ta tam te ten to tu u w we z za ze że the of in on and with "
           "zdjęcie zdjęcia fotka zrzut ekranu ekran screen napis napisem tekst tekstem".split())
STOP = {fold(w) for w in STOP}


@dataclass
class Hit:
    id: int
    score: float
    sure: bool
    by_text: bool


@dataclass
class Result:
    hits: list[Hit]
    text: str = ""
    date_label: str = ""


def query_words(text: str) -> list[str]:
    return list(dict.fromkeys(w for w in words(text.replace("_", " ")) if w not in STOP))


def text_scores(index: Index, text: str, total: int) -> dict[int, float]:
    """0..1 per photo: which share of the query's words it contains. Rare words count more."""
    wanted = query_words(text)
    found: dict[int, float] = {}
    weights = 0.0
    for word in wanted:
        ids = index.ids_with_word(stem(word))
        weight = math.log(1 + total / (1 + len(ids)))
        weights += weight
        for i in ids:
            found[i] = found.get(i, 0) + weight
    return {i: s / weights for i, s in found.items()} if weights else {}


def _in_range(index: Index, when: dates.DateFilter) -> set[int]:
    where = " OR ".join(["taken BETWEEN ? AND ?"] * len(when.ranges))
    args = [x for a, b in when.ranges for x in (a.isoformat(), b.isoformat() + "T99")]
    return {r[0] for r in index.rows(f"SELECT id FROM photos WHERE vector IS NOT NULL AND ({where})", args)}


def search(index: Index, embed, query: str, today: date | None = None) -> Result:
    """`embed` is Siglip.query. An empty description lists photos from newest to oldest."""
    when = dates.parse(query, today)
    allowed = _in_range(index, when) if when.ranges else None
    if not when.text:
        rows = index.rows("SELECT id FROM photos WHERE vector IS NOT NULL ORDER BY taken DESC, id DESC")
        hits = [Hit(r[0], 0, True, False) for r in rows if allowed is None or r[0] in allowed]
        return Result(hits, "", when.label)

    ids, matrix = index.vectors()
    if not len(ids):
        return Result([], when.text, when.label)
    picture = matrix @ embed(when.text)
    by_text = text_scores(index, when.text, len(ids))
    text = np.array([by_text.get(int(i), 0.0) for i in ids], np.float32)
    return Result(_ranked(ids, picture, text, allowed), when.text, when.label)


def similar(index: Index, photo_id: int) -> Result:
    ids, matrix = index.vectors()
    at = np.flatnonzero(ids == photo_id)
    if not len(at):
        return Result([])
    closeness = matrix @ matrix[at[0]]
    order = np.argsort(-closeness, kind="stable")
    return Result([Hit(int(ids[i]), float(closeness[i]), bool(closeness[i] > 0.75), False) for i in order])


def _ranked(ids, picture, text, allowed) -> list[Hit]:
    score = picture + TEXT_WEIGHT * text
    hits = []
    for i in np.argsort(-score, kind="stable"):
        photo = int(ids[i])
        if allowed is None or photo in allowed:
            strong_text = bool(text[i] >= 0.6)
            hits.append(Hit(photo, float(score[i]), bool(picture[i] >= SURE) or strong_text, strong_text))
    hits.sort(key=lambda h: not h.sure)  # stable: the certain ones first, each group still by score
    return hits


def snippet(ocr: str, text: str, width: int = 90) -> str:
    """The line of text on the picture that best matches the query."""
    stems = [stem(w) for w in query_words(text)]
    best, best_count = "", 0
    for line in ocr.splitlines():
        have = words(line.replace("_", " "))
        count = sum(any(w.startswith(s) for w in have) for s in stems)
        if count > best_count:
            best, best_count = line.strip(), count
    return best if len(best) <= width else best[:width - 1] + "…"
