#!/usr/bin/env bash
# Enter the (new) Telegram bot token on the server and start the desk.
# Usage on the server:  desk-setup
set -euo pipefail
ENV=/opt/trading-desk/.env
echo "Telegram-Bot-Token von @BotFather einfügen (Eingabe bleibt unsichtbar), dann Enter:"
read -rs TOKEN
echo
if ! [[ "$TOKEN" =~ ^[0-9]+:[A-Za-z0-9_-]{30,}$ ]]; then
  echo "Das sieht nicht wie ein Bot-Token aus (Format 123456789:ABC...). Nochmal: desk-setup"
  exit 1
fi
if curl -fsS "https://api.telegram.org/bot${TOKEN}/getMe" >/dev/null; then
  echo "Token gültig ✓"
else
  echo "Telegram lehnt den Token ab. Neuen Token bei @BotFather holen und nochmal: desk-setup"
  exit 1
fi
# replace or append TG_TOKEN
if grep -q '^TG_TOKEN=' "$ENV"; then
  sed -i "s|^TG_TOKEN=.*|TG_TOKEN=${TOKEN}|" "$ENV"
else
  echo "TG_TOKEN=${TOKEN}" >> "$ENV"
fi
chmod 600 "$ENV"
chown desk:desk "$ENV"
systemctl restart desk
sleep 5
if systemctl is-active --quiet desk; then
  echo "Desk läuft ✓  (PAPER-Modus). Schreib deinem Bot in Telegram: /status"
  echo "Live-Log ansehen: journalctl -u desk -f"
else
  echo "Desk ist nicht gestartet. Letzte Log-Zeilen:"
  journalctl -u desk -n 30 --no-pager
fi
