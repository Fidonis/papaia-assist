---
adr: 0032
title: Werkzeugserver der Plattform für die Assistenz
status: Proposed
date: 2026-11-20
tags:
  - werkzeuge
  - pforte
  - freigabe
requirements: [AR-05, AR-04, AR-09, AR-13, SE-02, SE-04, SE-21, FA-40, FA-77]
supersedes: null
superseded_by: null
---

# 0032. Werkzeugserver der Plattform für die Assistenz

## Kontext

Die Fidonis AI Plattform bindet Werkzeugserver an (Wissensablage, Dokumente,
Wiki, Wissenslandkarte, Abläufe; über Erweiterungen auch Warenwirtschaft und
anderes). Sie sprechen das Model Context Protocol über HTTP und nehmen das
Token der Person für ihre eigene Zielgruppe an. Die Assistenz kannte bisher nur
ihre sechs eigenen Werkzeuge für Postfach und Kalender.

Die Produktverantwortung will, dass jeder dieser Server in der Assistenz eine
Rolle spielen kann, „wenn dafür freigegeben, entweder auf Organisationsebene
oder eben auf Einzelpersonenebene“.

Die Plattform hat kein gemeinsames Verzeichnis dieser Server und keine
Freigabe je Person: Die Liste steht in der Konfiguration des Chat-Clients, und
jedes Token dieses Clients trägt die Zielgruppen aller Server.

## Entscheidung

1. **Verzeichnis in der Installation.** `ASSIST_TOOL_SERVERS_FILE` nennt die
   Server: Name, Titel, Adresse, Zielgruppe, Datenklasse, Zertifikatsstelle.
   Zur Laufzeit kommt nichts hinzu (AR-13). Eine Datei, die nicht passt, hält
   den Start an. Ohne TLS nur mit Entwicklungsschalter. Ein Server ohne
   Zielgruppe wird nicht angeschlossen: Ohne Token der Person gibt es keinen
   Aufruf.
2. **Freigabe je Werkzeug, mit Fingerabdruck.** Die Administration gibt
   einzelne Werkzeuge frei, „für alle“ oder „auf Anfrage“. Die Freigabe hält
   den Fingerabdruck über Name, Titel, Beschreibung, Schemata und die Hinweise
   des Servers. Weicht ein Werkzeug davon ab, wird es nicht angeboten und nicht
   aufgerufen, bis es neu freigegeben ist. Vor jedem Aufruf listet die Pforte
   die Werkzeuge erneut.
3. **Auf Anfrage heißt je Person.** Die Person fragt auf ihrer Seite an, die
   Administration erlaubt oder lehnt ab und kann zurücknehmen. Jede Person
   kann einen Server für ihre Assistenz ausschalten.
4. **Nur lesende Werkzeuge.** Freigegeben wird nur, was die Administration als
   lesend bestätigt. Der Hinweis des Servers wird angezeigt, entscheidet aber
   nicht. Was etwas ändert, läuft wie bisher als freigegebener Ablauf in Flow
   (AR-09, ADR 0029); Flow hat dafür eigene Schritte mit Vier-Augen-Freigabe.
5. **Token der Person, eine Zielgruppe.** Die Pforte tauscht die Freigabe der
   Person (ADR 0027) je Aufruf gegen ein Token für genau diesen Server. Kein
   Dienstkonto, kein Token verlässt die Pforte. Die Assistenz sieht dadurch
   nie mehr als die Person im Zielsystem.
6. **Ergebnis ist Fremdinhalt.** Der Text eines Ergebnisses geht an den Leser
   (Aufgabe `tool_result`) und erreicht den Planer nur als Auszug mit höchstens
   zehn kurzen Aussagen. Bilder, Verweise und Dateien entfallen. Nach einem
   solchen Lesen wird ein Antwortentwurf nur vorgeschlagen (ADR 0018).
