#!/usr/bin/env bash
# Checks, from the outside, that every kind of link Kanè sends is reachable through the proxy and that
# everything else is closed. Run after each update (update.sh does it), or by hand:
#   ./smoke.sh                        the PUBLIC_BASE_URL in /opt/kane/.env
#   ./smoke.sh https://kane.example.com
# It reads only. It sends one unsigned call to the webhook, which must be refused.
set -uo pipefail
ENV_FILE="${KANE_ENV_FILE:-/opt/kane/.env}"
BASE="${1:-}"
if [[ -z "$BASE" && -r "$ENV_FILE" ]]; then
  BASE="$(sed -n 's/^PUBLIC_BASE_URL=//p' "$ENV_FILE" | tail -n 1)"
fi
BASE="${BASE%/}"
[[ -n "$BASE" ]] || { echo "usage: smoke.sh <base-url>   (or set PUBLIC_BASE_URL in $ENV_FILE)" >&2; exit 2; }

fail=0
# check <what> <method> <path> <expected status> <text the answer must contain, or -> [other statuses that are fine]
check() {
  local what="$1" method="$2" path="$3" want="$4" text="$5" also="${6:-}" out status body
  out="$(curl -sS -m 15 -o - -w '\n%{http_code}' -X "$method" "$BASE$path" 2>&1)" || { echo "FAIL  $what: no answer from $BASE$path"; fail=1; return; }
  status="${out##*$'\n'}"; body="${out%$'\n'*}"
  if [[ " $also " == *" $status "* ]]; then echo "ok    $what (closed to this machine by the second lock: $status)"; return; fi
  if [[ "$status" != "$want" ]]; then echo "FAIL  $what: $method $path answered $status, expected $want"; fail=1; return; fi
  if [[ "$text" != "-" && "$body" != *"$text"* ]]; then echo "FAIL  $what: $method $path did not come from the right place"; fail=1; return; fi
  echo "ok    $what"
}

# Reachable: the app answers (its own pages, not the proxy's "Not found").
check "health check"                         GET  /healthz              200 '"ok"'
check "privacy page"                         GET  /privacy              200 'Kanè'
check "data and report links reach the app"  GET  /r/not-a-real-link    404 '<html'
check "loan page links reach the app"        GET  /p/not-a-real-link    404 '<html'
# The admin page may also be closed to this machine by KANE_ADMIN_IPS (404) or Cloudflare Access (302, 403).
check "admin page reaches the app"           GET  /admin                401 'Kanè admin' "302 403 404"
check "admin sign-in links reach the app"    GET  /admin/login/not-real 200 'Kanè admin' "302 403 404"
# Closed: an unsigned webhook call is refused by the app, and private paths never leave the proxy.
check "unsigned webhook call is refused"     POST /webhooks/whatsapp    401 -
check "test page is not public"              GET  /test                 404 'Not found'
check "readiness page is not public"         GET  /readyz               404 'Not found'
check "anything else is not public"          GET  /docs                 404 'Not found'

if [[ $fail -ne 0 ]]; then
  echo "Some checks failed for $BASE." >&2
  exit 1
fi
echo "All checks passed for $BASE."
