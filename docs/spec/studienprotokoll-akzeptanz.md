# Studienprotokoll: Akzeptanz durch die Nutzenden

**Vorgabe der Produktverantwortung (17.11.2026):** Mindestens 97 % der Nutzenden
sind von der Assistenz überzeugt.

**Stand: Entwurf, nicht durchgeführt.** Die Messung braucht echte Testpersonen und
kann nur die Produktverantwortung veranlassen. Bis dahin gibt es keinen Wert.
Vorher lässt sich nur prüfen, was ohne Menschen geht: aufgabenbasierte
Durchläufe mit Skript, Barrierefreiheit (NF-11), Verständlichkeit der Texte.

## 1. Was „überzeugt“ heißt (Vorschlag, von der Produktverantwortung festzulegen)

Eine Testperson zählt als überzeugt, wenn alle drei Bedingungen erfüllt sind:

1. **Weiter nutzen:** Am Ende antwortet sie auf „Möchten Sie die Assistenz nach der
   Testphase weiter nutzen?“ mit „ja“. Diese binäre Frage ist das
   Hauptkriterium.
2. **Aufgaben geschafft:** Sie hat mindestens 4 von 5 Kernaufgaben (Abschnitt 3)
   ohne Hilfe erledigt.
3. **Vertrauen:** Sie stimmt der Aussage „Ich verstehe, was die Assistenz in meinem
   Namen tut, und kann es jederzeit stoppen“ zu, mit 4 oder 5 auf einer
   Skala von 1 bis 5.

Zusätzlich wird erhoben, aber nicht bewertet: System Usability Scale, freie
Antworten, Zeit je Aufgabe.

## 2. Wie viele Personen nötig sind

Gemeint ist ein Beleg mit 95 % Konfidenz, dass der Anteil der Überzeugten
mindestens 97 % beträgt. Grundlage ist ein exakter Binomialtest gegen p = 0,97,
einseitig.

| Nicht überzeugte Personen | Nötige Stichprobe |
| --- | --- |
| 0 | 99 |
| 1 | 157 |
| 2 | 208 |
| 3 | 257 |

Was eine kleinere Studie belegt, wenn alle überzeugt sind (untere 95-%-Grenze):

| Stichprobe | Beleg |
| --- | --- |
| 20 | mindestens 86 % |
| 30 | mindestens 90 % |
| 50 | mindestens 94 % |
| 99 | mindestens 97 % |

**Folgerung:**

- Die Vorgabe lässt sich erst ab etwa 100 Personen belegen, und dann nur, wenn
  keine einzige widerspricht.
- Eine Pilotstudie mit 20 bis 30 Personen zeigt, ob die Vorgabe realistisch ist,
  belegt sie aber nicht.
- Die Produktverantwortung entscheidet: die Stichprobe passend wählen oder die
  Vorgabe als Zielwert statt als Abnahmekriterium führen.

## 3. Kernaufgaben

Im eigenen Postfach und Kalender der Testperson, Testdaten oder anonymisiert:

1. Die Assistenz im Chat fragen, was heute ansteht, und eine brauchbare Antwort
   erhalten.
2. Ungelesene Post zusammenfassen lassen und eine Mail als erledigt markieren
   lassen.
3. Einen Antwortentwurf erstellen lassen, ihn prüfen und selbst senden.
4. In den Einstellungen eine Stufe ändern und erklären können, was die Änderung
   bewirkt.
5. In der Transparenzseite eine Vollmacht widerrufen und sehen, was die Assistenz
   sich gemerkt hat.

## 4. Ablauf

- **Stufen:**
  1. Pilot mit 20 bis 30 Personen.
  2. Hauptstudie mit der Stichprobe aus Abschnitt 2.
- **Dauer:** je Person eine geführte Sitzung (60 Minuten) und zwei Wochen Nutzung im
  Alltag.
- **Auswahl:** Mischung aus Rollen (Sachbearbeitung, Leitung, Assistenz der
  Geschäftsführung), Alter und Technikerfahrung. Darunter Personen, die mit
  Hilfstechnik arbeiten (NF-11).
- **Durchführung:** Dritte, nicht das Entwicklungsteam. So wird die Bewertung nicht
  durch Erwartungen verzerrt.

## 5. Datenschutz

- Teilnahme freiwillig, schriftliche Einwilligung nach DSGVO Art. 6 Abs. 1 lit. a.
- Widerruf jederzeit.
- Antworten pseudonym erhoben; die Zuordnung liegt nur bei der durchführenden
  Stelle.
- Keine Inhalte aus Postfächern in den Studiendaten, nur Aufgabenerfolg, Zeiten
  und Antworten.
- Löschung der Studiendaten nach Abschluss des Berichts.

## 6. Abbruchkriterien

Die Studie wird angehalten, wenn:

- die Assistenz einer Testperson Daten zeigt, die nicht für sie bestimmt sind;
- die Assistenz ohne Freigabe nach außen wirkt.

Jeder solche Fall wird als Sicherheitsvorfall behandelt (`docs/cra/reporting.md`).
