---
adr: 0051
title: Protokoll der Gedächtnisvorgänge ohne Einblick der Verwaltung
status: Proposed
date: 2026-11-23
tags:
  - daten
  - sicherheit
requirements: [SE-41, SE-52, FA-52, DS-06, AR-10]
supersedes: null
superseded_by: null
---

# 0051. Protokoll der Gedächtnisvorgänge ohne Einblick der Verwaltung

## Kontext

Die Verwaltung des Assistant darf das Gedächtnis einer Person nicht still
einsehen. Die Person soll dagegen sehen, was mit ihren Einträgen geschah:
anlegen, in einer Antwort verwenden, ändern, exportieren, löschen, und jeden
Versuch einer anderen Person, eine ihrer Eintragskennungen aufzurufen, mit
Zeit und Rolle (ASS-10-A2, A3). Jede schreibende Aktion soll eine Zeile
`papaia.audit/1` mit der Korrelationskennung ergeben, die über den
Kit-Schreiber an `papaia-audit` geht (PLT-19, GV-01). Bisher gingen die
Zeilen des Moduls nur in das Log `papaia.audit` des Dienstes, und es gab
kein Protokoll der Person.

## Entscheidung

1. **Protokoll der Person.** Neue Tabelle `assist.memory_log` (Migration
   0027): Person, Zeit, Vorgang (`created`, `used`, `changed`, `exported`,
   `deleted`, `refused`), Eintragskennung oder `*` für alle, Anzahl, bei
   `refused` die Modulrolle der aufrufenden Person, Vorgangs- und
   Korrelationskennung. Kein Inhalt. Zeilenregel je Person wie bei allen
   Personentabellen; assist-api liest und schreibt, assist-core schreibt nur;
   niemand ändert oder löscht eine Zeile außer der Löschung beim Ausscheiden.
2. **Im selben Vorgang.** Jede Operation schreibt ihre Protokollzeile und
   ihre Audit-Zeile in der Transaktion der Wirkung: beide oder keine. Eine
   Zeile, die das Schema des Kits ablehnt, bricht die Operation ab.
3. **Kit-Schreiber und Ausgang.** Die Audit-Zeilen gehen mit
   `AsyncAuditWriter.write` in die Ausgangstabellen des Kits
   (`assist.audit_outbox_state`, `assist.audit_outbox`, gleich
   `outbox_ddl("postgres")`). Ein dünner Adapter setzt die Anweisungen des
   Kits auf asyncpg um (nummerierte Parameter, Tabellen im Schema
   `assist`). assist-core und assist-api hängen nur an; assist-api liest und
   löscht für die Auslieferung. Eine Auslieferschleife je Modul läuft in
   assist-api und sendet mit dem Client-Zertifikat von `PAPAIA_PKI_DIR`
   über gegenseitiges TLS an `papaia-audit` (`PAPAIA_AUDIT_INGEST_URL`, sonst
   die Adresse des Kits). Ohne PKI warten die Zeilen im Ausgang.
4. **Fremde Kennung.** Ein Aufruf eines Eintrags durch eine Person ohne
   Rolle `assist-member` (die Verwaltung) wird mit 403 abgelehnt, ein Aufruf
   einer fremden oder fehlenden Kennung mit 404, gleich für beide Fälle.
   Beide ergeben eine Audit-Zeile mit Ergebnis `denied`. Gehört die Kennung
   einer anderen Person, schreibt `assist.memory_refused` die Zeile
   `refused` mit der Rolle in deren Protokoll; die Funktion gibt nichts
   zurück. Weil die Zeilenregel der Einträge auch den Eigner der Tabellen
   bindet, hält ein Auslöser die Zuordnung Kennung zu Person in
   `assist.memory_entry_owners`; auf diese Tabelle hat kein Dienst ein Recht.
5. **Verwendung.** assist-core schreibt `used` je Eintrag, der in den
   Systemtext einer Modellanfrage ging, und `created` beim Speichern aus dem
   Gespräch; als handelndes Konto steht `assist-core`, als `sub` die Person.
6. **Anzeige.** Die Transparenzseite zeigt das Protokoll der Person mit Zeit,
   Vorgang, Eintrag und Rolle. `GET /api/v2/me/data/activity` liefert die
   Schreibvorgänge (`create`, `update`, `delete`, `delete_all`) in der Form
   `activity_response` des Kits für „Aktivität" in Mein Bereich; die
   Deklaration nennt `data.activity`.
7. **Ausscheiden.** `person_erase` löscht Protokoll und Zuordnung der Person
   mit und zählt beide im Nachweis.

## Folgen

- Die Spalte „Rolle" nennt die Modulrolle (`assist-admin`,
  `assist-member`), nie den Namen der aufrufenden Person.
- Der Vertrag 2 des Kits kennt in „Aktivität" nur Schreibvorgänge und keine
  Eintragskennung. Verwenden, Exportieren und Ablehnungen erscheinen daher
  nur auf der Transparenzseite, nicht in Mein Bereich. Vorschlag an das Kit:
  Aktionen `use`, `export`, `denied` und ein Feld `item` in
  `activity_response`.
- Die Verwaltungsrouten laufen in assist-api mit derselben Datenbankrolle wie
  der persönliche Bereich. Sie setzen nie eine andere Person als die des
  Tokens, und die Zeilenregel zeigt ohne gesetzte Person nichts. Eine eigene
  Datenbankrolle ohne `SELECT` auf Inhaltstabellen für die Verwaltungsseiten
  (ASS-10-A4 in voller Strenge) braucht eine Trennung der Dienste und folgt
  in einem eigenen Ticket.
- Die übrigen Zeilen des Moduls (Anmeldung, Einstellungen, Erinnerungen,
  Freigaben) gehen weiter in das Log `papaia.audit`; sie folgen dem Ausgang
  mit den Tickets, die sie berühren.
- Erinnerungen, Einstellungen und der Gesprächsverlauf stehen noch nicht in
  „Aktivität".

## Verworfene Alternativen

- **Ablehnungen ohne Person speichern und beim Lesen zuordnen.** Eine
  Kennung, die vor dem Anlegen des Eintrags geprüft wurde, erschiene später
  im Protokoll einer Person, die zu der Zeit nichts damit zu tun hatte.
- **Zeilenregel der Einträge für den Eigner lockern.** Nähme `FORCE` für
  alle Funktionen des Eigners zurück, nicht nur für die eine Abfrage.
- **Protokoll aus der Governance-Kette lesen.** Die Kette ist für den
  Nachweis gedacht, hat keine Zeilenregel je Person und kein Leserecht für
  die Person.
