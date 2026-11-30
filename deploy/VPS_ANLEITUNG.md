# Desk auf dem VPS (24/7)

**Empfehlung:** Hetzner CX22 (ca. 4 €/Monat) oder Oracle Cloud Free Tier, Ubuntu 24.04.

## Einmalig einrichten
```bash
ssh root@DEINE-SERVER-IP
git clone https://github.com/ericulmann4-del/Claude-and-Eric.git
cd Claude-and-Eric
bash deploy/install.sh
nano /opt/trading-desk/.env      # TG_TOKEN (neu!), OWNER_CHAT_ID, FOMO_REF eintragen
systemctl start desk
```

## Handy-App online stellen
```bash
desk-web
```
Zeigt am Ende den Link für das iPhone (Safari öffnen → Teilen → Zum Home-Bildschirm).
In der Hetzner-Firewall müssen dafür Port 80 und 443 offen sein.

## Täglich nützlich
| Was | Befehl |
|---|---|
| Läuft er? | `systemctl status desk` |
| Live-Log | `journalctl -u desk -f` |
| Neustart | `systemctl restart desk` |
| Stoppen | `systemctl stop desk` |

## Update nach neuem Code
```bash
cd ~/Claude-and-Eric && git pull && bash deploy/install.sh && systemctl restart desk
```
(`.env` und `desk.db` bleiben dabei erhalten.)

Der Desk startet nach Absturz oder Server-Neustart automatisch neu und startet **immer im PAPER-Modus**.
