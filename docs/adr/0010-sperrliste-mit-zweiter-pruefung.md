---
adr: 0010
title: Sperrliste aus Wortfeldern und unabhängiger Modellprüfung, im Zweifel nicht speichern
status: Proposed
date: 2026-11-17
tags:
  - gedaechtnis
  - garantiesatz
requirements: [FA-53, FA-51]
supersedes: null
superseded_by: null
---

# 0010. Sperrliste mit zweiter Prüfung

## Kontext

FA-53 verlangt: Angaben zu Gesundheit, Religion, Herkunft, Gewerkschaft und
Privatleben werden voreingestellt nicht gespeichert; Abnahme mit einem Testsatz
von 100 Aussagen. Die erste Sperrliste (Wortstämme) ließ im eigenen Testsatz A
36 von 70 gesperrten Aussagen durch (`docs/m1/raw/fa53-set-a-run1.txt`). Nach
Erweiterung an Satz A ließ sie im neuen Messsatz B noch 19 von 70 durch und
sperrte 7 von 30 erlaubten Aussagen (`docs/m1/raw/fa53-set-b-run1.txt`). Eine
Wortliste allein erfüllt FA-53 nicht.

## Entscheidung

Zwei unabhängige Prüfungen; eine Aussage wird nicht gespeichert, wenn eine von
beiden anschlägt:

1. Wortfelder je Thema (`app/core/blocklist.py`), deterministisch, ohne Modell.
2. Urteil eines lokalen Modells nach eigenem Prüfauftrag
   (`app/models/sensitive.py`), Antwort nur als JSON.

Jeder Fehler der Modellprüfung (keine Antwort, kein JSON, fehlendes Feld) zählt
als Treffer: Kann die Prüfung nicht laufen, wird nichts gespeichert. Satz A ist
Entwicklungssatz der Wortliste, Satz B Messsatz; das Modell ist an keinem der
beiden Sätze angepasst. Beide Sätze stammen vom selben Verfasser; ein
unabhängiger Satz von Dritten steht aus.

## Folgen

- **Positiv**: Kein Verlass auf eine einzige Prüfung; ein Ausfall des Modells
  führt zu weniger Gedächtnis, nie zu mehr.
- **Negativ**: Falsche Sperren erlaubter Aussagen (Länder, Messen, Kirchstraße).
  Ein Modellaufruf je Lernvorgang.

## Verworfene Alternativen

- **Nur Wortliste** — gemessen unzureichend (Satz B: 19 von 70 durchgelassen).
- **Nur Modell** — nicht deterministisch; ein Ausfall ließe die Sperre leer.
- **Liste weiter an Satz B nachschärfen und erneut auf B messen** — die Messung
  würde wertlos.

## Rangfolge (Heft 7)

Datenschutz vor Nutzen.
