#!/usr/bin/env bash
# Runs on the EC2 instance as root, started by the Deploy workflow through SSM Run Command:
#   deploy.sh <image-tag> <ecr-registry> <ops-bucket>
# Pulls the two app images, writes .env from SSM Parameter Store, restarts the stack,
# waits until the API is ready, and installs the nightly backup and statistics jobs.
set -euo pipefail

TAG=${1:?image tag}
REGISTRY=${2:?ecr registry}
OPS_BUCKET=${3:?ops bucket}
DIR=/opt/stepsolve
REGION=$(TOKEN=$(curl -sf -X PUT http://169.254.169.254/latest/api/token \
  -H "X-aws-ec2-metadata-token-ttl-seconds: 60") &&
  curl -sf -H "X-aws-ec2-metadata-token: $TOKEN" \
    http://169.254.169.254/latest/meta-data/placement/region)

cd "$DIR"

param() {
  aws ssm get-parameter --region "$REGION" --with-decryption --name "$1" \
    --query Parameter.Value --output text
}

echo "== logging in to $REGISTRY"
aws ecr get-login-password --region "$REGION" |
  docker login --username AWS --password-stdin "$REGISTRY" >/dev/null

echo "== writing .env for $TAG"
umask 077
ORIGIN_SECRET=$(param /stepsolve/origin_secret)
# Optional (phase 7): you put it in Parameter Store yourself (DEPLOY.md). Without it the
# site still solves everything; the AI service just logs that it has no key.
ANTHROPIC_API_KEY=$(param /stepsolve/anthropic_api_key 2>/dev/null || true)
cat >.env.new <<EOF
API_IMAGE=$REGISTRY/stepsolve-api:$TAG
WORKER_IMAGE=$REGISTRY/stepsolve-worker:$TAG
POSTGRES_PASSWORD=$(param /stepsolve/postgres_password)
ORIGIN_SECRET=$ORIGIN_SECRET
ANTHROPIC_API_KEY=$ANTHROPIC_API_KEY
AWS_REGION=$REGION
OPS_BUCKET=$OPS_BUCKET
EOF
mv .env.new .env

echo "== pulling images"
docker compose -f compose.prod.yaml pull --quiet

echo "== starting"
docker compose -f compose.prod.yaml up -d --remove-orphans

echo "== waiting for the API to be ready"
for i in $(seq 1 60); do
  if curl -sf -H "x-origin-verify: $ORIGIN_SECRET" http://localhost/api/readyz >/dev/null; then
    echo "ready after ${i}x2s"
    break
  fi
  if [ "$i" = 60 ]; then
    echo "not ready after 120s" >&2
    docker compose -f compose.prod.yaml ps >&2
    docker compose -f compose.prod.yaml logs --tail 50 api worker ai >&2
    exit 1
  fi
  sleep 2
done

echo "== installing the nightly backup"
install -m 0755 backup.sh /usr/local/bin/stepsolve-backup
cat >/etc/systemd/system/stepsolve-backup.service <<EOF
[Unit]
Description=StepSolve Postgres backup to S3
[Service]
Type=oneshot
Environment=OPS_BUCKET=$OPS_BUCKET
ExecStart=/usr/local/bin/stepsolve-backup
EOF
cat >/etc/systemd/system/stepsolve-backup.timer <<'EOF'
[Unit]
Description=Nightly StepSolve Postgres backup
[Timer]
OnCalendar=*-*-* 10:30:00 UTC
RandomizedDelaySec=15m
Persistent=true
[Install]
WantedBy=timers.target
EOF

echo "== installing the nightly statistics"
cat >/etc/systemd/system/stepsolve-stats.service <<'EOF'
[Unit]
Description=StepSolve usage events to S3, and daily totals
Requires=docker.service
After=docker.service
[Service]
Type=oneshot
WorkingDirectory=/opt/stepsolve
ExecStart=/usr/bin/docker compose -f compose.prod.yaml run --rm -T nightly
TimeoutStartSec=15m
EOF
cat >/etc/systemd/system/stepsolve-stats.timer <<'EOF'
[Unit]
Description=Nightly StepSolve usage statistics
[Timer]
OnCalendar=*-*-* 00:30:00 UTC
RandomizedDelaySec=10m
Persistent=true
[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable --now stepsolve-backup.timer stepsolve-stats.timer >/dev/null

echo "== cleaning up old images"
docker image prune -af --filter "until=168h" >/dev/null || true

docker compose -f compose.prod.yaml ps
echo "deployed $TAG"
