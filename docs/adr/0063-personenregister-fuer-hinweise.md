---
adr: 0063
title: Personenregister für Hinweise an Personen ohne Anmeldung
status: Proposed
date: 2026-11-23
tags:
  - identitaet
  - hinweise
  - datenschutz
requirements: [SE-10, AR-02, AR-08, AR-10, DS-03]
supersedes: null
superseded_by: null
---

# 0063. Personenregister für Hinweise an Personen ohne Anmeldung

## Kontext

Hinweise aus Flow (ADR 0034) und Studio (ADR 0069) nannten eine Person nur dann
„bekannt“, wenn unter ihrer Kennung ein Gespräch im Chatfenster oder
gespeicherte Einstellungen vorlagen. Wer Assistant nie geöffnet hatte, bekam
keinen Hinweis: Die Zustellung scheiterte mit 404 `ASSIST-NOTICE-PERSON`.
ASS-03-A1 verlangt das Gegenteil: Flow stellt einen Hinweis für `ben` zu, der
sich nie angemeldet hat; die Annahme ist 2xx, und nach der ersten Anmeldung
steht der Hinweis in seinem Chatfenster.

Die Person einer Meldung ist die Kennung, die der Anmeldedienst vergeben hat:
der Anspruch `sub` ihres Tokens, in Flow als `person_id` geführt (Flow ADR
0069). Der Anmeldedienst vergibt sie als UUID in kleiner Schreibweise.

## Entscheidung

1. **Kennung statt Bekanntschaft.** Eine Meldung von Flow oder Studio wird für
   jede Kennung im Format des Anmeldedienstes angenommen
   (`app.core.persons.PERSON_ID`: UUID, klein geschrieben, ganz). Eine Kennung
   anderen Formats nennt niemanden: Antwort 422 `ASSIST-NOTICE-PERSON`, nichts
   wird festgehalten. Flow und Studio wiederholen bei 4xx nicht.
2. **Reihenfolge der Prüfungen.** Erst Größe und Signatur (401/413), dann
   Umschlag und Kennung (422), dann Notstopp (503), dann die
   Zielgruppenregel (403). Erst danach wird etwas geschrieben.
3. **Register nur mit der Kennung.** Die erste Meldung für eine Person legt in
   `assist.persons` (Migration 0036) genau eine Zeile an: Kennung und Zeitpunkt
   des ersten Eintrags. Kein Name, keine Adresse, nichts aus dem Profil. Die
   Datenbank prüft das Format selbst. Zeilenregel wie beim Gespräch
   (Migration 0017): Ein Dienst sieht und legt nur die Zeile der Person an, die
   er für seine Transaktion gesetzt hat; `FORCE` gilt auch für den Eigentümer.
   Nur `assist-api` liest und schreibt (`SELECT`, `INSERT`).
4. **Zustellung bei der ersten Anmeldung.** Die Zeile des Hinweises steht im
   Gespräch der Person unter ihrer Kennung. Meldet sie sich zum ersten Mal an,
   zeigt das Chatfenster sie wie jede andere Zeile.
5. **Protokoll.** Der neue Eintrag im Register schreibt eine Zeile
   `papaia.audit/1` (`person_register`, Wirkung `write`), die gezeigte Zeile
   eine weitere (`flow_notice` bzw. `studio_notice`, Wirkung `send`); beide mit
   der Korrelationskennung der Anfrage und dem Dienstkonto des Absenders
   (`papaia-flow`, `papaia-studio`), keine mit dem Titel.
6. **Löschung und Auskunft.** Die Löschung einer ausgeschiedenen Person
   (`assist.person_erase`, ADR 0042) leert ihre Zeile im Register und zählt sie
   im Nachweis (`persons`). Die Auskunft (`assist.export_person`) nimmt die
   Tabelle über die Spalte `person` von selbst auf.

## Folgen

- **Positiv**: Hinweise erreichen jede Person des Anmeldedienstes, auch vor
  ihrer ersten Anmeldung (ASS-03-A1).
- **Positiv**: Eine Kennung, die nicht vom Anmeldedienst stammen kann, scheitert
  sofort und sichtbar (422) statt als „unbekannt“ (404).
- **Negativ**: Assistant prüft nicht beim Anmeldedienst, ob es die Kennung
  gibt. Ein Absender mit gültigem Schlüssel kann eine Zeile für eine erfundene
  Kennung anlegen; sie bleibt unsichtbar, weil sich niemand mit ihr anmeldet,
  und fällt mit der Aufbewahrung der Zeilen des Gesprächs.
- **Negativ**: Das Register wird nur von Hinweisen gefüllt, nicht bei der
  Anmeldung; der Personeneintrag mit Anzeigename (F-ASS-02 Nr. 5) bleibt offen.

## Verworfene Alternativen

- **Abfrage beim Anmeldedienst je Meldung** — braucht ein Dienstkonto mit
  Leserecht auf Personen, also ein neues Recht; das Register würde Profildaten
  ziehen.
- **Hinweis zurückhalten bis zur Anmeldung** — eine zweite Warteschlange neben
  dem Gespräch; das Gespräch hält die Zeile ohnehin unter der Kennung.

## Rangfolge (Heft 7)

Rechtetreue und Vertraulichkeit: nur die Kennung, Signatur zuerst, Zeilenregel.
Dann Nutzen: Hinweise erreichen jede Person.

## Verweise

- ASS-03-A1; ADR 0034 Punkt 5, ADR 0069 Folgen; Migration 0036.
