#!/usr/bin/env bash
# Pulls the newest code from GitHub and restarts Kanè. Run as the kane user:  /opt/kane/app/deploy/hetzner/update.sh
set -euo pipefail
APP_DIR="${KANE_APP_DIR:-/opt/kane/app}"
ENV_FILE="${KANE_ENV_FILE:-/opt/kane/.env}"

git -C "$APP_DIR" pull --ff-only
cd "$APP_DIR/deploy/hetzner"
docker compose --env-file "$ENV_FILE" up -d --build --remove-orphans
docker image prune -f >/dev/null

echo -n "Waiting for Kanè to report healthy"
for _ in $(seq 1 30); do
  state="$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose --env-file "$ENV_FILE" ps -q app)" 2>/dev/null || true)"
  if [[ "$state" == "healthy" ]]; then echo " ... healthy."; exit 0; fi
  echo -n "."; sleep 2
done
echo " ... not healthy yet. Look at: docker compose --env-file $ENV_FILE logs --tail 50 app" >&2
exit 1
