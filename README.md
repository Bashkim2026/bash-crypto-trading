# BA$H CRYTO TRADING – Crypto-Markt-Dashboard

Deutschsprachiges Dashboard mit FastAPI-Backend, SQLite-Datenbank, CoinGecko-Kursdaten und RSS-Newsfeeds.

## Voraussetzungen
- Python 3.10+
- Internetverbindung für Kursdaten und Nachrichten

## Installation und Start

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate

pip install -r requirements.txt
uvicorn app:app --reload
```

Im Browser öffnen: http://127.0.0.1:8000

## Was enthalten ist?
- Marktübersicht für BTC, ETH, SOL, BNB, XRP, ADA und DOGE
- USD-Kurse, 24h-Veränderung, Hoch/Tief, Volumen und Marktkapitalisierung (letztere wird in der API gespeichert)
- Automatische Aktualisierung etwa alle fünf Minuten
- Speicherung der Kurs-Snapshots in `crypto_platform.db` (SQLite)
- Bitcoin-Verlauf aus den gespeicherten Snapshots
- RSS-News von CoinDesk und Decrypt mit Links zu den Originalartikeln
- Manueller Aktualisieren-Button

## Hinweise
- CoinGecko Public API kann Rate-Limits haben oder zeitweise nicht erreichbar sein.
- Historische Chartdaten beginnen erst nach dem Start der Anwendung und füllen sich mit jedem Snapshot.
- RSS-Verfügbarkeit und Feed-Struktur können sich ändern.
- Das Projekt ist ein Markt-Dashboard/Prototyp, kein Broker: Es platziert keine echten Trades und verwahrt keine Kryptowährungen.
- Vor öffentlichem Betrieb: Authentifizierung, HTTPS, Secrets-Management, Datenbank-Backups, Logging, Monitoring und rechtliche Prüfung ergänzen.
- Kurs- und Nachrichteninhalte sind keine Anlageberatung. Krypto-Assets sind hoch volatil.


## Demo-Konten und Crypto Akademie
- Kundinnen und Kunden können sich mit E-Mail-Adresse und Passwort registrieren und anmelden.
- Jedes neue Konto erhält ein virtuelles Startguthaben von 10.000 USD.
- Konten, gehashte Passwörter, Demo-Guthaben und Sitzungen werden in SQLite gespeichert.
- Die Akademie enthält vier Einsteiger-Lektionen zu Bitcoin, Blockchain, Trading und Sicherheit.
- Das Guthaben ist derzeit nur ein Demo-Anzeigewert; echte Orders werden nicht ausgeführt.

## Vor echtem Kundenbetrieb zwingend ergänzen
Dies ist ein lokaler Prototyp, kein produktionsreifes Kundenportal. Vor Veröffentlichung im Internet sind insbesondere HTTPS, E-Mail-Verifizierung, Passwort-zurücksetzen, Rate-Limits/Brute-Force-Schutz, sichere Token-/Cookie-Verwaltung, CSRF-/XSS-Prüfung, Datenschutz- und Aufbewahrungskonzept, Backups, Monitoring und rechtliche Prüfung umzusetzen. Keine echten Gelder oder Kundeneinlagen entgegennehmen.


## Kostenlos online testen (Render)
1. Dieses Projekt in ein eigenes GitHub-Repository hochladen.
2. Bei https://render.com registrieren und GitHub verbinden.
3. In Render: **New → Blueprint** wählen und das Repository auswählen.
4. Render liest `render.yaml` und erstellt den Web Service. Danach erscheint eine öffentliche `onrender.com`-Adresse.

Wichtige Einschränkungen des kostenlosen Testbetriebs:
- Der Dienst schläft nach 15 Minuten ohne Besucher ein und braucht beim nächsten Aufruf ungefähr eine Minute zum Aufwachen.
- Das lokale Dateisystem ist nicht dauerhaft. Die SQLite-Datenbank und registrierte Demo-Konten können bei Neustarts/Deployments verloren gehen.
- Deshalb nur als öffentliche Vorschau ohne echte Kundendaten verwenden. Für dauerhaften Betrieb ist eine externe persistente Datenbank und ein Sicherheits-/Datenschutz-Review erforderlich.

## Super-Admin einrichten
Der Super-Admin wird sicher über Umgebungsvariablen angelegt (niemals ein Passwort in den Quellcode schreiben):
- `ADMIN_EMAIL` = `bashcryptotrading01@gmail.com`
- `ADMIN_PASSWORD` = ein eigenes, starkes Passwort mit mindestens 14 Zeichen

Diese Werte im Hosting-Dashboard unter **Environment Variables** eintragen. Beim Start wird das Konto mit dieser E-Mail als `admin` markiert bzw. erstmalig angelegt. Das Passwort wird gehasht gespeichert. Danach mit dieser E-Mail und dem gesetzten Passwort anmelden; der geschützte Super-Admin-Bereich zeigt die registrierten Konten. Das Passwort nicht an Entwickler oder im Chat weitergeben.

Der Admin-Bereich ist derzeit eine erste Kundenübersicht. Rollenverwaltung, Zahlungsabwicklung und Abo-Verwaltung sind noch nicht enthalten.

## Manuelle Bitcoin-Zahlung für die Crypto Academy (Grundgerüst)
- Jahresabo: 99,00 EUR, Zahlung nur in BTC.
- Kunden können eine Zahlungsanfrage anlegen und eine Bitcoin-Transaktions-ID (TXID) einreichen.
- Super-Admins können offene Anfragen über `/api/admin/academy/payments` prüfen und über `/approve` oder `/reject` entscheiden.
- Bei Freigabe wird der Academy-Zugang für 12 Monate aktiviert bzw. verlängert.
- Die TXID-Eingabe ist nur ein Prüfhinweis: Vor Freigabe muss der Admin die Transaktion unabhängig auf der Bitcoin-Blockchain prüfen (Empfangsadresse, BTC-Betrag, Bestätigungen und Zuordnung zur Bestellung). Ein Screenshot oder TXID allein reicht nicht.

Diese API-Grundfunktionen sind noch nicht mit Checkout-/Academy-Oberflächen verbunden. Es gibt noch keine automatische BTC-Umrechnung, Rechnungsadresse pro Bestellung oder produktionsreife Zahlungsabwicklung. Vor Livebetrieb sind Sicherheitsprüfung, dauerhafte Datenbank/Backups, Datenschutz- und Steuerprüfung sowie vollständige UI-Integration erforderlich.
