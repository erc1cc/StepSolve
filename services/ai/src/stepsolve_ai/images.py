"""Making an uploaded picture safe and readable (phase 8).

Whatever arrives is decoded, turned the right way up, flattened to grey, shrunk, and
written out again as a fresh JPEG. Only that JPEG goes any further, so metadata (a
photo's location, say) and anything hidden in the original file are gone. Nothing is
written to disk.
"""

from __future__ import annotations

import io
import threading

from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

register_heif_opener()

MAX_BYTES = 5 * 1024 * 1024
# The longest side sent on. Text in a textbook photo is still sharp here, and Claude
# bills by the 28-pixel square, so this caps a picture at about 3,100 tokens.
MAX_SIDE = 1568
MIN_SIDE = 12
# Decoding needs about three bytes a pixel, on a server with 1 GiB. JPEG can be decoded
# at a fraction of its size, so phone cameras' largest JPEGs still fit.
MAX_PIXELS = 25_000_000
MAX_PIXELS_JPEG = 120_000_000
FORMATS = {"JPEG", "MPO", "PNG", "WEBP", "GIF", "HEIF", "AVIF"}

_one_at_a_time = threading.Lock()


class BadImage(Exception):
    """The upload can't be used; the message is for the student."""


def clean(data: bytes) -> bytes:
    """The picture as a small grey JPEG, or BadImage."""
    if not data:
        raise BadImage("That file is empty.")
    if len(data) > MAX_BYTES:
        raise BadImage("That picture is over 5 MB. Try a smaller one, or a screenshot.")
    with _one_at_a_time:  # two large photos at once could use up the container's memory
        try:
            return _clean(data)
        except BadImage:
            raise
        except UnidentifiedImageError as exc:
            raise BadImage("That isn't a picture this can open. Try a JPEG or PNG.") from exc
        except Exception as exc:  # noqa: BLE001 - decoders fail in many ways on bad files
            raise BadImage("That picture looks damaged. Try taking it again.") from exc


def _clean(data: bytes) -> bytes:
    with Image.open(io.BytesIO(data)) as im:
        jpeg = im.format in ("JPEG", "MPO")
        if im.format not in FORMATS:
            raise BadImage("That kind of file isn't supported. Try a JPEG or PNG.")
        # Checked from the header, before any pixels are decoded.
        if im.width * im.height > (MAX_PIXELS_JPEG if jpeg else MAX_PIXELS):
            raise BadImage("That picture is too large. Try a screenshot of just the problem.")
        if min(im.size) < MIN_SIDE:
            raise BadImage("That picture is too small to read.")
        if jpeg:
            im.draft("L", (MAX_SIDE, MAX_SIDE))
        im.seek(0)
        im.load()
        out: Image.Image = ImageOps.exif_transpose(im)
        if out.mode in ("RGBA", "LA", "PA") or "transparency" in out.info:
            # Transparent pixels would turn black: black writing on black.
            layer = out.convert("RGBA")
            layer.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
            page = Image.new("RGBA", layer.size, "white")
            page.alpha_composite(layer)
            out = page
        out.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
        grey = ImageOps.autocontrast(out.convert("L"), cutoff=(0.5, 0.5))
        buf = io.BytesIO()
        grey.save(buf, "JPEG", quality=88, optimize=True)
        return buf.getvalue()
