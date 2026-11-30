---
adr: 0049
title: Merken im Gespräch hinter einer Karte
status: Proposed
date: 2026-11-23
tags:
  - daten
  - gespraech
requirements: [FA-50, FA-51, FA-52, FA-53, FA-54, AR-04]
supersedes: null
superseded_by: null
---

# 0049. Merken im Gespräch hinter einer Karte

## Kontext

Bisher merkt sich Assistant nur etwas, wenn die Nachricht mit dem festen
Wortlaut „merk dir …“ beginnt; das Modell hat dafür kein Werkzeug. Die Person
soll in freier Formulierung sagen können, dass Assistant sich etwas merken
soll, auch mit Rückbezug („das eben“, „behalt das im Kopf“). Gespeichert wird
nur nach Bestätigung, danach lässt sich der Eintrag ändern und kurz rückgängig
machen (ASS-05, F-ASS-08). Ein Vorschlag zu merken ist KANN (ASS-12) und darf
ohne Zustimmung nichts speichern. Etikett, Eigner und Herkunft setzt der Code
(ADR 0042). Ein Satz aus einer Sperrliste oder aus einem Werkzeugergebnis
darf nie zum Eintrag werden (ASS-05-A5).

## Entscheidung

1. **Zwei Werkzeuge ohne Wirkung.** Im Direktgespräch der Person bietet der
   Kern dem Planer `merken` an, und `merkvorschlag` nur, wenn die Organisation
   Vorschläge einschaltet (`ASSIST_MEMORY_SUGGESTIONS=on`, Vorgabe `off`) und
   der Lernmodus der Person `ask` ist. Beide laufen nicht über das Tor, sondern
   über `app.core.memory_capture`; sie speichern nichts. Der Aufruf hat genau
   das Feld `text` mit 1 bis 2000 Zeichen; alles andere wird abgewiesen. Im
   Gruppenraum gibt es beide nicht.
2. **Prüfung im Code, dann die Karte.** Vor der Karte prüft der Code: Gedächtnis
   aus → fester Hinweis; Sperrliste und Zweitprüfung → fester Hinweis „Das
   betrifft <Thema> … Es wurde nichts gespeichert.“; eine andere Person →
   fester Hinweis; ein Text, der ganz oder mit fünf Wörtern in Folge in dem
   steht, was der Planer in diesem Schritt gelesen hat → fester Hinweis „Das
   stammt aus Inhalten, die Assistant gelesen hat … Es wurde nichts
   gespeichert.“ Der Vergleich geht über Wörter, ohne Groß- und
   Kleinschreibung, Leer- und Satzzeichen. Höchstens eine Karte je Nachricht.
3. **Antwort auf die Karte.** Die Karte wartet im Prozess von `assist-core`,
   eine je Raum, höchstens 600 s. Die Antworten sind feste Wörter auf Deutsch
   und Englisch („Speichern“, „Verwerfen“, „Ändern: …“; beim Vorschlag „Ja“,
   „Nein“; nach dem Speichern „Rückgängig“ innerhalb von 15 s und „Ändern: …“).
   Jede andere Nachricht verwirft die Karte und geht ihren gewohnten Weg; so
   speichert nie eine Antwort, die nicht der Karte galt. Erst „Speichern“ bzw.
   „Ja“ legt den Eintrag an: Eigner ist die Person, Herkunft die Nachricht mit
   dem Wunsch, das Etikett folgt den Quellen der letzten Züge und dieses Zugs.
4. **Jede Schreibung und Löschung mit Prüfzeile.** Anlegen (`memory_create`),
   Ändern (`memory_correct`) und Rückgängig (`memory_undo`, über das
   Löschprotokoll) schreiben je eine Zeile `papaia.audit/1` mit eigener
   Korrelationskennung, nie den Inhalt.
5. **Karte im Gesprächsfenster.** Der Kern schickt die Karte über den
   signierten Kanalvertrag mit Code, Etikett und Inhalt (`card`), jeder andere
   Kanal zeigt den Text. Das Fenster legt eine Zeile `card` an (Migration 0023)
   und zeichnet die Karte mit Etikettsatz statt Etikettwert. Die Schaltflächen
   schicken das feste Antwortwort als Nachricht der Person; über das Speichern
   entscheidet der Kern. Nur die neueste Zeile behält ihre Schaltflächen,
   „Rückgängig“ verschwindet nach 15 s; „Ändern“ setzt den Text ins
   Eingabefeld und sendet nichts.

## Folgen

- Ohne Klick oder Antwort entsteht kein Eintrag; das gilt für jeden Kanal.
- Ein Neustart von `assist-core` verwirft offene Karten; gespeicherte Einträge
  bleiben in `assist-db` (ASS-05-A4).
- Der feste Wortlaut „merk dir …“ führt auf dieselbe Karte (ADR 0052, ASS-47).
- Die Verwendung der Einträge in Antworten ändert sich nicht.
