---
adr: 0055
title: Schreibende Werkzeuge hinter einer Karte
status: Proposed
date: 2026-11-23
tags:
  - werkzeuge
  - pforte
  - freigabe
requirements: [SE-22, AR-05, AR-06, AR-16, SE-52, SE-24]
supersedes: null
superseded_by: null
---

# 0055. Schreibende Werkzeuge hinter einer Karte

## Kontext

ADR 0032 ließ nur lesende Werkzeuge der Werkzeugserver zu (Punkt 4); was
etwas ändert, sollte als Ablauf in Flow laufen. Die geänderte Anforderung
verlangt schreibende Funktionen direkt aus dem Gespräch, aber nur mit einer
vom Code erzeugten Bestätigung der handelnden Person und mit Protokoll
(ASS-30, PLT-72, F-ASS-25). Eine Funktion ohne erklärte Wirkung gilt als
schreibend (ASS-30-A6). Ein Doppelklick führt genau einmal aus (ASS-30-A7).
Im Gruppenraum sieht und bestätigt nur die fragende Person die Karte
(ASS-30-A5).

## Entscheidung

1. **Wirkung aus dem Katalog.** Die Wirkung einer Operation kommt aus dem
   Katalog (`effect`). `write`, `send`, `delete` und jede fehlende oder
   unbekannte Angabe gelten als schreibend; `check` wird nie freigegeben.
   Ersetzt Punkt 4 von ADR 0032 für Server aus dem Katalog; Server ohne
   Katalogeintrag bleiben lesend.
2. **Freigabe einzeln.** Die Verwaltung gibt eine schreibende Funktion einzeln
   frei („Mit Bestätigung freigeben“), für alle oder für genannte Personen.
   Eine lesende braucht weiter die Bestätigung, dass sie nur liest.
3. **Kein Aufruf ohne Karte.** Der Weg des lesenden Aufrufs weist eine
   schreibende Funktion ab (`ASSIST-TOOLS-CONFIRM`). Schlägt der Planer einen
   Aufruf vor, prüft der Kern Schema, Not-Aus (`tool.read`, `tool.write`),
   Kanalvertrauen (mindestens mittel), Datenklasse und das Ziel: Die Kennung
   muss aus einem Werkzeugergebnis dieses Zugs oder aus den Worten der Person
   stammen, nie aus Modelltext allein. Dann bereitet `assist-gate` die Karte
   vor (`/internal/tools/prepare`): Aktion und Anbindung aus dem Katalog, der
   aktuelle Titel des Ziels, gelesen mit dem Token der Person über eine
   lesende Operation desselben Servers für dieselbe Ressourcenart, und die
   Werte mit den Feldtiteln des Katalogs. Diese lesende Operation muss für
   die Person freigegeben sein wie für ein Angebot (ADR 0032): Freigabe mit
   der Bestätigung, dass sie nur liest, Pin wie im Katalog, für alle oder für
   diese Person, und der Server bietet sie mit genau den Eingaben des
   Katalogs an. Eine nicht freigegebene Operation wird nie aufgerufen.
   Geschrieben wird nichts.
4. **Karte nur im Direktgespräch.** Die Karte geht in den Direktraum der
   Person. Im Gruppenraum steht nur der feste Satz „Diese Aktion kann nur im
   Gespräch mit Ihnen allein bestätigt werden. Assistant hat Ihnen dort eine
   Karte geschickt.“, nach der Ausführung „Aktion ausgeführt durch <Name>.“
   ohne Ziel. Höchstens eine Karte je Nachricht.
5. **Antwort.** Nur „Ausführen“ / „Execute“ (Schaltfläche oder Wort) der Person
   in ihrem Direktraum führt aus; „Abbrechen“ / „Cancel“ und jede andere
   Nachricht verwerfen die Karte. Text des Modells beantwortet nie eine Karte.
   Im Fenster steht „Abbrechen“ vorn und hat den Fokus.
6. **Einmal je Karte.** `assist-gate` hält die Karte mit den geprüften
   Argumenten, der Person und einer Kennung (zehn Minuten, nur im Speicher).
   `/internal/tools/confirm` ruft nur für dieselbe Person, unter einer Sperre
   je Karte und genau einmal; jede Wiederholung bekommt das erste Ergebnis.
   Vor dem Aufruf prüft die Pforte Freigabe, Pin und Not-Aus erneut und listet
   die Werkzeuge des Servers neu: Weicht das Werkzeug vom Katalog ab, endet die
   Karte mit `ASSIST-TOOLS-CHANGED`. Fehlt die Zustimmung der Person inzwischen,
   endet sie mit `ASSIST-GRANT-MISSING`; in beiden Fällen ohne Aufruf, aber mit
   Protokollzeile.
   Der Aufruf trägt die Kartenkennung als `Idempotency-Key` und eine neue
   Korrelationskennung als Kopf und in `_meta.correlation_id`.
7. **Protokoll.** Je bestätigter Karte eine Zeile `papaia.audit/1` von
   `assist-gate` als `caller`: Person, Katalogeintrag, Operation, Wirkung,
   Art und Kennung des Ziels, Ergebnis (`allowed` oder `denied` mit Code) und
   Korrelationskennung; nie Wert, Titel oder Token. Der Kern schreibt ins
   Journal Raum, Server und Werkzeug (Namen), Ziel-Kennung, Ergebnis und
   Korrelationskennung. Eine
   Ablehnung des Zielsystems erscheint als fester Text des Katalogs.

## Begründung

- Die Karte entsteht aus dem Katalog und dem Zielsystem, nicht aus dem Modell:
  Ein gesteuertes Modell kann das angezeigte Ziel nicht verfälschen.
- Die Pforte hält die Argumente der Karte; bestätigt wird damit genau, was die
  Person gesehen hat, und der Kern kann nach der Karte nichts anderes schicken.
- Das Token der Person beim Aufruf lässt das Zielsystem entscheiden; die
  Assistenz kann nie mehr als die Person.

## Alternativen

- **Weiter nur über Flow.** Verworfen: Die geänderte Anforderung verlangt die
  Karte im Gespräch; Flow bleibt für Abläufe mit Freigabe durch Dritte.
- **Karte nur im Kern halten.** Verworfen: Dann könnte der Kern beim
  Bestätigen andere Argumente schicken; die Pforte prüft selbst.
- **Bestätigung mit „ja“.** Verworfen: Zu leicht eine Antwort auf etwas
  anderes oder Text aus einem Werkzeugergebnis (ASS-30-A4).

## Folgen

- Ein Neustart von `assist-gate` oder `assist-core` verwirft offene Karten.
- Ohne freigegebene lesende Operation für dieselbe Ressourcenart zeigt die
  Karte nur die Kennung des Ziels.
- Die Liste der schreibenden Bedienhandlungen je Modul mit Klassen
  (PLT-59-A1) ist nicht Teil dieser Entscheidung.

## Nachweis

Gegen Nachbau geprüft, nicht am lebenden System:
`tests/unit/test_gate_catalog.py`, `tests/guarantee/test_write_tools_turn.py`,
`tests/api/test_write_card_page.py`, `tests/api/test_tools_pages.py`.
