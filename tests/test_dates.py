from datetime import date

import pytest

from szukacz.dates import from_filename, parse

TODAY = date(2026, 12, 22)  # a Tuesday


def d(text: str) -> date:
    return date.fromisoformat(text)


@pytest.mark.parametrize("query,text,start,end", [
    ("pies nad morzem w lipcu 2024", "pies nad morzem", "2024-07-01", "2024-07-31"),
    ("Tort z 12 maja 2023 r.", "Tort", "2023-05-12", "2023-05-12"),
    ("paragon 03.11.2025", "paragon", "2025-11-03", "2025-11-03"),
    ("2025-11-03 paragon", "paragon", "2025-11-03", "2025-11-03"),
    ("góry w październiku 2022 roku", "góry", "2022-10-01", "2022-10-31"),
    ("rower latem 2021", "rower", "2021-06-01", "2021-08-31"),
    ("wakacje 2023", "", "2023-07-01", "2023-08-31"),
    ("jezioro 2019", "jezioro", "2019-01-01", "2019-12-31"),
    ("zdjęcia z wczoraj", "", "2026-12-21", "2026-12-21"),
    ("kot dzisiaj", "kot", "2026-12-22", "2026-12-22"),
    ("notatki z zeszłego tygodnia", "notatki", "2026-12-14", "2026-12-20"),
    ("tablica w tym tygodniu", "tablica", "2026-12-21", "2026-12-27"),
    ("obiad w zeszłym miesiącu", "obiad", "2026-11-01", "2026-11-30"),
    ("samochód w zeszłym roku", "samochód", "2025-01-01", "2025-12-31"),
    ("z ostatnich 10 dni", "", "2026-12-12", "2026-12-22"),
    ("choinka dwa lata temu", "choinka", "2024-01-01", "2024-12-31"),
    ("mecz 3 miesiące temu", "mecz", "2026-09-01", "2026-09-30"),
    ("rachunek sprzed tygodnia, tydzień temu", "rachunek sprzed tygodnia", "2026-12-12", "2026-12-18"),
    ("luty 2024", "", "2024-02-01", "2024-02-29"),
])
def test_one_range(query, text, start, end):
    f = parse(query, TODAY)
    assert (f.text, f.ranges) == (text, [(d(start), d(end))])


@pytest.mark.parametrize("query", [
    "pies na plaży", "zima w górach", "lato nad jeziorem", "hasło do wifi", "3 koty", "majonez", "lipa w parku",
    "marchewka", "ul. Lipowa 12", "rok urodzenia", "31.02.2024", "przepis na 2050 pierogów", "",
])
def test_no_date(query):
    f = parse(query, TODAY)
    assert f.text == query and not f.ranges and TODAY in f


def test_month_without_year_means_any_year():
    f = parse("grzyby we wrześniu", TODAY)
    assert f.text == "grzyby" and d("2019-09-15") in f and d("2025-09-01") in f and d("2025-10-01") not in f
    birthday = parse("29 lutego", TODAY)
    assert d("2024-02-29") in birthday and d("2024-02-28") not in birthday


def test_winter_is_at_both_ends_of_a_year():
    f = parse("narty zimą 2024", TODAY)
    assert f.text == "narty" and all(d(x) in f for x in ("2023-12-30", "2024-02-29", "2024-12-24"))
    assert d("2024-07-01") not in f


@pytest.mark.parametrize("name,day", [
    ("IMG_20240712_153012.jpg", "2024-07-12"), ("Screenshot 2024-07-12 at 10.png", "2024-07-12"),
    ("IMG-20230101-WA0003.jpg", "2023-01-01"), ("DSC01234.jpg", None), ("20241399.jpg", None),
    ("1020240712345.jpg", None), ("20230231.jpg", None),
])
def test_date_in_file_name(name, day):
    assert from_filename(name) == (d(day) if day else None)
