"""Time every typed golden problem through the running stack (no cache yet: every
request is a cache miss). Usage: uv run python scripts/bench_solve.py [base_url]"""

from __future__ import annotations

import json
import os
import statistics
import sys
import time
import urllib.request
from pathlib import Path

TARGET_P50_MS = 2000  # DESIGN.md: typed, cache miss -> method list < 2 s p50


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
    # For a stack that wants the CloudFront header (deploy/compose.prod.yaml run locally).
    secret = os.environ.get("ORIGIN_SECRET", "")
    extra_headers = {"x-origin-verify": secret} if secret else {}
    if not base.startswith(("http://", "https://")):
        raise SystemExit("base URL must be http(s)")
    cases = json.loads((Path(__file__).parents[1] / "golden" / "typed.json").read_text())["cases"]
    total, worker, slow = [], [], []
    failures = 0
    for case in cases:
        req = urllib.request.Request(  # noqa: S310 - scheme checked above
            f"{base}/api/solve",
            data=json.dumps({"latex": case["input"]}).encode(),
            headers={"content-type": "application/json", **extra_headers},
        )
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - local URL
                body = json.loads(resp.read())
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"FAIL {case['id']}: {exc}")
            continue
        ms = (time.perf_counter() - t0) * 1000
        total.append(ms)
        worker.append(body["worker_ms"])
        slow.append((ms, case["id"], len(body["methods"])))
    q = statistics.quantiles(total, n=20)
    print(f"{len(total)} problems, {failures} failed")
    p50, p95, top = statistics.median(total), q[18], max(total)
    print(f"end to end: p50 {p50:.0f} ms, p95 {p95:.0f} ms, max {top:.0f} ms")
    print(f"in sandbox: p50 {statistics.median(worker):.0f} ms")
    print("slowest: " + ", ".join(f"{i} {ms:.0f} ms" for ms, i, _ in sorted(slow)[-3:]))
    ok = failures == 0 and statistics.median(total) < TARGET_P50_MS
    print("target p50 < 2000 ms:", "met" if ok else "MISSED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
