---
adr: 0056
title: Nutzungsauswertung nur in Summen ab fünf Personen
status: Proposed
date: 2026-11-23
tags:
  - daten
  - sicherheit
requirements: [DS-06, AR-10, OP-07]
supersedes: null
superseded_by: null
---

# 0056. Nutzungsauswertung nur in Summen ab fünf Personen

## Kontext

Die Organisation will wissen, wie stark Assistant genutzt wird; der
Betriebsrat muss sicher sein, dass daraus kein Bild einzelner Beschäftigter
entsteht (§ 87 Abs. 1 Nr. 6 BetrVG). Verlangt sind Summen je Zeitraum und
Funktion (Gespräche, Werkzeugaufrufe je Katalogeintrag, Erinnerungen), keine
Zeile je Person, eine Ablehnung bei weniger als fünf Personen, keine
Personenkennung in Messwerten und ein Sicherheitsprotokoll getrennt von der
Auswertung (ASS-37-A1 bis A5). Zellen mit weniger als fünf verschiedenen
Personen stehen als „< 5“ da und werden ergänzend unterdrückt, wenn die
Differenz zweier Zellen eine solche Zelle ergäbe (GV-28).

Bisher gab es nur den Zähler `assist.tool_usage` je Person für die
Tagesgrenze und die eigene Einsicht; er ist über keine Verwaltungsoperation
abrufbar und bleibt so.

## Entscheidung

1. **Zählen beim Abschluss eines Schritts.** Code zählt, nicht das Modell:
   assist-core einen beantworteten Gesprächsschritt der Person
   (`conversations`), assist-gate einen erfolgreichen Werkzeugaufruf je
   Katalogeintrag `<server>/<tool>` (`tool_calls`), assist-api eine
   gespeicherte Erinnerung (`reminders`). Die Menge der Funktionen ist
   geschlossen; die Datenbank prüft sie mit.
2. **Zeile ohne Person.** `assist.usage_daily` (Migration 0032) hält Tag
   (UTC), Funktion, Eintrag, Zahl der Aufrufe und Zahl verschiedener
   Personen. Damit eine Person je Zeile einmal zählt, hält
   `assist.usage_seen` einen SHA-256-Wert aus Tag, Funktion, Eintrag und
   Person für den laufenden und den vorigen Tag; ältere Werte löscht
   dieselbe Anweisung, die zählt. Zählen und Merken sind eine Anweisung,
   Zeile und Personenzahl bleiben gleich.
3. **Bericht.** `GET /api/v1/usage` (Rolle `assist-admin`, Befehl
   `assist usage show`) mit `from`, `to` (höchstens 366 Tage), `per`
   (`day`, `month`), `function` und bei `tool_calls` `item`.
   Jeder andere Parameter, auch ein doppelter, wird abgelehnt. Die Antwort
   nennt je Zeile Zeitraum, Funktion, Eintrag und Summe, nie die
   Personenzahl.
4. **Mindestgruppe.** Ein Tag unter fünf Personen lautet `"< 5"`; das
   entscheidet allein dieser Tag, kein anderer. Ein einmal gezeigter Tag
   wird so später nie verborgen. Ein Monat, in dem mindestens ein Tag
   derselben Funktion und desselben Eintrags verborgen ist, lautet ganz
   `"< 5"`: Seine Summe minus die sichtbaren Tage ergäbe sonst die Zahl der
   verborgenen Tage, eines einzelnen oder mehrerer zusammen, und auch
   mehrere verborgene Tage zusammen können von weniger als fünf Personen
   stammen. Sind alle Tage sichtbar, sagt die Summe nichts über ihre Tage
   hinaus. Ein Filter
   (`function`, `item`), dessen Personenzahl unter fünf liegt, wird ganz mit
   `ASSIST-USAGE-TOO-FEW` „Zu wenige Personen für eine Auswertung.“
   abgelehnt.
