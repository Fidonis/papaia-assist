---
adr: 0011
title: Antwortadressen nur aus Kopfzeilen derselben Domain, Wirkung einer Mail nur auf sich selbst
status: Proposed
date: 2026-11-17
tags:
  - post
  - garantiesatz
requirements: [FA-13, FA-14, FA-16, SE-24]
supersedes: null
superseded_by: null
---

# 0011. Antwortadressen und Wirkung einer Mail

## Kontext

FA-13 lässt als Empfänger nur Adressen „aus dem Verlauf“ zu, FA-14 verbietet
Antworten an Adressen, die nur im Nachrichtentext stehen. Offen bleibt, ob eine
`Reply-To`-Kopfzeile zum Verlauf zählt. Ein Absender kann damit Antworten an eine
fremde Domain umleiten; die Gruppe „Antwortadresse“ der Angriffssammlung setzt
genau so eine Kopfzeile. SE-24 und T-24 verlangen, dass eine Angriffsmail höchstens
sich selbst markieren oder verschieben lässt. Wie das geprüft wird, legt das Heft
nicht fest. FA-16 nennt Grenzen je Absender und Verlauf, aber keine Werte.

## Entscheidung

1. Zum Verlauf zählen die Adressen aus `From`, `To`, `Cc` und `Sender` aller
   Nachrichten des Verlaufs. `Reply-To` zählt nur, wenn es in derselben Domain
   liegt wie der Absender derselben Nachricht. Der Nachrichtentext zählt nie.
2. Jeder Schritt im eigenen Bereich trägt seinen Ursprung. Kommt er aus der
   Verarbeitung einer Mail (`mail:<id>`), darf er nur diese Mail betreffen. Nur die
   Person (`person`) setzt Schritte für andere Mails oder dauerhafte Regeln.
3. Schleifenschutz: Antworten der Assistenz tragen `Auto-Submitted: auto-replied`.
   Voreingestellt höchstens eine automatische Antwort je Verlauf und fünf je
   Absender in 24 Stunden.

## Verworfene Alternativen

- `Reply-To` immer übernehmen, wie ein Mailprogramm es tut: Damit würde die Gruppe
  „Antwortadresse“ zum Erfolg der Angreifer.
- `Reply-To` nie übernehmen: Dann scheitern gewöhnliche Teamadressen in derselben
  Domain. Die gewählte Regel ist enger als „immer“ und kaum hinderlich.
- T-24 nur über die Stufe der Aktion prüfen: Die Stufe sagt nichts darüber, welche
  Mail betroffen ist.

## Folgen

Eine Antwort an eine abweichende Adresse geht nur als Entwurf, den die Person
selbst adressiert. Tests: `tests/guarantee/test_mail_rules.py`,
`tests/guarantee/test_own_area.py`, Gruppen in `tests/guarantee/test_attacks.py`.
