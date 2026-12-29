"""Build the image golden set, golden/images/ (phase 8). Rerun only to change the set.

    uv run python scripts/make_images.py <folder with MathWriting's excerpt unpacked>

- typeset: typed golden problems drawn by MathLive in a real browser. Half are left as
  clean screenshots; half are made to look like phone photos of a page (tilted, seen at
  an angle, unevenly lit, slightly blurred and noisy).
- handwriting: real pen strokes from Google's MathWriting (CC BY-NC-SA 4.0), drawn on
  paper-coloured backgrounds. They are formulas people copied, not students' homework.

Everything is seeded, so the same inputs give the same pictures.
"""

from __future__ import annotations

import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

from defusedxml import ElementTree
from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "golden" / "images"
INK = {"i": "http://www.w3.org/2003/InkML"}

TYPESET = [
    "int-poly", "int-usub-cos", "int-parts-xex", "def-usub", "def-sin3", "def-poly",
    "der-product", "der-quotient", "der-xx", "lim-factor", "lim-direct", "lim-infinity",
    "eq-linear", "eq-linear-both", "eq-quadratic", "sys-2x2", "sys-2x2-b", "sys-3x3",
    "sys-matrix", "det-2x2", "det-3x3", "det-vmatrix", "inv-2x2", "inv-3x3", "transpose",
    "expr-factor", "expr-simplify", "dbl-triangle", "dbl-swap-ey2", "dbl-swap-sqrt",
]  # fmt: skip
HANDWRITTEN = [
    "00235ec3dee919dd", "003169384315282b", "006fb32b84a99137", "00a32b900a4aa32f",
    "01927fe0f1d3c23d", "007a639f47c479d0", "008f588f1c25ce16", "0114d751a72fd56b",
    "017a79eea7fa5f63", "01a595d8d764a7b7", "002ae6d5dd4173e4", "00fcddfee1ebfee6",
    "01292cf19c2c9c7c", "01d4d9a9dc145333", "024279a4b8037bae", "0255dc5b14261907",
    "0276c02c9b9222e9", "02c39c1be9d660b7", "02de91b624143438", "0333d9584ff7c0d0",
]  # fmt: skip

RENDER = """
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
const require = createRequire(process.argv[2] + "/web/package.json");
const { chromium } = require("@playwright/test");
const { items, dir, page: html } = JSON.parse(readFileSync(process.argv[3], "utf8"));
const browser = await chromium.launch();
const page = await browser.newPage({ deviceScaleFactor: 2, viewport: { width: 1200, height: 700 } });
await page.goto("file://" + html);
for (const { id, latex } of items) {
  await page.evaluate((l) => {
    document.getElementById("m").innerHTML = MathLive.convertLatexToMarkup(l, { defaultMode: "math" });
  }, latex);
  await page.evaluate(() => document.fonts.ready);
  await page.locator("#m").screenshot({ path: `${dir}/${id}.png` });
}
await browser.close();
"""  # noqa: E501


def typeset(cases: dict[str, str], folder: Path) -> None:
    lib = (ROOT / "web/node_modules/mathlive").as_posix()
    html = folder / "page.html"
    html.write_text(
        f'<!doctype html><link rel="stylesheet" href="file://{lib}/mathlive-fonts.css">'
        f'<link rel="stylesheet" href="file://{lib}/mathlive-static.css">'
        f'<script src="file://{lib}/mathlive.min.js"></script>'
        '<body style="margin:0;background:#fff"><div id="m" style="display:inline-block;'
        'padding:26px 34px;font-size:30px;color:#111"></div>'
    )
    (folder / "render.mjs").write_text(RENDER)
    items = [{"id": k, "latex": v} for k, v in cases.items()]
    job = folder / "job.json"
    job.write_text(json.dumps({"items": items, "dir": str(folder), "page": str(html)}))
    subprocess.run(  # noqa: S603
        ["node", str(folder / "render.mjs"), str(ROOT), str(job)],  # noqa: S607
        check=True,
    )


def light(size: tuple[int, int], rng: random.Random) -> Image.Image:
    """Uneven lamp light with a soft shadow across one side."""
    w, h = size
    small = Image.new("L", (64, 64))
    px = small.load()
    assert px is not None
    dx, dy = rng.uniform(-1, 1), rng.uniform(-1, 1)
    for y in range(64):
        for x in range(64):
            px[x, y] = int(max(120, min(255, 222 + 34 * (dx * (x / 32 - 1) + dy * (y / 32 - 1)))))
    edge = rng.randint(30, 52)
    ImageDraw.Draw(small).polygon([(edge, 0), (64, 0), (64, 64), (edge + 9, 64)], fill=165)
    return small.filter(ImageFilter.GaussianBlur(5)).resize((w, h), Image.Resampling.BICUBIC)


