---
adr: 0021
title: Postfach und Kalender aus dem Verbindungsregister des Kerns
status: Proposed
date: 2026-11-18
tags:
  - verbindungen
  - sicherheit
  - oberflaeche
requirements: [FA-11, FA-20, DS-04, SE-02, SE-04, AR-04, AR-18]
supersedes: null
superseded_by: null
---

# 0021. Postfach und Kalender aus dem Verbindungsregister des Kerns

## Kontext

ADR 0020 legt fest, dass Zugangsdaten im Verbindungsregister des Kerns liegen
und Assist keine eigenen hält. Das Register ist als eigener Dienst gebaut
(Repository `papaia-connections`) und im Kern als Profil `connections`
vorgeschlagen (papaia ADR 0012, Branch `feat/connection-registry`, nicht
angenommen). Offen war, wie Assist es nutzt.

## Entscheidung

1. **Abruf je Aufruf.** assist-core holt für jeden Werkzeugaufruf das Konto der
   Person neu und die Zugangsdaten versiegelt für genau diesen Aufruf
   (HPKE nach RFC 9180, seit ADR 0022). Nichts wird zwischengespeichert. Ein
   entzogenes Konto oder ein zurückgezogenes Ziel wirkt beim nächsten Aufruf.
2. **Dienstkonto.** assist-core meldet sich mit dem eigenen Client
   `assist-core` (Client Credentials) beim Register an. Das Token wird bis
   30 s vor Ablauf wiederverwendet.
3. **Fehlende Quelle ist kein Abbruch.** Ohne Konto meldet das Gate
   `ASSIST-SOURCE-NOT-CONNECTED`, bei gestörtem Register
   `ASSIST-SOURCE-UNAVAILABLE`. Der Schritt wird abgelehnt, der Zug antwortet.
   Nur diese Quellen-Codes gehen an den Planer, Gründe des Gates nicht.
4. **Kein Rückfall.** Ist das Register gesetzt, gibt es keinen Rückgriff auf
   Werte aus der Umgebung. `ASSIST_IMAP_*` gilt nur ohne
   `ASSIST_CONNECT_URL`, also in der Entwicklung.
5. **Kalender als fremder Inhalt.** Termine aus CalDAV gelten als fremd, weil
   der Organisator hier nicht sicher bekannt ist. Sie gehen nur über den
   Leser an den Planer (AR-04). Private und vertrauliche Termine erscheinen nur
   als belegt. Die Antwort des Servers wird ohne XML-Parser gelesen: Nur der
   Text von `calendar-data` wird entnommen.
6. **Seite „Verbindungen“.** Die Seite ruft das Register mit der Sitzung der
   Person auf, nicht mit einem Dienstkonto. Sie kann deshalb nur eigene Konten
   zeigen und ändern. Das Kennwort geht direkt an das Register und wird nie
   angezeigt.
7. **Navigation.** Jede Seite trägt die Seitenleiste des Moduls und die Links
   zu den anderen Diensten der Plattform. Diese Links kommen vorerst aus
   `ASSIST_SUITE`, bis der Kern die Liste veröffentlicht (Vorschlag
   `docs/upstream/papaia/0002`).

## Folgen

- Der Vollmachtsspeicher im Prozess (`auth/grants.py`) bleibt nur für Ziele
  außerhalb des Registers. Er wird abgelöst, sobald das Register angenommen ist.
- Ohne das Kernprofil `connect` läuft Assist weiter (Entwicklungsweg), die
  Repositories bleiben entkoppelt.
- Prüfstand: Postfach am lebenden Register, Keycloak und Mailserver
  (`docs/m6/raw/connections-live.txt`, `docs/m6/raw/connections-tour.txt`).
  Der Kalender ist nur gegen einen Nachbau geprüft, nicht am lebenden System:
  Die Plattform hat noch keinen CalDAV-Server für die Entwicklung.

## Verworfene Alternativen

- Zugangsdaten je Zug zwischenspeichern: spart Aufrufe, verzögert aber den
  Widerruf.
- Die Seite über das Dienstkonto von Assist: Das Register müsste dann der
  Personenangabe von Assist auch beim Anlegen trauen.

## Nachtrag 2026-11-29: Namen des Registers im Kern 1.10.0

Der Kern 1.10.0 führt das Register als Profil `connect` (papaia ADR 0021): das
Modul `papaia-connect`, erreichbar unter `https://connect:8080` mit TLS 1.3.
Assist folgt den Namen des Moduls und des Namensregisters im Kit 0.1.0; der
Kontext oben nennt den Stand des Vorschlags von damals.

| Bisher | Jetzt |
| --- | --- |
| Profil und Host `connections` | `connect` |
| Zielgruppe und Client `papaia-connections`, Scope `aud-papaia-connections` | `papaia-connect`, `aud-papaia-connect` |
| Realm-Rolle `connections-admin` | `connect-admin` |
| Einstellungen des Registers `CONNECTIONS_*` | `CONNECT_*` |
| Einstellungen von Assist `ASSIST_CONNECTIONS_*` | `ASSIST_CONNECT_*` |
| Codes des Registers `CONNECTIONS-*` | `CONNECT-*` |
| Kontext der Übergabe `papaia-connections/hand-over/v3` | `papaia-connect/hand-over/v3` |
| Client in Assist `connectors/connections.py` | `connectors/connect.py` |

Die Seite „Verbindungen“ (Pfad `/connections`) und die eigenen Codes
`ASSIST-CONNECTIONS-*` behalten ihre Namen. Das Paket des Add-ons bindet das
Register in 0.1.0 nicht an; ohne `ASSIST_CONNECT_URL` gibt es die Seite nicht.
