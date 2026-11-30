---
adr: 0030
title: Natürliches Gespräch beim Start eines Ablaufs
status: Proposed
date: 2026-11-19
tags:
  - flow
  - leser
  - freigabe
requirements: [FA-61, SE-22, SE-24, AR-04, NF-02]
supersedes: null
superseded_by: null
---

# 0030. Natürliches Gespräch beim Start eines Ablaufs

## Kontext

ADR 0029 fragte jedes Pflichtfeld einzeln ab, verglich Sätze wörtlich und
startete nur auf „ja <Code>“. Die Produktverantwortung will, dass die Assistenz
dabei „nicht so komisch an einem Ablauf hängt, sondern möglichst natürlich
bleibt“ (Vorgabe vom 19.11.2026). Im Einzelnen störte:

- „Löse eine Bestellung aus“ traf den Beispielsatz „Bestellung auslösen“ nicht.
- „Neue Bestellung: 5 Toner“ führte trotzdem zu zwei Rückfragen.
- Eine Zwischenfrage wurde als Wert genommen.
- Der vierstellige Code musste abgetippt werden.

Diese Entscheidung ändert die Punkte 4 und 6 aus ADR 0029. Alle anderen Punkte
gelten weiter.

## Entscheidung

1. **Der Leser zeigt auf Werte, der Planer bleibt draußen.** `assist-reader`
   bekommt die offenen Felder (Name, Beschriftung, Art) und die Nachricht der
   Person als Daten und nennt, welcher Teil der Nachricht zu welchem Feld
   gehört (Aufgabe `fill_fields`). Der Leser hat keine Werkzeuge und sieht
   seine Eingabe als Daten (AR-04). Die Worte, die den Ablauf benannt haben,
   werden vorher entfernt. Titel, Beschreibung und Beispielsätze gehen an kein
   Modell; der Planer sieht weiterhin nichts vom Autor.
2. **Nur was dasteht und passt.** Code übernimmt einen Vorschlag des Lesers
   nur, wenn das Feld offen ist, der Wert zum Feld passt und wörtlich in der
   Nachricht der Person steht (Zahlen als Zahl). Ja/Nein-Felder liest der
   Leser nicht. Der Leser kann so nichts hinzufügen, höchstens falsch
   zuordnen; das zeigt die Karte.
3. **Gemeinsam fragen.** Fehlen mehrere Pflichtfelder, fragt die Assistenz sie
   in einem Satz. Findet der Leser in der Antwort nichts oder antwortet er
   nicht, fragt sie das erste Feld allein; ohne Leser bleibt es bei einem Feld
   je Frage (NF-02).
4. **Getrennte Verben.** Ein Wort eines Beispielsatzes gilt auch als genannt,
   wenn seine Vorsilbe (ab, an, auf, aus, bei, ein, los, mit, nach, vor, weg,
   zu) und sein Rest getrennt in der Nachricht stehen.
5. **Das Gespräch geht weiter.** Eine Frage (Satz mit Fragezeichen) während
   der Abfrage und jede andere Nachricht an der Karte beantwortet der Planer;
   die Assistenz sagt vorher in einem festen Satz, worauf der Start wartet.
   Nennt die Person einen anderen Ablauf, ersetzt er die offene Anfrage.
6. **Ein Ja statt eines Codes.** Gestartet wird auf ein Ja aus einer festen
   Liste, wenn es die unmittelbare Antwort auf die Karte ist. Kam dazwischen
   eine andere Nachricht, könnte das Ja deren Antwort meinen: Dann zeigt die
   Assistenz die Karte erneut und startet erst auf das nächste Ja. Die Karte
   bleibt an Ablauf, Fingerabdruck, Werte und Schlüssel gebunden, gilt zehn
   Minuten und bestätigt einmal; der Notstopp gilt weiter.
7. **Ändern an der Karte.** „Menge: 6“ ändert den Wert des so beschrifteten
   Feldes und erzeugt eine neue Karte mit neuer Bindung. Passt der Wert nicht,
   kommt die Karte unverändert wieder.

## Begründung

- Der Code band das Ja an die Karte. Dieselbe Bindung leistet die Regel „Ja
  nur als unmittelbare Antwort“; im Direktgespräch schreibt nur die Person.
  Gegen jemanden mit Zugriff auf ihr Konto half auch der Code nicht, denn er
  stand in der Karte.
- Der Leser ist der Dienst, der Text ohne Werkzeuge in ein Schema liest.
  Beschriftungen des Autors sind dort Daten wie eine fremde E-Mail.
- Die Prüfung „steht wörtlich in der Nachricht“ macht die Karte zur Abschrift
  dessen, was die Person schrieb.

## Verworfen

- **Planer füllt die Felder:** Text des Autors käme zum Modell mit Werkzeugen.
- **Code behalten:** Abtippen ohne Gewinn im Direktgespräch.
- **Zwischenfragen als Abbruch:** Die Person müsste von vorn beginnen.
- **Freie Bestätigung („klar, mach“):** Ohne feste Liste entscheidet ein
  Modell über den Start.

## Folgen

- Mit Leser kostet ein Start bis zu zwei Modellaufrufe; ohne Leser keinen.
- Eine Aussage ohne Fragezeichen während der Abfrage eines Textfeldes gilt
  als Wert. Die Karte zeigt ihn; „nein“ oder „Feld: Wert“ korrigiert.
- Nicht gebaut: Werte für freiwillige Felder erfragen, Ja/Nein-Felder aus dem
  Satz lesen.

## Nachweis

`tests/guarantee/test_workflow_start.py` (26 Fälle), gegen Nachbauten von
Flow und des Lesers geprüft, nicht am lebenden System.
