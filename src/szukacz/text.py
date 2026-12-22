"""Text normalisation shared by the index, the queries and the date parser."""

from __future__ import annotations

import re
import unicodedata

_SPECIAL = str.maketrans({"ł": "l", "Ł": "l", "ß": "s", "đ": "d", "ø": "o"})


def fold(text: str) -> str:
    """Lower case without diacritics. Every character maps to exactly one, so positions stay valid."""
    out = []
    for ch in text.translate(_SPECIAL):
        base = unicodedata.normalize("NFD", ch)[0].lower()
        out.append(base if len(base) == 1 else ch)
    return "".join(out)


def words(text: str) -> list[str]:
    return re.findall(r"\w+", fold(text))


def searchable(text: str) -> str:
    """What goes into the full-text index. 'Wi-Fi' is stored as 'wi fi wifi', so both spellings find it."""
    folded = fold(unicodedata.normalize("NFC", text)).replace("_", " ")
    joined = [m.replace("-", "") for m in re.findall(r"\w+(?:-\w+)+", folded)]
    return " ".join([folded, *joined])


def stem(word: str) -> str:
    """Cuts a typical Polish ending: 'faktury' and 'fakturę' both become 'faktur'. Used as a prefix, never alone."""
    if word.isdigit() or len(word) < 5:
        return word
    return word[:-2] if len(word) >= 8 else word[:-1]
