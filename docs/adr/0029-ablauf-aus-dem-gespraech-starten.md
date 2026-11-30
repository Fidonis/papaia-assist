---
adr: 0029
title: Einen Ablauf aus dem Gespräch starten
status: Proposed
date: 2026-11-19
tags:
  - flow
  - pforte
  - freigabe
requirements: [FA-61, SE-03, SE-06, SE-10, SE-21, SE-22, SE-24, AR-04, AR-08, FA-06, FA-73]
supersedes: null
superseded_by: null
---

# 0029. Einen Ablauf aus dem Gespräch starten

## Kontext

Die Produktverantwortung will Sätze wie „Fido, löse eine neue Bestellung aus“:
Die Assistenz erkennt, dass es dafür einen Ablauf in Flow gibt, und startet ihn
(Vorgabe vom 19.11.2026). Bisher rief Assist Flow nie auf. Vorhanden waren nur
der Katalog eigener Abläufe und die Pforte als Aktionsanbieter für Flow, beide
hinter `ASSIST_FLOW_PROVIDER`.

Flow listet aktive Abläufe mit Chat-Auslöser (`mcp@1`) je Aufrufer, wenn dieser
sie sehen und starten darf (`GET /api/v1/exposed/workflows`, Flow ADR 0092),
und startet einen Lauf mit dem Token der Person (`POST /api/v1/runs`). Vier
Fachsichten (Flow, Assist, Kern, Sicherheit) haben den Entwurf geprüft; ihre
Pflichtregeln stehen unter „Entscheidung“.

## Entscheidung

1. *(geändert durch ADR 0059)* **Flow ist die einzige Quelle.** Welche Abläufe es gibt und wer sie starten
   darf, sagt Flow, gefragt mit dem Token der Person. Assist führt keinen
   Katalog und keine Stichwörter. Die Sätze, auf die ein Ablauf passt, stehen
   als `examples` am Auslöser in Flow (Flow ADR 0112, allgemein für jeden
   Chat-Client, kein Bezug auf Assist).
2. *(geändert durch ADR 0059)* **Die Organisation gibt jeden Ablauf frei.** Auf der Seite „Abläufe“
   (nur Rolle `assist-admin`) gibt die Administration einen Ablauf frei. Assist
   merkt sich nur Name und Fingerabdruck (Name, Titel, Eingabeschema,
   Beispielsätze, Digest der Freigabe in Flow). Ändert sich der Ablauf, fällt
   er heraus, bis er erneut freigegeben ist. Freigabe und Rücknahme stehen in
   der Governance-Kette.
3. **Eigene Aktionsart `workflow.start`** in der Wirkklasse „wirkt auf Dritte“.
   Die Klasse erlaubt höchstens Stufe 3: Jeder Start braucht eine Bestätigung.
   Mit `ASSIST_FLOW_URL` und der Pforte öffnet die Organisation genau diese
   Aktionsart bis Stufe 3; alle anderen Aktionen der Klasse behalten ihre
   Obergrenze. Unter Stufe 3 nennt Assist den Ablauf nur.
4. *(geändert durch ADR 0030)* **Kein Modell im Ablauf des Starts.** Vor dem Planer vergleicht Code die
   Nachricht mit den Beispielsätzen (jedes Wort eines Satzes muss vorkommen),
   fragt die Pflichtfelder einzeln mit festen Texten ab und prüft jeden Wert
   gegen das Feld. Titel, Feldnamen und Beispielsätze sind Text des Autors: Sie
   werden von Verweisen und Auszeichnung befreit, der Person in festen Sätzen
   gezeigt und nie einem Modell gegeben.
5. **Nur einfache Eingaben.** Angeboten werden Abläufe mit höchstens zwölf
   flachen Feldern aus Text, Zahl, Ja/Nein oder Auswahl.
6. *(geändert durch ADR 0030)* **Karte mit Code.** Vor dem Start zeigt Assist Ablauf und Werte und nennt
   einen vierstelligen Code. Gestartet wird nur auf „ja <Code>“. Die Karte ist
   an Ablauf, Fingerabdruck, Werte und Idempotenz-Schlüssel gebunden, gilt
   zehn Minuten und endet nach drei falschen Codes. Ein Notstopp zwischen
   Karte und Bestätigung gilt.
7. **Nur die Person, nur im Direktgespräch.** In einem Gruppenraum findet
   keine Suche statt; der Raum erfährt keinen Ablaufnamen.
8. **Start in der Pforte mit dem Token der Person.** `assist-gate` tauscht die
   Freigabe der Person (ADR 0027) in ein Token für Flow und ruft Flow selbst.
   Vor dem Start prüft die Pforte erneut Freigabe, Fingerabdruck und die Werte
   gegen das Schema. `assist-core` erhält nur die Angebote und die Lauf-ID. Ein
   Dienstkonto startet nie.
9. **Ein Auftrag, ein Lauf.** Der Idempotenz-Schlüssel entsteht aus Assistenz,
   Raum, Nachricht und Ablauf.
10. **Ohne Person startet nichts.** Eingehende Post löst keinen Start aus; ein
    unbeaufsichtigtes Postfach ist Sache eines Mail-Auslösers in Flow.

## Folgen

- **Positiv**: Rechte, Freigabestand und Rücknahme kommen live aus Flow. Der
  Start ist ohne Modell nachvollziehbar und in den Angriffstests abgedeckt.
- **Negativ**:
  - Der Vergleich ist wörtlich. „Löse eine Bestellung aus“ trifft den Satz
    „Bestellung auslösen“ nicht; der Autor muss die Sätze so schreiben, wie
    Menschen sie sagen.
  - Werte werden einzeln erfragt, nicht aus dem ersten Satz gelesen.
  - Optionale Felder lassen sich noch nicht füllen.
  - Die Administration sieht nur Abläufe, die sie selbst starten darf.
  - Die Karte zeigt nicht, welche Schritte unter einer Dienst-Identität
    laufen; Flows Liste liefert die Abschnitte nicht.
  - Zwischen der Prüfung des Fingerabdrucks und dem Start kann Flow eine neue
    Freigabe aktivieren; der Start nimmt den Digest noch nicht entgegen.
- **Stand der Prüfung**: Start, Liste und Freigabe gegen Nachbauten von Flow
  und des Anmeldedienstes geprüft, nicht am lebenden System. Am lebenden
  Keycloak geprüft ist nur der Tausch der Freigabe in ein Token für die
  Zielgruppe `flow` (`docs/m6/raw/flow-exchange-live.txt`). Den Anspruch
  `person_id`, den Flow liest, richtet Flows eigene Realm-Einrichtung ein; das
  ist ungeprüft.

## Verworfene Alternativen

- **Stichwörter und Zuordnung in Assist pflegen** — zweite Liste, die bei
  jeder Umbenennung veraltet und eigene Rechte bräuchte.
- **Katalog im Wissensverzeichnis oder im Manager** — Flow ADR 0070 hat
  Einträge je Ablauf dort verworfen; der Manager hat keine Moduleinstellungen.
- **Der Planer wählt den Ablauf und füllt die Felder** — ein kleines lokales
  Modell erfindet Werte; Text des Autors käme in die Anweisungsposition.
- **Start ohne Bestätigung für freigegebene Abläufe** — widerspricht der
  Klassenobergrenze und der Zwei-von-drei-Regel.
