---
adr: 0057
title: Hinweis auf Zurückgehaltenes und Aufholen mit Beleg je Aussage
status: Proposed
date: 2026-11-23
tags:
  - zielgruppe
  - daten
  - modell
requirements: [SE-10, SE-12, AR-04, AR-10, FA-05, FA-11, DS-03]
supersedes: null
superseded_by: null
---

# 0057. Hinweis auf Zurückgehaltenes und Aufholen mit Beleg je Aussage

## Kontext

In Gruppenräumen (ADR 0054) lässt die Pforte Treffer weg, die nicht alle
Mitglieder sehen dürfen, und meldet das als `withheld` mit dem Ergebnis. Die
fragende Person soll davon erfahren, ohne dass andere Mitglieder etwas über
Titel, Anzahl oder Inhalt lernen (ASS-24, KE-17, ISB-B04; Pflichtenheft
F-ASS-20). Wer eine Weile nicht im Raum war, soll mit „Was habe ich
verpasst?“ eine Zusammenfassung erhalten, deren Aussagen je auf Nachrichten
des Raums verweisen (ASS-25; F-ASS-22).

## Entscheidung

1. **Eigener Teil der Antwort.** Hat eine Lese-Operation eines Zuges in einem
   Gruppenraum Treffer weggelassen und bleibt die Antwort im Raum, sendet
   assist-core nach der Antwort einen weiteren Teil `withheld` mit dem festen
   Satz. Die Antwort selbst ist mit und ohne Weggelassenes zeichengleich. Geht
   die Antwort ins Direktgespräch, entfällt der Hinweis.
   **Geltungsbereich:** Den Teil erhält nur ein Raum, dessen Kanal ihn allein
   der fragenden Person zeigt, das sind die Web-Gruppenräume von assist-api
   (Instanz `web`, Raum `room:<id>`). Gruppenräume einer Chat-Brücke (etwa
   Matrix `!…`) erhalten keinen Hinweis: Die Brücke stellt jeden Teil in den
   gemeinsamen Raum, die anderen Mitglieder erführen sonst, dass etwas
   zurückgehalten wurde (ASS-24-A1, A2, A4). Ihre gesendeten Teile sind mit und
   ohne Weggelassenes gleich; die fragende Person kann dort die Frage im
   Direktgespräch neu stellen.
2. **Nur für die fragende Person.** assist-api behält den Teil nur, wenn eine
   Antwort derselben Runde für dieselben Mitglieder geblieben ist, und nur als
   Zeile in `assist.room_notices` (Migration 0033): Antwortzeile, Fragezeile,
   Person, Zeit, kein Text. Die Zeilenregel zeigt sie nur der Person selbst,
   solange sie Mitglied ist. Die Raumzeile, der Verlauf anderer, der Export,
   die Modellanfragen und das Aufholen bleiben unberührt. Der Text des Kerns
   wird verworfen; die Seite zeigt den festen Satz mit Schloss aus dem
   Kit-Symbolsatz, „Nur für Sie sichtbar“ und
   „Vollständige Antwort nur für mich anzeigen“.
3. **Vollständige Antwort.** Die Schaltfläche schreibt „Frage aus dem Raum
   <Raumname>: <Frage>“ in das Gespräch der Person und schickt sie als
   Direktnachricht an den Kern; er antwortet neu mit den Rechten der Person
   allein. Nichts wird aus dem Raum kopiert, im Raum erscheint nichts. Das
   Gesprächsfenster zeigt „Zurück zu <Raumname>“ zur Stelle der Frage. Wer
   keinen Hinweis zu dieser Antwort hat, erhält die 404 eines unbekannten
   Raums.
4. **Lesestand.** `assist.room_reads` hält je Person und Raum `seen` (bis wohin
   gelesen) und `since` (wo der vorige Besuch endete). Ein Seitenaufruf setzt
   `since` auf das alte `seen`; das Nachladen der Zeilen rückt `seen` vor. Beide
   Tabellen gehen mit der Mitgliedschaft, der Antwortzeile und dem Raum.
5. **Aufholen.** assist-api wählt die Zeilen nach `since` und nach dem Beitritt,
   menschliche Zeilen und Antworten, deren Stempel die Person umfasst,
   höchstens die letzten 200. Es schickt sie signiert wie ein Ereignis an
   `POST /room/catch-up` des Kerns; der Kern hält den Modellschlüssel und
   fragt den strukturierten Alias mit dem Schema
   `{aussagen: [{text ≤ 300, belege: [message_id] (1…5)}]}` (≤ 8). Die Zeilen
   sind Daten, keine Anweisungen. assist-api verwirft jede Aussage ohne Beleg
   oder mit einem Beleg außerhalb der gesendeten Zeilen. Die Zusammenfassung
   wird nur der Person angezeigt und nirgends gespeichert; jeder Beleg ist ein
   Verweis „Zur Nachricht“ auf `/rooms/<id>#m-<seq>`. Erst nach einer
   brauchbaren Antwort rückt der Lesestand vor; sonst steht der feste Text,
   dass das Modell nicht erreichbar ist.
6. **Protokoll.** Hinweis (`room_withheld_notice`), vollständige Antwort
   (`room_private_answer`) und Aufholen (`room_catch_up`) ergeben je eine
   Zeile `papaia.audit/1` für die handelnde Person mit Raumkennung, ohne
   Titel, Inhalt oder Mitgliedsnamen.

## Folgen

- **Positiv**: Die Raumzeile verrät weder über ihren Text noch über ihre
  Metadaten, ob etwas weggelassen wurde; die Pforte gibt keine Anzahl weiter.
- **Positiv**: assist-api erhält keinen Modellschlüssel; das Modell bleibt
  beim Kern.
- **Negativ**: Ein Hinweis, der vor seiner Antwort eintrifft, entfällt; der
  Kern sendet die Teile eines Zuges der Reihe nach.
- **Negativ**: In Gruppenräumen einer Chat-Brücke erfährt die fragende Person
  nicht, dass etwas weggelassen wurde.
- **Neutral**: Die Schaltfläche „Vollständige Antwort nur für mich anzeigen“
  trägt einen Schlüssel je Darstellung; ein doppeltes Absenden oder Neuladen
  schreibt die Frage nur einmal ins Gespräch. „Was habe ich verpasst?“ ist je
  Person und Raum auf fünf Modellanfragen in zehn Minuten begrenzt
  (`ASSIST-ROOM-CATCHUP-BUSY`), weil ein ausgefallenes Modell den Lesestand
  nicht verschiebt.
- **Neutral**: Der Eintrag in Me „Aktivität“ folgt aus der Protokollzeile der
  Plattform; einen eigenen Aktivitätseintrag schreibt Assist nicht.

## Verworfene Alternativen

- **Hinweis als Raumzeile mit Stempel nur der fragenden Person** — die Zeile
  stünde in der Tabelle aller Mitglieder und rückte die Nummern der folgenden
  Zeilen.
- **Modellschlüssel für assist-api** — erweitert das Recht des Dienstes, der
  die Seiten ausliefert.

## Verweise

- ADR 0020, 0036, 0040, 0054.
- Nachweis: `tests/guarantee/test_room_withheld_turn.py`,
  `tests/unit/test_room_withheld_catch_up.py`, `tests/unit/test_core_catch_up.py`,
  `tests/api/test_room_withheld.py`, `tests/live/test_rooms_live.py`.
