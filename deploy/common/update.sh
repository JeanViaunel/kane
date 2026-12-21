#!/usr/bin/env bash
# Pulls the newest code from GitHub and restarts Kanè. Run as the server's login user:  /opt/kane/app/deploy/common/update.sh
set -euo pipefail
APP_DIR="${KANE_APP_DIR:-/opt/kane/app}"
ENV_FILE="${KANE_ENV_FILE:-/opt/kane/.env}"
# Which setup this server uses (hetzner or raspberry-pi), as make-env.sh wrote it.
deploy_dir() { local d; d="$(sed -n 's/^KANE_DEPLOY=//p' "$ENV_FILE" | tail -n 1)"; echo "$APP_DIR/deploy/${d:-hetzner}"; }

git -C "$APP_DIR" pull --ff-only
# The commit goes into the image, and from there into the daily ops summary.
KANE_COMMIT="$(git -C "$APP_DIR" rev-parse --short HEAD)"
export KANE_COMMIT
cd "$(deploy_dir)"
docker compose --env-file "$ENV_FILE" up -d --build --remove-orphans
docker image prune -f >/dev/null

echo -n "Waiting for Kanè to report healthy"
for _ in $(seq 1 30); do
  state="$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose --env-file "$ENV_FILE" ps -q app)" 2>/dev/null || true)"
  if [[ "$state" == "healthy" ]]; then
    echo " ... healthy."
    # The app is up. Now check from the outside that every kind of link Kanè sends gets through the proxy.
    "$APP_DIR/deploy/common/smoke.sh" || { echo "Kanè is running, but the check from the outside failed (see above)." >&2; exit 1; }
    exit 0
  fi
  echo -n "."; sleep 2
done
echo " ... not healthy yet. Look at: docker compose --env-file $ENV_FILE logs --tail 50 app" >&2
exit 1
