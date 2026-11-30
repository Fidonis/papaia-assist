---
adr: 0066
title: Erinnerung zum Ende eines Flow-Laufs und ungelesene Zustellungen
status: Proposed
date: 2026-11-24
tags:
  - daten
  - schnittstelle
  - oberflaeche
requirements: [FA-61, FA-63, SE-52, AR-10]
supersedes: null
superseded_by: null
---

# 0066. Erinnerung zum Ende eines Flow-Laufs und ungelesene Zustellungen

## Kontext

ASS-15-A4 verlangt „sag mir Bescheid, wenn der Lauf X fertig ist“: Endet der
Lauf und stellt Flow den Hinweis zu, kommt genau eine Erinnerung im
Vorzugskanal mit Verweis auf den Lauf. ASS-42-A1 verlangt, dass Zustellungen,
die ankamen, während die Person abgemeldet war, im Chatfenster als ungelesen
oben stehen und die Navigation ihre Zahl zeigt. Anlässe im Archiv prüft der
Fälligkeitsdienst alle fünf Minuten mit der Vollmacht der Person (ADR 0047);
für Flow gibt es den signierten Hinweis an `/hooks/flow` (ADR 0034), der die
Person schon nennt. Die Zeilen des Kit-Rahmens haben kein eigenes Feld für
eine Zahl (`papaia.shell-input/1`).

## Entscheidung

1. **Regel auf einen Lauf ohne Abfrage.** Eine Regel ist eine Erinnerung mit
   Auslöser `anlass` und einer Zeile in `assist.occasions` mit Operation
   `run_end`, Katalogeintrag `flow.runs` und der Bedingung `{run: <Nummer>}`
   (Migration 0038). Sie plant keinen Auftrag; nichts fragt Flow ab.
   Angelegt wird sie über `POST /api/v1/me/reminders/run` (Rolle
   `assist-member`, Audit-Zeile `reminder_run_create`); ohne Flow-Hinweise
   in der Installation gibt es die Route nicht als Leistung (404).
2. **Der Hinweis macht fällig.** Nennt ein geprüfter Hinweis `kind`
   `completed` und `data.run`, werden die wartenden Regeln genau dieser Person
   auf genau diesen Lauf fällig: Zustand `faellig`, Verweis
   `{flow.runs, run, <Nummer>}`, ein Fälligkeitsauftrag zur Zeit des
   Hinweises, eine Audit-Zeile `reminder_run_due` mit der Korrelationskennung.
   Zugestellt wird wie jede Erinnerung (Vorliebe, Ruhezeit, Ausweichkanal,
   Prüfung des Verweises). Eine Regel endet mit ihrer Zustellung; ein
   wiederholter oder späterer Hinweis zum Lauf findet nichts Wartendes.
3. **Rechte.** Welche Person von einem Lauf erfährt, entscheidet Flow mit
   seinem Hinweis. Eine Regel auf einen fremden Lauf wird nie fällig und
   verrät nichts. Ohne Adresse aus dem Katalog nennt die Zeile den Lauf mit
   seiner Nummer („Verweis: Lauf 4711 in Flow“); öffnen prüft Flow.
4. **Nach einer Wiederherstellung** bleibt eine Regel auf einen Lauf geplant:
   sie braucht keine Vollmacht (ADR 0048 hält nur Regeln auf das Archiv an).
5. **Ungelesen.** Eine Zeile des Chatfensters, die etwas zustellt (Schlüssel
   `reminder:`, `occasion:`, `occasion-held:`, `room-notice:`, `flow:`,
   `studio:`), ist ungelesen, bis das Fenster sie der Person gezeigt hat
   (`web_chat_lines.read_at`, nur assist-api setzt es). Das Fenster zeigt oben
   die Zahl mit Sprung zur ersten ungelesenen Zeile und markiert diese Zeilen.
   Jede Seite mit Rahmen zählt sie vorher für die angemeldete Person; die Zeile
   „Gespräch“ der Navigation trägt die Zahl im Text („Gespräch (2 ungelesen)“),
   weil der Rahmen kein Zahlenfeld hat und die Zahl so mit vorgelesen wird.

## Folgen

- **Positiv**: kein zusätzlicher Auftrag und keine Abfrage bei Flow; der eine
  Zustellweg mit Vorliebe und Ausweichkanal gilt auch für Läufe.
- **Negativ**: Flow muss die Nummer des Laufs als `data.run` im Hinweis
  mitsenden. Ohne sie bleibt die Regel wartend.

## Verworfene Alternativen

- **Lauf über das Modul-Relais abfragen** — braucht eine Vollmacht der Person
  und eine Abfrage je Prüfintervall für ein Ereignis, das Flow ohnehin meldet.
- **Eigene Zahl als Abzeichen am Rahmen** — das Schema des Rahmens lässt an
  einer Zeile nur Text, Ziel und Modul zu.

## Rangfolge (Heft 7)

Rechtetreue: nur der Hinweis an die Person macht ihre Regel fällig.
Verlässlichkeit: eine Zustellung je Regel über den bestehenden Weg.

## Verweise

- ASS-15-A4, ASS-42-A1; ADR 0034, 0041, 0047, 0048, 0065.
