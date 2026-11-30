---
adr: 0027
title: Das Verbindungsregister mit dem Token der Person
status: Proposed
date: 2026-11-19
tags:
  - verbindungen
  - sicherheit
  - kritis
requirements: [SE-02, SE-03, SE-04, AR-08]
supersedes: null
superseded_by: null
---

# 0027. Das Verbindungsregister mit dem Token der Person

## Kontext

Befund F1 des Sicherheitsgutachtens: Ein kompromittierter Dienst kann die
Zugangsdaten aller Personen abrufen, die ihm das erlaubt haben, weil das
Register dem Dienst glaubt, für wen er handelt. Die Produktverantwortung will am
19.11.2026, dass Assist möglichst mit dem Token der Person arbeitet, auch wenn
ein Kanal wie ein Messenger kein Token der Person kennt.

## Entscheidung

1. **Freigabe einmal, im eigenen Login.** Auf der Seite „Verbindungen“
   erteilt die Person `assist-gate` eine Offline-Sitzung:
   - Ablauf: Autorisierungscode mit PKCE.
   - Scope: `offline_access`.
   - Bestätigung beim Anmeldedienst.

   Den Code löst nur die Pforte mit ihrem Geheimnis ein. Sie prüft, dass er
   der angemeldeten Person gehört, und legt die Freigabe versiegelt in
   `assist.sealed_grants` ab. Der Hauptschlüssel liegt außerhalb der
   Datenbank (`ASSIST_GRANT_KEY_DIR`, Modus 0600). Freigabe und Entzug
   stehen in der Governance-Kette.
2. **Je Abruf ein Token nur für das Register.** Die Pforte frischt die
   Freigabe auf und tauscht sie (Standard Token Exchange V2) gegen ein Token
   mit:
   - genau der Zielgruppe `papaia-connect`;
   - `azp=assist-gate`;
   - der Person als `sub`;
   - höchstens 300 s Laufzeit.

   Die Prüfung erfolgt nach ADR 0006.
3. **Das Register sieht die Person.** Mit
   `CONNECT_DELEGATE_CLIENTS=assist-gate=assist` nimmt das Register
   solche Tokens an. Die Person kommt dann aus dem Token, nicht aus der
   Anfrage. Einen Aufruf für eine andere Person weist es ab.
4. **Kanäle und Hintergrund.** Eingangskanäle sehen nie ein Token. Sie
   nennen die verknüpfte Person, und die Pforte hält deren Freigabe. Damit
   arbeiten Web-Chat, Mail, Messenger und Hintergrundarbeit gleich.
5. **Ohne Token der Person nur mit Vollmacht.** Nutzt ein Dienst ein Konto
   nur mit seinem eigenen Token, braucht er eine laufende Vollmacht im
   Register:
   - Sie entsteht, wenn die Person den Dienst ankreuzt.
   - Sie läuft nach `CONNECT_MANDATE_DAYS` ab, solange die Person nicht
     aktiv ist.
   - Die Person kann sie beenden.
6. **Unter `kritis`:**
   - Assist fällt nie auf das Dienst-Token zurück, und die Pforte ist
     Pflicht.
   - Eine Freigabe gilt nur für ein Zeitfenster
     (`ASSIST_APPROVAL_WINDOW_HOURS`, Vorgabe 8 h, höchstens 24 h).
     Danach fragt die Pforte die Person per Tipp (CIBA, Poll-Modus):
     - Keycloak meldet die Anfrage an `assist-api` (`/ciba/notify`) mit
       einem signierten Kanal-Token der Person.
     - Die Seite „Verbindungen“ zeigt sie nur dieser Person mit einem
       vierstelligen Code, den auch der Chat nennt.
     - Die Antwort geht mit demselben Token an Keycloak zurück.
     - Gehört die bestätigte Sitzung nicht der angefragten Person, verwirft
       die Pforte sie.
     - Nichts wartet im Hintergrund (FA-61): Nach dem Tipp bittet
       `assist-api` die Pforte, die Antwort einmal abzuholen. Geht dieser
       Aufruf verloren, holt der nächste Abruf des Registers sie ab.
     - Im Kanal (Chat, Messenger, Mail) hängt der Kern an die Antwort einen
       festen Text aus dem Katalog mit dem Code an. Das Sprachmodell sieht
       den Code nie und kann ihn nicht verändern.
   - Vollmachten enden spätestens nach 30 Tagen.
   - Dienste mit einer Pforte arbeiten im Register nur mit dem Token der
     Person.
7. **Interne Aufrufe.** Kern und API sprechen die Pforte signiert an
   (Standard Webhooks). Jeder Dienst hat ein eigenes Geheimnis und nur seine
   Aufrufe:
   - der Kern Tokens;
   - die API Erteilen, Status und Entzug.

## Folgen

- Am lebenden System geprüft (`docs/m6/raw/registry-grant-live.txt`):
  - Keycloak 26.7.0, assist-db mit der Rolle der Pforte, Register und
    Entwicklungspostfach;
  - Erteilen im Browser-Ablauf gegen die Demo.

  Die Anmeldung im Live-Test steht für den Code-Ablauf. Sie ist eine
  Passwortanmeldung des Gate-Clients und nur in der Entwicklung möglich.
- Eine kompromittierte Pforte könnte weiter für alle Personen mit Freigabe
  Tokens holen. Die Pforte ist der kleinste Dienst und hält allein Tokens
  (ADR 0006). Begrenzt wird das durch Abrufbremse, Entzug, Ablauf der
  Offline-Sitzung beim Anmeldedienst und die Nutzungsübersicht.
- Bestätigung per Tipp am lebenden Keycloak geprüft
  (`docs/m6/raw/ciba-live.txt`). Die Anmeldung der Seite war dabei ein
  Nachbau. Keycloak verlangt eine Bindungsnachricht ohne Leerzeichen.
- Offene Anfragen hält `assist-api` nur im Speicher (zwei Minuten). Nach
  einem Neustart wird erneut gefragt.
- Hauptschlüssel der Pforte: Datei oder OpenBao Transit
  (`ASSIST_GRANT_KEY_PROVIDER=openbao`). Unter `kritis` nur Transit über
  https. Associated Data ist dieselbe wie bei der Datei. Live geprüft gegen
  OpenBao 2.4.4 der Entwicklung (`tests/live/test_transit_live.py`).
- Offen:
  - Realm-Vorlage des Kerns: Client `papaia-connect` und Scope
    `aud-papaia-connect` für `assist-gate` (Vorschlag papaia 0002).

## Verworfene Alternativen

- Das Token der Web-Sitzung weiterreichen: Es fehlt in Kanälen und im
  Hintergrund, und es läge in Ereignissen der Datenbank.
- Jede Nutzung einzeln bestätigen: zu viel Komfortverlust.
- Freigaben in assist-core halten: Der Kern liest fremde Inhalte. Tokens hält
  nach ADR 0006 nur die Pforte.
