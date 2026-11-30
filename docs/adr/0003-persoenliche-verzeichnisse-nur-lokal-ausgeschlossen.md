---
adr: 0003
title: Persönliche Verzeichnisse nur lokal ausschließen
status: Proposed
date: 2026-11-17
tags:
  - governance
requirements: [OS-03]
supersedes: null
superseded_by: null
---

# 0003. Persönliche Verzeichnisse nur lokal ausschließen

## Kontext

`.gitignore` gilt für jeden Klon. In einem Arbeitsverzeichnis entstehen neben den
Dateien des Projekts auch Verzeichnisse, die nur eine Person für ihre eigene
Einrichtung anlegt. Sie gehören nicht ins Repo und sind auch nicht Teil des
Projekts.

## Entscheidung

`.gitignore` nennt die Dateien des Projekts, etwa die Entwurfsvorlagen unter
`docs/spec/mockups/`, und verbreitete Editor- und Systemdateien. Weitere
persönliche Verzeichnisse schließt jede Person in ihrem Klon über
`.git/info/exclude` aus; die Wirkung (nichts davon wird versioniert) ist dieselbe.

## Folgen

- **Positiv**: `.gitignore` bleibt kurz und beschreibt das Projekt.
- **Negativ**: Jeder Klon setzt seine persönlichen Ausschlüsse selbst.

## Verworfene Alternativen

- **Jedes persönliche Verzeichnis in `.gitignore`** — die Liste wüchse mit jeder
  Einrichtung und sagte nichts über das Projekt.

## Rangfolge (Heft 7)

Vertraulichkeit; im Zweifel die engere Lesart.

## Verweise

- Muster: papaia Flow, `.git/info/exclude`.
