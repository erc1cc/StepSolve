"""Uploads become one small grey JPEG, whatever they were."""

from __future__ import annotations

import io
from typing import Any

import pytest
from PIL import Image, ImageDraw

from stepsolve_ai.images import MAX_BYTES, MAX_SIDE, BadImage, clean


def picture(w: int = 400, h: int = 200, mode: str = "RGB", bg: Any = "white") -> Image.Image:
    im = Image.new(mode, (w, h), bg)
    ImageDraw.Draw(im).rectangle((w // 40, h // 20, w // 4, h // 4), fill="black")
    return im


def encoded(im: Image.Image, fmt: str, **kw: Any) -> bytes:
    buf = io.BytesIO()
    im.save(buf, fmt, **kw)
    return buf.getvalue()


def opened(data: bytes) -> Image.Image:
    im = Image.open(io.BytesIO(data))
    im.load()
    return im


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP", "GIF", "HEIF"])
def test_every_format_comes_out_as_a_grey_jpeg(fmt: str) -> None:
    out = opened(clean(encoded(picture(), fmt)))
    assert (out.format, out.mode, out.size) == ("JPEG", "L", (400, 200))


def test_a_sideways_photo_is_turned_and_its_metadata_dropped() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # taken with the phone upright, stored on its side
    exif[0x010F] = "SecretPhone"
    out = clean(encoded(picture(), "JPEG", exif=exif))
    im = opened(out)
    assert im.size == (200, 400)
    assert not im.getexif() and b"SecretPhone" not in out


def test_large_photos_are_shrunk() -> None:
    assert max(opened(clean(encoded(picture(4000, 3000), "JPEG"))).size) == MAX_SIDE
    assert max(opened(clean(encoded(picture(4000, 3000), "PNG"))).size) == MAX_SIDE


def test_transparent_screenshots_get_a_white_page() -> None:
    im = opened(clean(encoded(picture(mode="RGBA", bg=(0, 0, 0, 0)), "PNG")))
    corner, ink = im.getpixel((390, 190)), im.getpixel((30, 30))
    assert isinstance(corner, int) and isinstance(ink, int)
    assert corner > 240 and ink < 20


def test_an_animation_uses_its_first_frame() -> None:
    frames = [picture(), picture(bg="grey")]
    data = encoded(frames[0], "GIF", save_all=True, append_images=frames[1:])
    assert opened(clean(data)).size == (400, 200)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "empty"),
        (b"%PDF-1.7 not a picture", "isn't a picture"),
        (b"x" * (MAX_BYTES + 1), "over 5 MB"),
        (encoded(picture(8, 8), "PNG"), "too small"),
        (encoded(picture(), "BMP"), "isn't supported"),
        (encoded(picture(), "PNG")[:150], "damaged"),
    ],
)
def test_unusable_files_say_why(data: bytes, message: str) -> None:
    with pytest.raises(BadImage, match=message):
        clean(data)


def test_a_decompression_bomb_is_refused_before_decoding() -> None:
    bomb = encoded(Image.new("1", (12_000, 12_000)), "PNG")
    assert len(bomb) < 100_000  # tiny on the wire, 144 megapixels in memory
    with pytest.raises(BadImage, match="too large"):
        clean(bomb)
