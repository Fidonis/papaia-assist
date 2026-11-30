---
adr: 0024
title: Kalenderdaten als fremder Inhalt
status: Proposed
date: 2026-11-19
tags:
  - kalender
  - sicherheit
requirements: [FA-20, DS-04, AR-04]
supersedes: null
superseded_by: null
---

# 0024. Kalenderdaten als fremder Inhalt

## Kontext

Jeder, der eine Einladung schicken kann, schreibt in einen Kalender.
Einladungen werden oft automatisch angenommen. Der Absender eines Termins ist
nicht geprüft. Titel, Beschreibung, Ort und Teilnehmer sind deshalb Eingaben
eines Fremden, und über sie lässt sich der Planer steuern. Die
Produktverantwortung hat die Bewertung an Fachleute übergeben. Das
Sicherheitsgutachten bestätigt den bisherigen Weg, Termine als fremden Inhalt
über den Leser zu führen. Es verlangt Ergänzungen (Befund F18).

## Entscheidung

1. Vom Termin liest Assist nur:
   - Beginn, Ende, Titel, Klasse und Kategorien;
   - Status und Wiederholung.

   Teilnehmer, Organisator, Beschreibung und Ort erreichen den Planer nie.
   Auch Eigenschaften von Unterkomponenten wie Erinnerungen werden nicht
   gelesen.
2. Ob ein Titel sichtbar ist, hängt von der Klasse ab:
   - `CLASS:PUBLIC` oder keine Klasse (Vorgabe nach RFC 5545): Titel
     sichtbar.
   - Private, vertrauliche und unbekannte Klassen: nur belegte Zeit ohne
     Titel.
3. Abgesagte Termine sind keine belegte Zeit.
4. Eine unbekannte Zeitzone oder ein unlesbares Datum macht den Kalender
   unverfügbar. Assist rät keine Uhrzeit.
5. Wiederholungen:
   - Assist bittet den Server, sie aufzulösen (`expand`).
   - Löst der Server nicht auf, legt Assist den Termin auf den Tag, zur
     Ortszeit des Termins.
   - Das gilt nur als belegte Zeit, weil eine geänderte Einzelinstanz
     abweichen kann.

## Folgen

- Gegen Nachbau geprüft, nicht am lebenden System: In der
  Entwicklungsumgebung gibt es keinen CalDAV-Server
  (`tests/unit/test_caldav_hardening.py`).
- Ein Kalender mit Zeitzonennamen, die die Zonendatenbank nicht kennt (etwa
  Windows-Namen), ist unverfügbar, bis eine Zuordnung ergänzt ist. Das ist
  gewollt: lieber keine Auskunft als eine falsche freie Zeit.

## Verworfene Alternativen

- Unbekannte Klassen als öffentlich lesen: RFC 5545 verlangt, sie wie privat
  zu behandeln.
- Wiederholungen selbst auflösen: Das bräuchte eine neue Abhängigkeit oder
  einen eigenen RRULE-Rechner. Der Server kann es zuverlässiger.