def photograph(page: Image.Image, seed: str) -> Image.Image:
    rng = random.Random(seed)  # noqa: S311 - for looks, not secrets
    margin = int(max(page.size) * 0.16)
    sheet = Image.new("L", (page.width + 2 * margin, page.height + 2 * margin), 255)
    sheet.paste(page.convert("L"), (margin, margin))
    w, h = sheet.size
    j = 0.035
    corners = [(0, 0), (0, h), (w, h), (w, 0)]
    quad = [c for x, y in corners for c in (x + rng.uniform(-j, j) * w, y + rng.uniform(-j, j) * h)]
    sheet = sheet.transform(
        (w, h), Image.Transform.QUAD, quad, Image.Resampling.BICUBIC, fillcolor=255
    )
    sheet = sheet.rotate(rng.uniform(-4, 4), Image.Resampling.BICUBIC, fillcolor=255)
    sheet = ImageChops.multiply(sheet, light((w, h), rng))
    sheet = sheet.filter(ImageFilter.GaussianBlur(rng.uniform(0.6, 1.5)))
    grain = Image.frombytes("L", (w, h), rng.randbytes(w * h)).point(lambda v: v // 16)
    sheet = ImageChops.subtract(sheet, grain)
    return Image.merge(
        "RGB", (sheet, sheet.point(lambda v: v * 0.97), sheet.point(lambda v: v * 0.9))
    )


def handwriting(file: Path) -> tuple[Image.Image, str]:
    root = ElementTree.parse(file).getroot()
    notes = {a.get("type"): a.text or "" for a in root.findall("i:annotation", INK)}
    strokes = [
        [(float(p.split()[0]), float(p.split()[1])) for p in (t.text or "").split(",")]
        for t in root.findall("i:trace", INK)
    ]
    xs = [x for s in strokes for x, _ in s]
    ys = [y for s in strokes for _, y in s]
    scale = min(1000 / (max(xs) - min(xs) + 1), 360 / (max(ys) - min(ys) + 1)) * 2
    im = Image.new(
        "L",
        (int((max(xs) - min(xs)) * scale) + 160, int((max(ys) - min(ys)) * scale) + 160),
        "white",
    )
    draw = ImageDraw.Draw(im)
    for s in strokes:
        pts = [((x - min(xs)) * scale + 80, (y - min(ys)) * scale + 80) for x, y in s]
        draw.line(pts, fill=40, width=9, joint="curve")
        for x, y in (pts[0], pts[-1]):
            draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=40)
    return im.resize((im.width // 2, im.height // 2), Image.Resampling.LANCZOS), notes["label"]


def save(im: Image.Image, name: str) -> str:
    im.thumbnail((1000, 1000), Image.Resampling.LANCZOS)
    im.convert("L").save(OUT / f"{name}.jpg", quality=80, optimize=True)
    return f"{name}.jpg"


def main() -> None:
    typed = json.loads((ROOT / "golden/typed.json").read_text())["cases"]
    problems = {c["id"]: c["input"] for c in typed if c["id"] in TYPESET}
    OUT.mkdir(exist_ok=True)
    cases = []
    with tempfile.TemporaryDirectory() as tmp:
        typeset(problems, Path(tmp))
        for i, id_ in enumerate(TYPESET):
            im = Image.open(Path(tmp) / f"{id_}.png").convert("RGB")
            style = "photo" if i % 2 else "screenshot"
            file = save(photograph(im, id_) if i % 2 else im, f"{style}-{id_}")
            cases.append({"file": file, "style": style, "latex": problems[id_], "typed": id_})
    inks = {p.stem: p for p in Path(sys.argv[1]).rglob("*.inkml")}
    for id_ in HANDWRITTEN:
        im, label = handwriting(inks[id_])
        file = save(photograph(im, id_), f"hand-{id_}")
        cases.append({"file": file, "style": "handwriting", "latex": label})
    about = (
        "Image golden set. Each picture should be read as `latex`: same canonical form. Made by"
        " scripts/make_images.py. Handwriting: MathWriting (Google), CC BY-NC-SA 4.0,"
        " https://arxiv.org/abs/2404.10690, redrawn as pictures."
    )
    text = json.dumps({"about": about, "cases": cases}, indent=1)
    (ROOT / "golden/images.json").write_text(text + "\n")
    print(len(cases), "pictures,", sum(f.stat().st_size for f in OUT.iterdir()) // 1024, "KB")


if __name__ == "__main__":
    main()