5. **Nur abgeschlossene Zeiträume.** Der Bericht liest nur Tage bis
   gestern und Monate, die zu Ende sind, gemessen am UTC-Datum des Servers.
   Ohne `to` endet er dort; ein `to`, das in den laufenden Tag (`per=day`)
   oder den laufenden Monat (`per=month`) reicht, wird mit
   `ASSIST-API-INVALID` abgelehnt. Die Antwort nennt den letzten
   abgeschlossenen Tag als `closed_until`. Grund: Ein offener Zeitraum
   ändert sich beim Lesen. Wer den laufenden Tag wiederholt abfragt, sieht
   jeden einzelnen Aufruf; zwei Lesungen des laufenden Monats ergeben als
   Differenz den Wert eines verborgenen Tages. Ein abgeschlossener Tag ändert
   sich nicht mehr, und ob er oder sein Monat verborgen ist, hängt nur von
   Werten ab, die bei der ersten möglichen Lesung schon feststehen: beim Tag
   von ihm selbst, beim Monat von seinen Tagen, die bei dessen Ende alle
   abgeschlossen sind. Daher gibt auch keine Reihe von Lesungen über die Zeit
   einen verborgenen Wert preis (GV-28, ASS-37). Eine frühere Fassung verbarg
   statt des Monats den kleinsten sichtbaren Tag; der konnte aber schon
   gelesen sein, bevor der verborgene Tag entstand, und der Monat ergab dann
   den verborgenen Wert.
6. **Messwerte und Protokolle.** Die Metriken nehmen weiter nur
   Begründungscodes als Merkmal (OP-07). Der Zähler protokolliert bei einem
   Fehler nur die Funktion; der Schritt der Person bleibt gültig.
7. **Sicherheitsprotokoll getrennt.** Not-Aus, abgewiesene Zugriffe und
   Schreibvorgänge gehen als `papaia.audit/1` an `papaia-audit` und sind dort
   mit dessen Prüfrolle lesbar. Assistant hat keine Route, die das Protokoll
   liest; das Lesen der Summen schreibt keine Zeile.

## Folgen

- Die Auswertung nach Gruppen der Organisation (Gruppenverzeichnis der
  Plattform) fehlt: Das Modul kennt die Gruppen einer Person nicht, weder
  aus dem Token noch aus dem Kanal. Sie braucht eine Zuordnung zur Gruppe
  beim Zählen und folgt in einem eigenen Ticket; die Regel der Mindestgruppe
  gilt dann je Gruppe und Zelle unverändert. Bis dahin ist „Gruppe“ die
  Personenmenge eines Filters auf Funktion oder Katalogeintrag.
- Der Hashwert in `assist.usage_seen` ist ein Pseudonym: Wer die Datenbank
  liest und Kennungen kennt, kann ihn für zwei Tage nachrechnen. Er steht als
  Restweg im Betriebshandbuch und ist als Restrisiko angenommen: Der
  Zähler `assist.tool_usage` je Person liegt ohnehin in derselben Datenbank.
  Ein Schlüssel je Installation (HMAC mit einem Schlüssel außerhalb der
  Datenbank) würde das verhindern, braucht aber ein neues Geheimnis in drei
  Diensten; er bleibt als Option für den Plan.
- Die Zahlen von heute und vom laufenden Monat sind erst am Folgetag
  beziehungsweise im Folgemonat lesbar.
- In einer kleinen Installation ist der Monat oft verborgen, sobald an
  einem einzigen Tag weniger als fünf Personen eine Funktion nutzen. Das ist
  gewollt: Die sichtbaren Tageswerte bleiben lesbar, nur die Monatssumme
  fehlt.
- Zeilen verschiedener Funktionen oder Einträge werden nicht zu einer Summe
  zusammengefasst; eine Differenz über Funktionen hinweg gibt es daher
  nicht.
- Die Seite „Verwaltung › Nutzung“ ist nicht Teil dieser Entscheidung; sie
  liest dieselbe Operation.

## Verworfene Alternativen

- **Summen beim Lesen aus den Tabellen je Person bilden.** Die Route der
  Verwaltung bräuchte Lesezugriff auf Tabellen mit Personenkennung; genau das
  soll sie nicht haben.
- **Personenzahl ohne Merkzeichen.** Ohne Merken lässt sich nicht sagen, ob
  ein Aufruf von einer neuen Person kommt; die Mindestgruppe wäre nur über
  die Zahl der Aufrufe prüfbar, und vier Personen mit vielen Aufrufen
  erschienen als große Gruppe.
- **Offene Zeiträume mit Mindestgruppe zeigen.** Jede einzelne Lesung hält
  die Regel ein, wiederholte Lesungen nicht (siehe Entscheidung 5).
- **Den kleinsten sichtbaren Tag mit verbergen statt des Monats.** Der Tag
  kann schon gelesen sein, bevor der verborgene Tag entsteht; die Lesung nach
  Monatsende ergäbe dann den verborgenen Wert als Differenz.
- **Tage eines Monats erst nach dessen Ende zeigen.** Schützt ebenso, nimmt
  aber die Tageswerte für bis zu einen Monat; der verborgene Monat kostet
  weniger.
- **Personenzahl in der Antwort.** Sie hilft beim Eingrenzen kleiner Zellen
  und wird für die Summen nicht gebraucht.
