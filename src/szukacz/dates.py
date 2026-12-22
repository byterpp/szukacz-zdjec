"""Finds dates in Polish queries: 'pies nad morzem w lipcu 2024' -> ('pies nad morzem', July 2024)."""

from __future__ import annotations

import re
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, timedelta

from .text import fold

FIRST_YEAR = 1990

_MONTHS = ["stycz(?:en|nia|niu)", "lut(?:y|ego|ym)", "mar(?:zec|ca|cu)", "kwie(?:cien|tnia|tniu)", "maj[au]?",
           "czerw(?:iec|ca|cu)", "lip(?:iec|ca|cu)", "sierp(?:ien|nia|niu)", "wrzes(?:ien|nia|niu)",
           "pazdziernik[au]?", "listopad(?:a|zie)?", "grud(?:zien|nia|niu)"]
_SEASONS = {"wiosn[aeyo]|wiosenn\\w+": (3, 5), "lato|lata|latem|lecie": (6, 8), "jesien(?:i|ia)?": (9, 11),
            "wakacj\\w+": (7, 8)}
_UNITS = {"dni|dzien|dnia": 1, "tydzien|tygodni[ea]?": 7, "miesiac[ae]?|miesiecy": 30, "rok|roku|lata|lat": 365}
_NUMBERS = {"dwa": 2, "dwoch": 2, "dwie": 2, "trzy": 3, "trzech": 3, "cztery": 4, "piec": 5}

_PRE = r"\b(?:(?:w|we|z|ze|na|od|podczas|dnia|zrobione|zrobiony)\s+)*"
_YEAR = r"(?P<y>19[89]\d|20\d\d)"
_YEAR_END = r"(?:\s*(?:roku|rok|r\.|r\b))?"
_MONTH = "(?:" + "|".join(f"(?P<m{i}>{m})" for i, m in enumerate(_MONTHS, 1)) + r")\b"
_NUMBER = r"(?:(?P<n>\d{1,3}|" + "|".join(_NUMBERS) + r")\s+)?"
_UNIT = "(?:" + "|".join(f"(?P<u{days}>{p})" for p, days in _UNITS.items()) + r")\b"


@dataclass
class DateFilter:
    text: str  # the query without the date
    label: str = ""  # the date as the user wrote it
    ranges: list[tuple[date, date]] = field(default_factory=list)  # inclusive; empty = no filter

    def __contains__(self, day: date) -> bool:
        return not self.ranges or any(a <= day <= b for a, b in self.ranges)


def _month(year: int, first: int, last: int | None = None) -> tuple[date, date]:
    last = last or first
    return date(year, first, 1), date(year, last, monthrange(year, last)[1])


def _day(year: int, month: int, day: int) -> list[tuple[date, date]]:
    try:
        return [(date(year, month, day),) * 2]
    except ValueError:
        return []


def _back(today: date, months: int) -> tuple[int, int]:
    index = today.year * 12 + today.month - 1 - months
    return index // 12, index % 12 + 1


def _numeric(m, today):
    year, month, day = int(m["y"]), int(m["mm"]), int(m["d"])
    return _day(year, month, day)


def _named_month(m, today):
    month = next(i for i in range(1, 13) if m[f"m{i}"])
    years = [int(m["y"])] if m["y"] else range(FIRST_YEAR, today.year + 1)  # without a year: that month in any year
    if m["d"]:
        return [r for y in years for r in _day(y, month, int(m["d"]))]
    return [_month(y, month) for y in years]


def _season(m, today):
    year = int(m["y"])
    if m["winter"]:  # 'zima 2024' can mean either end of the year
        return [(date(year - 1, 12, 1), _month(year, 2)[1]), (date(year, 12, 1), _month(year + 1, 2)[1])]
    first, last = next(v for i, v in enumerate(_SEASONS.values()) if m[f"s{i}"])
    return [_month(year, first, last)]


def _near(m, today):
    this = m["which"].startswith("ty") or m["which"].startswith("te")
    if m["week"]:
        monday = today - timedelta(days=today.weekday() + (0 if this else 7))
        return [(monday, monday + timedelta(days=6))]
    if m["month"]:
        return [_month(*_back(today, 0 if this else 1))]
    year = today.year - (not this)
    return [(date(year, 1, 1), date(year, 12, 31))]


