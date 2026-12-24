#!/usr/bin/env bash
# The Compose stack must become ready, then solve a problem end to end:
# API -> Redis -> sandboxed worker -> back, with every method verified.
set -euo pipefail
base="${1:-http://localhost:8000}"
for _ in $(seq 1 60); do
  if body=$(curl -fsS "$base/api/readyz" 2>/dev/null); then
    echo "ready: $body"
    break
  fi
  sleep 1
done
curl -fsS "$base/api/readyz" >/dev/null || { echo "stack never became ready" >&2; curl -sS "$base/api/readyz" >&2 || true; exit 1; }

solved=$(curl -fsS -X POST "$base/api/solve" -H 'content-type: application/json' \
  -d '{"latex": "\\int x e^x\\,dx"}')
python3 - "$solved" <<'PY'
import json, sys
out = json.loads(sys.argv[1])
methods = out["methods"]
assert out["kind"] == "indefinite_integral", out
assert methods and all(m["verified"] for m in methods), out
print(f"solved: {out['answer']}  ({len(methods)} methods: "
      + ", ".join(m["name"] for m in methods) + f"; worker {out['worker_ms']:.0f} ms)")
PY

status=$(curl -sS -o /dev/null -w '%{http_code}' -X POST "$base/api/solve" \
  -H 'content-type: application/json' -d '{"latex": "\\int x^2"}' || true)
[ "$status" = "400" ] || { echo "parse error gave HTTP $status, expected 400" >&2; exit 1; }
echo "parse errors: 400 as expected"
curl -fsS "$base/api/sandbox" | python3 -c '
import json, sys
workers = json.load(sys.stdin)["workers"]
for name, s in workers.items():
    print(f"sandbox {name}: " + ", ".join(s["protections"]))
'
