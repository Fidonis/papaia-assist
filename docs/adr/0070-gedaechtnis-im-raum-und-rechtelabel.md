---
adr: 0070
title: Eigenes Gedächtnis im Gruppenraum, Löschen im Gespräch, Label einer Erinnerung
status: Proposed
date: 2026-11-24
tags:
  - daten
  - gespraech
  - sicherheit
requirements: [FA-41, FA-52, FA-54, SE-11, SE-13, DS-08]
supersedes: null
superseded_by: null
---

# 0070. Eigenes Gedächtnis im Gruppenraum, Löschen im Gespräch, Label einer Erinnerung

Früher unter der Nummer 0067 geführt, die doppelt vergeben war.

## Kontext

Die Tests mit dem Skriptmodell zu ASS-04 bis ASS-26 zeigten Lücken: Ein
Eintrag der Person mit Label `quelle` ging in keinen Gruppenraum, auch wenn
jedes Mitglied die Quelle sehen darf (ASS-07-A3); niemand konnte die
wirksamen Einträge eines Raums abfragen (ASS-07-A4); das Modell konnte
Einträge weder zeigen noch löschen (ASS-08-A5); eine Erinnerung, deren Text
nach einer nicht öffentlichen Quelle entstand, ging im Volltext per Mail
(ASS-17-A5); der Export enthielt den Inhalt gesperrter Einträge (ASS-06-A5),
und sein Format war nirgends beschrieben (ME-10-A5).

## Entscheidung

1. **Eigene Einträge im Raum nur mit Quelle und Schnittmenge.** Ein Eintrag
   `persoenlich` geht nie in einen Gruppenraum. Ein aktiver Eintrag `quelle`
   geht nur hinein, wenn jedes Mitglied jede seiner Quellen sieht, geprüft
   mit dem eigenen Recht des Mitglieds über das Gate (`Delivery.refs`); eine
   Prüfung, die scheitert, zählt als Nein. Höchstens `ROOM_MEMORY_MAX`
   Einträge, die des Raums zuerst. Bei „Gedächtnis aus“ keine eigenen.
2. **Wirksame Einträge abfragbar.** `GET /api/v1/me/rooms/{id}/memory/effective`
   liefert für das fragende Mitglied genau die Einträge, die mit dem Ereignis
   an assist-core gehen, als `room:<id>` und `personal:<n>`. Die Antwort des
   Raums trägt dieselben Kennungen als `memory_used`; andere Mitglieder sehen
   nur die `room:`-Kennungen. Einträge des Raums tragen `rights` und
   `sources`; für ein gesperrtes Mitglied ist `sources` leer.
3. **Zeigen und Löschen im Gespräch.** Die Werkzeuge `gedaechtnis_zeigen` und
   `eintrag_loeschen`: Das Zeigen nennt der Person nur Texte, die dieser
   Schritt ohnehin verwendet, und zählt die übrigen; das Modell erfährt nur
   die Anzahl. Das Löschen zeigt eine Karte; erst „Löschen“ auf der Karte
   löscht, mit einer Zeile im Sicherheitsprotokoll ohne Text.
4. **Label einer Erinnerung.** Der Code, nie das Modell, setzt `refs` aus den
   Quellen des Schritts und der letzten Züge; die Karte trägt sie bis zum
   Speichern. `assist.reminders.label` (Migration 0039) ist `quelle` genau
   dann, wenn Quellen genannt sind. Eine Mail sagt bei `quelle` nur einen
   festen Satz mit dem Link, nie den Text.
5. **Export.** Ein gesperrter Eintrag steht im Export mit Zustand, ohne
   Inhalt. `docs/me/papaia-assist.schema.json` beschreibt das Format; ein
   Test prüft den Export dagegen.

## Folgen

- Ein Raum mit einem Mitglied ohne Leserecht bekommt keinen eigenen Eintrag;
  das ist gewollt und sichtbar über die wirksamen Einträge.
- Jede Frage im Raum kostet je Eintrag mit Quelle eine Prüfung je Mitglied.
- Ältere Erinnerungen behalten `persoenlich` und damit ihren Text in der Mail.
