---
adr: 0043
title: Gedächtnis in Mein Bereich über die Modul-API Version 2
status: Proposed
date: 2026-11-22
tags:
  - daten
  - schnittstelle
requirements: [FA-52, FA-77, DS-06, DS-08, AR-10]
supersedes: null
superseded_by: null
---

# 0043. Gedächtnis in Mein Bereich über die Modul-API Version 2

## Kontext

Die Person sah ihre Gedächtniseinträge bisher auf der Transparenzseite des
Assistant und löschte sie dort. Ein Löschen setzte in assist-db nur
`deleted_at`; der Inhalt blieb in der Tabelle. Die Spezifikation verlangt,
dass die Person Einträge im persönlichen Bereich der Plattform einsieht,
berichtigt und löscht, dass es keine zweite Liste im Assistant gibt und dass
ein gelöschter Inhalt in keiner Tabelle des Moduls bleibt (ASS-08). Auskunft
und Export laufen über „Meine Daten" (ASS-09), jedes Modul bedient dafür die
Modul-API des persönlichen Bereichs (PLT-57, D-08, Vertrag Version 2 des
Kits).

## Entscheidung

1. **Vertrag Version 2.** Die Deklaration `personal_settings:` trägt `api: 2`
   und verweist mit `exposes: assist.me` auf den Eintrag der Art `me`; dessen
   Pfad ist `/api/v2/me`. Die Einstellungsgruppen bleiben, wie sie sind; dazu
   kommt die Sammlung `memory_entries` (Rolle `memory`) mit den Feldern
   Inhalt (`text`, als Inhalt markiert), Herkunft, Etikett und Ablauf. Nur
   der Inhalt ist änderbar.
2. **Schreiben nach Vertrag.** Jede Schreibanfrage braucht einen
   `Idempotency-Key` (sonst 400) und die gelesene Version in `If-Match`
   (sonst 428, veraltet 412 mit der aktuellen Version). Eine Wiederholung mit
   gleichem Schlüssel und gleichem Inhalt beantwortet die erste Antwort samt
   Quittung erneut; derselbe Schlüssel mit anderem Inhalt ergibt 409. Die
   Schlüssel hält assist-api 24 Stunden im Prozess.
3. **Frische Anmeldung.** Jede Schreibanfrage an eine sensible Gruppe, das
   Löschen aller Einträge, das Löschen einer Kategorie und der Export
   brauchen eine Anmeldung von höchstens 300 Sekunden (`auth_time`), sonst
   403 `step_up_required` mit `max_age: 300`.
4. **Löschen ohne Rest.** Migration 0020 ändert `assist.memory_forget` auf
   ein echtes `DELETE` und löscht die nur markierten Zeilen der alten
   Fassung. `memory_forget_all` löscht alle Einträge der Person des
   Vorgangs. Das Löschprotokoll `memory_deletions` behält Kennung, Eigner
   und Grund; die Governance-Kette erhält `memory.deleted` oder `data.erased`
   mit Quittung, Vorgangskennung und Anzahl, nie Inhalt.
5. **Berichtigen.** `memory_correct` ersetzt den Inhalt nur, wenn er noch
   dem gelesenen entspricht; Herkunft, Etikett, Zweck und Ablauf bleiben. Ein
   still gelernter Eintrag bleibt `derived` (Herkunft „assistant“); `confirmed`
   hält fest, dass die Person ihn bestätigt hat. Ohne assist-db gilt dasselbe
   (`MemoryStore.correct`). Die
   Prüfungen eines neuen Eintrags gelten auch hier (Sperrliste, Länge,
   druckbarer Text). Die Kette erhält `memory.changed` ohne Inhalt.
6. **Kategorien.** Die Zusammenfassung zählt aus demselben Export, den die
   Person lädt: `memory`, `reminders` und `conversations` löscht die Person
   selbst; `settings` und `journal` (Governance-Kette und Löschprotokoll,
   ohne Inhalt) bleiben mit dem genannten Grund. Erinnerungen löscht
   assist-api mit `DELETE` auf `assist.reminders` (Zeilenregel je Person);
   Fälligkeiten und Zustellungen folgen über den Fremdschlüssel.
7. **Nur die eigene Person.** Jede Route antwortet nur für die Person des
   Tokens und nur mit der Rolle `assist-member`. Unbekannte
   Abfrageparameter werden mit 400 abgelehnt; es gibt keinen Parameter, der
   eine andere Person wählt. Ein Eintrag einer anderen Person antwortet wie
   ein nicht vorhandener (404).
8. **Prüfprotokoll.** Jede Schreibanfrage schreibt eine Zeile
   `papaia.audit/1` mit der Korrelationskennung des persönlichen Bereichs
   (`X-Papaia-Correlation-Id`), der Gruppe und den geänderten Schlüsseln
   bzw. der Anzahl, nie Werte.
9. **Keine zweite Liste.** Die Transparenzseite zeigt keine Einträge mehr
   und hat keine Löschroute; sie verlinkt auf die Seite „Gedächtnis" in Mein
   Bereich (`ASSIST_ME_URL` + `/memory`).

## Folgen

- Die Konformitätssuite `me-v2` des Kits läuft im Test gegen die App (alle
  neun Fälle grün).
- Die Routen der Version 1 unter `/api/v1/me/` bleiben für die
  Einstellungsseite und die Kommandozeile; der persönliche Bereich nutzt
  Version 2.
- Offen: Einträge im Gespräch zeigen und mit Bestätigungskarte löschen
  (ASS-08-A5) braucht Werkzeuge des Planers und eine Karte; das folgt in
  einem eigenen Ticket. Die Sammlung der Erinnerungen mit Anlegen und Ändern
  folgt mit der Verwaltung der Erinnerungen.
- Quittungen der Kategorien stehen in der Governance-Kette; ein erneutes
  Anwenden auf Erinnerungen und Gespräch nach einer Wiederherstellung ist
  noch nicht gebaut (für Einträge gilt das Löschprotokoll).
- Die Idempotenzschlüssel liegen im Prozess; ein Neustart von assist-api
  vergisst sie früher als nach 24 Stunden.

## Verworfene Alternativen

- **Liste im Assistant behalten.** Zwei Orte mit unterschiedlichem Stand
  widersprechen ASS-08-A6.
- **Markieren statt Löschen.** Der Inhalt bliebe in Tabelle und Abzug
  (ASS-08-A3).
- **Version als eigene Spalte.** Die Version eines Eintrags ist ein Digest
  seiner Darstellung; gleiche Darstellung, gleiche Version. Das reicht für
  `If-Match` und spart eine Migration der Eintragsspalten.
