---
adr: 0014
title: Vorgabewerte und Bauweise der Zusammenarbeit zwischen Assistenzen
status: Proposed
date: 2026-11-17
tags:
  - zusammenarbeit
  - datenschutz
  - identitaet
requirements: [SE-30, SE-31, SE-32, SE-33, SE-41, AR-11, FA-21, DS-06, DS-08]
supersedes: null
superseded_by: null
---

# 0014. Vorgabewerte und Bauweise der Zusammenarbeit

## Kontext

M5 braucht Werte und Bauweisen, die das Heft offen lässt: die Mengengrenze je
Gegenstelle, wann ein Hin und Her abbricht, wie lange ein vorläufiger Eintrag gilt,
die Arbeitszeit vor einer persönlichen Einstellung, wer die Karten signiert, wie der
Export alle Tabellen findet, die Mindestgruppe für Kennzahlen und die Rollen beim
Notzugriff.

## Entscheidung

1. **Mengengrenze:** 20 Anfragen je Gegenstelle und Stunde. Je Korrelationskennung
   nimmt eine Assistenz höchstens 6 Anfragen an, danach `ASSIST-PEER-LOOP`.
2. **Vorläufige Einträge** verfallen nach 48 Stunden.
3. **Arbeitszeit** vor einer persönlichen Einstellung: Montag bis Freitag, 8 bis
   17 Uhr. Zeiten außerhalb gibt die Assistenz gar nicht preis, auch nicht als
   „belegt“.
4. **Karten** signiert die Installation mit einem eigenen Ed25519-Schlüssel. Eine
   Karte einer anderen Installation wird nicht angenommen.
5. **Export:** Eine Funktion in assist-db sucht jede Tabelle mit einer Spalte, die
   eine Person nennt. Eine neue Tabelle ist damit ohne Änderung erfasst.
   Versiegelte Zugangsdaten gehen nur als Metadaten hinaus. Aufrufen darf sie nur
   assist-api und nur für die angemeldete Person.
6. **Mindestgruppe** für Kennzahlen: 5 Personen.
7. **Notzugriff:** Er braucht die Rolle `assist-breakglass`, eine Begründung und
   1 bis 240 Minuten. Bestätigen muss eine Person mit `assist-admin` oder
   `assist-breakglass`, eine zweite, solange `approvals.four_eyes` an ist
   (ADR 0071). Die Begründung steht nicht in der Kette.

## Verworfene Alternativen

- Freie Zeiten außerhalb der Arbeitszeit als „belegt“ melden: Das gäbe trotzdem
  preis, wann jemand außerhalb der Arbeitszeit Termine hat.
- Eine feste Tabellenliste im Export: Eine neue Tabelle würde unbemerkt fehlen.
- Eine Kartensignatur je Assistenz: Es bliebe offen, wem ein fremder Schlüssel
  gehört.

## Folgen

Die Werte stehen in `app/peers/exchange.py`, `app/peers/planning.py`,
`app/peers/reveal.py`, `app/core/aggregate.py` und `app/core/delegation.py`.
Ändern lassen sie sich nur mit neuer Entscheidung.
