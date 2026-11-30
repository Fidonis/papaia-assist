---
adr: 0047
title: Erinnerungen bei Eingang im Archiv mit der Vollmacht der Person
status: Proposed
date: 2026-11-23
tags:
  - daten
  - sicherheit
  - schnittstelle
requirements: [FA-61, SE-02, SE-52, AR-10]
supersedes: null
superseded_by: null
---

# 0047. Erinnerungen bei Eingang im Archiv mit der Vollmacht der Person

## Kontext

Neben Erinnerungen zu einer Zeit (ADR 0041, 0044) verlangt ASS-15 Erinnerungen
zu einem Anlass: „wenn im Archiv ein Dokument von Lieferant Y eingeht“. Die
Prüfung läuft ohne die Person, also im Hintergrund. Sie darf dabei nie mehr
sehen als die Person selbst (ASS-15-A2), nie mit einem Dienstkonto fragen
(ASS-15-A6) und muss enden, wenn die Person ihre Vollmacht widerruft
(ASS-15-A5). F-ASS-13 legt die Bedingung über Kennungen des Archivs fest
(Korrespondent Pflicht, Dokumentart und Schlagwort wahlfrei) und verlangt, dass
die Person den geprüften Satz vor dem Speichern sieht (UXA-B11).

## Entscheidung

1. **Regel als Erinnerung mit Auslöser `anlass`.** Eine Regel ist eine Zeile in
   `assist.reminders` (Auslöser `anlass`) mit einer Zeile in `assist.occasions`:
   Katalogkennung des Werkzeugservers, die feste lesende Operation
   `search_documents`, die Bedingung als Kennungen, `einmalig` oder
   `wiederkehrend` und die Wassermarke der letzten Prüfung. Beide Tabellen
   gehören der Person (Zeilenregel wie bei den Erinnerungen); `assist_timer`
   liest keine von beiden.
2. **Prüfung über den einen Fälligkeitsdienst.** `assist-timer` kennt nur einen
   weiteren Auftrag der Art `occasion_check`. assist-api lädt Regel und Person
   aus dem Auftrag, fragt das Archiv und plant die nächste Prüfung nach
   `ASSIST_OCCASION_CHECK_S` (Vorgabe 300 s).
3. **Nur mit der Vollmacht `assist.event`.** assist-api fragt über die signierte
   interne Verbindung `assist-gate` (`/internal/occasion/*`, nur für
   assist-api). Das Tor öffnet die Vollmacht der Person (ADR 0039), tauscht sie
   gegen ein Token mit ihrem `sub` und genau der Zielgruppe des Archivs und ruft
   nur Operationen, die der Plattformkatalog für den Server als lesend nennt.
   Fehlt die Vollmacht oder ist sie beendet, fragt das Tor das Archiv nicht und
   antwortet „angehalten“; die Regel geht auf `angehalten`, die Person bekommt
   genau einen Hinweis, und eine Zeile `reminder_hold` geht ins Audit.
4. **Rechte bei der Zustellung.** Das Archiv liefert mit dem Token der Person nur
   Dokumente, die sie lesen darf. Vor jeder Zeile prüft das Tor das Dokument noch
   einmal mit ihrem Token (`get_document_metadata`). Sieht sie es nicht, gibt es
   keine Zeile, keine Zeile in `occasion_seen` und keine Audit-Zeile.
5. **Einmal je Dokument.** `assist.occasion_seen (reminder_id, resource_id,
   version_marker)` hält nur Kennungen. Eine einmalige Regel endet mit ihrer
   ersten Zeile (`zugestellt`), eine wiederkehrende meldet jedes Dokument
   höchstens einmal, auch wenn es geändert wird.
6. **Satz und Struktur aus einer Quelle.** `render_condition` macht aus der
   Struktur den Satz, `read_condition` aus dem Satz die Struktur. Die Namen
   holt das Tor mit der Vollmacht der Person über `list_correspondents`,
   `list_document_types` und `list_tags`; ein Wert, den sie nicht sieht, wird
   abgewiesen. Ohne Vollmacht antwortet die Karte mit dem Verweis auf die
   Vollmacht-Seite `assistant:delegation`.

## Folgen

- Migration 0024: `assist.occasions`, `assist.occasion_seen`; die Rücknahme
  hält offene Regeln an und entfernt ihre Prüfaufträge.
- Die Zeile in der Unterhaltung nennt den Text der Person und den Verweis
  „Dokument <id> im Archiv“, nie einen Inhalt (ASS-17).
- Eine Regel lässt sich nur absagen bzw. nach der Zustellung erledigen; Ändern
  und Verschieben gelten für Zeiterinnerungen.
- Der Werkzeugserver des Archivs filtert heute nicht nach Korrespondent. Das Tor
  liest deshalb je Prüfung eine Seite (100) der neuesten Dokumente der Person
  und filtert selbst. Eine Abfrage mit Bedingung und `check_access` am Server
  bleiben Vorschläge an `paperless-mcp-rbac`.
- Nennt der Katalog den Eintrag einer Regel nicht mehr (Add-on deinstalliert),
  antwortet das Tor `ASSIST-OCCASION-GONE`; die Regel geht auf `angehalten`, die
  Person bekommt genau einen Hinweis, und das Archiv wird nicht mehr gefragt
  (ASS-28-A6). Ein gestoppter Eintrag hält die Regel nicht an; die Prüfung
  kommt wieder, sobald er läuft.
- Anlässe aus Flow-Läufen (ASS-15-A4) nutzen später denselben Weg der
  Zustellung; sie sind nicht Teil dieser Entscheidung.

## Verworfene Alternativen

- **Prüfung in assist-core mit dem Registry-Token:** der Token gilt nur, solange
  die Person angemeldet ist, und ist nicht an den Zweck `assist.event` gebunden.
- **Dienstkonto am Archiv mit nachträglicher Filterung:** widerspricht
  ASS-15-A6 und würde Dokumente anderer Personen in assist-api bringen.
- **Eigener Dienst für Anlässe:** ein zweiter Zeitgeber neben `assist-timer`
  ohne Nutzen gegenüber einer weiteren Auftragsart.