def _count(m) -> tuple[int, int]:
    n = 1 if not m["n"] else int(m["n"]) if m["n"].isdigit() else _NUMBERS[m["n"]]
    return n, next(d for d in _UNITS.values() if m[f"u{d}"])


def _last(m, today):
    n, days = _count(m)
    return [(today - timedelta(days=n * days), today)]


def _ago(m, today):
    n, days = _count(m)
    if days == 365:
        return [(date(today.year - n, 1, 1), date(today.year - n, 12, 31))]
    if days == 30:
        return [_month(*_back(today, n))]
    middle, slack = today - timedelta(days=n * days), {1: 0, 7: 3}[days]  # 'two weeks ago' is not exact
    return [(middle - timedelta(days=slack), middle + timedelta(days=slack))]


def _relative_day(m, today):
    day = today - timedelta(days={"dz": 0, "wc": 1, "pr": 2}[m["rel"][:2]])
    return [(day, day)]


def _year(m, today):
    year = int(m["y"])
    return [(date(year, 1, 1), date(year, 12, 31))] if FIRST_YEAR <= year <= today.year else []


_SEASON = "(?:" + "|".join(f"(?P<s{i}>{p})" for i, p in enumerate(_SEASONS)) + r"|(?P<winter>zim[aeyo]|zimie))\b"
_RULES = [(re.compile(_PRE + p), f) for p, f in [
    (r"(?P<d>\d{1,2})[./-](?P<mm>\d{1,2})[./-]" + _YEAR + r"\b" + _YEAR_END, _numeric),
    (_YEAR + r"-(?P<mm>\d{1,2})-(?P<d>\d{1,2})\b", _numeric),
    (r"(?:(?P<d>\d{1,2})\s+)?" + _MONTH + r"(?:\s+" + _YEAR + r"\b" + _YEAR_END + ")?", _named_month),
    (_SEASON + r"\s+" + _YEAR + r"\b" + _YEAR_END, _season),
    (r"(?P<which>tym|tego|zeszlym|zeszlego|ubieglym|ubieglego|poprzednim|poprzedniego)\s+"
     r"(?:(?P<week>tygodniu|tygodnia)|(?P<month>miesiacu|miesiaca)|roku)\b", _near),
    (r"(?:ostatni|ostatnich|ostatnie|ostatniego)\s+" + _NUMBER + _UNIT, _last),
    (_NUMBER + _UNIT + r"\s+temu\b", _ago),
    (r"(?P<rel>dzisiaj|dzisiejsz\w+|dzis|przedwczoraj\w*|wczoraj\w*)\b", _relative_day),
    (r"(?<![\d./-])" + _YEAR + r"\b(?![./-]\d)" + _YEAR_END, _year),
]]
_FILLER = {"zdjecia", "zdjecie", "zdjec", "fotki", "fotka", "fotek", "foto", "obrazy", "wszystkie",
           "z", "ze", "w", "we"}


def parse(query: str, today: date | None = None) -> DateFilter:
    """The first date in the query becomes a filter. What remains is the description to look for."""
    today = today or date.today()
    folded = fold(query)
    for pattern, handler in _RULES:
        for m in pattern.finditer(folded):
            ranges = handler(m, today)
            if not ranges:
                continue
            label = re.sub(r"^(?:(?:w|we|z|ze|na|od|podczas|dnia)\s+)+", "", query[m.start():m.end()].strip())
            rest = " ".join((query[:m.start()] + " " + query[m.end():]).split()).strip(" ,.")
            if all(w in _FILLER for w in re.findall(r"\w+", fold(rest))):
                rest = ""
            return DateFilter(rest, label, ranges)
    return DateFilter(query.strip())


_NAME_DATE = re.compile(r"(?<!\d)(19[89]\d|20\d\d)[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])(?!\d)")


def from_filename(name: str) -> date | None:
    """IMG_20240712_153012.jpg, Screenshot 2024-07-12 ..., IMG-20240712-WA0003.jpg"""
    m = _NAME_DATE.search(name)
    try:
        return date(*map(int, m.groups())) if m else None
    except ValueError:
        return None
