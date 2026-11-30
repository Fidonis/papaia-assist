---
adr: 0054
title: Gruppenräume im Gesprächsfenster mit Schnittmenge der Rechte
status: Proposed
date: 2026-11-23
tags:
  - zielgruppe
  - pforte
  - daten
requirements: [SE-10, SE-11, SE-12, SE-02, AR-10, DS-05, DS-08]
supersedes: null
superseded_by: null
---

# 0054. Gruppenräume im Gesprächsfenster mit Schnittmenge der Rechte

## Kontext

Bisher kannte das Gesprächsfenster nur das Gespräch einer Person mit ihrer
Assistenz (`web:<person>`, ADR 0020). Gruppenräume gab es nur in Kanälen mit
eigener Mitgliederliste (ADR 0036). Verlangt sind Räume im Fenster selbst
(ASS-21, ASS-22, ASS-23; Pflichtenheft F-ASS-17, F-ASS-19, sicherheit 2.4):
Mitglieder über die Personensuche des Kerns, eine Antwort aus der Schnittmenge
der Rechte aller Anwesenden, und ein Mitgliederwechsel während einer Antwort
darf nichts an Neue durchlassen.

## Entscheidung

1. **Räume in assist-db** (Migration 0030): `rooms`, `room_members`,
   `room_messages`, `room_asks`. Jede Tabelle hat eine Zeilenregel: sichtbar
   und schreibbar nur, solange die in `assist.principal` gesetzte Person
   Mitglied ist (`assist.room_member`). Die eigene Mitgliedszeile darf nur
   die Person schreiben, die den Raum anlegt, und nur solange er noch kein
   Mitglied hat (`assist.room_founder`); niemand trägt sich selbst in einen
   fremden Raum ein. Nur assist-api liest und schreibt.
   Wer nicht Mitglied ist, erhält auf Seite und Schnittstelle dieselbe 404 wie
   bei einem Raum, den es nicht gibt. Höchstens 25 Mitglieder, Name höchstens
   80 Zeichen. Hinzufügen und Entfernen darf, wer den Raum verwaltet (der
   Ersteller); austreten darf jede Person selbst.
2. **Personensuche** nur über die Pforte: `/internal/people/lookup` fragt
   `GET /v1/people/lookup` des Kerns mit dem Token der Person für genau die
   Zielgruppe `papaia-people` (RE-51). Teilsuchen verlassen die Pforte nicht.
   Adresse `ASSIST_PEOPLE_URL`; leer: niemand kann hinzugefügt werden.
3. **Frage an die Assistenz.** Die Frage wird Zeile der fragenden Person und
   eine wartende Frage mit den Mitgliedern des Augenblicks. Das Ereignis geht
   wie jeder Gruppenraum an assist-core (`room:<id>`, Mitglieder als
   Personenkennungen, Direktraum der fragenden Person für ADR 0007).
4. **Freigabe unter Raumsperre.** Die Antwort des Kerns wird über ihren
   Zustellschlüssel der wartenden Frage zugeordnet. Unter der Raumsperre
   (`SELECT … FOR UPDATE` auf `assist.rooms`, dieselbe Sperre nehmen
   Mitgliederänderungen) werden die Mitglieder erneut gelesen. Gleich: die
   Antwort bleibt mit dem Publikumsstempel `{members, computed_at,
   procedure_per_source}`. Verschieden: Die Antwort wird verworfen und die
   Frage für die neuen Mitglieder erneut gerechnet, höchstens dreimal; ist
   die fragende Person nicht mehr Mitglied, entfällt sie. Ist eine Antwort
   der Runde schon geblieben, gilt jede Wiederholung und jeder weitere Teil
   dieser Runde nur noch für dieselben Mitglieder; nach einer Änderung wird
   er verworfen und nicht erneut gerechnet.
