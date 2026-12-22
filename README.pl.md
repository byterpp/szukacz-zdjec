# Szukacz zdjęć

[English](README.md)

Wpisujesz po polsku, czego szukasz, i dostajesz zdjęcie: `pies na plaży w lipcu 2024`, `hasło do wifi`,
`gwarancja na pralkę`, `Chorwacja 2023`. Wszystko dzieje się na Twoim komputerze. Zdjęcia, opisy i zapytania
nigdzie nie są wysyłane.

## Uruchomienie

Kliknij dwa razy **`Szukacz zdjęć.cmd`**. Otworzy się strona w przeglądarce, w której wybierasz foldery.
Program wyłączasz przyciskiem **Foldery → Wyłącz program**.

Za pierwszym razem, jeśli brakuje programu lub modelu, skrypt sam je pobierze (ok. 1 GB). Potrzebny jest
Windows 10/11 i Python 3.11 z python.org. Karta graficzna przyspiesza oglądanie zdjęć, ale nie jest konieczna.

## Co potrafi

- **Szuka po tym, co widać** na zdjęciu, bez żadnego podpisywania ani tagowania.
- **Szuka po tekście ze zdjęcia**: zrzuty ekranu, faktury, bilety, tablice. Polskie znaki i odmiana słów nie
  przeszkadzają, a tekst można skopiować.
- **Rozumie daty**: `w zeszłym tygodniu`, `latem 2022`, `12 maja`, `dwa lata temu`, `03.11.2025`.
- **Szuka po nazwach folderów i plików** oraz znajduje **podobne zdjęcia**.
- **Nextcloud**: czyta zdjęcia z serwera (np. kopię telefonu). Używa podglądów, więc nie pobiera całych plików.
  Ta część jest na razie sprawdzona tylko na udawanym serwerze.
- Nowe zdjęcia dodaje sam: przy starcie i co 10 minut.

Filmów nie przeszukuje. Pliki OneDrive, które są tylko w chmurze, pomija, żeby ich nie pobierać.

## Bezpieczeństwo

- Zdjęcia są tylko czytane. „Usuń” przy folderze usuwa go z wyszukiwarki, a nie z dysku.
- Indeks z miniaturami i odczytanym tekstem leży w `dane/`. **Nie jest zaszyfrowany**, a może zawierać np. hasła
  ze zrzutów ekranu, więc nie udostępniaj tego folderu.
- Hasło aplikacji Nextcloud jest szyfrowane przez Windows (DPAPI) i działa tylko na Twoim koncie.
- Strona działa pod adresem 127.0.0.1. Inne komputery i inne strony w przeglądarce nie mają do niej dostępu.

## Jak to działa

```
zdjęcie ─┬─► SigLIP 2 ──► 768 liczb opisujących treść ─┐
         ├─► PP-OCRv6 ─► tekst ────────────────────────┼─► SQLite (dane/indeks.sqlite)
         └─► EXIF / nazwa pliku ─► data ───────────────┘
zapytanie ─► data wycięta z tekstu ─► podobieństwo do zdjęć + pasujące słowa ─► wyniki
```

| Plik | Co robi |
|---|---|
| `models.py` | oba modele przez ONNX Runtime (DirectML albo procesor), bez PyTorcha |
| `search.py` | ranking: podobieństwo obrazu + słowa ważone rzadkością |
| `dates.py` | polskie daty w zapytaniach i w nazwach plików |
| `indexer.py` | praca w tle: lista plików, potem oglądanie, potem czytanie tekstu |
| `sources.py` | foldery na dysku i Nextcloud (WebDAV) |
| `web.py`, `static/index.html` | lokalny serwer i strona |

Dwie poprawki, które najwięcej dały:

- **„Pies” znajdował bułki, a „rower” wioślarzy**, bo model czytał krótkie słowa po angielsku (*pies* to placki,
  *rower* to wioślarz). Dlatego każde hasło jest też czytane jako „na zdjęciu jest …”.
- **Zdjęcia dokumentów pasowały do wszystkiego.** Od wyniku odejmuję więc to, jak bardzo zdjęcie pasuje do
  120 zwykłych haseł z `bank.txt`.

## Sprawdzona skuteczność

`scripts/evaluate.py`, 3600 zdjęć ze zbioru [Crossmodal-3600](https://google.github.io/crossmodal-3600/) i 60
narysowanych obrazów z polskim tekstem:

| Test | Wynik |
|---|---|
| Pełny polski opis zdjęcia (1200 opisów) → właściwe zdjęcie na 1. miejscu / w pierwszej 10 | 64% / 91% |
| Krótkie hasło (35 haseł) → trafne zdjęcia w pierwszej 10 | 82% (bez poprawek 66%) |
| Hasło do tekstu na obrazie (15 haseł) → wszystkie właściwe obrazy na początku | 15 z 15 |

Zapytania, szablon hasła, waga tekstu i próg „pasuje” były dobierane na tych samych danych, więc na innych
zdjęciach wyniki mogą być trochę słabsze. Obrazy z tekstem są sztuczne; prawdziwe zdjęcia bywają trudniejsze.

## Dla programisty

```
.venv\Scripts\python -m pip install -e .[dev]
.venv\Scripts\python -m pytest
.venv\Scripts\ruff check .
```

Testy nie wymagają modeli ani internetu. Program ma opcje `--port`, `--data`, `--cpu`, `--no-browser`.

Modele: [SigLIP 2](https://huggingface.co/google/siglip2-base-patch16-256) (Google, Apache-2.0),
[PP-OCRv6 przez RapidOCR](https://github.com/RapidAI/RapidOCR) (Apache-2.0). Kod: MIT.
