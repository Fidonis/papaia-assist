---
adr: 0016
title: Der Gesprächsschritt vom Kanal bis zur Antwort
status: Proposed
date: 2026-11-17
tags:
  - gespraech
  - sicherheit
  - publikum
requirements: [AR-04, AR-05, AR-06, SE-10, SE-12, SE-13, SE-24, FA-09, FA-05]
supersedes: null
superseded_by: null
---

# 0016. Der Gesprächsschritt vom Kanal bis zur Antwort

## Kontext

Beim Vorführen am 17.11.2026 zeigte sich eine Lücke: Die Bausteine waren gebaut
und geprüft, aber keiner verband sie. `assist-core` nahm Ereignisse an und
verarbeitete sie nicht. Das Heft beschreibt die Reihenfolge (10.2). Offen lässt
es drei Punkte:

- wie der Weg einer Antwort im Gruppenraum gewählt wird;
- wo die Pforte läuft, solange es keinen eigenen Pfortendienst mit Vollmachten
  gibt;
- wie streng die Ausgabeprüfung mit Hostnamen ohne Link umgeht.

## Entscheidung

1. **Ein Gesprächsschritt ist eine Funktion** (`app/core/turn.py`) ohne eigene
   Ein- und Ausgabe. Planer, Leser, Pforte und Protokoll werden übergeben. So
   laufen die Sammlungen gegen genau den Code, der im Betrieb läuft.
2. **Nur die eigene Person gibt Arbeit.**
   - Andere bekommen im Direktraum einen festen Satz.
   - Im Gruppenraum bekommen sie nichts, und kein Modell wird aufgerufen.
3. **Der Weg der Antwort im Gruppenraum hängt an den benutzten Werkzeugen, nicht
   am Fund.**
   - Sobald ein Werkzeug benutzt wurde, bekommt der Raum immer denselben neutralen
     Satz, und die Antwort geht als Direktnachricht.
   - Hinge der Weg am Fund, verriete schon er, dass es Inhalte gibt (SE-12).
4. **Die Pforte läuft vorerst im Prozess des Schritts** (`app/core/turn_gate.py`).
   - Sie entscheidet mit `decide`, prüft Schema und Hash jedes Werkzeugs und filtert
     Leseergebnisse nach dem Raum, in den die Antwort geht.
   - Ziele von Aktionen nimmt sie nur aus dem Arbeitsbereich der Person (SE-24).
   - Werkzeuge mit Wirkung auf andere bietet der Schritt nicht an.
5. **Fremde Inhalte erreichen den Planer nur als Auszug des Lesers**
   (`summarize_content`, höchstens 300 Zeichen und drei Anliegen), gekennzeichnet
   als `foreign`.
6. **Die Ausgabeprüfung entfernt auch Hostnamen ohne Link.** Chat-Programme machen
   daraus Links, und eine Subdomain kann Daten tragen. Gängige Dateinamen bleiben
   stehen.

## Verworfene Alternativen

- **Weg nach Fund:** Er verrät, dass es Inhalte gibt.
- **Eigener Pfortendienst schon jetzt:** Ohne Vollmachtsspeicher (SE-04 in Arbeit)
  hätte er nichts zu halten. Er kommt, wenn Vollmachten am lebenden System
  vorliegen.
- **Hostnamen stehen lassen:** Das öffnet einen Weg über Subdomains.

## Folgen

- Für Gesprächsschritte gibt es keinen getrennten Pfortendienst. Das weicht von
  10.1 ab, solange die Arbeitsbereiche Nachbauten oder der Entwicklungs-Mailserver
  sind. Der Bericht nennt es so.
- Im Gruppenraum bekommt die Person für jede Frage, für die ein Werkzeug nötig ist,
  eine Direktnachricht, auch wenn die Antwort öffentlich sein könnte.
