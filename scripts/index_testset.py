"""Indexes the test photos (testdata/xm3600) with the real indexer. Used by evaluate.py."""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from szukacz.db import Index  # noqa: E402
from szukacz.indexer import Indexer  # noqa: E402
from szukacz.models import Ocr, Siglip  # noqa: E402

index = Index(ROOT / "testdata" / "index.sqlite")
if not index.rows("SELECT 1 FROM sources"):
    index.add_source("folder", "xm3600", {"path": str(ROOT / "testdata" / "xm3600" / "images")})
    index.add_source("folder", "screens", {"path": str(ROOT / "testdata" / "screens")})
worker = Indexer(index, Siglip(ROOT / "models" / "siglip2"), Ocr(gpu=True))
started = time.time()
worker.run_once()
print(f"{time.time() - started:.0f} s", index.counts(), worker.problems)
