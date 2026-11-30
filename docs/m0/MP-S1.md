# MP-S1: Dauervollmacht (Spike S1)

Stand: gemessen am 17.11.2026 auf dem Entwicklungsrechner (Apple M3 Max, Docker
Desktop), nicht auf Referenzhardware. Code: `spikes/s1-standing-grant/s1.py`.
Rohdaten: `docs/m0/raw/s1/`.

## Frage und Schwelle (Heft 17.1)

Trägt die Dauervollmacht? Token für eine abwesende Person über Offline-Sitzung und
Tokentausch in Keycloak; delegierter Zugriff auf Microsoft Graph und IMAP.
Schwelle: 1.000 Läufe, jedes Token höchstens 300 s und eine Zielgruppe; Widerruf
wirkt in 300 s.

## Aufbau

| Teil | Wert |
| --- | --- |
| Identitätsdienst | Keycloak 26.7.0 (`start-dev`), PostgreSQL 18.3, Realm `papaia`, Zugriffstoken 300 s |
| Client der Pforte | `assist-gate`, vertraulich, `standard.token.exchange.enabled=true`; eigene Zielgruppe nur über den optionalen Scope `aud-assist-gate` |
| Ziele | `mcp-wiki`, `mcp-docs`, `mcp-knowledge-map` (Clients ohne Abläufe); je optionaler Scope `aud-<ziel>` |
| Erteilung | Passwort-Grant mit `offline_access` steht für den Code-Fluss einer angemeldeten Sitzung (nur Entwicklung) |
| Schritt | Auffrischen mit dem Offline-Token, dann Austausch `audience=scope=<ziel>` |
| Prüfung je Token | Signatur (JWKS), Aussteller, Ablauf, `aud` = Ziel, Laufzeit ≤ 300 s, `azp=assist-gate`, `sub` = Person |
| Personen | fünf synthetische (anna, ben, cem, dora, erik) |

## Ergebnisse

| Messgröße | Schwelle | Ergebnis | erfüllt | Fundstelle |
| --- | --- | --- | --- | --- |
| Läufe ohne Fehler | 1.000 | 1.000 / 1.000, keine Ausfälle | ja | `runs.json` → `failures` |
| Größte Laufzeit eines Schritt-Tokens | ≤ 300 s | 300 s | ja | `runs.json` → `max_lifetime_s` |
| Tokens mit mehr als einer Zielgruppe | 0 | 0 (341 / 349 / 310 je Ziel) | ja | `runs.json` → `audiences` |
| Auffrischen + Austausch | – | p50 29,8 ms, p95 37,5 ms, max 61,7 ms | – | `runs.json` |
| Abwesende Person (alle Online-Sitzungen beendet, Offline-Sitzung bleibt) | trägt | Auffrischen 200, Austausch 200 | ja | `absent.json` |
| Widerruf durch Token-Rücknahme der Pforte | ≤ 300 s | Auffrischen und Austausch scheitern sofort (0 s); ausgegebenes Schritt-Token zuletzt gültig nach 298,9 s | ja | `revoke.json` |
| Widerruf durch Entzug der Zustimmung | ≤ 300 s | sofort; Schritt-Token zuletzt gültig nach 298,8 s | ja | `revoke.json` |
| Widerruf durch Löschen der Offline-Sitzung | ≤ 300 s | sofort; Schritt-Token zuletzt gültig nach 298,9 s | ja | `revoke.json` |
| Zwei Zielgruppen angefragt | abgewiesen | **ausgestellt** mit `aud=[mcp-wiki, mcp-docs]` | nein (Keycloak) | `negative.json` |
| Unbekannte Zielgruppe / fremder Client tauscht | abgewiesen | 400 / 400 | ja | `negative.json` |
| Ziel lehnt Person ohne Rolle ab (T-01) | Ablehnung | ja (gegen Ziel-Attrappe) | ja, gegen Nachbau | `negative.json` |
| Token wird von anderem Ziel abgelehnt | Ablehnung | ja | ja | `negative.json` |
| IMAP mit versiegelter Vollmacht | Anmeldung | OK an der Mail-Attrappe; Abzug ohne Klartext; anderer Schlüsselkontext öffnet nicht | ja, gegen Nachbau | `imap.json` |
| Microsoft Graph delegiert | Zugriff | nicht gemessen: kein Mandant | offen | – |

## Bewertung

Die Schwelle ist am lebenden Keycloak erfüllt, **mit einer Bedingung**: Keycloak
setzt „eine Zielgruppe“ nicht selbst durch. Die Pforte muss je Schritt genau eine
Zielgruppe anfordern und jedes ausgestellte Token prüfen (ADR 0006). Ein
Schritt-Token bleibt nach dem Widerruf bis zu seinem Ablauf gültig; die obere
Grenze ist damit die Token-Laufzeit von 300 s. Die Pforte verwirft beim Widerruf
zusätzlich alle zwischengespeicherten Tokens der Vollmacht (T-02).

V2 setzt keinen `act`-Anspruch; die handelnde Assistenz wird über eine signierte
Zusicherung der Pforte ausgewiesen (ADR 0006).

**Rückfallstufe:** nicht gezogen.

**Nicht geprüft:** Microsoft Graph (kein Mandant, „Braucht die
Produktverantwortung“); der Code-Fluss im Browser (ersetzt durch
Passwort-Grant); Verhalten bei Neustart von Keycloak während einer Messung;
Lastverhalten über fünf Personen hinaus.

## Nachstellen

```bash
make dev-up
O=docs/m0/raw/s1
uv run --locked python spikes/s1-standing-grant/s1.py runs 1000 --out $O
uv run --locked python spikes/s1-standing-grant/s1.py absent --out $O
uv run --locked python spikes/s1-standing-grant/s1.py negative --out $O
uv run --locked python spikes/s1-standing-grant/s1.py imap --out $O
uv run --locked python spikes/s1-standing-grant/s1.py revoke --out $O   # ~16 min
```
