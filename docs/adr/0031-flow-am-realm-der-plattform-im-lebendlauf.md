---
adr: 0031
title: Flow am Realm der Plattform für den Lebendlauf
status: Proposed
date: 2026-11-19
tags:
  - flow
  - anmeldedienst
  - nachweis
requirements: [FA-61, SE-03, SE-22, FA-06, AR-08]
supersedes: null
superseded_by: null
---

# 0031. Flow am Realm der Plattform für den Lebendlauf

## Kontext

Der Ablaufstart aus dem Gespräch (ADR 0029) war nur gegen Nachbauten geprüft.
Für einen Lauf am lebenden System muss Flow Tokens desselben Realms annehmen,
aus dem `assist-gate` die Freigabe der Person tauscht. Flows Entwicklungs-Stapel
bringt einen eigenen Keycloak mit, und seine Adressen des Anmeldedienstes
stehen fest in der Compose-Datei. Auf dem Entwicklungsrechner lief bereits ein
solcher Stapel.

## Entscheidung

1. **Kopie statt Änderung.** `tests/live/flow_stack/render.py` liest Flows
   Compose-Datei und schreibt eine Kopie außerhalb beider Repositorys: eigener
   Projektname, eigenes Image aus dem Branch, eigene Ports und Adressen, kein
   eigener Keycloak. Flows Repository und der laufende Stapel bleiben
   unberührt.
2. **Ein Realm.** Die Kopie vertraut dem Realm `papaia`. Der Keycloak von
   Assist tritt ihren Netzen unter dem Namen `keycloak` bei. Rollen liest Flow
   dort aus dem Claim `roles` (`FLOW_OIDC_ROLES_CLAIM`).
3. **Realm-Einrichtung in zwei Schritten.** Assists Einrichtung legt die
   Rollen `flow-*`, den Scope `person-id` (als Standard an `assist-gate`) und
   den Entwicklungs-Client `flow-dev-cli` an. Danach läuft Flows eigenes
   `flow-idp setup`, ohne `assist-gate` in dessen Client-Liste: Sonst trüge
   jedes Token der Pforte zusätzlich die Zielgruppe `provider-sql`.
4. **Flows Austausch-Regel begrenzen.** `flow-idp setup` legt eine Regel für
   jeden Token-Austausch des Realms an; sie weist den Austausch der Pforte ab.
   `scope_policy.py` begrenzt sie im Entwicklungs-Realm auf Flows Clients
   (Vorschlag papaia-flow 0004).
5. **Freigabe in Flow mit zwei Personen.** Ein Ablauf mit Chat-Auslöser hat
   in Flow Risikostufe T: Erik reicht ein, Ben gibt frei. Anna darf starten.

## Begründung

- Ein gemeinsames Realm ist die Lage der Plattform; nur so zeigt der Lauf,
  dass Flow das getauschte Token samt Rollen und `person_id` annimmt.
- Eine Kopie hält die Schreibgrenze und stört keinen laufenden Stapel.

## Verworfen

- **Flows Stapel umstellen:** ändert das fremde Repository und den laufenden
  Stapel.
- **Zweites Realm mit Vertrauensstellung:** mehr Einrichtung, anderer Weg als
  in der Plattform.
- **`assist-gate` in Flows Client-Liste:** zusätzliche Zielgruppe in jedem
  Token der Pforte.

## Folgen

- Der Lebendlauf braucht die Schritte aus `tests/live/flow_stack/README.md`;
  er ist nicht Teil von `make test`.
- `flow-egress` startet in der Kopie nicht (eingebundene Adressliste von
  Flow). Der Ablaufstart braucht den Dienst nicht.
- Flows `flow-doctor` meldet die begrenzte Regel voraussichtlich als
  Abweichung; nicht geprüft.

## Nachweis

- `tests/live/test_flow_start_live.py`, Ausgabe in
  `docs/m6/raw/flow-start-live.txt`: Liste, Freigabe, Start, zweiter Start mit
  demselben Schlüssel ergibt denselben Lauf, unpassende Eingabe abgewiesen.
- Im Chat am 19.11.2026: „Fido, löse eine neue Bestellung aus: 5 Toner
  schwarz“, Karte mit Artikel und Menge, „ja“, Lauf 1 in Flow mit Zustand
  `succeeded`, `started_by` gleich der Kennung von Anna, Modus `caller`.
  Der Leser lief mit dem lokalen Modell `local-medium` und brauchte 32
  Sekunden (Journal von assist-core, 23:41:53 bis 23:42:24).
