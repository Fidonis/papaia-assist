---
adr: 0040
title: Strikte Trennung je Person und Gesprächsverlauf am Modell
status: Proposed
date: 2026-11-22
tags:
  - sicherheit
  - daten
requirements: [AR-10, SE-06, FA-52, FA-54]
supersedes: null
superseded_by: null
---

# 0040. Strikte Trennung je Person und Gesprächsverlauf am Modell

## Kontext

Das Gedächtnis hatte seit Migration 0001 eine Zeilenregel nach
`assist.principal`. Das Gespräch des Chatfensters (`web_chat_lines`,
`web_chat_waiting`) hatte keine: Getrennt war es nur durch die Abfrage von
`assist-api`. An das Modell ging bisher nur die aktuelle Nachricht; frühere
Zeilen des Gesprächs fehlten. Die Spezifikation verlangt beides: keine Zeile
einer anderen Person, auch nicht ohne gesetzte Person in der Transaktion
(ASS-02-A4), und den Verlauf dieses einen Gesprächs am Modell (ASS-04,
F-ASS-03).

## Entscheidung

1. **Zeilenregel für das Gespräch.** Migration 0017 schaltet für
   `web_chat_lines` und `web_chat_waiting` die Zeilenregel ein (`ENABLE` und
   `FORCE`): sichtbar, schreib- und löschbar ist nur die Zeile der Person, die
   der Dienst mit `set_config('assist.principal', …, true)` für die Transaktion
   nennt. Ohne Person liefert die Tabelle nichts. `FORCE` gilt auch für den
   Eigentümer der Tabellen, also für die Funktionen mit `SECURITY DEFINER`.
2. **Jede Anweisung mit Person.** `DbWebChat` öffnet für jede Anweisung eine
   Transaktion der Person. Auch der Export (`export_person`) setzt die Person,
   bevor er liest.
3. **Verlauf aus derselben Quelle.** `assist-core` liest den Verlauf mit der
   eigenen Rolle aus `web_chat_lines` (nur `SELECT`). Löscht die Person ihr
   Gespräch, ist es damit auch für den nächsten Modellaufruf weg (ASS-04-A4).
   Der Verlauf geht nur in Zügen der eigenen Person im Direktgespräch an das
   Modell, nie im Gruppenraum und nie für die Nachricht eines anderen.
4. **Obergrenze.** `ASSIST_HISTORY_MAX_LINES`, 0 bis 50, Vorgabe 20; die
   ältesten Zeilen fallen zuerst weg. Ein anderer Wert hält den Start an.
5. **Keine rohen Werkzeugergebnisse.** Das Gespräch enthält nur Nachrichten der
   Person und Antworten der Assistenz. Werkzeugergebnisse gehen nur innerhalb
   ihres Zuges als Auszug des Lesers an das Modell (AR-04). Hinweise aus
   Abläufen (ADR 0034) gehen nicht in den Verlauf.
6. **Löschen mit Audit.** „Gespräch löschen“ (`POST /chat/clear`) und das
   Löschen eines Gedächtniseintrags schreiben je eine Zeile `papaia.audit/1`
   mit Korrelationskennung, ohne Inhalt. Eine fremde Kennung antwortet wie eine
   nicht vorhandene (404).
7. **Neue Personentabellen.** Der Repo-Test `tests/repo/test_person_tables.py`
   verlangt für jede Tabelle mit Gespräch, Gedächtnis oder Erinnerungen im
   Namen dieselbe Regel. Erinnerungen und Raumgedächtnis kommen mit eigenen
   Änderungen und müssen sie mitbringen.

## Folgen

- Ein Dienst, der die Person vergisst, sieht nichts, statt alles zu sehen.
- Der Verlauf gilt für das Chatfenster. Für Brücken (Matrix, Zulip, Talk)
  speichert Assist keine Zeilen; dort geht kein Verlauf an das Modell, bis die
  Gesprächskennungen je Person aus F-ASS-02 gebaut sind.
- Die Eingangstabelle `inbox` hält eine Nachricht bis zur Bearbeitung und hat
  keine Zeilenregel: `assist-core` arbeitet sie als einzige Rolle ab.