7. **Name mit Server.** Ein Werkzeug heißt für den Planer
   `<server>__<werkzeug>`. Servernamen, die wie eigene Werkzeuge der Assistenz
   beginnen, sind gesperrt.
8. **Grenzen.** Antwort des Servers höchstens 256 kB, Text an den Leser
   höchstens 6000 Zeichen (gekürzt wird gekennzeichnet), 20 Sekunden je
   Anfrage, 200 Aufrufe je Person und Tag (einstellbar), drei Aufrufe je Zug
   wie bisher. Umleitungen werden nicht verfolgt. Eine Werkzeugliste in
   mehreren Seiten wird ganz abgewiesen.
9. **Datenklasse.** Liegt die Klasse des Servers über der des Raums, wird der
   Server nicht gefragt. In Gruppenräumen geht der Inhalt wie bei Mails nur in
   den Direktraum.
10. **Protokoll ohne Inhalt.** Freigabe, Rücknahme, Entscheidung je Person und
    ein als geändert erkanntes Werkzeug stehen in der Governance-Kette. Aufrufe
    werden je Person, Tag, Werkzeug und Ergebnis nur gezählt. Die Person sieht
    das Lesen auf der Seite Transparenz. Einzelne Aufrufe, Argumente und
    Ergebnisse werden nicht gespeichert.
11. **Seiten.** „Fähigkeiten“ zeigt jeder Person, was ihre Assistenz für sie
    kann: Postfach und Kalender, startbare Abläufe mit Beispielsätzen,
    freigegebene Systeme. „Werkzeugserver“ ist die Seite der Administration.

## Begründung

- Der Fingerabdruck fängt den Fall ab, dass ein Server nach der Freigabe seine
  Beschreibung ändert und darüber Anweisungen einschleust.
- Die Einstufung „lesend“ darf nicht vom Server kommen: Ein falsch
  beschriebenes Werkzeug würde sonst ohne Bestätigung schreiben.
- Einzelne Aufrufe in der Kette wären eine Auswertung des Verhaltens einzelner
  Beschäftigter (Mitbestimmung). Die Zählung reicht für Grenze und Einsicht.
- Ein eigenes Verzeichnis ist nötig, solange die Plattform keines führt
  (Vorschlag `docs/upstream/papaia/0003`).

## Alternativen

- **Liste des Chat-Clients mitlesen.** Verworfen: fremde Konfiguration, ohne
  Datenklasse und ohne Freigabe.
- **Schreibende Werkzeuge mit Bestätigungskarte direkt aufrufen.** Verworfen:
  Wirkung auf andere entsteht nur als Lauf in Flow (AR-09).
- **Rohes Ergebnis an den Planer.** Verworfen: Fremdinhalt erreicht den Planer
  nur als Auszug (AR-04).
- **Freigabe je Server statt je Werkzeug.** Verworfen: Ein Server mischt
  lesende und schreibende Werkzeuge.
- **Jeden Aufruf in die Kette schreiben.** Verworfen, siehe Begründung.

## Konsequenzen

- Der Auszug verliert Einzelheiten langer Ergebnisse. Tabellen mit vielen
  Zeilen kommen nur in Teilen an.
- Der Fingerabdruck im Auftrag des Zugs stammt aus demselben Angebot wie das
  Werkzeug; geprüft wird die Abweichung in der Pforte, nicht im Kern.
- Server mit eigener Anmeldung je Person (das Wiki der Plattform) und Server
  ohne Anmeldung (Websuche) sind so nicht anschließbar.
- Die Zielgruppen der Server müssen am Client `assist-gate` als wählbarer
  Scope `aud-<zielgruppe>` liegen. Wer das Token für welche Zielgruppe bekommt,
  regelt der Anmeldedienst nicht je Person; das leistet die Freigabe hier.
- Keine Trennung der Verwaltungsrollen: Wer `assist-admin` hat, gibt frei und
  entscheidet Anfragen, auch die eigene.
- Keine eigene Anforderungsnummer; zugeordnet sind AR-05, FA-40, SE-21, FA-77.

