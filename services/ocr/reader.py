"""An open-source image-to-LaTeX model (Pix2Text MFR 1.5, MIT licence) on plain ONNX Runtime.

An image encoder, then a decoder that writes one token at a time, each time the likeliest
(greedy). It reads one formula per picture. Used by the Lambda (handler.py) and measured
against Claude by scripts/read_eval.py.
"""

from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort
from notation import plain
from PIL import Image, ImageOps
from tokenizers import Tokenizer

SIDE = 384
START, END = 1, 2
MAX_TOKENS = 256
MARGIN = 0.04


def crop_to_ink(grey: Image.Image) -> Image.Image:
    """Cut away blank page. The model squeezes every picture into a square, so empty
    margins would shrink the formula. Shadows are evened out first, on a small copy."""
    small = grey.copy()
    small.thumbnail((800, 800))
    a = np.asarray(small, dtype=np.float32)
    if a.mean() < 110:  # light writing on dark: a screenshot in dark mode
        a = 255 - a
        grey = ImageOps.invert(grey)
    cell = 32
    rows, cols = -(-a.shape[0] // cell), -(-a.shape[1] // cell)
    paper = np.empty((rows, cols), dtype=np.float32)
    for r in range(rows):
        for c in range(cols):
            block = a[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell]
            paper[r, c] = np.percentile(block, 90)
    page = np.asarray(
        Image.fromarray(paper).resize((a.shape[1], a.shape[0]), Image.Resampling.BILINEAR)
    )
    ink = (page - a) > 45
    ys, xs = np.nonzero(ink)
    if len(xs) < 10:
        return grey
    x0, x1 = np.percentile(xs, [0.1, 99.9])
    y0, y1 = np.percentile(ys, [0.1, 99.9])
    scale = grey.width / small.width
    pad = MARGIN * max(x1 - x0, y1 - y0) + 4
    return grey.crop(
        (
            max(0, int((x0 - pad) * scale)),
            max(0, int((y0 - pad) * scale)),
            min(grey.width, int((x1 + pad) * scale)),
            min(grey.height, int((y1 + pad) * scale)),
        )
    )


class FormulaReader:
    def __init__(self, folder: str | Path | None = None, threads: int = 0) -> None:
        path = Path(folder or os.environ.get("MODEL_DIR", "/opt/model"))
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        cpu = ["CPUExecutionProvider"]
        self.encoder = ort.InferenceSession(str(path / "encoder_model.onnx"), options, cpu)
        self.decoder = ort.InferenceSession(str(path / "decoder_model.onnx"), options, cpu)
        self.tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))

    def read(self, image: bytes) -> dict[str, Any]:
        """The formula as LaTeX, and how sure the model was: its mean token probability."""
        grey = crop_to_ink(Image.open(io.BytesIO(image)).convert("L"))
        square = grey.convert("RGB").resize((SIDE, SIDE), Image.Resampling.BICUBIC)
        pixels = (np.asarray(square, dtype=np.float32) / 255 - 0.5) / 0.5
        hidden = self.encoder.run(None, {"pixel_values": pixels.transpose(2, 0, 1)[None]})[0]
        ids, chances = [START], []
        while len(ids) < MAX_TOKENS:
            logits = self.decoder.run(
                ["logits"],
                {
                    "input_ids": np.array([ids], dtype=np.int64),
                    "encoder_hidden_states": hidden,
                },
            )[0][0, -1]
            token = int(logits.argmax())
            chances.append(float(1 / np.exp(logits - logits[token]).sum()))
            if token == END:
                break
            ids.append(token)
        return {
            "latex": plain(self.tokenizer.decode(ids[1:], skip_special_tokens=True)),
            "confidence": round(float(np.mean(chances)), 4),
            "finished": ids[-1] != END and len(ids) < MAX_TOKENS,
        }
