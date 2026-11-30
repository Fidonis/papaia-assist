---
adr: 0061
title: Sitzung der Seiten auf dem Server hinter einer undurchsichtigen Kennung
status: Proposed
date: 2026-11-23
tags:
  - anmeldung
  - sicherheit
requirements: [AR-18, SE-56, SE-02, AR-10]
supersedes: null
superseded_by: null
---

# 0061. Sitzung der Seiten auf dem Server hinter einer undurchsichtigen Kennung

## Kontext

Die Seitenanmeldung (Bericht M1) legte das Zugriffstoken als Sitzungscookie
ab, das ID-Token in einem zweiten Cookie für die Abmeldung. HttpOnly und eine
Lebensdauer von höchstens 300 s mindern das Risiko, aber das Token verlässt den
Server. Das Pflichtenheft (F-ASS-02.1) verlangt eine Sitzung auf dem Server.

## Entscheidung

1. **Cookie mit Kennung.** `assist_session` trägt 32 Zufallsbytes aus dem
   Zufallsgenerator des Betriebssystems (base64url, 43 Zeichen), nie ein
   Token. Ein Wert anderer Form wird ohne Nachschlagen abgewiesen. Das
   Cookie `assist_id` entfällt.
2. **Tabelle `assist.web_sessions`** (Migration 0035): SHA-256 der Kennung als
   Schlüssel, SHA-256 der Person und der Sitzung beim Identitätsanbieter
   (`sid`), Zeitpunkt der Erneuerung und Ende der Sitzung. Zugriffs-,
   Erneuerungs- und ID-Token liegen nur versiegelt darin (AES-256-GCM mit
   eigenem Datenschlüssel je Zeile, wie die Vollmachten, SE-04); Kennungs-Digest und
   Personen-Digest sind gebundene Zusatzdaten, eine verschobene Zeile öffnet
   sich nicht. Nur assist-api hat Rechte (`SELECT`, `INSERT`, `DELETE`).
3. **Schlüssel.** Der Versiegelungsschlüssel wird per HKDF aus dem
   vorhandenen Prozessschlüssel der Anmeldung abgeleitet, der auch das
   Ablauf-Cookie signiert. Er liegt nur im Speicher von assist-api; assist-api
   erhält weder den Schlüssel der Pforte noch ein weiteres Volume.
4. **Drehung.** Jede Anmeldung zieht eine neue Kennung und beendet die
   Sitzung, die der Browser vorher hatte. Bleiben dem Zugriffstoken weniger
   als 30 s, erneuert assist-api es mit dem Erneuerungstoken; die alte Zeile
   wird dabei zuerst gelöscht (`DELETE … RETURNING`), erst dann entsteht die
   neue mit neuer Kennung. Eine gestohlene alte Kennung findet keine Zeile.
   Von zwei gleichzeitigen Anfragen mit derselben Kennung erneuert nur eine;
   die andere wird zur Anmeldung geleitet.
5. **Ende.** Abmelden, die Abmeldung beim Identitätsanbieter (nach `sid` oder
   für alle Sitzungen der Person), eine abgelehnte Erneuerung (Konto
   deaktiviert, Sitzung beendet) und das Ende der Sitzungsdauer löschen die
   Zeile. Die Sitzungsdauer ist die des Erneuerungstokens, höchstens 10 h.
   Jede Anmeldung löscht abgelaufene Zeilen.
6. **Protokoll.** Je Änderung eine Zeile `papaia.audit/1`: `session_start`,
   `session_refresh` (write), `session_end` (delete) mit der Person,
   `session_purge` (delete) als Dienst mit der Anzahl. Keine Zeile enthält ein
   Token oder die Kennung.
7. **REST bleibt beim Bearer-Token.** Ohne konfigurierte Seitenanmeldung gibt
   es keine Sitzung; ein Cookie meldet dann niemanden an.

## Folgen

- **Positiv**: Kein Token im Browser; ein Abzug der Datenbank öffnet keine
  Sitzung. Ein deaktiviertes Konto verliert die Sitzung spätestens bei der
  nächsten Erneuerung (ASS-03-A3).
- **Negativ**: Ein Neustart von assist-api beendet alle Sitzungen; die
  Personen melden sich neu an, beim laufenden Konto des Identitätsanbieters
  ohne Passwort. Mehrere Instanzen von assist-api teilen keine Sitzungen.
- Eine Seitenanfrage kostet eine Abfrage an assist-db.

## Verworfene Alternativen

- **Schlüssel der Pforte mitbenutzen** — assist-api bräuchte das Volume der
  Pforte und könnte deren Vollmachten auspacken; verstößt gegen kleinstes Recht.
- **Kennung nach der Drehung kurz weiter gelten lassen** — fängt gleichzeitige
  Anfragen ab, lässt aber eine gestohlene alte Kennung für dieses Fenster zu.
- **Token im Cookie verschlüsseln** — das Token verließe den Server weiter, und
  eine abgemeldete Sitzung wäre im Browser nicht zu löschen.

## Rangfolge (Heft 7)

Rechtetreue und Vertraulichkeit vor Verlässlichkeit: der Verlust der Sitzungen
beim Neustart wird für einen Schlüssel ohne Platte in Kauf genommen.

## Verweise

- AR-18, SE-56, SE-02, AR-10, SE-04 (`app.auth.sealed`); ADR 0019.
- Migration 0035, `app.api.sessions`, `app.db.web_sessions`.
