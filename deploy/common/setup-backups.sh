#!/usr/bin/env bash
# One-time backup setup, run as root on the server (or the Pi) after you order the Storage Box:
#   sudo ./setup-backups.sh u123456
# u123456 is the Storage Box username from Hetzner's console (turn on "SSH support" there first).
set -euo pipefail
SB_USER="${1:?usage: setup-backups.sh <storage-box-username, e.g. u123456>}"
SB_HOST="$SB_USER.your-storagebox.de"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }

install -d -m 700 /root/.ssh
if [[ ! -f /root/.ssh/storagebox ]]; then
  ssh-keygen -t ed25519 -N "" -C "kane-backup@$(hostname)" -f /root/.ssh/storagebox >/dev/null
fi
if ! grep -q '^Host storagebox$' /root/.ssh/config 2>/dev/null; then
  cat >> /root/.ssh/config <<CFG
Host storagebox
  HostName $SB_HOST
  User $SB_USER
  Port 23
  IdentityFile /root/.ssh/storagebox
  IdentitiesOnly yes
  ServerAliveInterval 30
CFG
  chmod 600 /root/.ssh/config
fi

echo "Copying the backup key to the Storage Box. Type the Storage Box password once when asked."
ssh-keyscan -p 23 "$SB_HOST" >> /root/.ssh/known_hosts 2>/dev/null
ssh-copy-id -s -p 23 -i /root/.ssh/storagebox.pub "$SB_USER@$SB_HOST"

umask 077
if [[ ! -f /opt/kane/restic-password ]]; then
  head -c 32 /dev/urandom | base64 > /opt/kane/restic-password
fi
cat > /opt/kane/backup.env <<ENV
RESTIC_REPOSITORY=sftp:storagebox:kane-backups
RESTIC_PASSWORD_FILE=/opt/kane/restic-password
# Optional: a healthchecks.io ping URL, so you get an email if a nightly backup fails.
HEALTHCHECK_URL=
# How long backups are kept. Sellers who delete their data stay in these copies until they age out, and the
# privacy page says how long: when you change these, set BACKUP_RETENTION_DAYS in /opt/kane/.env to match.
KEEP_DAILY=14
KEEP_WEEKLY=8
KEEP_MONTHLY=6
ENV

export RESTIC_REPOSITORY=sftp:storagebox:kane-backups RESTIC_PASSWORD_FILE=/opt/kane/restic-password
restic cat config >/dev/null 2>&1 || restic init

install -m 644 "$HERE/systemd/kane-backup.service" "$HERE/systemd/kane-backup.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now kane-backup.timer

echo
echo "Backups are on. First one now:"
systemctl start kane-backup.service && journalctl -u kane-backup.service -n 5 --no-pager
echo
echo "IMPORTANT: save this backup password in your password manager. Without it the Storage Box copies can't be opened:"
cat /opt/kane/restic-password
