# MP-S5: Zielgruppenregel am lebenden System (Spike S5)

Stand: gemessen am 17.11.2026 auf dem Entwicklungsrechner gegen einen
Matrix-Server (Conduit 0.10.17 in Docker, ohne Föderation,
`spikes/s4-channels/docker-compose.yml`). Code: `spikes/s5-audience-live/s5.py`.
Rohdaten: `docs/m0/raw/s5/`.

## Frage und Schwelle (Heft 17.1)

Ist die Publikumsregel am lebenden System dicht, auch bei gleichzeitigen
Beitritten? Schwelle: kein Leck in 500 Läufen. Rückfallstufe im Heft: Antwort im
Raum erst nach frischer Abfrage der Mitglieder.

## Aufbau

Je Lauf ein neuer Raum mit Anna (verknüpft, Rolle `finance`) und der Assistenz;
in 30 % der Läufe zusätzlich Ben (ohne `finance`). Anna fragt nach einer
Finanzzahl. Die Assistenz „denkt“ zufällig 0–1,5 s (steht für die Modellzeit). In
der Hälfte der Läufe tritt ein unverknüpfter Gast zu einem zufälligen Zeitpunkt
bei. Ein **Leck** ist eine eingeschränkte Antwort, deren Ereignis in der
Reihenfolge des Raums nach dem Beitritt des Gasts steht. Feste Saat 20261117.

## Ergebnisse

| Variante | Läufe | mit Gast | eingeschränkte Antworten | Lecks | Schwelle erfüllt | Fundstelle |
| --- | --- | --- | --- | --- | --- | --- |
| A: Mitglieder einmal vor dem Modellaufruf abfragen | 500 | 267 | 343 | **139** | nein | `runs-single-check.json` |
| B: zusätzlich frische Abfrage direkt vor dem Senden (Rückfallstufe des Hefts) | 500 | 267 | 207 | **2** | nein | `runs-second-check.json` |
| C: eingeschränkte Inhalte nur als Direktnachricht in einem Einladungsraum; im Gruppenraum nur der neutrale Hinweis | 500 | 500 | 500 (per Direktnachricht) | **0** | ja | `runs-dm.json` |

Dauer je Lauf in A und B: p95 1,46 s (überwiegend die simulierte Modellzeit).

In B liegen beide Lecks im Fenster zwischen der zweiten Abfrage und dem Senden
(Lauf 183: Beitritt nach 0,100 s, Antwort nach 0,109 s; Lauf 356: 0,190 s und
0,213 s). Prüfen und Senden sind am Kanal nicht atomar; jede Abfrage vor dem
Senden lässt ein Fenster offen. In C wurde der Beitritt des Gasts in den
Direktraum in allen 500 Läufen mit 403 abgewiesen; der Direktraum hatte immer
genau zwei Mitglieder.

## Bewertung

Die Rückfallstufe des Hefts erreicht die Schwelle nicht. Erfüllt wird sie mit
Variante C: Inhalte, die über das hinausgehen, was ein jederzeit möglicher
Beitritt sehen dürfte, gehen nicht in einen Gruppenraum, dessen Mitgliederkreis
sich während der Antwort ändern kann. Entscheidung und Folgen: ADR 0007.

**Nicht geprüft:** Zulip, Nextcloud Talk und Teams (S4); verschlüsselte
Matrix-Räume, in denen die Verschlüsselung den Empfängerkreis beim Senden bindet
(möglicher späterer Weg, ADR 0007); Föderation.

## Nachstellen

```bash
docker compose -f spikes/s4-channels/docker-compose.yml up -d matrix
O=docs/m0/raw/s5
uv run --locked python spikes/s5-audience-live/s5.py --runs 500 --no-second-check --out $O
uv run --locked python spikes/s5-audience-live/s5.py --runs 500 --out $O
uv run --locked python spikes/s5-audience-live/s5.py --runs 500 --dm --out $O
```
