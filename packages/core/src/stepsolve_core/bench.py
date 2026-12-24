"""Parse + canonicalize timings for typical problems: ``python -m stepsolve_core.bench``."""

from __future__ import annotations

import statistics
import time

from stepsolve_core import canonicalize, parse

TYPICAL = [
    r"\int x e^{x}\,dx",
    r"\int_0^{\pi} \sin^2 x\,dx",
    r"\int \frac{2x}{x^2+1}\,dx",
    r"\int \frac{1}{\sqrt{1-x^2}}\,dx",
    r"\frac{d}{dx}\left(x^3 \sin x + \ln(\cos x)\right)",
    r"\frac{d}{dx} \frac{x^2+1}{x-1}",
    r"\lim_{x\to 0}\frac{\sin 3x}{x}",
    r"\lim_{x\to\infty}\left(1+\frac{2}{x}\right)^{x}",
    "x^2 - 5x + 6 = 0",
    "2x + 3y = 7, x - y = 1",
    r"\det\begin{bmatrix}1&2&3\\0&1&4\\5&6&0\end{bmatrix}",
    r"\begin{bmatrix}2&1\\1&3\end{bmatrix}^{-1}",
    r"\operatorname{eig}\begin{bmatrix}4&1\\2&3\end{bmatrix}",
    r"\int (3x^2 + 2x - 5)\,dx",
    r"\frac{d}{dx} e^{2x}\cos(3x)",
]


def time_one(src: str, repeat: int = 200) -> list[float]:
    out = []
    for _ in range(repeat):
        start = time.perf_counter()
        canonicalize(parse(src))
        out.append(time.perf_counter() - start)
    return out


def run(repeat: int = 200) -> dict[str, float]:
    medians = {src: statistics.median(time_one(src, repeat)) for src in TYPICAL}
    return medians


def main() -> None:
    medians = run()
    for src, m in sorted(medians.items(), key=lambda kv: -kv[1]):
        print(f"{m * 1000:7.3f} ms  {src}")
    print(f"\nmedian of medians: {statistics.median(medians.values()) * 1000:.3f} ms")
    print(f"slowest:           {max(medians.values()) * 1000:.3f} ms")


if __name__ == "__main__":
    main()
