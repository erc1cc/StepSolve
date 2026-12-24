#!/usr/bin/env bash
# Nightly: dump Postgres and upload it to s3://$OPS_BUCKET/backups/ (kept 14 days by an
# S3 lifecycle rule). Installed as /usr/local/bin/stepsolve-backup by deploy.sh.
set -euo pipefail
: "${OPS_BUCKET:?}"
cd /opt/stepsolve
key="backups/stepsolve-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
docker compose -f compose.prod.yaml exec -T postgres pg_dump -U stepsolve stepsolve |
  gzip -9 | aws s3 cp - "s3://$OPS_BUCKET/$key"
echo "uploaded $key"
