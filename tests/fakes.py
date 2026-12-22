"""Stand-ins for the models, so that the tests need no downloads: a 'photo' of a colour matches the colour's name."""

from io import BytesIO

import numpy as np
from PIL import Image

from szukacz.models import DIM

COLOURS = {"czerwony": (220, 20, 20), "zielony": (20, 200, 20), "niebieski": (20, 20, 220)}


def jpeg(colour="czerwony", size=(80, 60), exif_date=None, orientation=None, fmt="JPEG") -> bytes:
    im = Image.new("RGB", size, COLOURS.get(colour, colour))
    exif = Image.Exif()
    if exif_date:
        exif.get_ifd(0x8769)[0x9003] = exif_date
    if orientation:
        exif[0x0112] = orientation
    out = BytesIO()
    im.save(out, fmt, exif=exif)
    return out.getvalue()


class FakeSiglip:
    def __init__(self):
        self.seen = 0

    def images(self, batch):
        self.seen += len(batch)
        out = np.zeros((len(batch), DIM), np.float32)
        for row, px in zip(out, batch, strict=True):
            row[:3] = (px.mean((1, 2)) + 1) / 2
        return out / np.linalg.norm(out, axis=1, keepdims=True)

    def query(self, text):
        out = np.zeros(DIM, np.float32)
        for word, rgb in COLOURS.items():
            if word in text.lower():
                out[:3] += np.array(rgb) / 255
        return out / (np.linalg.norm(out) or 1) - 0.5 * np.eye(1, DIM, 700, np.float32)[0]

    def release_vision(self):
        pass


class FakeOcr:
    """'Reads' the text given for a picture size, because a size survives decoding."""

    def __init__(self, texts=None):
        self.texts, self.calls = texts or {}, 0

    def read(self, image):
        self.calls += 1
        return self.texts.get(image.size, "")

    def release(self):
        pass
