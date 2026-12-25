"""Time every typed golden problem through the running stack, twice: the first pass
solves whatever isn't cached yet, the second must come entirely from the cache.
Usage: uv run python scripts/bench_solve.py [base_url]   (or: make bench)

To time cache misses, start from empty caches: `docker compose down -v && make up`
(this deletes the local Postgres data too)."""

from __future__ import annotations

import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

TARGET_MISS_P50_MS = 2000  # DESIGN.md: typed, cache miss -> method list < 2 s p50
TARGET_HIT_P95_MS = 150  # DESIGN.md: cache hit -> methods in < 150 ms p95


def call(url: str, headers: dict[str, str], data: bytes | None = None) -> tuple[int, Any]:
    req = urllib.request.Request(url, data=data, headers=headers)  # noqa: S310 - checked
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - local URL
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read() or b"{}")


def solve(base: str, headers: dict[str, str], latex: str) -> tuple[float, dict[str, Any]]:
    """POST, then poll if the API answered 202, as the browser does. Returns ms and body."""
    t0 = time.perf_counter()
    code, body = call(f"{base}/api/solve", headers, json.dumps({"latex": latex}).encode())
    while code == 202:
        time.sleep(0.1)
        code, body = call(base + body["poll"], headers)
    if code != 200:
        raise RuntimeError(f"HTTP {code}: {body}")
    return (time.perf_counter() - t0) * 1000, body


def run(base: str, headers: dict[str, str], cases: list[dict[str, Any]]) -> dict[str, Any]:
    times, sources, slow, failures = [], Counter[str](), [], 0
    for case in cases:
        try:
            ms, body = solve(base, headers, case["input"])
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"FAIL {case['id']}: {exc}")
            continue
        times.append(ms)
        sources[body.get("cache", "?")] += 1
        slow.append((ms, case["id"]))
    q = statistics.quantiles(times, n=20)
    return {
        "n": len(times),
        "failures": failures,
        "p50": statistics.median(times),
        "p95": q[18],
        "max": max(times),
        "sources": dict(sources),
        "slowest": sorted(slow)[-3:],
    }


def report(name: str, r: dict[str, Any]) -> None:
    print(f"{name}: {r['n']} problems, {r['failures']} failed, from {r['sources']}")
    print(f"  p50 {r['p50']:.0f} ms, p95 {r['p95']:.0f} ms, max {r['max']:.0f} ms")
    print("  slowest: " + ", ".join(f"{i} {ms:.0f} ms" for ms, i in r["slowest"]))


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
    if not base.startswith(("http://", "https://")):
        raise SystemExit("base URL must be http(s)")
    # For a stack that wants the CloudFront header (deploy/compose.prod.yaml run locally).
    secret = os.environ.get("ORIGIN_SECRET", "")
    headers = {"content-type": "application/json"}
    if secret:
        headers["x-origin-verify"] = secret
    cases = json.loads((Path(__file__).parents[1] / "golden" / "typed.json").read_text())["cases"]

    first = run(base, headers, cases)
    report("first pass", first)
    second = run(base, headers, cases)
    report("second pass", second)

    misses = first["sources"].get("solved", 0) + first["sources"].get("dynamodb", 0)
    ok = first["failures"] == 0 and second["failures"] == 0
    if misses:
        met = first["p50"] < TARGET_MISS_P50_MS
        print(f"target cache miss p50 < {TARGET_MISS_P50_MS} ms:", "met" if met else "MISSED")
        ok &= met
    else:
        print("first pass was all cache hits; for miss times start from empty caches")
    all_hits = set(second["sources"]) == {"redis"}
    met = all_hits and second["p95"] < TARGET_HIT_P95_MS
    print(f"target cache hit p95 < {TARGET_HIT_P95_MS} ms:", "met" if met else "MISSED")
    return 0 if ok and met else 1


if __name__ == "__main__":
    raise SystemExit(main())
