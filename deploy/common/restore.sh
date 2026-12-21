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
list="$(mktemp)"
cleanup() { [[ -n "$tmp" ]] && rm -f "$tmp"; rm -f "$list" "$list.box"; }
trap cleanup EXIT
DELETIONS="$LOCAL_DIR/deletions.tsv"

cd "$(deploy_dir)"
dc() { docker compose --env-file "$ENV_FILE" "$@"; }
# The newest backup of one kind on the Storage Box: "<snapshot id> <path inside it>".
newest() { restic snapshots --tag "$1" --host kane --json | python3 -c 'import json,sys
s = sorted(json.load(sys.stdin), key=lambda x: x["time"])
print(s[-1]["short_id"], s[-1]["paths"][0]) if s else sys.exit(1)'; }

if [[ "$src" == "latest" ]]; then
  # shellcheck disable=SC1090
  source "$BACKUP_ENV"; export RESTIC_REPOSITORY RESTIC_PASSWORD_FILE
  tmp="$(mktemp)"
  read -r snap path < <(newest kane)
  restic dump "$snap" "$path" > "$tmp"
  file="$tmp"
  # the deletion list saved with the backups, if there is one yet
  if read -r lsnap lpath < <(newest kane-deletions); then restic dump "$lsnap" "$lpath" > "$list.box" 2>/dev/null || true; fi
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

# Everyone who wrote DELETE EVERYTHING must stay deleted, also when the backup is older than their delete.
# The list comes from three places, whichever exist: the database as it is now (it may be gone, which is why the
# other two exist), the file backup.sh keeps on this machine, and the copy on the Storage Box.
dc exec -T db psql -U kane -d kane -At -F "$(printf '\t')" -c \
  "select target, coalesce(detail->>'at', created_at::text) from audit_log where action = 'delete_everything' and detail->>'tag' = 'hmac-v1'" \
  >> "$list" 2>/dev/null || true
[[ -f "$DELETIONS" ]] && cat "$DELETIONS" >> "$list"
[[ -f "$list.box" ]] && cat "$list.box" >> "$list"
sort -u "$list" -o "$list"

dc stop app
dc exec -T db pg_restore -U kane -d kane --clean --if-exists --no-owner --single-transaction < "$file"
# Before the app comes back: delete again the notebooks on the list that this backup brought back.
dc run --rm -T --no-deps app python -m kane.redelete < "$list"
install -d -m 700 "$LOCAL_DIR"
install -m 600 "$list" "$DELETIONS"
dc start app
echo "Restored. Kanè is starting again."
