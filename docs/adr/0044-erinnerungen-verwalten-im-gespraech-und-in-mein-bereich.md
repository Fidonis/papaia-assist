---
adr: 0044
title: Erinnerungen verwalten im Gespräch und in Mein Bereich
status: Proposed
date: 2026-11-22
tags:
  - daten
  - schnittstelle
requirements: [FA-61, FA-77, SE-52, AR-10]
supersedes: null
superseded_by: null
---

# 0044. Erinnerungen verwalten im Gespräch und in Mein Bereich

## Kontext

Mit ADR 0041 legt die Person Erinnerungen an, und `assist-timer` stellt sie
zu. Die Person muss sie auch auflisten, ändern, verschieben, absagen und nach
der Zustellung erledigen oder „in einer Stunde erneut“ wählen, im Gespräch
und in Mein Bereich (ASS-18). Wiederkehrende Erinnerungen sind SOLL (ASS-20).
Die Anzeigetabelle der Zustände in d&a 2.7 legt Gruppen, Sätze und Aktionen
fest; Mein Bereich spricht nur die Modul-API Version 2 mit `update`, `end` und
`renew`.

## Entscheidung

1. **Ein Zustandsautomat im Kern.** `app.core.reminders.plan` rechnet jede
   Aktion (`change`, `postpone`, `cancel`, `snooze`, `done`, `restore`) aus
   Zustand und Uhr in einen Schritt um; die Speicher wenden ihn in einer
   Transaktion an. Jede Aktion nennt die gelesene `version`; eine ältere wird
   abgewiesen. Jede Aktion entfernt die offenen Aufträge der Erinnerung und
   legt die neuen an, deshalb kommt zum alten Zeitpunkt nichts. Zusätzlich
   liefert ein Auftrag, dessen Zeit nicht mehr die der Erinnerung ist, nichts.
2. **Zuordnung in Mein Bereich.** Die Sammlung `reminders` (Rolle `reminders`)
   bildet die Karten so ab: `update` = Ändern; `end` = Absagen (geplant,
   verschoben, angehalten) oder Erledigt (fällig, zugestellt); `renew` = In
   einer Stunde erneut (fällig, zugestellt) oder Wiederherstellen (abgesagt);
   `delete` löscht mit Aufträgen und Zustellungen. Der genaue Zustand steht im
   nur lesbaren Feld `status`, der Zustand des Vertrags ist `active`, `ended`
   oder `expired`.
3. **Aufbewahrung über den Fälligkeitsdienst.** Absagen und Erledigt legen
   einen Auftrag der Art `retention` an, der nach `ASSIST_REMINDERS_KEEP_DAYS`
   (Vorgabe 30) die Erinnerung löscht, wenn sie dann noch beendet ist. Der
   Auftrag nennt die Erinnerung in `retires` ohne Fremdschlüssel: Der
   Fälligkeitsdienst hält die Zeile seines Auftrags gesperrt, während
   assist-api löscht; eine Kaskade auf diese Zeile würde warten.
4. **Wiederholung als kurzes Wort.** `none`, `daily`, `weekdays`,
   `weekly:<Tage>`, `monthly:<Tag>` (Teilmenge von RFC 5545). Nach jeder
   Zustellung plant assist-api den nächsten Zeitpunkt auf der Wanduhr der
   Zone der Erinnerung; ein Monatstag, den ein Monat nicht hat, fällt aus.
   `ASSIST_REMINDERS_RECURRING=off` schaltet Wiederholungen ab.
5. **Im Gespräch.** Die Absichten `erinnerungen_zeigen` und
   `erinnerung_verschieben` des Strukturmodells ergeben eine Liste bzw. eine
   Bestätigungskarte; verschoben wird erst nach der Bestätigung über die
   REST-Aktion `postpone` mit dem Zeitpunkt der Karte.

## Folgen

- Jede schreibende Aktion schreibt eine `papaia.audit/1`-Zeile mit Kennung der
  Erinnerung, nie mit ihrem Text.
- Migration 0021: Regel der Wiederholung, `retires`, Löschrecht von assist-api
  auf `timer_jobs`. Die Rolle `assist_timer` liest weiter nur Kennung, Art und
  Zeit.
- Der Tagesüberblick (ASS-20-A2) ist nicht Teil dieser Entscheidung; er braucht
  das Lesen offener Aufgaben aus Flow mit der Vollmacht der Person und den
  Vorzugskanal.

## Verworfene Alternativen

- **Aufbewahrung beim Lesen der Liste löschen:** Erinnerungen von Personen,
  die die Liste nicht mehr öffnen, blieben unbegrenzt.
- **Mehrere Wochentage in eigener Tabelle:** mehr Schema für eine Regel, die
  in ein Feld passt.
