"""Starts the program and opens it in the browser: python -m szukacz"""

from __future__ import annotations

import argparse
import logging
import socket
import sys
import threading
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

import httpx
import uvicorn

from .db import Index
from .indexer import Indexer
from .models import Ocr, Siglip
from .web import create_app

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    p = argparse.ArgumentParser(prog="szukacz", description="Prywatna wyszukiwarka zdjęć")
    p.add_argument("--data", type=Path, default=ROOT / "dane", help="folder z indeksem")
    p.add_argument("--models", type=Path, default=ROOT / "models" / "siglip2")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--cpu", action="store_true", help="nie używaj karty graficznej")
    p.add_argument("--no-browser", action="store_true")
    args = p.parse_args()
    url = f"http://127.0.0.1:{args.port}/"

    args.data.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(args.data / "log.txt", maxBytes=500_000, backupCount=1, encoding="utf-8")]
    if sys.stderr:  # there is none under pythonw
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.WARNING, handlers=handlers, format="%(asctime)s %(levelname)s %(message)s")

    if _already_running(url):
        if not args.no_browser:
            webbrowser.open(url)
        return 0
    if not (args.models / "vision_model_fp16.onnx").is_file():
        logging.error("Brak modeli w %s. Uruchom: python scripts/download_models.py", args.models)
        return 1

    listener = socket.socket()
    try:
        listener.bind(("127.0.0.1", args.port))
    except OSError:
        logging.error("Port %s jest zajęty przez inny program. Wybierz inny: --port 8766", args.port)
        return 1

    index = Index(args.data / "indeks.sqlite")
    indexer = Indexer(index, Siglip(args.models, gpu=not args.cpu), Ocr(gpu=not args.cpu))
    server = uvicorn.Server(uvicorn.Config(None, log_config=None, access_log=False, timeout_graceful_shutdown=3))
    server.config.app = create_app(index, indexer, on_quit=lambda: setattr(server, "should_exit", True))
    indexer.start()
    threading.Thread(target=indexer.siglip.query, args=("start",), daemon=True).start()  # makes the first search quick
    if not args.no_browser:
        webbrowser.open(url)  # the socket is bound; the browser waits the moment until the server answers
    listener.listen(64)
    try:
        server.run(sockets=[listener])
    finally:
        indexer.stop()
        index.close()
    return 0


def _already_running(url: str) -> bool:
    try:
        return "sources" in httpx.get(url + "api/state", timeout=2).json()
    except (httpx.HTTPError, ValueError):
        return False


if __name__ == "__main__":
    sys.exit(main())
