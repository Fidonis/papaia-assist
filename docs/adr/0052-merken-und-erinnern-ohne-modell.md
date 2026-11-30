---
adr: 0052
title: Merken und Erinnern ohne Modell
status: Proposed
date: 2026-11-23
tags:
  - daten
  - oberflaeche
requirements: [FA-24, FA-51, FA-53, FA-77, SE-52, AR-10]
supersedes: null
superseded_by: null
---

# 0052. Merken und Erinnern ohne Modell

## Kontext

Merken und Erinnern dürfen nicht an der Sprachgüte des Modells hängen
(ASS-47, L-A4). Fällt das Modell-Gateway aus, muss die Person weiter
Einträge und Erinnerungen anlegen können, im Chatfenster und in Mein Bereich
(ME-48). Ein Satz „Erinnere mich morgen um 9 an die Rechnung“ soll ohne
Modell zur Karte „Erinnerung anlegen?“ führen.

## Entscheidung

1. **Feste Auslöser im Repo.** `src/app/channels/triggers/<art>.<sprache>.txt`
   (`merken`, `erinnern`) halten die Wendungen, mit denen eine Nachricht
   beginnt. `app.core.triggers` erkennt sie ohne Modell; der Kern nimmt die
   Merk-Wendungen aus derselben Liste (`remember_of`).
2. **Merk-Wendung auf die Karte „Merken?“.** Beginnt eine Nachricht im
   Direktgespräch mit einer Merk-Wendung, fragt der Kern das Modell nicht.
   Der Text nach der Wendung ist der Vorschlag der Karte aus ADR 0049
   (`Capture.fixed`): dieselben Prüfungen (Gedächtnis aus, gesperrte Themen
   mit Zweitprüfung, andere Personen), das Etikett aus den Quellen der
   letzten Schritte, gespeichert erst nach „Speichern“, mit einer
   `papaia.audit/1`-Zeile. Den Weg, der die Wendung sofort speicherte, gibt
   es nicht mehr; im Gruppenraum und für andere Absender bleibt es bei der
   festen Antwort, dass nur im Direktgespräch gemerkt wird.
3. **Zeit aus dem Datumsleser.** Für eine Erinnerung sucht der Datumsleser
   (`app.core.when`) die längste lesbare Zeitangabe am Anfang, sonst am Ende
   des Rests. Was er liest und in der Zukunft liegt, belegt Datum und Uhrzeit
   der Karte vor; sonst bleiben beide leer und Pflicht.
4. **Schaltflächen und Karten in assist-api.** „Merken“ und „Erinnerung“ am
   Eingabefeld öffnen eine Karte mit Formular. Ein Satz mit Erinnerungs-Wendung
   geht nicht an assist-core, sondern zeigt die Karte. Gespeichert wird nur
   nach „Speichern“. Nichts davon erreicht assist-core oder das Modell.
5. **Dieselben Speicher und Prüfungen.** Einträge gehen über
   `Installation.write_memory` (Gedächtnis aus, gesperrte Themen, Länge),
   ebenso „Eintrag anlegen“ der Modul-API v2 (`create` der Sammlung
   `memory_entries`). Erinnerungen prüft dieselbe Feldprüfung wie in Mein
   Bereich, mit der Höchstzahl offener Erinnerungen.
6. **Schreiben nur über eine Funktion.** assist-api hat kein Schreibrecht auf
   `memory_entries`. `assist.memory_note` (Migration 0028) nimmt Text, Art,
   Ursprungsraum und Ablauf und setzt den Rest selbst: Eigentümerin ist die
   Person der Transaktion, Etikett `persoenlich`, Zweck
   `personal_assistance`, bestätigt, aktiv, Ablauf höchstens 36 Monate.

## Folgen

- Jede Speicherung schreibt eine `papaia.audit/1`-Zeile ohne Inhalt und eine
  Zeile im Gespräch. Ein Eintrag von Hand schreibt dazu seine Zeile im
  Protokoll der Person; die Audit-Zeile geht mit ihr in derselben Transaktion
  in den Ausgang (ADR 0051).
- Die Meldungen „Modell nicht erreichbar“ und „Budget erschöpft“ tragen den
  Satz zu „Merken“ und „Erinnerung“.
- Ohne „Speichern“ entsteht aus einer Merk-Wendung kein Eintrag; eine andere
  Nachricht verwirft die Karte.
- **Sicherheitsmodell: Einträge von Hand ohne Zweitprüfung.** Die Formulare
  („Merken“ im Chatfenster, „Eintrag anlegen“ in Mein Bereich) prüfen nur
  die feste Liste gesperrter Themen, nicht die modellgestützte Zweitprüfung
  (ADR 0010). Grund: Diese Wege sollen gerade dann funktionieren, wenn das
  Modell-Gateway nicht erreichbar ist; eine Zweitprüfung, die bei Ausfall
  sperrt, würde sie unbrauchbar machen. Vertretbar ist das, weil die Person
  den Text selbst schreibt und bewusst speichert (kein Inhalt aus Gelesenem,
  keine Ableitung des Modells), der Eintrag immer `persoenlich` ist und nur
  ihr dient, und sie ihn in Mein Bereich jederzeit sieht und löscht. Die
  Berichtigung in Mein Bereich verhält sich schon so. Die Merk-Wendung im
  Gespräch läuft dagegen über die Karte des Kerns mit Zweitprüfung; fällt
  diese aus, wird nichts angeboten (fail closed) und die Formulare bleiben
  der Weg.

## Verworfene Alternativen

- **Merk-Sätze im Fenster abfangen:** Das Etikett hängt an den Quellen der
  letzten Schritte, die nur assist-core kennt; abgefangen hätte assist-api
  `persoenlich` gesetzt, wo `quelle` gilt.
- **Schreibrecht von assist-api auf die Tabelle:** Dann könnte assist-api
  Etikett, Zweck und Klasse frei setzen.
