#!/usr/bin/env bash
# Enter the (new) Telegram bot token on the server and start the desk.
# Usage on the server:  desk-setup
set -euo pipefail
ENV=/opt/trading-desk/.env
echo "Telegram-Bot-Token (oder die ganze BotFather-Nachricht) einfügen – Eingabe bleibt unsichtbar – dann Enter:"
read -rs RAW
echo
# Accept the bare token OR the whole BotFather message: pick the token pattern out of it.
TOKEN="$(printf '%s' "$RAW" | grep -oE '[0-9]{6,}:[A-Za-z0-9_-]{30,}' | head -1 || true)"
[ -n "$TOKEN" ] || TOKEN="$(printf '%s' "$RAW" | tr -cd 'A-Za-z0-9:_-')"
unset RAW
if ! [[ "$TOKEN" =~ ^[0-9]+:[A-Za-z0-9_-]{30,}$ ]]; then
  echo "Das sieht nicht wie ein Bot-Token aus (Format 123456789:ABC...)."
  if [ -z "$TOKEN" ]; then
    echo "Es kam GAR NICHTS an – die Zwischenablage war leer. Token neu kopieren."
  else
    echo "Angekommen: ${#TOKEN} Zeichen, beginnt mit '${TOKEN:0:4}', Doppelpunkt: $([[ $TOKEN == *:* ]] && echo ja || echo NEIN)"
    echo "(Ein Bot-Token hat ca. 46 Zeichen und einen Doppelpunkt.)"
  fi
  echo "Nochmal: desk-setup"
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
