---
adr: 0006
title: Die Pforte erzwingt eine Zielgruppe; die handelnde Assistenz weist eine signierte Zusicherung aus
status: Proposed
date: 2026-11-17
tags:
  - sicherheit
  - identität
requirements: [SE-02, SE-03, AR-08]
supersedes: null
superseded_by: null
---

# 0006. Eine Zielgruppe, handelnde Assistenz per Zusicherung

## Kontext

Spike S1 (`docs/m0/MP-S1.md`) zeigt mit Keycloak 26.7.0:

- Ein Zugriffstoken aus einer Offline-Sitzung des Clients `assist-gate` taugt als
  Subjekt für Standard Token Exchange V2, auch wenn die Person keine Online-Sitzung
  mehr hat.
- Fragt der Client zwei Zielgruppen an, stellt Keycloak ein Token mit zwei
  Zielgruppen aus. Die Grenze „genau eine Zielgruppe“ (SE-02) setzt Keycloak
  also nicht selbst durch.
- V2 trägt keinen `act`-Anspruch. Das Token nennt als handelnde Partei nur
  `azp=assist-gate`, nicht die einzelne Assistenz.

## Entscheidung

1. Die Pforte fordert je Schritt genau eine Zielgruppe an und prüft das
   ausgestellte Token vor Gebrauch: genau eine Zielgruppe gleich dem Ziel,
   Laufzeit ≤ 300 s, `azp=assist-gate`, `sub` gleich der Person der Vollmacht.
   Jede Abweichung verwirft das Token mit Grundcode.
2. Die einzelne Assistenz weist die Pforte gegenüber dem Ziel durch eine
   signierte Zusicherung neben dem Token aus (Kopfzeile `X-Papaia-Assist-Context`,
   JWT ES256, 60 s, Ansprüche `act.sub=assist:<assistant-id>`, `sub` der Person,
   `aud` des Ziels, `ty_tok`=SHA-256 des Tokens), nach dem Muster der
   Kontextzusicherung von Flow (ADR 0056). Ziele, die sie nicht prüfen, sehen
   weiterhin `azp=assist-gate`.
3. Ein Vorschlag an den Kern (Realm-Vorlage) ergänzt eine Client-Policy, die
   Austausch mit mehr als einer Zielgruppe für `assist-gate` abweist.

## Folgen

- **Positiv**: SE-02 hängt nicht an einer Keycloak-Voreinstellung; die handelnde
  Assistenz ist nachweisbar.
- **Negativ**: Ziele müssen die Zusicherung kennen, um sie zu prüfen.

## Verworfene Alternativen

- **Eigener Keycloak-Client je Assistenz** — vervielfacht Clients und Geheimnisse,
  widerspricht „kein Sammelkonto“ nicht, aber dem Einrichtungsaufwand; die
  Offline-Sitzung wäre je Assistenz neu zu erteilen.
- **Legacy-Token-Exchange mit `actor_token`** — Vorschaufunktion, in Flow bewusst aus.

## Rangfolge (Heft 7)

Rechtetreue, Nachvollziehbarkeit.
