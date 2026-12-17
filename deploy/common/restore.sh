#!/usr/bin/env bash
# Restores the Kanè database from a backup. This replaces everything in the live database.
#   ./restore.sh                 newest local dump in /var/backups/kane
#   ./restore.sh latest          newest copy on the Storage Box
#   ./restore.sh /path/x.dump    a dump file you choose
set -euo pipefail
APP_DIR="${KANE_APP_DIR:-/opt/kane/app}"
ENV_FILE="${KANE_ENV_FILE:-/opt/kane/.env}"
BACKUP_ENV="${KANE_BACKUP_ENV:-/opt/kane/backup.env}"
LOCAL_DIR="${KANE_LOCAL_BACKUPS:-/var/backups/kane}"
# Which setup this server uses (hetzner or raspberry-pi), as make-env.sh wrote it.
deploy_dir() { local d; d="$(sed -n 's/^KANE_DEPLOY=//p' "$ENV_FILE" | tail -n 1)"; echo "$APP_DIR/deploy/${d:-hetzner}"; }
src="${1:-}"

tmp=""
cleanup() { [[ -n "$tmp" ]] && rm -f "$tmp"; }
trap cleanup EXIT

if [[ "$src" == "latest" ]]; then
  # shellcheck disable=SC1090
  source "$BACKUP_ENV"; export RESTIC_REPOSITORY RESTIC_PASSWORD_FILE
  tmp="$(mktemp)"
  path="$(restic snapshots --tag kane --latest 1 --json | python3 -c 'import json,sys; print(json.load(sys.stdin)[-1]["paths"][0])')"
  restic dump --tag kane latest "$path" > "$tmp"
  file="$tmp"
elif [[ -n "$src" ]]; then
  file="$src"
else
  # shellcheck disable=SC2012
  file="$(ls -1t "$LOCAL_DIR"/kane-*.dump | head -n 1)"
fi
[[ "$(head -c 5 "$file")" == "PGDMP" ]] || { echo "$file is not a Kanè backup" >&2; exit 1; }

if [[ "${KANE_RESTORE_YES:-}" != "yes" ]]; then
  read -r -p "Replace the live Kanè database with $( [[ -n "$tmp" ]] && echo 'the newest Storage Box copy' || echo "$file")? Type RESTORE: " ok
  [[ "$ok" == "RESTORE" ]] || { echo "Cancelled."; exit 1; }
fi

cd "$(deploy_dir)"
dc() { docker compose --env-file "$ENV_FILE" "$@"; }
dc stop app
dc exec -T db pg_restore -U kane -d kane --clean --if-exists --no-owner --single-transaction < "$file"
dc start app
echo "Restored. Kanè is starting again."
