#!/usr/bin/env bash
# Writes /opt/kane/.env with fresh random secrets. Run once on the server:
#   ./make-env.sh raspberry-pi kane.example.com     (the Pi at home)
#   ./make-env.sh hetzner kane.example.com          (a Hetzner server)
# Then open /opt/kane/.env and fill the empty Meta, Anthropic and seller lines.
set -euo pipefail

USAGE="usage: make-env.sh <raspberry-pi|hetzner> <domain>   e.g. make-env.sh raspberry-pi kane.example.com"
DEPLOY="${1:?$USAGE}"
DOMAIN="${2:?$USAGE}"
case "$DEPLOY" in raspberry-pi|hetzner) ;; *) echo "$USAGE" >&2; exit 2 ;; esac
ENV_FILE="${KANE_ENV_FILE:-/opt/kane/.env}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EXAMPLE="$HERE/../../.env.example"

if [[ -e "$ENV_FILE" ]]; then
  echo "$ENV_FILE already exists; not touching it." >&2
  exit 1
fi

rand() { head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'; }

umask 077
{
  echo "# Kanè settings for this server. Written by make-env.sh on $(date -u +%F). Keep this file private."
  echo "KANE_DEPLOY=$DEPLOY"
  echo "KANE_DOMAIN=$DOMAIN"
  if [[ "$DEPLOY" == raspberry-pi ]]; then
    echo "# Paste the Cloudflare Tunnel token after the = (Zero Trust > Networks > Tunnels)."
    echo "TUNNEL_TOKEN="
  fi
  echo "POSTGRES_PASSWORD=$(rand)"
  # Copy the example without comments, then fill in what we know.
  grep -v '^\s*#' "$EXAMPLE" | sed -e 's/[[:space:]]\+#.*$//' -e '/^\s*$/d' \
    | grep -v '^DATABASE_URL=' \
    | sed -e "s|^PUBLIC_BASE_URL=.*|PUBLIC_BASE_URL=https://$DOMAIN|" \
          -e "s|^APP_SECRET=.*|APP_SECRET=$(rand)|" \
          -e "s|^WHATSAPP_VERIFY_TOKEN=.*|WHATSAPP_VERIFY_TOKEN=$(rand)|" \
          -e "s|^WHATSAPP_SEND_MODE=.*|WHATSAPP_SEND_MODE=log|"
} > "$ENV_FILE"
chmod 600 "$ENV_FILE"

echo "Wrote $ENV_FILE."
echo "Your WhatsApp webhook verify token (type it into Meta's webhook form):"
grep '^WHATSAPP_VERIFY_TOKEN=' "$ENV_FILE" | cut -d= -f2
echo "Still empty, fill these in with: nano $ENV_FILE"
grep -E '^[A-Z_]+=$' "$ENV_FILE" | cut -d= -f1 | sed 's/^/  /'
