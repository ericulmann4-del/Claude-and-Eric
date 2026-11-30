#!/usr/bin/env bash
# Puts the phone app online: Caddy serves web/ and the desk JSON over HTTPS.
# Usage on the server (as root):  desk-web
set -euo pipefail
APP=/opt/trading-desk
ENV=$APP/.env

# 1) Secret data path + app token (only if still empty)
for KEY in DATA_PATH APP_TOKEN; do
  VAL="$(grep -E "^${KEY}=" "$ENV" | cut -d= -f2- || true)"
  if [ -z "$VAL" ]; then
    VAL="$(openssl rand -hex 20)"
    if grep -q "^${KEY}=" "$ENV"; then sed -i "s|^${KEY}=.*|${KEY}=${VAL}|" "$ENV"; else echo "${KEY}=${VAL}" >> "$ENV"; fi
  fi
done
DATA_PATH="$(grep -E '^DATA_PATH=' "$ENV" | cut -d= -f2-)"
APP_TOKEN="$(grep -E '^APP_TOKEN=' "$ENV" | cut -d= -f2-)"
chmod 600 "$ENV"; chown desk:desk "$ENV"
# JSON written while DATA_PATH was empty landed directly in data/ (would be public) – remove it
rm -rf "$APP/data/coin" "$APP"/data/*.json "$APP"/data/*.tmp

# 2) Caddy (Ubuntu 24.04 has it; otherwise use the official repo)
if ! command -v caddy >/dev/null; then
  if ! apt-get install -y caddy; then
    apt-get install -y debian-keyring debian-archive-keyring apt-transport-https curl gpg
    curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
    apt-get update -y && apt-get install -y caddy
  fi
fi

# 3) Free HTTPS name for the server IP (sslip.io resolves 1-2-3-4.sslip.io -> 1.2.3.4)
IP="$(hostname -I | awk '{print $1}')"
DOMAIN="${IP//./-}.sslip.io"
cat > /etc/caddy/Caddyfile <<EOF
$DOMAIN {
	encode gzip
	header X-Content-Type-Options nosniff
	header Referrer-Policy no-referrer
	handle_path /d/* {
		root * $APP/data
		header Cache-Control no-store
		file_server
	}
	handle {
		root * $APP/web
		header /sw.js Cache-Control no-cache
		try_files {path} /index.html
		file_server
	}
}
EOF
systemctl enable caddy >/dev/null 2>&1 || true
systemctl reload caddy 2>/dev/null || systemctl restart caddy
systemctl restart desk

sleep 20
if curl -fsS -o /dev/null "https://$DOMAIN/d/$DATA_PATH/state.json"; then
  echo "App ist online ✓"
else
  echo "Noch nicht erreichbar. Prüfen: In der Hetzner-Firewall müssen Port 80 und 443 offen sein."
  echo "Log: journalctl -u caddy -n 30 --no-pager"
fi
echo
echo "Diesen Link auf dem iPhone in Safari öffnen, dann Teilen → Zum Home-Bildschirm:"
echo "https://$DOMAIN/#t=$APP_TOKEN&d=$DATA_PATH"
