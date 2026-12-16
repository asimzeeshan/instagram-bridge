#!/bin/bash
# Create data/session.json from a browser `sessionid` cookie, without a password login.
#
# Use this when Instagram refuses instagrapi's password login from your server
# (for example HTTP 401 on launcher/sync, "did not return the password encryption key"),
# or when a challenge cannot be answered from a headless container.
#
#   1. Log in to instagram.com in a desktop browser with the account in .env.
#   2. DevTools > Application > Cookies > https://www.instagram.com > filter "sessionid".
#      Click the row and copy the full value from the panel below the table.
#      (It is an HttpOnly cookie: page scripts cannot read it, so copy it by hand.)
#   3. Run this from the repo folder, in a real terminal:  ./scripts/login-with-sessionid.sh
#      and paste the value at the prompt (it is not echoed).
#
# Makes ONE login request, then restarts the container (whose startup makes one more
# to validate the session). Do not run it in a loop: repeated logins get accounts
# locked. Safe to re-run; the previous session is kept as data/session.json.prev-<timestamp>.
set -euo pipefail
cd "$(dirname "$0")/.."

SERVICE="${SERVICE:-instagram-bridge}"

read -rsp "sessionid: " SID; echo
[ -n "$SID" ] || { echo "no sessionid given" >&2; exit 1; }

mkdir -p data
if [ -f data/session.json ]; then
  cp -p data/session.json "data/session.json.prev-$(date +%Y%m%d-%H%M%S)"
fi

SID="$SID" docker compose run --rm --no-deps -e SID -e IG_SKIP_STARTUP_LOGIN=1 "$SERVICE" python -c '
import os
from instagrapi import Client
cl = Client()
cl.login_by_sessionid(os.environ["SID"])
cl.dump_settings("/data/session.json.new")
print("OK, logged in as", cl.username)
'
mv data/session.json.new data/session.json
chmod 600 data/session.json data/session.json.prev-* 2>/dev/null || true

docker compose up -d --force-recreate "$SERVICE"
sleep 15
docker compose logs --since 1m "$SERVICE" 2>&1 | grep -E "instagram-bridge|startup" || true
