---
adr: 0067
title: Zustellung ins offene Chatfenster ohne Neuladen
status: Proposed
date: 2026-11-24
tags:
  - oberflaeche
  - schnittstelle
  - sicherheit
requirements: [FA-63, FA-61, SE-06, SE-10, AR-02]
supersedes: null
superseded_by: null
---

# 0067. Zustellung ins offene Chatfenster ohne Neuladen

## Kontext

ASS-42-A2 verlangt, dass eine fällig gewordene Erinnerung im offenen
Chatfenster erscheint, ohne dass die Seite neu geladen wird. Bisher fragte das
Fenster alle 20 Sekunden (während einer erwarteten Antwort alle 2 Sekunden)
nach neuen Zeilen. Der Test `tests/repo/test_no_scheduler.py` (ASS-14-A4)
verbietet außerhalb von `assist-timer` jede Schleife, die schläft. Alle Zeilen
des Fensters schreibt assist-api selbst: Fälligkeiten über `/internal/due`,
Antworten des Kerns über `/channel/send`, Hinweise von Flow und Studio über
ihre Haken.

## Entscheidung

1. **Ereignisstrom auf der eigenen Sitzung.** `GET /chat/events` ist ein Strom
   von Server-Sent Events auf der Sitzung der Seite (Cookie, wie jede Seite).
   Er nennt je neuer Zeile der Person nur ihre Nummer (`event: line`,
   `id: <Nummer>`), nie einen Text; das Fenster holt daraufhin seine Zeilen wie
   bisher über `/chat/lines`. Eingabe ist nur `after` (eine Nummer) oder die
   Kopfzeile `Last-Event-ID`; alles andere wird mit `ASSIST-API-INVALID`
   abgelehnt.
2. **Prüfung je Ereignis.** Vor jedem Ereignis prüft assist-api die Anmeldung
   neu: das Token (Ablauf, beim Anmeldedienst beendete Sitzung), dieselbe
   Person, und bei einer Seite die Sitzung auf dem Server ohne fällige
   Erneuerung. Fällt eine Prüfung aus, endet der Strom mit `event: end`
   (`session`); das Fenster zeigt das Sitzungsende beim nächsten Abruf. Die
   Zeilen kommen aus dem Speicher nur unter der Kennung der angemeldeten
   Person (Zeilenregel der Datenbank).
3. **Wecken statt Abfragen.** Der Speicher des Fensters (`WebChat`) weckt beim
   Anlegen einer Zeile die offenen Ströme genau dieser Person
   (`WebChat.new_lines`). Ein Strom wartet auf dieses Wecken, höchstens bis zu
   seinem Ende nach 25 Sekunden (`event: end`, `renew`); dann öffnet das
   Fenster den nächsten ab seiner neuesten Zeile. Es gibt keine Schleife, die
   schläft; `assist-timer` bleibt der einzige Zeitgeber.
4. **Rückfall.** Ohne Ereignisstrom (älterer Browser, Proxy ohne Durchreichen)
   fragt das Fenster weiter in seinem Abstand. Der Strom setzt
   `Cache-Control: no-store` und `X-Accel-Buffering: no`.

## Folgen

- **Positiv**: eine Erinnerung steht ohne Neuladen und ohne Abfrageschleife im
  Fenster; der Strom trägt keinen Inhalt.
- **Negativ**: das Wecken gilt für den Prozess von assist-api. Schreibt
  künftig ein zweiter Prozess Zeilen, erreicht dessen Zeile das Fenster erst
  mit dem nächsten Abruf. Jedes offene Fenster hält eine Verbindung.

## Verworfene Alternativen

- **Kürzerer Abfrageabstand** — mehr Last bei jedem offenen Fenster und
  weiterhin eine Verzögerung.
- **WebSocket** — braucht eine eigene Aushandlung am Proxy des Kerns; die
  Richtung ist ohnehin nur Server zu Browser.
- **Text im Strom** — ein zweiter Weg für Inhalte neben dem geprüften Abruf
  der Zeilen.

## Rangfolge (Heft 7)

Rechtetreue: jedes Ereignis nur nach erneuter Prüfung und nur für die eigene
Person. Datensparsamkeit: nur Nummern im Strom.

## Verweise

- ASS-42-A2, ASS-14-A1, ASS-14-A4; ADR 0020, 0041, 0061, 0066.
