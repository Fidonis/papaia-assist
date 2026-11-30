# MP-S4: Kanäle gegen den Kanalvertrag (Spike S4)

Stand: geprüft am 17.11.2026 auf dem Entwicklungsrechner gegen Testinstanzen in
Docker (`spikes/s4-channels/docker-compose.yml`), alle unverändert betrieben.
Code: `spikes/s4-channels/s4.py`. Rohdaten: `docs/m0/raw/s4/probe.json`.

## Frage und Schwelle (Heft 17.1)

Liefern die Kanäle, was der Kanalvertrag verlangt? Durchstich Teams, Zulip,
Matrix (auch verschlüsselter Raum), Nextcloud Talk. Schwelle: Pflichtfelder,
Mitgliederliste und Art der Ansprache in jedem Kanal verfügbar. Rückfallstufe:
Kanal ohne verlässliche Mitgliederliste nur für Direktnachrichten.

## Aufbau

Je Kanal ein Gruppenraum mit Anna, Ben und dem Konto der Assistenz. Anna spricht
die Assistenz mit Erwähnung an, Ben schreibt ohne Ansprache. Danach tritt ein
Gast bei, gibt sich Annas Anzeigenamen, schreibt und wird wieder entfernt. Die
Probe liest Ereignisse und Mitgliederliste über die Schnittstelle des Kanals.

| Kanal | Server |
| --- | --- |
| Matrix | Conduit 0.10.17 (Apache-2.0), ohne Föderation |
| Zulip | Zulip 11.6 (Apache-2.0) |
| Nextcloud Talk | Nextcloud 32.0.15, Talk 22.0.20 (AGPL, nur als unveränderter Testdienst) |
| Teams | nicht erreichbar: kein Microsoft-365-Mandant |

## Ergebnisse

| Prüfpunkt (AR-01) | Matrix | Zulip | Nextcloud Talk | Teams |
| --- | --- | --- | --- | --- |
| Kanalinstanz | ja | ja | ja | nicht geprüft |
| Raum je Ereignis | ja (`room_id`) | ja (`stream_id` + Thema) | ja (`token`) | nicht geprüft |
| Absenderkennung vom Server gesetzt | ja (`sender`) | ja (`sender_id`) | ja (`actorId`) | nicht geprüft |
| Nachrichtenkennung / Idempotenz beim Senden | ja (`event_id`, `txn_id`) | Kennung ja; **kein** Idempotenzschlüssel beim Senden | ja (`id`, `referenceId`) | nicht geprüft |
| Art der Ansprache (Erwähnung) | ja (`m.mentions`) | ja (`flags: mentioned`) | ja (`messageParameters`) | nicht geprüft |
| Mitgliederliste über Schnittstelle | ja | ja | ja | nicht geprüft |
| Beitritt und Austritt als Ereignis | ja | ja (`peer_add`/`peer_remove`) | ja (Systemnachrichten) | nicht geprüft |
| Mitgliederliste folgt Beitritt/Austritt | ja | ja | ja | nicht geprüft |
| Zuordnung nicht über Anzeigenamen (gefälschter Name) | ja | ja | ja | nicht geprüft |
| Nicht adressierte Nachrichten gar nicht zugestellt (FA-02) | nein | nein (Bot-Typ nicht geprüft) | nein (Bot-Webhook nicht geprüft) | nicht geprüft |

## Bewertung

Matrix, Zulip und Nextcloud Talk erfüllen die Schwelle am lebenden System.
Rückfallstufe nicht gezogen.

Folgerungen für den Bau:

- **Zulip** kennt keinen Idempotenzschlüssel beim Senden. Der Kanalanbieter
  hält deshalb selbst fest, welche Sendungen schon erfolgt sind, und sendet bei
  Unklarheit nicht doppelt.
- **FA-02**: In allen drei Kanälen erhält das Konto der Assistenz auch nicht
  adressierte Nachrichten. Der Kanalanbieter verwirft sie vor dem Kern, ohne
  Inhalt zu speichern. Zulips Bot-Typ für Erwähnungen und die Bot-Schnittstelle
  von Talk prüfen wir beim Bau des jeweiligen Kanals (M3).
- Beitritte sind sichtbar, das schließt das Zeitfenster aus S5 aber nicht
  (ADR 0007).

**Nicht geprüft:** Teams (kein Mandant, „Braucht die Produktverantwortung“);
verschlüsselte Matrix-Räume (der Client braucht eine Olm/Megolm-Implementierung;
folgt mit dem Matrix-Kanal in M3, bis dahin gilt für verschlüsselte Räume nichts
als nachgewiesen); Föderation.

## Nachstellen

```bash
docker compose -f spikes/s4-channels/docker-compose.yml up -d
# Zulip-Organisation und Konten: siehe spikes/s4-channels/README.md
uv run --locked python spikes/s4-channels/s4.py --out docs/m0/raw/s4
```