## Nachweis

Gegen Nachbau geprüft, nicht am lebenden System:
`tests/unit/test_platform_tools.py`, `tests/unit/test_gate_tools.py`,
`tests/guarantee/test_platform_tools_turn.py`, `tests/api/test_tools_pages.py`,
`tests/unit/test_core_worker.py`.

## Nachtrag 2026-11-22: Verzeichnis aus dem Katalog der Plattform

Punkt 1 ist ersetzt (F-ASS-23, ASS-28): Die Plattform rendert ihren Katalog
`platform/services.json` und hängt ihn nur lesend ein. `assist-gate` liest ihn
mit dem Katalogleser des Kits (`ASSIST_PLATFORM_CATALOG`);
`ASSIST_TOOL_SERVERS_FILE` entfällt.

- Jeder Eintrag der Art `mcp`, dessen `identity` `person` enthält, ist ein
  Werkzeugserver. Der Name ist die Kennung des Eintrags mit `-` statt `.`.
  Ein Eintrag, dessen `azp` die Pforte nicht nennt, ein Name wie die eigenen
  Werkzeuge und doppelte Namen werden nicht angeschlossen.
- Werkzeuge sind die Operationen des Eintrags über `tools`. Titel, Wirkung
  und Datenklasse stammen aus dem Katalog; die Liste der Administration ruft
  den Server nicht auf (ASS-10).
- Der Fingerabdruck einer Freigabe ist der der Operation mit Adresse und
  Zielgruppe des Servers. Freigegeben wird nur, was der Katalog als lesend
  nennt und die Administration bestätigt. Bietet der Server andere Eingaben an
  als sein Eintrag, wird er nicht aufgerufen.
- Der Planer bekommt Titel und Eingaben aus dem Katalog, nicht die
  Beschreibung des Servers.
- „Für genannte Personen“: Die Administration kann eine Person auch ohne
  Anfrage nennen.
- Ablehnungen des Zielsystems (Fehlerklasse des Kits) werden auf Codes des
  Katalogs der Assistenz abgebildet; `forbidden_or_not_found` wird
  `ASSIST-TOOLS-DENIED`.
- Jede Änderung einer Freigabe schreibt zusätzlich eine Zeile
  `papaia.audit/1`.
- Kontext, Gruppenantworten und Entwürfe (ADR 0036) kann der Katalog noch
  nicht ausdrücken. Server aus dem Katalog nehmen sie nicht; der Weg für
  Entwürfe bleibt zu, bis der Katalog sie beschreibt.


## Nachtrag 2026-11-23: schreibende Funktionen

Punkt 4 gilt nur noch für Server ohne Katalogeintrag. Funktionen, die der
Katalog als schreibend erklärt oder ohne bekannte Wirkung führt, gibt die
Verwaltung einzeln frei; aufgerufen werden sie nur hinter einer Karte, die die
Person bestätigt (ADR 0055).

## Nachtrag 2026-11-24: fehlende Freigabe der Person

Zu Punkt 5: Fehlt die Freigabe der Person an der Pforte, fragt die Pforte keinen
Server, auch nicht mit einer anderen Identität. Die freigegebenen, unveränderten
Funktionen eines Katalogservers bekommt der Planer trotzdem, gekennzeichnet mit
`"grant": "missing"`. Nennt er eine davon, wird nichts aufgerufen; die Person
bekommt nach der Antwort einmal in ihrem Direktgespräch die Karte
`ASSIST-GRANT-TOOLS`, die die Seite „Vollmacht für Assistant“ und den Zweck
nennt, den sie dort ankreuzt, und für eine frühere Registerfreigabe die Seite
„Verbindungen“ (ASS-29-A5, ADR 0039). Ein
Token, das der Anmeldedienst gegen die Regeln ausstellt (zweite Zielgruppe,
fremder Client), wird nie gesendet; der Server bietet dann nichts an.
