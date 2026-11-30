# Vorschlag 0002 an papaia: Verbindungsregister und Liste der Dienste

Stand 19.11.2026, nicht angenommen.

## 1. Kernprofil `connections`

Ausgearbeitet als Branch `feat/connection-registry` des Kern-Repos (Basis
`releases/1.9.0`). Fünf Commits:

- `90ec53f` feat: add the connection registry as an optional core profile
- `0481322` docs: document the connection registry and record its decision
- `6e1acb2` feat(connections): let one administrator set up a target
- `1995436` feat(connections): run the registry as a login with data rights only
- `b4a3c75` docs(connections): record hardening, key providers and hand-over v3

Inhalt: Compose-Datei `src/infra/connections/`, Realm-Rolle
`connections-admin` (Teil von `papaia-admin`: Ein Admin reicht, das
Vier-Augen-Prinzip ist mit `CONNECTIONS_FOUR_EYES=true` zuschaltbar), Schalter `--connections` in `papaia-ctl setup`,
Sicherung von Schlüssel- und Datenbank-Volume als ein Modul, ADR 0012.
Seit 19.11.2026 außerdem (ADR 0023 dieses Repos):

- eigener Dienst-Login mit reinen Datenrechten, angelegt durch ein
  Init-Skript der Datenbank;
- Bereitschaftsprüfung über `/readyz`;
- Datenbank-Container ohne Capabilities außer den fünf für sein
  Einstiegsskript;
- Variablen für Profil `kritis` und Schlüsselquelle.

Tests: `tools/tests` 2066 bestanden, 18 übersprungen. Den `config`-Hash im
Golden-Snapshot muss die CI mit Docker Compose 5.6.0 neu erzeugen; lokal läuft
nur 5.0.2, daher sind nur die Datei-Hashes erneuert. Die gehärtete Datenbank
mit Init-Skript und Rollen ist in einem Wegwerf-Container geprüft
(`docs/m6/raw/connections-live.txt`).

Weitere Empfehlung des Gutachtens: `cap_drop: [NET_RAW]` für alle Dienste
auf `papaia-net`, damit kein Container ARP fälschen kann.
Nicht am lebenden System geprüft: Das Image ist noch nicht veröffentlicht.
Push und Pull Request sind vorbereitet, nicht ausgeführt.

Assist nutzt das Register nur, wenn `ASSIST_CONNECTIONS_URL` gesetzt ist.

## 2. Liste der Dienste für die Navigation (offen)

Jede Oberfläche der Plattform soll dieselben Links zu den anderen Diensten
zeigen. Vorschlag: Der Kern legt beim Setup eine Liste der aktiven Dienste
mit Bezeichnung und öffentlicher URL ab (abgeleitet aus Profilen und
Add-ons) und gibt sie den Diensten als eine Variable mit. Bis dahin setzt
der Betrieb `ASSIST_SUITE=Label=URL,...`.

## Nachtrag 19.11.2026: plattformweites Sicherheitsprofil

Auf dem Branch `feat/connection-registry` kommt ein sechster Commit hinzu:
`PAPAIA_SECURITY_PROFILE` (`standard` oder `kritis`) in der zentralen
`.env.example`, an das Register durchgereicht. `CONNECTIONS_PROFILE` ist leer
und folgt damit der Plattform; das Register darf nur strenger sein. Dazu
kommt die Abrufbremse `CONNECTIONS_USE_PERSONS_PER_HOUR`. Begründung: Kern-ADR
0013 (vorgeschlagen). Kern-Tests: `tools/tests` grün, Golden-Datei nur mit
neuen Datei-Hashes (der `config`-Hash braucht Compose 5.6.0 wie in der CI).


## Nachtrag 19.11.2026: Token der Person über die Pforte

Für ADR 0027 braucht die Realm-Vorlage des Kerns:

- einen Client `papaia-connections` als Ressourcenserver ohne Flows;
- den Scope `aud-papaia-connections` als optionalen Scope von `assist-gate`.

Das Register erhält dazu `CONNECTIONS_DELEGATE_CLIENTS=assist-gate=assist`.
Im Entwicklungs-Realm dieses Repos ist beides gesetzt
(`docker/dev/keycloak/setup_realm.py`).

## Nachtrag 19.11.2026: Kopie des Journals und Einstellungen des Registers

Im Kern-Branch `feat/connection-registry` (9d05cdd):

- Dienst `connections-journal-export` im Profil `connections`. Ohne
  Speicher endet er sofort (Neustart nur bei Fehler); unter `kritis` ist die
  Kopie Pflicht.
- Durchgereichte Einstellungen `CONNECTIONS_DELEGATE_CLIENTS`,
  `CONNECTIONS_MANDATE_DAYS`, `CONNECTIONS_PERSON_TOKEN_SERVICES` und
  `CONNECTIONS_PKCS11_*`.

Die Tests des Kerns liefen lokal: 2068 passed, 18 skipped. Der Compose-Digest
im Golden-Snapshot ließ sich nicht neu erzeugen: Lokal ist Docker Compose
5.0.2 installiert, der Snapshot verlangt 5.6.0. Der CI-Lauf mit
`PAPAIA_REQUIRE_GOLDEN_COMPOSE=1` schlägt deshalb bis zur Neuerzeugung fehl.
