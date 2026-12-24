#!/usr/bin/env bash
# Bring up the Compose stack and wait until /api/readyz says every dependency is ready.
set -euo pipefail
url="${1:-http://localhost:8000/api/readyz}"
for _ in $(seq 1 60); do
  if body=$(curl -fsS "$url" 2>/dev/null); then
    echo "ready: $body"
    exit 0
  fi
  sleep 1
done
echo "stack never became ready; last response:" >&2
curl -sS "$url" >&2 || true
exit 1