5. **Stempel und Platzhalter.** Eine Antwort sieht nur, wer im Stempel steht;
   andere sehen den festen Platzhalter ohne Zeitangabe einer Quelle (ASS-23-A6).
   Ins Modell dürfen nur Zeilen, deren Stempel alle aktuellen Mitglieder
   umfasst. Was Menschen schreiben, wird nicht gefiltert; das steht unter
   „Über diesen Raum“. Der Export eines Mitglieds enthält seine eigenen Zeilen
   und die Antworten auf seine eigenen Fragen, die es im Stempel hatte.
6. **Schnittmenge je Quelle (Verfahren 2).** In einem Gruppenraum ruft die
   Pforte eine Lese-Operation aus dem Katalog nur auf, wenn sie
   `rights_check: server_and_check_access` erklärt; sonst nicht (ASS-22-A8).
   Die Treffer kommen aus `structuredContent.items[]` mit `type` und `id`.
   Für jedes weitere Mitglied löst die Pforte dessen eigene Vollmacht
   `assist.room-check` ein, tauscht sie auf die Zielgruppe des Servers und
   fragt `check_access` einmal mit allen Kennungen (V-05). In den Raum gehen
   nur die Einträge, die alle sehen dürfen, nie der Text des Servers. Fehlt
   eine Vollmacht, ist ein Mitglied keiner Person zugeordnet, zählt der Raum
   mehr Mitglieder, als er nennt, oder hat er mehr als 25 Mitglieder, bleiben
   nur öffentliche Treffer (Verfahren 3).
   Nichts wird über die Frage hinaus behalten.
7. **Aufbewahrung.** Raumzeilen 90 Tage (`ASSIST_ROOM_LINES_DAYS`, 1 bis 365).
   Der Löschlauf geht mit der Nutzung der Räume, höchstens alle zehn Minuten;
   einen eigenen Zeitgeber gibt es nicht (ADR 0041). Die Löschung eines
   ausgeschiedenen Kontos erfasst Mitgliedschaften, eigene Zeilen und
   wartende Fragen; ein Raum ohne Mitglieder geht mit allen Zeilen.
8. **Protokoll.** Jedes Schreiben (Anlegen, Hinzufügen, Entfernen, Austreten,
   Nachricht) ergibt eine Zeile `papaia.audit/1` mit Raumkennung und
   Korrelationskennung, ohne Raumnamen, Text oder Mitgliedsnamen.

## Folgen

- **Positiv**: Eine Antwort im Raum ist nie größer als das, was jedes Mitglied
  im Moment der Freigabe sehen darf; wer später beitritt, sieht den Platzhalter.
- **Positiv**: Keine Abfrage mit dem Token einer anderen Person, kein
  Dienstkonto, kein Zwischenspeicher über Personen.
- **Negativ**: Der Kern rechnet weiter mit seinem Raumprofil (ADR 0007, 0036).
  Mitglieder, die ihm nicht als Personen bekannt sind, machen den Raum
  „extern“; dann bleibt eine Antwort im Raum öffentlich, der Rest geht ins
  Direktgespräch.
- **Negativ**: `procedure_per_source` im Stempel bleibt leer, bis der Kern das
  Verfahren je Quelle mit der Antwort meldet.
- **Neutral**: Der Hinweis auf Zurückgehaltenes (F-ASS-20) und „Was habe ich
  verpasst?“ (F-ASS-22) bauen auf dem Stempel auf; die Pforte meldet
  `withheld` schon mit dem Ergebnis.

## Verworfene Alternativen

- **Mitglieder nur beim Fragen lesen** — ein Beitritt während der Antwort
  würde sie für die vorherigen Mitglieder zeigen (S5).
- **Treffer des Servers als Text weitergeben und filtern** — der Text kann
  weggelassene Treffer nennen; nur die behaltenen Einträge gehen weiter.

## Verweise

- ADR 0007, 0020, 0036, 0039, 0040, 0041.
- Nachweis: `tests/unit/test_group_rooms.py` (1 150 Wettläufe ohne Leck),
  `tests/unit/test_room_rights.py`, `tests/unit/test_gate_rooms.py`,
  `tests/api/test_rooms.py`, `tests/repo/test_person_tables.py`.
