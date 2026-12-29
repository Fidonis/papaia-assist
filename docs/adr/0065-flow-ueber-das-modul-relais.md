---
adr: 0065
title: Flow über das Modul-Relais, Adresse aus dem Katalogeintrag
status: Proposed
date: 2026-11-24
tags:
  - flow
  - netz
  - sicherheit
requirements: [AR-09, SE-02, SE-25, OP-01, OP-02, OP-11]
supersedes: null
superseded_by: null
---

# 0065. Flow über das Modul-Relais, Adresse aus dem Katalogeintrag

## Kontext

Das installierte Paket hatte weder eine Adresse von Flow noch einen Netzweg
dorthin: `ASSIST_FLOW_URL` setzte nur der Entwicklungsstapel. Flow bietet seine
Schnittstelle anderen Modulen nur über das Relais `flow-module-relay:8080` im
internen Netz `${PAPAIA_PROJECT:-papaia}-papaia-flow-modules` an (Flow ADR 0127,
0173); dem App-Netz von Flow beizutreten, lehnt der Kern ab. Das Relais läuft,
sobald Flow läuft, und leitet nur die gelisteten Routen für die gelisteten
Aufrufer weiter, darunter `assist-gate`. Der Kern ab Vertragsgeneration 17
liest `networks.join_addons[].network`: Er lässt die genannten Dienste genau
dem Netz beitreten, das das Ziel über einen `exposes`-Eintrag anbietet, und
rendert den Eintrag `flow.runs` mit der Adresse des Relais in
`platform/services.json`.

## Entscheidung

1. **Ein Dienst, ein Netz.** Das Manifest verlangt Generation 17 und nur sie
   (Generationen sind additiv; ein älterer Kern muss ablehnen, statt das App-Netz
   von Flow zu nehmen) und nennt einen Beitritt: `assist-gate` zu
   `${PAPAIA_PROJECT:-papaia}-papaia-flow-modules`. Kein anderer Dienst des
   Assistant, kein anderes Netz von Flow oder eines anderen Add-ons. Flow bleibt
   optional; ohne Flow überspringt der Kern den Beitritt.
2. **Adresse aus dem Katalog.** `app.services.flow_address` liest den Eintrag
   `flow.runs` und nimmt ihn nur, wenn er `rest` ist, das Token der Person
   verlangt, die Zielgruppe `flow` nennt, `assist-gate` als Aufrufer zulässt,
   sofern er Aufrufer nennt, und eine Adresse aus Schema, Host und Port hat.
   Das Paket nennt keinen Host von Flow; `ASSIST_FLOW_URL` bleibt dem
   Entwicklungsstapel vorbehalten.
3. **TLS aus der Plattform-PKI.** Mit `PAPAIA_PKI_DIR` dient jeder interne
   Listener TLS, das Relais auch; die Adresse wird mit https genommen und mit
   der CA der Plattform geprüft (`ASSIST_FLOW_CA_FILE`). Unter `kritis` beendet
   eine Adresse ohne TLS den Start.
4. **Token der Person.** Jeder Aufruf trägt das Token der Person, getauscht für
   die Zielgruppe `flow` (ADR 0027, 0029); kein Dienstkonto, kein neuer Client,
   keine neue Rolle.
5. **Flow installiert oder nicht.** `assist-api`, `assist-core` und
   `assist-gate` lesen beim Start denselben Katalog: Gibt es den Eintrag, ist
   Flow installiert (Stufen bis zur Freigabe, Seite „Abläufe“, Abläufe im
   Gespräch). Sonst wird nichts von Flow angeboten, die Stufen bleiben unter
   der Grenze ohne Flow, und das Gate antwortet auf Freigabe oder Start mit
   `ASSIST-WORKFLOW-NOT-RELEASED`, ohne ein Token zu tauschen (ASS-31-A4).
   `assist-core` liest den Katalog nur dafür; seine Werkzeuge kommen weiter
   allein über das Gate (ADR 0060).

## Folgen

- Der Beitritt entsteht, wenn der Kern den Assistant startet. Wird Flow später
  installiert, ist `papaia-ctl addon start papaia-assist` nötig; die Dienste
  entscheiden ebenfalls beim Start.
- Ein Kern unter Generation 17 lehnt das Paket ab.
- Die Beispielsätze der Abläufe (`/api/v1/exposed/workflows`) leitet das Relais
  nicht weiter; das Gate fällt dann wie bisher auf den Titel zurück. Ein
  Vorschlag an Flow ist nötig, wenn die Sätze über das Relais kommen sollen.
- Der Test `make test-core-render` rendert die Überschreibungen mit einem Kern
  und dem Paket von Flow; der Lebendtest `tests/live/test_flow_relay_live.py`
  braucht eine Installation mit beiden.

## Nachtrag 2026-12-14: Schema und Host aus dem Eintrag (#18)

Punkt 3 gilt so nicht mehr. Der Kern 1.13 setzt `PAPAIA_PKI_DIR` auf jeder
Installation, auch unter `standard`; das Relais dient TLS aber nur unter
`kritis` (Fidonis/papaia-flow#38). Der Kern rendert den Eintrag `flow.runs`
entsprechend: unter `standard` `http://flow-module-relay:8080/`, unter
`kritis` `https://papaia-flow-api:8080/`, mit dem Namen, den das Zertifikat
deckt. Aus `PAPAIA_PKI_DIR` https abzuleiten, traf unter `standard` ein Relais
ohne TLS und unter `kritis` einen Namen, den das Zertifikat nicht deckt.

`app.services.flow_address` nimmt Schema, Host, Port und Pfad deshalb so, wie
der Eintrag sie nennt, und leitet nichts aus `PAPAIA_PKI_DIR` ab. Die CA der
Plattform (`ASSIST_FLOW_CA_FILE`) prüft weiter jede https-Adresse. Unter
`kritis` beendet eine Adresse ohne TLS weiterhin den Start, aus dem Katalog wie
aus `ASSIST_FLOW_URL`.

## Nachtrag 2026-12-29: Auch die Werkzeuge von Flow kommen über das Relais

Der Eintrag `flow.use` nannte bis Flow 0.2 `flow-api` in Flows Anwendungsnetz, dem
assist-gate nicht beitreten darf; kein Werkzeug von Flow war im Gespräch erreichbar.
Flow 0.3.0 nennt das Relais (`flow-module-relay:8080/mcp/use`). Die Erteilung je
Werkzeug hält die Adresse fest und ist deshalb nach dem Upgrade neu zu geben.

`tests/repo/test_tool_server_reach.py` vergleicht ohne Docker, ob assist-gate mit dem
Dienst jedes Eintrags ein Netz teilt und ob das Relais den Pfad weiterleitet. Die
Werkzeugserver anderer Add-ons (Data, Studio, Paperless), die Websuche und die
Wissenskarte teilen kein Netz mit assist-gate; das bleibt in 0.2.0 offen und steht
unter „Known issues".
