---
adr: 0059
title: Start über den Gesprächskanal von Flow
status: Proposed
date: 2026-11-23
tags:
  - flow
  - pforte
  - freigabe
requirements: [FA-61, SE-21, SE-22, SE-24, AR-13]
supersedes: null
superseded_by: null
---

# 0059. Start über den Gesprächskanal von Flow

## Kontext

ADR 0029 lässt die Pforte Flows Liste der Abläufe mit Chat-Auslöser lesen
(`GET /api/v1/exposed/workflows`) und einen Lauf über die gewöhnliche
REST-Schnittstelle starten. Flow hat inzwischen einen eigenen Kanal zur
Assistenz (Flow ADR 0150): Ein Ablauf ist aus dem Gespräch nur startbar, wenn
seine Freigabe in Flow `spec.conversation.startable` trägt. Flow listet diese
Abläufe unter `GET /api/v1/workflows?startable=true&channel=conversation` und
startet mit `channel: conversation` als die angemeldete Person mit der Herkunft
„Assistant“. Einen Start, den Flow nicht zulässt, beantwortet es immer gleich
(`403 FLOW-CONVERSATION-NOT-STARTABLE`). Die Liste trägt keine Beispielsätze.

## Entscheidung

1. **Flows Gesprächskanal ist die Liste.** Die Pforte fragt nur noch die Liste
   des Gesprächskanals, mit dem Token der Person. Was Flow dort nicht nennt,
   kann die Organisation nicht freigeben, wird nicht angeboten und nicht
   gestartet.
2. **Start mit `channel: conversation`.** Flow prüft beim Start erneut. Seine
   Ablehnung wird zu `ASSIST-WORKFLOW-NOT-RELEASED`; es entsteht kein Lauf.
3. **Beispielsätze nur zum Vergleich.** Die Pforte liest sie aus der Liste des
   Chat-Auslösers und übernimmt sie nur für dieselbe Freigabe (gleicher Ablauf,
   gleicher Digest). Fehlt die Liste, bleibt der Titel als Satz.
4. **Fingerabdruck ohne Beispielsätze.** Der Fingerabdruck einer Freigabe deckt
   Name, Titel, Eingabeschema und Digest. Die Beispielsätze gehören zur
   Freigabe in Flow und ändern deren Digest; einzeln gepinnt würde jede
   ausgefallene Abfrage eine Freigabe als geändert zeigen.
5. **Hinweise des Kanals.** Die Arten `closed` (Aufgabe entschieden) und
   `completed` (Antwort eines Laufs aus dem Gespräch) werden als solche
   protokolliert und wie jeder Hinweis als feste Zeile gezeigt, die kein Modell
   liest (ADR 0034). Eine Entscheidung über eine Freigabe fällt nie im
   Gespräch.
6. **Andere Module nur über den Katalog.** Studio antwortet über seinen
   eigenen Kanal (ADR 0036). Für Data und jedes weitere Modul gibt es keinen
   eigenen Code; Einträge der Art `rest` ruft die Assistenz in der ersten
   Lieferung nicht.

## Folgen

- **Positiv**: Flow entscheidet zweimal, beim Anbieten und beim Start, ob ein
  Ablauf im Gespräch startbar ist. Läufe tragen die Herkunft „Assistant“.
- **Negativ**: Bestehende Freigaben zeigen nach dem Update „geändert“ und
  müssen einmal neu erteilt werden (Hinweis im Betriebsteil des Add-ons).
- **Negativ**: Je Liste fragt die Pforte Flow zweimal.
- **Stand der Prüfung**: gegen einen Nachbau von Flow geprüft, nicht am
  lebenden System.

## Verworfene Alternativen

- **Weiter die Liste des Chat-Auslösers** — sie kennt die Freigabe für das
  Gespräch nicht; ein Ablauf ohne sie würde angeboten und erst beim Start
  abgelehnt.
- **Beispielsätze im Fingerabdruck behalten** — bindet die Freigabe an eine
  zweite, für den Start unnötige Abfrage.
