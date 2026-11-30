# Vorschlag papaia 0001: Profil `assist`, Profil `flow`, Realm-Richtlinie

**Stand des Ziels:** papaia `717dc5b`. **Patch:** [0001-assist-profile.patch](0001-assist-profile.patch)
für Punkt 1 (M6); Punkte 2 bis 4 ohne Patch. **Status:** zurückgezogen. Der Assistent wird als
Add-on `deploy/papaia-addon/` geliefert (Vertragsgeneration 12); Clients `assist-api` und
`assist-gate` und die Rollen legt der Realm-Abgleich des Kerns aus dem Manifest an.

1. **Profil `assist`** (AR, OP): optionales Kernprofil mit `assist-api`,
   `assist-reader`, `assist-core`, `assist-gate`, `assist-db`.
2. **Profil `flow`** (AN1): Auf keinem Branch gibt es heute ein Profil `flow`.
   Stufen über 2 setzen Flow voraus (SE-25); ohne Profil bietet der Assistent sie
   nicht an.
3. **Realm-Vorlage** (ADR 0006): Client `assist-gate` mit Standard Token Exchange,
   optionale Scopes `aud-<ziel>` und `aud-assist-gate`, Client-Richtlinie, die einen
   Austausch mit mehr als einer Zielgruppe abweist (S1: Keycloak 26.7.0 stellt
   sonst Tokens mit zwei Zielgruppen aus).
   Außerdem ein Client `assist-api` (Ressourcenserver) mit den Client-Rollen
   `assist-user` und `assist-admin`, dazu ein Client `assist-web` für die
   Anmeldung der Seiten mit der Standard-Scope `aud-assist-api`. Sie trägt die
   Zielgruppe und diese Rollen ins Token. Erprobt im Entwicklungs-Realm
   (`docker/dev/keycloak/setup_realm.py`, Test `tests/live/test_oidc_live.py`).
4. **Profil `voice`** (V22): liegt nur auf `feat/voice` und `releases/1.9.0`.

## Patch zu Punkt 1 (M6)

Neue Datei `src/ai/assist/docker-compose.yml`, eingebunden in `src/docker-compose.yml`.
Drei interne Netze ohne Route nach außen:

| Netz | Mitglieder |
| --- | --- |
| `assist-platform` | `assist-api`, `assist-gate`, `keycloak`, `nginx-proxy-manager` |
| `assist-internal` | `assist-api`, `assist-core`, `assist-gate`, `assist-db` |
| `assist-reader` | `assist-reader`, `litellm` |

Dafür treten `keycloak`, `nginx-proxy-manager` und `litellm` je einem weiteren Netz bei
(je eine Zeile). Kein Dienst des Moduls veröffentlicht einen Port. Der Leser bekommt
keine `.env`, nur seinen LiteLLM-Schlüssel. Wirkungen auf Dritte gehen nur über das
Netz `flow-egress` des Profils `flow` (Punkt 2), das der Patch nicht anlegt.

Geprüft: Der Patch lässt sich auf `717dc5b` ohne Abweichung anwenden (Kopie im
Arbeitsverzeichnis, nicht im Kern-Repo). Die neue Datei besteht `assist doctor --network`
(Test `tests/unit/test_network_doctor.py`). Die Wirkung im laufenden Kern ist nicht
geprüft. Lokal gemessen ist nur das eigene Profil `docker/assist/compose.yaml`
(`docs/m6/raw/ops.json`).

Die Datenbank richtet der Einmal-Dienst `assist-migrate` ein: Schema und Rollen, mit
Schritt zurück je Migration (OP-06). `assist-core` startet erst danach.

Offen für die Annahme: Image `ghcr.io/fidonis/papaia-assist` und Variable
`ASSIST_VERSION` in `deployment.template.yaml`; Schlüssel `ASSIST_READER_LITELLM_KEY`,
`ASSIST_DB_OWNER_PASSWORD` und `ASSIST_DB_PASSWORD_<ROLLE>` in `src/.env.example`.

Nachtrag 18.11.2026 (ADR 0019): `assist-api` liest und schreibt seit Migration
0009 Einstellungen und Gedächtnis in `assist-db`. Im Patch fehlt dafür beim Dienst
`assist-api` noch:

- `ASSIST_DB_DSN: postgresql://assist_api:${ASSIST_DB_PASSWORD_ASSIST_API}@assist-db/assist`;
- `depends_on: assist-migrate` wie bei `assist-core`.

Der Patch wird bei der Annahme entsprechend ergänzt. Das lokale Profil
`docker/assist/compose.yaml` hat beides schon.
