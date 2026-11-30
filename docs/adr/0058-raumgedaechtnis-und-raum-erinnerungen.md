---
adr: 0058
title: Raumgedächtnis und Raum-Erinnerungen mit Mitgliedschaftsprüfung
status: Proposed
date: 2026-11-23
tags:
  - daten
  - zielgruppe
requirements: [FA-52, FA-54, FA-61, AR-10, NF-05, SE-11]
supersedes: null
superseded_by: null
---

# 0058. Raumgedächtnis und Raum-Erinnerungen mit Mitgliedschaftsprüfung

## Kontext

Gruppenräume im Gesprächsfenster gibt es seit ADR 0054. Verlangt sind
zusätzlich ein Gedächtnis des Raums (ASS-26, Pflichtenheft F-ASS-21, d&a 2.3
und 2.4) und Erinnerungen für den Raum (ASS-27, F-ASS-16, d&a 2.7 und 2.9).
Beides gehört dem Raum, nicht einer Person: alle Mitglieder sehen, ändern und
löschen es. Die Mitgliedschaft wird bei jeder Verwendung und jeder Zustellung
geprüft. Das persönliche Gedächtnis (Zeilenregel je Eigner, ADR 0042) und die
persönlichen Erinnerungen (ADR 0041) bleiben unverändert.

## Entscheidung

1. **Tabellen des Raums** (Migration 0034): `room_memory` und `room_reminders`
   mit derselben Zeilenregel wie die Raumzeilen (`assist.room_member`). Nur
   assist-api liest und schreibt. Ein Eintrag trägt das Etikett `raum:<id>`
   und als Beleg die Nachricht, aus der er stammt (Zeile des Raums, sonst 0),
   Zeit und anlegende Person; jede Änderung nennt die ändernde Person und
   erhöht die Version (Änderung nur mit der gelesenen Version). Höchstens 200
   Einträge und 50 geplante Erinnerungen je Raum, Texte höchstens 2000 bzw.
   500 Zeichen, höchstens drei Verweise. Die Zeilenregel trennt nach Befehl:
   Anlegen nur im Namen der Person der Transaktion (`created_by`), Ändern nur
   mit ihrem Namen (`changed_by`); assist-api darf nur die änderbaren Spalten
   ändern (`body`, `changed_by`, `changed_at`, `version` bzw. `state`,
   `changed_by`, `changed_at`). Raum, anlegende Person, Zeit, Herkunftszeile
   und Verweise bleiben, wie sie geschrieben wurden. Kennungen von
   Erinnerungen haben auf jedem Weg nach außen eine Form: 32 Hexzeichen; die
   Absage nimmt auch die kanonische Form mit Bindestrichen an.
2. **Verwendung.** Stellt ein Mitglied im Raum eine Frage, legt assist-api die
   Einträge des Raums dem Ereignis an assist-core bei (`room_memory`, höchstens
   20), berechnet für genau die Mitglieder dieser Runde. Ändert sich die
   Mitgliederliste vor der Freigabe, wird die Frage nach ADR 0054 neu
   gerechnet und die Einträge werden neu bestimmt. assist-core nimmt sie nur
   für eine Frage eines Gruppenraums des Fensters (`room:<id>`, nicht direkt)
   an; ein Direktgespräch erhält nie einen Raumeintrag (ASS-26-A2).
3. **Wunsch aus dem Gespräch.** In einer Frage in einem Gruppenraum des
   Fensters (`room:<id>`) bietet assist-core dem Planer zwei Werkzeuge an,
   `raum_merken` (Text) und `raum_erinnerung` (Text, Zeitausdruck); sonst nie.
   Sie speichern in assist-core nichts: Der Code prüft genau die genannten
   Felder, die Länge, höchstens einen Wunsch je Art und Nachricht und dass der
   Text nicht aus dem in dieser Runde Gelesenen stammt; die in dieser Runde
   gelesenen Quellen gehen als Verweise mit (nur Kennungen; lässt sich eine
   nicht verweisen, wird der Wunsch abgelehnt). Der Wunsch geht als eigene
   Sendung mit Aktion an den Raum. assist-api führt ihn als fragende Person
   aus, über dieselben Regeln wie die Formulare (`RoomMemory.remember` mit der
   Frage als Herkunftszeile, `RoomReminders.plan` mit dem Zeitpunkt des
   Zeitlesers, nie einem des Modells), nur solange die Runde ihrer Frage gilt
   (Mitglieder unverändert, sie selbst Mitglied), mit derselben Protokollzeile
   (Client `assist-core`). Eine Kennung je Frage und Art hält eine Wiederholung
   bei einem Eintrag. Der Raum erhält eine Zeile, was geschah; bei einem
   Eintrag mit Verweis ohne dessen Text.
