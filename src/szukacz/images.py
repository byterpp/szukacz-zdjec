"""Opening pictures: rotation, iPhone's HEIC, dates from EXIF, thumbnails."""

from __future__ import annotations

import io
import warnings
from dataclasses import dataclass
from datetime import datetime

import pillow_heif
from PIL import Image, ImageOps

pillow_heif.register_heif_opener()
# Pillow refuses pictures over twice this limit (decompression bombs) and warns below it. Phones make 200 MP photos.
Image.MAX_IMAGE_PIXELS = 110_000_000
warnings.simplefilter("ignore", Image.DecompressionBombWarning)

EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif", ".bmp", ".tif", ".tiff"}
IN_BROWSER = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
THUMB = 400


@dataclass
class Picture:
    image: Image.Image  # upright RGB, possibly smaller than the original
    width: int  # of the original, upright
    height: int
    taken: datetime | None  # from EXIF


def open_picture(data: bytes, max_side: int | None = None) -> Picture:
    """Decodes a picture. With max_side a JPEG is decoded at reduced size, which is several times faster."""
    image = Image.open(io.BytesIO(data))
    width, height = image.size
    exif = image.getexif()
    taken = _exif_date(exif)
    if exif.get(0x0112, 1) >= 5:  # rotated by 90 degrees
        width, height = height, width
    if max_side:
        image.draft("RGB", (max_side, max_side))
    image = ImageOps.exif_transpose(image)
    if max_side and max(image.size) > max_side:
        image.thumbnail((max_side, max_side), Image.Resampling.BILINEAR, reducing_gap=2)
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:  # screenshots and logos: on white
        rgba = image.convert("RGBA")
        image = Image.new("RGB", rgba.size, "white")
        image.paste(rgba, mask=rgba.getchannel("A"))
    return Picture(image.convert("RGB"), width, height, taken)


def _exif_date(exif) -> datetime | None:
    raw = exif.get_ifd(0x8769).get(0x9003) or exif.get(0x0132)
    try:
        taken = datetime.strptime(str(raw).strip("\0 ")[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None
    return taken if taken.year >= 1990 else None  # cameras with an empty battery say 1970 or 1980


def thumbnail(image: Image.Image) -> bytes:
    small = image.copy()
    small.thumbnail((THUMB, THUMB), Image.Resampling.LANCZOS)
    return encode(small, "WEBP", quality=78)


def encode(image: Image.Image, fmt: str, **options) -> bytes:
    out = io.BytesIO()
    image.save(out, fmt, **options)
    return out.getvalue()
