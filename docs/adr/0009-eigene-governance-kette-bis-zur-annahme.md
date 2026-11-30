---
adr: 0009
title: Eigene Governance-Kette gleicher Form, bis Flow eine Rolle für Module anbietet
status: Proposed
date: 2026-11-17
tags:
  - governance
requirements: [SE-52]
supersedes: null
superseded_by: null
---

# 0009. Eigene Governance-Kette bis zur Annahme von Vorschlag Flow 0001

## Kontext

SE-52 verlangt die Governance-Kette von Flow. Flow schreibt nur über die
SQL-Funktion `flow_gov.append`; Module haben keinen Zugang.

## Entscheidung

Der Assistent führt eine eigene, hash-verkettete Kette mit derselben Form
(Aktion, Objekt, Handelnder, kurzes Detail ohne Nutzdaten, Pseudonyme im Export)
in `assist-db`. Vorschlag Flow 0001 beschreibt eine Rolle `assist_gov` nur für
`flow_gov.append`. Bei Annahme schaltet `ASSIST_GOVERNANCE_FLOW` auf die Flow-Kette
um; die eigene Kette wird mit Ursprungs-Hash eingespielt.

## Folgen

- **Positiv**: SE-52 ist ab M1 prüfbar, ohne ein anderes Repo zu ändern.
- **Negativ**: Bis zur Annahme zwei Ketten in einer Installation.

## Verworfene Alternativen

- **Direkter Schreibzugriff auf die Flow-Datenbank** — bräuchte Rechte, die Flow
  nicht vergibt; ändert das andere Repo faktisch.
- **Keine Kette bis zur Annahme** — Garantiesatz unvollständig.

## Rangfolge (Heft 7)

Nachvollziehbarkeit.
