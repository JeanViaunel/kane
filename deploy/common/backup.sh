#!/usr/bin/env bash
# Daily database backup: dumps Postgres, keeps 3 copies on the server and sends an encrypted copy
# off the server with restic (a Hetzner Storage Box). Run by kane-backup.timer; safe to run by hand as root.
set -euo pipefail
APP_DIR="${KANE_APP_DIR:-/opt/kane/app}"
ENV_FILE="${KANE_ENV_FILE:-/opt/kane/.env}"
BACKUP_ENV="${KANE_BACKUP_ENV:-/opt/kane/backup.env}"
LOCAL_DIR="${KANE_LOCAL_BACKUPS:-/var/backups/kane}"
# Which setup this server uses (hetzner or raspberry-pi), as make-env.sh wrote it.
deploy_dir() { local d; d="$(sed -n 's/^KANE_DEPLOY=//p' "$ENV_FILE" | tail -n 1)"; echo "$APP_DIR/deploy/${d:-hetzner}"; }

# shellcheck disable=SC1090
source "$BACKUP_ENV"          # RESTIC_REPOSITORY, RESTIC_PASSWORD_FILE, optional HEALTHCHECK_URL
export RESTIC_REPOSITORY RESTIC_PASSWORD_FILE

ping() { [[ -n "${HEALTHCHECK_URL:-}" ]] && curl -fsS -m 10 --retry 3 "$HEALTHCHECK_URL$1" >/dev/null || true; }
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
dump="$LOCAL_DIR/kane-$stamp.dump"
trap 'rm -f "$dump.partial"; ping /fail' ERR

install -d -m 700 "$LOCAL_DIR"

cd "$(deploy_dir)"
docker compose --env-file "$ENV_FILE" exec -T db pg_dump -U kane -d kane --format=custom --no-owner > "$dump.partial"
# A custom-format dump starts with PGDMP; anything else means pg_dump failed part way.
[[ "$(head -c 5 "$dump.partial")" == "PGDMP" ]] || { echo "dump looks wrong" >&2; false; }
mv "$dump.partial" "$dump"
chmod 600 "$dump"

# shellcheck disable=SC2012  # our own file names, no spaces
ls -1t "$LOCAL_DIR"/kane-*.dump | tail -n +4 | xargs -r rm -f

restic backup --tag kane --host kane "$dump"
restic forget --tag kane --host kane --keep-daily 14 --keep-weekly 8 --keep-monthly 6 --prune
echo "Backup $stamp done: $(du -h "$dump" | cut -f1) local, copy sent to $RESTIC_REPOSITORY"
ping ""
