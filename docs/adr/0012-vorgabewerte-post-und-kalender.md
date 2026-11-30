---
adr: 0012
title: Vorgabewerte für Post und Kalender, wo das Heft keine Zahl nennt
status: Proposed
date: 2026-11-17
tags:
  - post
  - kalender
  - datenschutz
requirements: [FA-62, FA-64, SE-24, DS-03, DS-05, OP-04, FA-17]
supersedes: null
superseded_by: null
---

# 0012. Vorgabewerte für Post und Kalender

## Kontext

M2 braucht Zahlen, die das Heft offen lässt: die voreingestellte Obergrenze der
Organisation für den Proaktivmodus, die Rückholfrist der Stufe 4, wann eine
unbeantwortete Nachfrage in den Sammelüberblick wandert, die Mengengrenze je Stunde
im eigenen Bereich, die längste zulässige Frist, die Frist nach dem Abschalten und
die Verteilung der Modellkapazität auf Gespräch und Einstufung.

## Entscheidung

| Wert | Vorgabe | Begründung |
| --- | --- | --- |
| Obergrenze Proaktivmodus | Stufe 3 | Stufe 3 legt nur Entwürfe an; das erlaubt SE-21 nach der Installation. Stufe 4 handelt und braucht die Organisation. |
| Rückholfrist Stufe 4 | 24 Stunden | Das Journal hält 30 Tage; die Frist in der Meldung ist kürzer und klar benannt. |
| Unbeantwortete Nachfrage | nach 4 Stunden in den Sammelüberblick | Ein halber Arbeitstag; danach geschieht weiter nichts (FA-64). |
| Mengengrenze eigener Bereich | 50 Schritte je Stunde | Deckt das Vorsortieren einer Stunde Post bei 40 Mails je Tag mit Reserve. |
| Längste Frist | Vorgänge 365, Journal, Auszüge und Ereignisse 90, Zugriffsprotokoll 90 Tage | Fristen lassen sich nur verkürzen; das Zugriffsprotokoll folgt Flow P-20. |
| Frist nach dem Abschalten | Löschung beim nächsten Löschlauf | Engere Lesart von „nach Frist“: keine Schonfrist. |
| Modellkapazität | ein Platz nur für Gespräche, ein gemeinsamer Platz | Eine lange Einstufung blockiert nie eine Antwort (OP-04, NF-02). |
| Anhänge nach Freischaltung | ohne angeschlossene Virenprüfung bleibt alles zu | Ein fehlender oder fehlerhafter Prüfer sperrt. |

## Verworfene Alternativen

- Obergrenze Proaktivmodus Stufe 1 wie die Voreinstellung der Person: Dann wäre
  die Person-Einstellung bedeutungslos, bis die Organisation eingreift.
- Schonfrist von 30 Tagen nach dem Abschalten: Inhalte blieben ohne Zweck liegen.
- Gemeinsame Warteschlange ohne reservierten Platz: Gespräche warteten bis zu einer
  vollen Einstufung (MP-S7: p95 23 s mit 7B auf der CPU).

## Folgen

Alle Werte sind Einstellungen. Die Werte stehen in `app/core/attention.py`,
`app/core/own_area.py`, `app/core/retention.py`, `app/core/workqueue.py` und
`app/core/mail_rules.py`. Ihre Tests liegen unter `tests/guarantee/`.
