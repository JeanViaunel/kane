#!/usr/bin/env bash
# One-time setup for the Raspberry Pi 5 that runs Kanè. Run it once, with sudo, as the user you
# made in Raspberry Pi Imager, after cloning the code to /opt/kane/app:
#   sudo /opt/kane/app/deploy/raspberry-pi/pi-setup.sh
#
# What it does:
#  - checks this is a 64-bit Pi 5 running from the NVMe SSD (not the SD card)
#  - installs all updates, then Docker (with Compose), git, restic (backups), ufw and fail2ban
#  - SSH: no root login, and keys only once your key is on the Pi
#  - firewall: nothing comes in except SSH from your home network. Meta reaches Kanè through the
#    Cloudflare Tunnel, which is an outgoing connection, so no router port is opened.
#  - automatic security updates, with a reboot at 08:00 UTC (3 AM in Haiti) when one needs it
#  - the hardware watchdog restarts the Pi if it freezes; Docker starts Kanè again after any reboot
#    or power cut
# Safe to run again.
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }
ADMIN="${SUDO_USER:-}"
[[ -n "$ADMIN" && "$ADMIN" != root ]] || { echo "Run with sudo from your own user, not as root." >&2; exit 1; }
ADMIN_HOME="$(getent passwd "$ADMIN" | cut -d: -f6)"

say() { printf '\n== %s\n' "$*"; }

say "Checking the hardware"
[[ "$(uname -m)" == aarch64 ]] || { echo "This needs the 64-bit Raspberry Pi OS (aarch64); this is $(uname -m)." >&2; exit 1; }
MODEL="$(tr -d '\0' </proc/device-tree/model 2>/dev/null || echo unknown)"
echo "Model: $MODEL"
[[ "$MODEL" == *"Raspberry Pi 5"* ]] || echo "Warning: this isn't a Raspberry Pi 5. Going on anyway."
ROOT_DEV="$(findmnt -no SOURCE /)"
echo "Running from: $ROOT_DEV"
if [[ "$ROOT_DEV" != /dev/nvme* && "${KANE_ALLOW_SD:-}" != 1 ]]; then
  echo "The Pi is not running from the NVMe SSD. SD cards wear out under a database." >&2
  echo "Flash the SSD as the setup guide says, or set KANE_ALLOW_SD=1 to go on anyway." >&2
  exit 1
fi

say "Installing updates and packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get -y full-upgrade
apt-get install -y git restic ufw fail2ban python3-systemd unattended-upgrades ca-certificates curl

say "Installing Docker from Docker's own repository (it includes Docker Compose)"
if ! docker compose version >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  CODENAME="$(. /etc/os-release && echo "$VERSION_CODENAME")"
  cat > /etc/apt/sources.list.d/docker.sources <<SRC
Types: deb
URIs: https://download.docker.com/linux/debian
Suites: $CODENAME
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
SRC
  apt-get update
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
install -d -m 755 /etc/docker
cat > /etc/docker/daemon.json <<'JSON'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "5" },
  "live-restore": true
}
JSON
systemctl enable docker containerd
systemctl restart docker
usermod -aG docker "$ADMIN"
docker compose version

say "Folders"
install -d -m 750 -o "$ADMIN" -g "$ADMIN" /opt/kane

say "SSH"
KEYS="$ADMIN_HOME/.ssh/authorized_keys"
{
  echo "PermitRootLogin no"
  echo "X11Forwarding no"
  echo "MaxAuthTries 3"
  if [[ -s "$KEYS" ]]; then
    echo "PasswordAuthentication no"
    echo "KbdInteractiveAuthentication no"
  fi
} > /etc/ssh/sshd_config.d/10-kane-hardening.conf
sshd -t
systemctl restart ssh
if [[ -s "$KEYS" ]]; then
  echo "SSH now takes keys only."
else
  echo "No SSH key found in $KEYS, so password login stays on. Add your key and run this again."
fi

say "Firewall: only SSH from your home network"
ufw default deny incoming
ufw default allow outgoing
for net in 192.168.0.0/16 10.0.0.0/8 172.16.0.0/12 fd00::/8 fe80::/10; do
  ufw allow from "$net" to any port 22 proto tcp comment "SSH from the home network"
done
ufw --force enable

say "fail2ban"
cat > /etc/fail2ban/jail.d/sshd.local <<'JAIL'
[sshd]
enabled = true
backend = systemd
maxretry = 5
bantime = 1h
JAIL
systemctl enable fail2ban
systemctl restart fail2ban

say "Automatic security updates"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'APT'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
APT
# 08:00 UTC is 3 AM in Haiti, when nobody is selling. Written in the Pi's own time zone.
REBOOT_AT="$(date -d '08:00 UTC' +%H:%M)"
cat > /etc/apt/apt.conf.d/52kane-unattended <<APT
Unattended-Upgrade::Origins-Pattern {
  "origin=Raspberry Pi Foundation,codename=\${distro_codename},label=Raspberry Pi Foundation";
  "origin=Docker,label=Docker CE";
};
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "$REBOOT_AT";
Unattended-Upgrade::Remove-Unused-Dependencies "true";
APT
systemctl enable unattended-upgrades
systemctl restart unattended-upgrades

say "Watchdog, logs and power cuts"
install -d /etc/systemd/system.conf.d /etc/systemd/journald.conf.d
cat > /etc/systemd/system.conf.d/kane-watchdog.conf <<'WD'
# The Pi's hardware watchdog restarts it if the system freezes.
[Manager]
RuntimeWatchdogSec=15s
RebootWatchdogSec=2min
WD
cat > /etc/systemd/journald.conf.d/kane.conf <<'JD'
[Journal]
SystemMaxUse=200M
JD
systemctl daemon-reexec
systemctl restart systemd-journald
if command -v rpi-eeprom-config >/dev/null 2>&1; then
  if grep -q '^POWER_OFF_ON_HALT=1' <<<"$(rpi-eeprom-config 2>/dev/null || true)"; then
    echo "Note: POWER_OFF_ON_HALT=1 is set in the bootloader. The Pi still starts when power comes back,"
    echo "but after 'sudo poweroff' it waits for the power button. Leave it if that's what you want."
  fi
fi
echo "A Pi 5 starts by itself when power comes back, and Docker then starts Kanè."

say "Done"
echo "Log out and back in (so '$ADMIN' can use Docker), then go on with the setup guide:"
echo "  /opt/kane/app/deploy/common/make-env.sh raspberry-pi kane.yourdomain.com"
