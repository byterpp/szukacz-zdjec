# szukacz-zdjec

[Polski](README.pl.md)

Private photo search in Polish. Type `pies na plaży w lipcu 2024` ("dog on the beach in July 2024") or
`hasło do wifi` ("wifi password") and get the picture. It searches by **what is in the photo**, by **text on it** and
by **date**, with no tagging. Everything runs on your own computer: photos, index and queries are never sent anywhere.

The interface is in Polish. Queries can be in other languages too, but only Polish was measured.

## How it works

```
photo ─┬─► SigLIP 2 ─► 768 numbers describing the content ─┐
       ├─► PP-OCRv6 ─► text ───────────────────────────────┼─► SQLite (vectors, FTS5, thumbnails)
       └─► EXIF / file name ─► date ───────────────────────┘
query ─► date cut out of the sentence ─► similarity to photos + matching words ─► ranking
```

| Module | What it does |
|---|---|
| `models.py` | both models through ONNX Runtime (DirectML or CPU), no PyTorch |
| `search.py` | hybrid ranking: image similarity + words weighted by rarity |
| `dates.py` | Polish dates: `w zeszłym tygodniu`, `latem 2022`, `12 maja`, `dwa lata temu` |
| `indexer.py` | background work: list files, look at photos (search works from here on), then read text |
| `sources.py` | read-only sources: local folders and Nextcloud (WebDAV) |
| `web.py`, `static/index.html` | Starlette server on 127.0.0.1 and one plain HTML/JS page |

## What measuring changed

Looking at real results for short queries showed two problems that the usual caption benchmark hides:

- **Polish words read as English.** `pies` (dog) found buns, `rower` (bicycle) found people rowing. Each query is now
  also embedded inside a Polish sentence, *na zdjęciu jest …* ("the photo shows …").
- **Documents matched everything.** Pictures of text were close to any query and crowded out photos. The average
  similarity to 120 ordinary phrases (`bank.txt`) is now subtracted. It costs one vector subtraction per query.

## Results

`scripts/evaluate.py`: 3600 photos from [Crossmodal-3600](https://google.github.io/crossmodal-3600/) with human-written
captions, mixed with 60 generated pictures of Polish text.

| Test | Result |
|---|---|
| Short query (35 everyday words), share of right photos in the top 10 | **82%** (66% without the two fixes) |
| Full Polish caption (1200), its photo ranked first / in the top 10 | 64% / 91% |
| Query for text on a picture (15), all matching pictures ranked first | 15 of 15 |

Limits of these numbers: the query wording, text weight and threshold were chosen on the same data, so expect somewhat
less on other photos. For short queries a photo counts as right when an English caption mentions the thing. The pictures
with text are synthetic, and real photos of documents are harder.

Indexing all 3660 pictures took 340 s on an RTX 4070 SUPER, nearly all of it OCR. A query takes about 16 ms per
sentence embedding on the CPU.

## Privacy and safety

- Sources are only read. An unplugged disk, a server error or a broken listing never removes photos from the index.
- The server listens on 127.0.0.1 and rejects requests from other websites, including DNS rebinding.
- The Nextcloud app password is encrypted with Windows DPAPI. Redirects are not followed, so it can't leak elsewhere.
- Text of removed photos is really erased from the index (SQLite `secure_delete`, also for FTS5).
- The index in `dane/` is **not encrypted** and may contain, for example, passwords from screenshots.

Nextcloud support has so far been tested only against a simulated server. Videos are not searched.

## Running it

Windows 10/11 with Python 3.11: double-click `Szukacz zdjęć.cmd`. The first start installs the program and downloads the
model (about 1 GB in total), then opens the page in the browser.

Tests need no models and no internet:

```
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -e .[dev]
.venv\Scripts\python -m pytest
```

Models: [SigLIP 2](https://huggingface.co/google/siglip2-base-patch16-256) (Google, Apache-2.0) and PP-OCRv6 through
[RapidOCR](https://github.com/RapidAI/RapidOCR) (Apache-2.0). Code: MIT.
