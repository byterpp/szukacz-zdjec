"""Downloads SigLIP 2 (785 MB, Apache-2.0, by Google) to models/siglip2 and checks SHA-256. Needed once."""

import hashlib
import sys
from pathlib import Path

import httpx

BASE = ("https://huggingface.co/onnx-community/siglip2-base-patch16-256-ONNX/resolve/"
        "d1114256522a37ffa257a0a58017348ab0058db2/")
FILES = {
    "onnx/text_model_fp16.onnx": "80954edffdc689599e5d5bc6a1738380bc9e8139a18e5c8892485f248b6b4890",
    "onnx/vision_model_fp16.onnx": "fe9ad8020a6d3d98d394c9be8f07064066135fc2f87ec11692de0b677c0ac4db",
    "tokenizer.json": "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322",
}
OUT = Path(__file__).resolve().parents[1] / "models" / "siglip2"


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, expected in FILES.items():
        target = OUT / Path(name).name
        if target.is_file() and sha256(target) == expected:
            print(f"{target.name}: jest")
            continue
        part = target.with_suffix(".part")
        with httpx.stream("GET", BASE + name, follow_redirects=True, timeout=60) as r, open(part, "wb") as f:
            r.raise_for_status()
            total, got = int(r.headers.get("content-length", 0)), 0
            for chunk in r.iter_bytes(1 << 20):
                got += f.write(chunk)
                print(f"\r{target.name}: {got / 1e6:.0f} / {total / 1e6:.0f} MB", end="", flush=True)
        print()
        if sha256(part) != expected:
            part.unlink()
            print("Plik pobrał się z błędem. Uruchom skrypt jeszcze raz.")
            return 1
        part.replace(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
