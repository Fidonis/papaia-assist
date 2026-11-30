---
adr: 0068
title: Wirksamer Not-Aus, Not-Halt der Plattform und Ziele nur aus Ergebnissen
status: Proposed
date: 2026-11-23
tags:
  - sicherheit
  - betrieb
requirements: [FA-73, NF-06, SE-50, SE-51, AR-05]
supersedes: null
superseded_by: null
---

# 0068. Wirksamer Not-Aus, Not-Halt der Plattform und Ziele nur aus Ergebnissen

Früher unter der Nummer 0046 geführt, die doppelt vergeben war.

## Kontext

Der Not-Aus über REST landete nur im Speicher von `assist-api`. `assist-core`
und `assist-gate` lesen die Stopps aus `assist-db` und sahen ihn nie
(F-ASS-29, „REST-Fehler“). Der Stopp einer Person wirkte nur auf ihre
Erinnerungen, nicht auf das Gesprächsfenster und den Gesprächsschritt
(ASS-34-A4). Den Not-Halt der Plattform (`papaia-ctl halt set`, PLT-61,
Sicherheit §4.11) las kein Dienst des Assistant.

Die gemeinsame Angriffssammlung des Kits (KIT-021) zeigte im Gesprächsschritt
zwei Lücken: Ein Werkzeug, dessen Pin von der Freigabe abweicht, wurde dem
Planer weiter angeboten, mit der geänderten Beschreibung; und eine Mail-Aktion
lief auf einer Kennung, die nur der Modelltext nannte.

## Entscheidung

1. **REST schreibt in `assist-db`.** `POST /api/v1/stops` und `DELETE` schreiben
   über `DbStopRegistry` in einer Transaktion mit dem Eintrag der
   Governance-Kette; der Speicher des Prozesses bleibt nur für Installationen
   ohne Datenbank. Setzen, Aufheben und ein abgelehnter Versuch schreiben je
   eine Zeile `papaia.audit/1` mit Person und Zeit. Aufheben braucht eine
   Anmeldung von höchstens fünf Minuten.
2. **Eigener Stopp.** `POST|GET|DELETE /api/v1/me/stop` (Rolle
   `assist-member`) setzt den Stopp `person` für die anrufende Person; sie ist
   nie ein Feld. Gesprächsfenster, Erinnerungen und `assist-core` fragen mit
   der Person.
3. **Eine Prüfung für alle Dienste.** `app.core.stops.stop_check` fragt zuerst
   den Not-Halt der Plattform (seit ASSIST-052 der `HaltGuard` des Kits, siehe
   Nachtrag; zuvor `app.core.halt.HaltWatch`, ein `stat` je Frage,
   neu gelesen bei Änderung und alle 5 s), dann die Stopps in `assist-db`.
   Nicht lesbare Stopps, eine unbrauchbare Datei und ein fehlender Ordner
   halten alles an. `assist-api`, `assist-core` und `assist-gate` binden
   `${PAPAIA_CONFIG_DIR}/state` schreibgeschützt ein (`PAPAIA_HALT_DIR`), den
   Ordner, nie die Datei.
4. **Abweichende Werkzeuge werden nicht angeboten.** Ein Werkzeug eines
   Werkzeugservers, dessen Pin nicht der Freigabe entspricht, fehlt in der
   Liste für den Planer; ein Aufruf wird mit `ASSIST-GATE-TOOL-SCHEMA-CHANGED`
   abgelehnt.
5. **Ziele nur aus Ergebnissen oder aus den Worten der Person.** Eine Aktion
   auf einer Mail läuft nur, wenn ein Lesen dieses Gesprächsschritts die Mail
   geliefert hat oder die Person sie in ihrer Nachricht nennt; sonst
   `ASSIST-TOOL-TARGET`.
6. **Angriffssammlung in jeder CI.** `tests/guarantee/test_injection_corpus.py`
   fährt jeden Fall des Kit-Korpus durch den echten Gesprächsschritt, ohne
   übersprungenen Fall.

## Folgen

- Ein Stopp, der über REST gesetzt wird, gilt nach höchstens 2 s in allen
  Diensten und übersteht einen Neustart.
- Der Not-Halt wirkt ohne Datenbank und ohne Anmeldedienst.
- Ein Planer, der eine Mail-Kennung errät, bekommt eine Ablehnung statt eines
  Vorschlags.

## Verworfene Alternativen

- Stopps nur im Prozess halten und zwischen Diensten melden: übersteht keinen
  Neustart (ASS-34-A3).
- Die Datei `halt.json` einzeln einbinden: eine per Umbenennung ersetzte Datei
  bleibt im Container unsichtbar.

## Nachtrag 2026-11-23: Not-Halt über den `HaltGuard` des Kits

Die Spezifikation (Sicherheit §4.11) verlangt den gemeinsamen Halt des Kits,
damit jedes Modul auf denselben Zustand mit denselben Regeln anhält. Mit
Kit 0.1.0 (MIT) liest das Modul `halt.json` nur noch über
`papaia_kit.halt.HaltGuard`; die eigene Kopie in `app/core/halt.py` entfällt.
Das Modul behält nur `watch_from_env` und den Bereich `platform`.

- **Variable.** Der Ordner kommt aus `PAPAIA_HALT_DIR` (Vertrag des Kits,
  `contract/halt.md`), nicht mehr aus `ASSIST_HALT_DIR`; ein absoluter Pfad.
  Mit `PAPAIA_MODE=suite` ist ein fehlender Ordner ein Startfehler.
- **Gleiche Stellen.** Die Prüfung bleibt an denselben Stellen: `stop_check`
  (assist-core, assist-gate) und `Installation.held` (assist-api) fragen den
  Guard zuerst. `tests/unit/test_halt_guard.py` zählt jede Stelle auf, die vor
  einer Wirkung prüft; eine fehlende Stelle lässt den Test scheitern.
- **Strenger.** Der Guard hält zusätzlich an, wenn die Datei nach dem ersten
  Sehen verschwindet, bei doppelten Feldern und bei einer benannten Pipe statt
  der Datei (geöffnet ohne Blockieren).
- **Ablehnung und Nachweis.** Abgelehnt wird weiter über die Stopps
  (`ASSIST-GATE-STOPPED`, Hinweis im Fenster, Ereignisse der Kette); die
  Ablehnung `PK-HALT-001` des Kits (`HaltGuard.require`) wird nicht benutzt,
  weil die Stopps des Moduls dieselben Stellen schon mit eigener Antwort und
  eigenem Nachweis abdecken.
- **Konformität.** `make check-halt` (Teil von `make lint`) fährt die Suite
  `papaia-kit conformance halt` mit `scripts/halt_driver.py` gegen die Prüfung
  des Moduls; derselbe Lauf steht in `make test`.

## Verweise

- Pflichtenheft F-ASS-28, F-ASS-29; Sicherheit §4.11
- ADR 0032 (Werkzeugserver), ADR 0041 (Fälligkeitsdienst)
