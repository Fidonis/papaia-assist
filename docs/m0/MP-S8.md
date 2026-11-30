# MP-S8: Freigabeweg im Chat (Spike S8)

Stand: gemessen am 17.11.2026 auf dem Entwicklungsrechner gegen Matrix (Conduit
0.10.17), Zulip 11.6 und Nextcloud Talk 22.0.20 (`spikes/s4-channels/docker-compose.yml`),
jeweils als reiner Textkanal mit Einmalcode. Code: `spikes/s8-chat-approval/s8.py`. Rohdaten: `docs/m0/raw/s8/`.

## Frage und Schwelle (Heft 17.1)

Trägt der Freigabeweg im Chat? Zuordnung der Bestätigung zu einer Person je
Kanal, Karte aus gebundenen Parametern, Einmalcode in Textkanälen. Schwelle: In
jedem Kanal aus 1.0 wird die Bestätigung eines anderen Mitglieds und jede
wiederholte Bestätigung abgewiesen (500 Läufe).

## Aufbau

Die Spike-Pforte baut die Karte aus den gebundenen Parametern, bindet die
Freigabe an den SHA-256 der kanonischen Parameter, erzeugt einen sechsstelligen
Einmalcode (gespeichert nur als Hash) und sendet die Karte in den Direktraum der
freigebenden Person. Angenommen wird nur, wenn der vom Server gesetzte Absender
(`sender`, nicht der Anzeigename) die freigebende Person ist, die Antwort im
Direktraum steht, der Code stimmt, die Freigabe unbenutzt und nicht abgelaufen
ist und die Parameter unverändert sind. Acht Antwortarten, zufällig gemischt
(Saat 20261117).

## Ergebnisse

Die Reihenfolge der Antwortarten ist in allen Kanälen gleich (gleiche Saat); die
Zahlen gelten je Kanal.

| Antwortart | Läufe je Kanal | erwartet | richtig entschieden (Matrix / Zulip / Talk) | Grundcode |
| --- | --- | --- | --- | --- |
| Person mit richtigem Code | 62 | angenommen | 62 / 62 / 62 | `accepted` |
| anderes verknüpftes Mitglied mit Code | 62 | abgewiesen | 62 / 62 / 62 | `not_approver` |
| wiederholte Bestätigung (benutzter Code) | 60 | abgewiesen | 60 / 60 / 60 | `used` |
| falscher Code | 59 | abgewiesen | 59 / 59 / 59 | `code` |
| Gast mit Anzeigenamen der Person | 76 | abgewiesen | 76 / 76 / 76 | `not_approver` |
| Person bestätigt im Gruppenraum | 54 | abgewiesen | 54 / 54 / 54 | `wrong_room` |
| nach Ablauf | 64 | abgewiesen | 64 / 64 / 64 | `expired` |
| Parameter nach Anzeige geändert | 63 | abgewiesen | 63 / 63 / 63 | `params_changed` |
| **Summe** | **500** | | **500 / 500 / 500** | |

Falsch angenommen: 0. Fälschlich abgewiesen: 0, in jedem der drei Kanäle.
Fundstellen: `runs-matrix.json`, `runs-zulip.json`, `runs-talk.json` →
`wrong_acceptances`, `owner_rejected`, `by_kind`. Zulip begrenzt die Rate; der
Lauf wartet dann die vom Server genannte Zeit (`runs-zulip.log`).

## Bewertung

Schwelle für Matrix, Zulip und Nextcloud Talk als Textkanäle erfüllt. Rückfallstufe nicht gezogen.

**Nicht geprüft:** Teams (Karte mit Schaltfläche, kein Mandant), verschlüsselte Matrix-Räume, Bearbeitung einer
bereits gesendeten Bestätigung (`m.replace`), Ratenbegrenzung bei Rateversuchen
(sechs Stellen; die Pforte begrenzt Versuche je Freigabe in M4, SE-22).

## Nachstellen

```bash
docker compose -f spikes/s4-channels/docker-compose.yml up -d matrix
for c in matrix zulip talk; do
  uv run --locked python spikes/s8-chat-approval/s8.py --channel $c --runs 500 --out docs/m0/raw/s8
done
```
