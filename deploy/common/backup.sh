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
source "$BACKUP_ENV"          # RESTIC_REPOSITORY, RESTIC_PASSWORD_FILE, optional HEALTHCHECK_URL and KEEP_*
export RESTIC_REPOSITORY RESTIC_PASSWORD_FILE
# How long a backup lives. A seller who writes DELETE EVERYTHING is in these copies until they age out, and the
# privacy page tells sellers how long that is: keep BACKUP_RETENTION_DAYS in /opt/kane/.env in step with these.
# 14 daily + 8 weekly + 6 monthly = up to about 190 days. For a 7-day promise: KEEP_DAILY=7, the other two 0.
KEEP_DAILY="${KEEP_DAILY:-14}"
KEEP_WEEKLY="${KEEP_WEEKLY:-8}"
KEEP_MONTHLY="${KEEP_MONTHLY:-6}"
DELETIONS="$LOCAL_DIR/deletions.tsv"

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

# The deletion list: one line for each DELETE EVERYTHING (a keyed tag of the number, never the number, and the time).
# It is kept outside the database, and grows only, so that restore.sh can delete those notebooks again after a
# restore from a backup made before the delete.
touch "$DELETIONS" && chmod 600 "$DELETIONS"
docker compose --env-file "$ENV_FILE" exec -T db psql -U kane -d kane -At -F "$(printf '\t')" -c \
  "select target, coalesce(detail->>'at', created_at::text) from audit_log where action = 'delete_everything' and detail->>'tag' = 'hmac-v1'" \
  > "$DELETIONS.new"
sort -u "$DELETIONS" "$DELETIONS.new" -o "$DELETIONS"
rm -f "$DELETIONS.new"

restic backup --tag kane --host kane "$dump"
restic backup --tag kane-deletions --host kane "$DELETIONS"
# --group-by host,tags: every dump has its own file name, and restic's default grouping (by host and path) would
# put each backup in a group of its own and never remove any of them.
keep=()
[[ "$KEEP_DAILY" -gt 0 ]] && keep+=(--keep-daily "$KEEP_DAILY")
[[ "$KEEP_WEEKLY" -gt 0 ]] && keep+=(--keep-weekly "$KEEP_WEEKLY")
[[ "$KEEP_MONTHLY" -gt 0 ]] && keep+=(--keep-monthly "$KEEP_MONTHLY")
[[ ${#keep[@]} -gt 0 ]] || keep=(--keep-daily 1)
restic forget --tag kane --host kane --group-by host,tags "${keep[@]}" --prune
restic forget --tag kane-deletions --host kane --group-by host,tags --keep-last 30 --prune
echo "Backup $stamp done: $(du -h "$dump" | cut -f1) local, copy sent to $RESTIC_REPOSITORY"
ping ""
