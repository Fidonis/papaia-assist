---
adr: 0062
title: Erinnerungen aus dem Gespräch über das Fenster
status: Proposed
date: 2026-11-23
tags:
  - schnittstelle
  - sicherheit
requirements: [FA-61, FA-24, AR-08, SE-52]
supersedes: null
superseded_by: null
---

# 0062. Erinnerungen aus dem Gespräch über das Fenster

## Kontext

ADR 0044 Punkt 5 legt fest, dass die Absichten `erinnerungen_zeigen` und
`erinnerung_verschieben` im Gespräch eine Liste bzw. eine Bestätigungskarte
ergeben. Bisher erreichte das Gespräch Erinnerungen nur über die festen
Auslöser des Fensters (ADR 0052); das Modell konnte keine Erinnerung
vorschlagen, und Auflisten und Verschieben im Gespräch gab es nicht
(ASS-13-A1, ASS-18-A5). assist-core hat kein Recht auf `assist.reminders`
(Migration 0018); das soll so bleiben.

## Entscheidung

1. **Drei Werkzeuge im eigenen Fenster.** Im Direktgespräch des Fensters
   (`web:<person>`, nur Nachrichten der Person selbst) bietet assist-core dem
   Planer `erinnern` (Text, Zeitausdruck), `erinnerungen_zeigen` (ohne
   Argumente) und `erinnerung_verschieben` (Wort des Texts, Zeitausdruck) an;
   in Gruppenräumen und anderen Kanälen nie. Der Code prüft genau die Felder,
   Längen (Text 500, Zeitausdruck und Ziel 200 Zeichen), keine Steuerzeichen,
   höchstens einen Wunsch je Nachricht und dass der Text nicht aus dem in
   dieser Runde Gelesenen stammt.
2. **Kein Speichern im Kern.** Der Wunsch verlässt die Runde als eigene
   Sendung an das Direktgespräch mit einer Aktion
   (`reminder_create|reminder_list|reminder_move`, Sprache der Person). Der
   Kanal nimmt eine solche Aktion nur für das Fenster einer Person an, eine
   Raumaktion (ADR 0058) nur für einen Gruppenraum.
3. **Zeit vom Zeitleser.** assist-api löst den Zeitausdruck mit
   `app.core.when` in der Zone der Installation auf, nie mit einem Zeitpunkt
   des Modells. Das Modell gibt den Ausdruck in deutschen Worten weiter, weil
   der Zeitleser Deutsch liest (seit 0.2.0 dazu die englischen Formen, die das
   Fenster als Beispiel anbietet, und ihre nahen Verwandten). Nicht lesbar oder vergangen: eine Rückfrage,
   keine Karte.
4. **Karte als Gesprächszeile.** Die Karte „Erinnerung anlegen?“ (Text,
   aufgelöster Zeitpunkt; Speichern, Ändern, Verwerfen) und die Karte
   „Erinnerung verschieben?“ (Verschieben, Verwerfen) stehen als Zeile im
   Gespräch und werden in der Sprache der Ansicht gezeichnet; nur die
   neueste Zeile hat Schaltflächen. Die Liste ist eine Textzeile.
5. **Nur die Schaltfläche schreibt.** Speichern sendet die Werte der Karte an
   das Formular der Schaltfläche „Erinnerung“ (gleiche Prüfungen, Höchstzahl,
   Protokollzeile `reminder_create`). Verschieben ruft die Aktion `postpone`
   mit der gelesenen Version für die angemeldete Person auf und schreibt
   `reminder_postpone` mit Kennung, nie mit Text. Ändern öffnet das Formular
   mit den Werten der Karte; Verwerfen speichert nichts.

## Folgen

- **Positiv**: Keine neue Rolle, kein neues Recht, kein neuer Dienst; assist-core
  liest und schreibt weiterhin keine Erinnerung.
- **Positiv**: Eine wiederholte Sendung zeigt keine zweite Karte (Schlüssel der
  Sendung).
- **Negativ**: Andere Kanäle (Matrix, Talk, Zulip) bieten die Werkzeuge nicht
  an, weil nur das Fenster die Karte zeichnet.
- **Negativ**: Ein englischer Zeitausdruck wird nur aufgelöst, wenn das Modell
  ihn in deutsche Worte überträgt.

## Verworfene Alternativen

- **Leserecht von assist-core auf `assist.reminders`** für die Liste — ein
  neues Recht für eine Anzeige, die assist-api ohnehin hat.
- **Karte nur im Speicher der Anfrage** wie die Karte der festen Auslöser — die
  Antwort des Kerns kommt ohne Anfrage der Person an und muss das Neuzeichnen
  überstehen.

## Verweise

- ADR 0041, 0044, 0049, 0052, 0058.
- Nachweis: `tests/guarantee/test_reminder_intents_turn.py`,
  `tests/api/test_reminder_intents_chat.py`, `tests/unit/test_core_worker.py`,
  `tests/unit/test_reminder_model_sets.py`, `tests/guarantee/test_reminder_model.py`
  (Lauf mit Referenzmodell).