4. **Verweise.** Ein Eintrag mit Verweis wird nur verwendet, wenn jedes
   anwesende Mitglied jede Quelle öffnen darf (`check_access` über die
   Verweisprüfung der Zustellung, ADR 0053); eine fehlgeschlagene Prüfung
   zählt als nicht sichtbar. Wer die Quelle nicht öffnen darf, sieht den
   Eintrag gesperrt, ohne Text, und kann ihn nur löschen (ASS-26-A3).
5. **Raum-Erinnerung.** Bei Fälligkeit feuert der Fälligkeitsdienst einen
   Auftrag `room_due` wie jeden anderen (er sieht nur Kennung, Art und Zeit).
   assist-api liest Erinnerung und Mitglieder dieses Augenblicks über
   `assist.room_job`, schreibt genau eine Zeile in den Raum (Schlüssel aus
   Erinnerung und Fälligkeit, Publikumsstempel der Mitglieder unter der
   Raumsperre) und gibt jedem Mitglied einen Hinweis nach eigener Vorliebe
   (ADR 0053). Liegt ein Mitglied in seiner Ruhezeit, entsteht ein Auftrag
   `room_notice` für dieses Mitglied zum Ende der Ruhezeit; bei dessen
   Zustellung wird die Mitgliedschaft erneut geprüft, wer ausgetreten ist,
   erhält nichts. Nimmt kein Kanal den Hinweis eines Mitglieds an, entsteht
   eine Protokollzeile `room_reminder_undelivered`; ein Mailbeleg wird wieder
   frei, wenn das Relais die Mail ablehnt. Ein Verweis wird in der Raumzeile
   nur verlinkt, wenn alle Mitglieder ihn öffnen dürfen, sonst steht dort der
   feste Satz über weggelassene Inhalte (ASS-27-A2); Titel und Inhalt einer
   Quelle stehen nie in Raumzeile, Hinweis oder Mail.
6. **Absagen.** Jedes Mitglied sagt eine geplante Raum-Erinnerung ab; offene
   Aufträge entfallen, und im Raum steht, wer abgesagt hat (ASS-27-A3).
7. **Protokoll.** Anlegen, Ändern und Löschen eines Eintrags, Anlegen und
   Absagen einer Erinnerung ergeben je eine Zeile `papaia.audit/1` mit
   Raumkennung und Korrelationskennung, ohne Text. Die Raumzeile und jeder
   Hinweis der Zustellung ergeben je eine Zeile des Dienstes `assist-timer`.
8. **Löschung eines ausgeschiedenen Kontos.** Eigene Einträge und Erinnerungen
   gehen mit; in Änderungsvermerken wird der Name geleert. Mailbelege der
   Hinweise sind Prüfsummen ohne Person oder Erinnerung.
9. **Auskunft und Export (DS-08).** `assist.export_person` nennt zusätzlich
   Zeilen mit `created_by`, `changed_by` und `asked_by` der Person:
   Raumeinträge, Raum-Erinnerungen und die Antworten auf ihre Fragen im Raum.

## Folgen

- **Positiv**: Kein Raumeintrag erreicht je eine Modellanfrage außerhalb des
  Raums; ausgetretene Mitglieder erhalten weder Einsicht noch Hinweise.
- **Positiv**: Keine neue Rolle, kein neuer Dienst, kein neuer Zeitgeber.
- **Negativ**: Ein Hinweis kennt keinen verzögerten Ausweichkanal; kann der
  Vorzugskanal nicht zustellen, geht der Hinweis sofort in den Ausweichkanal.
- **Negativ**: Ein Wunsch aus dem Gespräch wird nicht ausgeführt, wenn sich
  die Mitglieder vor seiner Ausführung ändern; die Frage wird dann nach
  ADR 0054 neu gerechnet und der Wunsch kommt mit der neuen Runde.

## Verworfene Alternativen

- **Raumeinträge im persönlichen Gedächtnis der anlegenden Person** — andere
  Mitglieder könnten sie wegen der Zeilenregel je Eigner weder sehen noch
  ändern.
- **Eine persönliche Erinnerung je Mitglied** — Beitritt und Austritt müssten
  Kopien anlegen und löschen; die Prüfung bei Zustellung genügt.

## Verweise

- ADR 0041, 0042, 0053, 0054.
- Nachweis: `tests/unit/test_room_memory.py`, `tests/unit/test_room_reminders.py`,
  `tests/api/test_room_extras.py`, `tests/unit/test_core_worker.py`,
  `tests/guarantee/test_room_intents_turn.py`, `tests/unit/test_room_extras_db.py`,
  `tests/repo/test_person_tables.py`, `tests/repo/test_memory_migration.py`.
