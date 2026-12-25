#!/usr/bin/env bash
# The Compose stack must become ready, then solve a problem end to end:
# API -> SQS -> sandboxed worker -> Postgres, Redis, DynamoDB -> back, every method
# verified; the same problem again must come from the cache.
#   scripts/smoke.sh [base_url]     (ORIGIN_SECRET in the environment adds the header)
set -euo pipefail
base="${1:-http://localhost:8000}"
hdr=()
[ -n "${ORIGIN_SECRET:-}" ] && hdr=(-H "x-origin-verify: $ORIGIN_SECRET")

for _ in $(seq 1 60); do
  if body=$(curl -fsS ${hdr[@]+"${hdr[@]}"} "$base/api/readyz" 2>/dev/null); then
    echo "ready: $body"
    break
  fi
  sleep 1
done
curl -fsS ${hdr[@]+"${hdr[@]}"} "$base/api/readyz" >/dev/null || {
  echo "stack never became ready" >&2
  curl -sS ${hdr[@]+"${hdr[@]}"} "$base/api/readyz" >&2 || true
  exit 1
}

# A problem unlikely to be cached already: a random constant term.
n=$((RANDOM % 100000 + 7))
latex="\\\\int x e^x + $n\\\\,dx"
solve() {
  curl -sS ${hdr[@]+"${hdr[@]}"} -w '\n%{http_code}' -X POST "$base/api/solve" \
    -H 'content-type: application/json' -d "{\"latex\": \"$latex\"}"
}
first=$(solve)
second=$(solve)
python3 - "$first" "$second" "$base" "${ORIGIN_SECRET:-}" <<'PY'
import json, sys, time, urllib.request

def parse(raw):
    body, code = raw.rsplit("\n", 1)
    return int(code), json.loads(body)

base, secret = sys.argv[3], sys.argv[4]
code, out = parse(sys.argv[1])
if code == 202:  # still working after the API's inline wait: poll like the browser does
    for _ in range(100):
        time.sleep(0.2)
        req = urllib.request.Request(base + out["poll"], headers={"x-origin-verify": secret})
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 - our own URL
            code, out = resp.status, json.loads(resp.read())
        if code != 202:
            break
assert code == 200, (code, out)
methods = out["methods"]
assert out["kind"] == "indefinite_integral", out
assert methods and all(m["verified"] for m in methods), out
assert out["cache"] in ("solved", "dynamodb"), out
print(f"solved: {out['answer']}  ({len(methods)} methods: "
      + ", ".join(m["name"] for m in methods) + f"; worker {out['worker_ms']:.0f} ms)")
code2, again = parse(sys.argv[2])
assert code2 == 200 and again["cache"] == "redis" and again["job"] == out["job"], (code2, again)
print("same problem again: from the Redis cache")
PY

status=$(curl -sS ${hdr[@]+"${hdr[@]}"} -o /dev/null -w '%{http_code}' -X POST "$base/api/solve" \
  -H 'content-type: application/json' -d '{"latex": "\\int x^2"}' || true)
[ "$status" = "400" ] || { echo "parse error gave HTTP $status, expected 400" >&2; exit 1; }
echo "parse errors: 400 as expected"

curl -fsS ${hdr[@]+"${hdr[@]}"} "$base/api/sandbox" | python3 -c '
import json, sys
s = json.load(sys.stdin)
assert s["workers"], "no workers reported"
for name, w in s["workers"].items():
    print(f"sandbox {name}: " + ", ".join(w["protections"]))
    assert w["solver"] == s["solver"], f"worker {name} runs solver {w['"'"'solver'"'"']}, API {s['"'"'solver'"'"']}"
print(f"API and workers on the same solver: {s['"'"'solver'"'"']}")
'
