"""The two models: SigLIP 2 (what is in a picture) and PP-OCR (what is written on it). ONNX, no PyTorch needed."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np
from PIL import Image

SIZE = 256  # SigLIP input
TOKENS = 64
# The bare word alone is often read as English: 'pies' finds pastry and 'rower' finds rowing. The sentence prevents it.
WORDINGS = ("{}", "na zdjęciu jest {}")
DIM = 768


def _session(path: Path, gpu: bool):
    import onnxruntime as ort
    ort.disable_telemetry_events()  # on by default in the Windows builds
    options = ort.SessionOptions()
    options.log_severity_level = 3
    wanted = ["DmlExecutionProvider", "CUDAExecutionProvider"] if gpu else []
    available = ort.get_available_providers()
    providers = [p for p in wanted if p in available]
    if "DmlExecutionProvider" in providers:  # both are required by DirectML
        options.enable_mem_pattern = False
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    # This fusion crashes onnxruntime 1.24 on half-precision models when they run on the CPU.
    return ort.InferenceSession(str(path), options, providers=[*providers, "CPUExecutionProvider"],
                                disabled_optimizers=[] if providers else ["SimplifiedLayerNormFusion"])


def _unit(x: np.ndarray) -> np.ndarray:
    return (x / np.linalg.norm(x, axis=1, keepdims=True)).astype(np.float32)


def pixels(image: Image.Image) -> np.ndarray:
    """[3, 256, 256] in -1..1. SigLIP was trained on squashed squares, so nothing is cropped away."""
    small = image.convert("RGB").resize((SIZE, SIZE), Image.Resampling.BILINEAR)
    return (np.asarray(small, np.float32) / 127.5 - 1).transpose(2, 0, 1)


class Siglip:
    """Puts pictures and sentences into one space: a picture lies close to its description, in many languages."""

    def __init__(self, folder: Path, gpu: bool = True):
        self.folder, self.gpu = Path(folder), gpu
        self._vision = self._text = self._tokenizer = None
        self._lock = threading.Lock()
        self._typical: np.ndarray | None = None

    def images(self, batch: list[np.ndarray]) -> np.ndarray:
        with self._lock:
            self._vision = self._vision or _session(self.folder / "vision_model_fp16.onnx", self.gpu)
            out = self._vision.run(["pooler_output"], {"pixel_values": np.stack(batch)})[0]
        if not np.isfinite(out).all():
            raise RuntimeError("model obrazu zwrócił błędne liczby")
        return _unit(out)

    def release_vision(self) -> None:
        """Frees GPU memory when there is nothing left to index."""
        with self._lock:
            self._vision = None

    def query(self, description: str) -> np.ndarray:
        """The vector whose dot product with a picture says how much better than usual the description fits it.

        Some pictures (documents, blank walls) are fairly close to any sentence and would show up in every search. So
        their closeness to typical sentences (bank.txt) is subtracted, which is the same as subtracting one vector here.
        """
        if self._typical is None:
            bank = (Path(__file__).parent / "bank.txt").read_text(encoding="utf-8").splitlines()
            self._typical = np.mean([self.text(line) for line in bank], axis=0)
        both = sum(self.text(w.format(description)) for w in WORDINGS)
        return (both / np.linalg.norm(both) - self._typical).astype(np.float32)

    def text(self, sentence: str) -> np.ndarray:
        with self._lock:
            if self._text is None:
                from tokenizers import Tokenizer
                self._tokenizer = Tokenizer.from_file(str(self.folder / "tokenizer.json")).compile()
                # On the CPU: one sentence is quick there, and the graphics card stays free for games.
                self._text = _session(self.folder / "text_model_fp16.onnx", gpu=False)
            ids = np.asarray(self._tokenizer.encode(sentence.lower()).ids, np.int64)[:TOKENS]
            return _unit(self._text.run(["pooler_output"], {"input_ids": ids[None]})[0])[0]


class Ocr:
    def __init__(self, gpu: bool = False):
        self.gpu, self._engine = gpu, None

    def read(self, image: Image.Image) -> str:
        if self._engine is None:
            from rapidocr import RapidOCR
            logging.getLogger("RapidOCR").setLevel(logging.ERROR)
            self._engine = RapidOCR(params={"Global.log_level": "error", "EngineConfig.onnxruntime.use_dml": self.gpu})
        result = self._engine(np.asarray(image.convert("RGB"))[:, :, ::-1])
        return "\n".join(result.txts or ())

    def release(self) -> None:
        self._engine = None
