---
adr: 0001
title: Arbeitsfassung des Hefts bleibt außerhalb der Versionsverwaltung
status: Proposed
date: 2026-11-17
tags:
  - governance
  - open-source
requirements: [OS-03, OS-05]
supersedes: null
superseded_by: null
---

# 0001. Arbeitsfassung des Hefts bleibt außerhalb der Versionsverwaltung

## Kontext

Das Repo ist zur Veröffentlichung unter MIT bestimmt. Das Lastenheft (Entwurf 0.1)
nennt in den Abschnitten 14 und 18 ein anderes Assistenzprodukt und Vorfälle mit
weiteren Produkten beim Namen, enthält rechtliche Einordnungen und ist nicht
begutachtet. OS-03 verlangt, dass andere Assistenzprodukte im Repo nicht genannt
werden. Das Heft selbst bleibt unverändert. Eine Veröffentlichung lässt sich nicht
zurücknehmen.

## Entscheidung

- `docs/spec/lastenheft.md` bleibt im Arbeitsverzeichnis, ist aber über
  `.git/info/exclude` von der Versionsverwaltung ausgenommen (lokaler Ausschluss,
  damit die Ausnahme selbst nichts über den Inhalt verrät).
- Die Entwurfsvorlagen unter `docs/spec/mockups/` sind über `.gitignore`
  ausgenommen.
- Versioniert werden die abgeleiteten, selbst verfassten Dateien: Anforderungsliste
  (nur Kennungen und eigene Kurzbeschreibungen), Status, Entscheidungen, Berichte.
- Ob und in welcher Form das Heft veröffentlicht wird, entscheidet Fidonis.

## Folgen

- **Positiv**: Nichts Unumkehrbares wird veröffentlicht; OS-03 bleibt prüfbar
  (`scripts/check_foreign_marks.py`).
- **Negativ**: Ein frischer Klon enthält das Heft nicht; Prüfer brauchen es gesondert.

## Verworfene Alternativen

- **Heft committen** — verletzt OS-03 und macht einen ungeprüften Entwurf öffentlich.
- **Heft bereinigt committen** — das Heft bleibt als Quelle unverändert; eine
  zweite, bereinigte Fassung liefe ihm auseinander.

## Rangfolge (Heft 7)

Rechtetreue und Vertraulichkeit; im Zweifel die engere Lesart.

## Verweise

- Muster: papaia Flow ADR 0023.
