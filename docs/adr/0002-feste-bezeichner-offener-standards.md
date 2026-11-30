---
adr: 0002
title: Feste Bezeichner offener Standards
status: Proposed
date: 2026-11-17
tags:
  - open-source
  - governance
requirements: [OS-03, DS-01, DS-02, AR-11, FA-45]
supersedes: null
superseded_by: null
---

# 0002. Feste Bezeichner offener Standards

## Kontext

Der Fließtext des Repos verwendet eigene deutsche Begriffe („Assistenz“, „KI“).
Das Heft verlangt aber Bezeichner, die fremde Standards und die Plattform fest
vorgeben: das Protokoll Agent2Agent mit seiner Karte (AR-11, SE-30), die
Eintragsart `agent` und das Werkzeug `find_agent` der Wissenslandkarte (FA-45),
die gesetzlich verlangte Kennzeichnung als KI auch in englischen
Oberflächentexten und Kopfzeilen (DS-01, DS-02) und den Plattformnamen.

## Entscheidung

Feste Bezeichner stehen genau so im Repo, wie Standard, Gesetz und Plattform sie
festlegen: der Protokollname Agent2Agent mit seiner Karte, Werkzeug und
Eintragsart der Wissenslandkarte, der Plattformname, die englischen Formen der
KI-Kennzeichnung und die Kopfzeile der maschinenlesbaren Kennzeichnung
(`X-AI-Generated`). Sie werden weder übersetzt noch umbenannt; der übrige
Fließtext bleibt bei den eigenen Begriffen.

## Folgen

- **Positiv**: Schnittstellen und Kennzeichnung stimmen genau mit Standard,
  Gesetz und Plattform überein.
- **Negativ**: Englische Bezeichner stehen neben deutschen Begriffen.

## Verworfene Alternativen

- **Bezeichner umbenennen oder übersetzen** — `find_agent` und Agent2Agent sind
  fremde, feste Namen; die Form der Kennzeichnung ist vorgegeben.

## Rangfolge (Heft 7)

Nachvollziehbarkeit: dieselben Namen wie in Standard und Plattform.

## Verweise

- Heft 8.4, 9.5, 12.
