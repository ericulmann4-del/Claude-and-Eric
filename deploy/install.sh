#!/usr/bin/env bash
# Run ONCE on a fresh Ubuntu 22.04/24.04 VPS as root:
#   bash deploy/install.sh
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/trading-desk

apt-get update -y
apt-get install -y python3 python3-venv python3-pip git sqlite3

id desk >/dev/null 2>&1 || useradd --system --create-home --shell /usr/sbin/nologin desk

if [ "$REPO_DIR" != "$APP" ]; then
  mkdir -p "$APP"
  cp -a "$REPO_DIR"/. "$APP"/
fi
cd "$APP"
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

if [ ! -f .env ]; then
  cp deploy/env.example .env
  echo ">>> .env created from template. Fill it in: nano $APP/.env"
fi
chmod 600 .env
mkdir -p logs data
chown -R desk:desk "$APP"

cp deploy/desk.service /etc/systemd/system/desk.service
systemctl daemon-reload
ln -sf "$APP/deploy/setup-telegram.sh" /usr/local/bin/desk-setup
ln -sf "$APP/deploy/setup-web.sh" /usr/local/bin/desk-web
systemctl enable desk
echo
echo "Done. Next:"
echo "  1) desk-setup              (Telegram-Token eintragen + Desk starten)"
echo "  2) desk-web                (Handy-App online stellen, zeigt den Link)"
echo "  3) journalctl -u desk -f   (Live-Log)"
