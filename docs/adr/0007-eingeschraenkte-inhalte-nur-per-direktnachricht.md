---
adr: 0007
title: Eingeschränkte Inhalte in Gruppenräumen nur per Direktnachricht
status: Proposed
date: 2026-11-17
tags:
  - sicherheit
  - zielgruppe
requirements: [SE-10, SE-11, SE-12, SE-15]
supersedes: null
superseded_by: null
---

# 0007. Eingeschränkte Inhalte in Gruppenräumen nur per Direktnachricht

## Kontext

Spike S5 (`docs/m0/MP-S5.md`) misst die Zielgruppenregel gegen einen lebenden
Matrix-Server bei gleichzeitigen Beitritten. Auch mit der Rückfallstufe des
Hefts (frische Abfrage der Mitglieder direkt vor dem Senden) bleiben 2 Lecks in
500 Läufen: Abfrage und Senden sind am Kanal nicht atomar. Die Schwelle ist null.

## Entscheidung

1. Das Raumprofil bestimmt weiterhin, welche Quellen in einen Raum dürfen
   (SE-10, SE-11). Zusätzlich gilt für jeden Gruppenraum eine **Beitrittsgrenze**:
   Kann ein Kanal den Mitgliederkreis während einer Antwort ändern (offener
   Beitritt, Einladung durch Mitglieder, Gäste), gehen in den Raum nur Inhalte,
   die auch ein unverknüpftes Mitglied sehen dürfte (öffentliche Quellen,
   Datenklasse `public`).
2. Was das Raumprofil darüber hinaus erlaubt, geht als Direktnachricht an die
   fragende Person in einen Raum nur auf Einladung, mit genau ihr und ihrer
   Assistenz. Im Gruppenraum steht der neutrale Hinweis aus SE-12.
3. Ausnahme nur für Kanäle, die den Empfängerkreis beim Senden binden (etwa
   verschlüsselte Räume, deren Schlüssel nur an die geprüften Mitglieder gehen).
   Jede solche Ausnahme braucht eine eigene Messung nach S5 und ein eigenes ADR.
   Bis dahin gilt sie für keinen Kanal.
4. Die Freischaltung einer Quelle für einen Raum (SE-15) wirkt nur in Kanälen mit
   gebundenem Empfängerkreis nach Punkt 3; sonst wirkt sie als Direktnachricht an
   die Mitglieder der Freischaltung.

## Folgen

- **Positiv**: Kein Leck durch Beitritte während einer Antwort, am lebenden
  System gemessen (Variante C, 500 Läufe, 0 Lecks).
- **Negativ**: In Gruppenräumen beantwortet die Assistenz interne Fragen nicht im
  Raum, sondern per Direktnachricht. Das senkt den Nutzen gemeinsamer Antworten
  (L3). Die Produktverantwortung soll das bewerten („Braucht die
  Produktverantwortung“).

## Verworfene Alternativen

- **Frische Abfrage vor dem Senden (Rückfallstufe des Hefts)** — gemessen 2 Lecks.
- **Nach dem Senden prüfen und zurückziehen** — der Gast kann die Nachricht schon
  gesehen haben; kein Schutz, nur Erkennung.
- **Räume für die Dauer einer Antwort sperren** — verlangt Verwaltungsrechte der
  Assistenz im Raum und ändert Räume Dritter.

## Rangfolge (Heft 7)

Vertraulichkeit vor Nutzen.

## Verweise

- Spike S5, SE-10 bis SE-15, L3.
