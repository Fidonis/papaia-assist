---
adr: 0004
title: Feste, öffentliche Entwicklungswerte statt erzeugter .env-Datei
status: Proposed
date: 2026-11-17
tags:
  - betrieb
  - sicherheit
requirements: [OP-09]
supersedes: null
superseded_by: null
---

# 0004. Feste, öffentliche Entwicklungswerte statt erzeugter .env-Datei

## Kontext

Die Entwicklungsumgebung braucht Passwörter für PostgreSQL, Keycloak, LiteLLM und
die Mail-Attrappe. Flow erzeugt dafür eine `.env`-Datei mit Zufallswerten. Eine
`.env`-Datei kann echte Geheimnisse enthalten und bleibt ungelesen; Testläufe
und das Realm-Skript müssten sie aber lesen.

## Entscheidung

Die Entwicklungsumgebung nutzt feste, absichtlich veröffentlichte Werte in
`docker/dev/dev-values.conf` (Präfix `dev-only-`). Sie gelten nur für synthetische
Personen, alle Ports binden an `127.0.0.1`. Für echte Installationen gilt
weiterhin `.env.example` mit `CHANGE_ME`/`GENERATE_…`.

## Folgen

- **Positiv**: Kein Geheimnis wird gelesen oder erzeugt; Tests und Skripte sind
  reproduzierbar.
- **Negativ**: Wer die Umgebung fälschlich nach außen öffnet, öffnet bekannte
  Passwörter. Gegenmaßnahme: Bindung an `127.0.0.1`, Hinweis in `SECURITY.md`.

## Verworfene Alternativen

- **Erzeugte `.env` wie in Flow** — müsste von Tests gelesen werden und kann
  echte Geheimnisse enthalten.
- **Werte als Umgebungsvariablen der Shell** — nicht reproduzierbar.

## Rangfolge (Heft 7)

Vertraulichkeit (keine echten Geheimnisse im Spiel), Nachvollziehbarkeit.
