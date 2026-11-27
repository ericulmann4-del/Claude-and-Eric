# Code-Review Trading Desk (Stand 27.11.2026)

## 🚨 Sofort
1. **Telegram-Bot-Token ist geleakt.** Er stand im Klartext in `logs/desk.log.bak` (alte httpx-Logs).
   → In @BotFather `/revoke` ausführen, dann den neuen Token nur auf dem VPS in die `.env` schreiben.
   (Die Log-Datei habe ich aus dem Projekt gelöscht.)

## 🔴 Kritische Bugs
2. **Warum der Desk (fast) nie tradet:** Der Auditor sucht den LP-Lock in RugCheck über die Pool-Adresse.
   Der Scanner nimmt aber das `pool`-Feld von PumpPortal, wenn es gesetzt ist. Wahrscheinlich ist das keine
   Adresse (zum Beispiel „pump-amm“), dann lautet das Ergebnis immer „no data: liquidity“, und jeder Coin fliegt raus.
   Live geprüft an einem echten Coin: Mit der echten Pool-Adresse von DexScreener ergibt der Check 100 %, mit „pump-amm“ None.
   Zweiter Effekt: Der Pool wird beim Top-10-Check nicht herausgerechnet, dadurch werden die Werte zu hoch (zum Beispiel 35,1 %).
   Fix: immer die `pairAddress` von DexScreener als Pool verwenden.
3. **Settings werden nicht gespeichert.** `set stop 12` per Telegram gilt nur bis zum nächsten Neustart, danach
   ist der Stop wieder bei 6 % (die `settings`-Tabelle in der DB ist leer).
4. **LIVE-Modus ist kaputt:**
   - Wenn du „Bought“ drückst, wird keine Position angelegt, Risk überwacht also nichts.
   - Bei einem Exit bleibt die Position offen, deshalb kommt die Sell-Nachricht **alle 15 s erneut** (Spam).
5. **Das LIVE-Safety-Gate ist zu schwach:** 5 Scans reichen schon, um LIVE freizuschalten.
6. **Fehler beim Start auf einem frischen VPS:** Der Ordner `logs/` wird erst nach dem Logging-Setup angelegt, dadurch stürzt der Desk ab.

## 🟡 Wichtig
7. Auditor-Layer 8 (Delegations): Der öffentliche Solana-RPC sperrt `getProgramAccounts`, deshalb steht da immer
   „None“, und der Check läuft ins Leere. Das braucht einen RPC wie Helius oder QuickNode.
8. Der Health-Check sagt „Restarted“, startet aber nichts neu. Die Lösung dafür ist systemd mit Restart auf dem VPS.
9. PAPER-Fills ohne Slippage, die Ergebnisse sind dadurch zu optimistisch.
10. Prüfen: Ist der Referral-Code `r=savipww` in `links.py` dein eigener?

## ℹ️ Datenstand
`desk.db` enthält 0 Scans, 0 Trades und ein Guthaben von 200 $. Die „172,77 $“ aus den Bot-Updates stammen aus keiner Datenbank, die hier vorliegt.

## Umgebung
- Neue Cloud-Umgebung `trading-desk` mit Zugriff auf DexScreener, RugCheck, PumpPortal und Solana-RPC.
- Der PumpPortal-WebSocket läuft durch den Proxy hier nicht. Den Dauerbetrieb muss deshalb der VPS übernehmen.
