---
adr: 0064
title: Der Leser als eigener Dienst im abgeschotteten Netz des Add-ons
status: Proposed
date: 2026-11-23
tags:
  - sicherheit
  - netz
  - fremdinhalte
requirements: [AR-04, OP-02, SE-04]
supersedes: null
superseded_by: null
---

# 0064. Der Leser als eigener Dienst im abgeschotteten Netz des Add-ons

## Kontext

Fremdinhalt (Mails, Dokumente, Ergebnisse der Werkzeugserver) las bisher
`assist-core` selbst: Der Kern rief für den Auszug dasselbe Modell-Gateway mit
demselben Modulschlüssel auf wie für die Planung. Der Kern sitzt auf den Netzen
der Datenbank und des Gates. Seit die Werkzeuge je Zug für die Person des
Ereignisses aufgelöst werden (ADR 0060), liefern sie Ergebnisse in den Zug;
eine eingeschleuste Anweisung erreichte damit einen Prozess mit Datenrechten.
ASS-35-A1 verlangt: Der Dienst, der Fremdinhalt an ein Modell gibt, hat kein
Client-Geheimnis, keine Vollmacht und kein Netz zu Gate, Werkzeugservern oder
Datenbank; der Dienst, der Tokens hält, hat keinen Modellschlüssel.

Das Paket lieferte `assist-reader` nicht aus, weil ein Add-on bis
Vertragsgeneration 15 nur ein Netz hatte, an das der Kern Dienste anhängt
(Vorschlag papaia 0006). Der Kern ab 1.10.0 bietet Generation 16:
`networks.isolated`, interne Netze, an die er nur `litellm` anhängt.

## Entscheidung

1. **Eigener Dienst.** Das Paket liefert `assist-reader` aus. Der Kern schickt
   Aufgabe und Fremdtext an `POST /read` (`ASSIST_READER_URL`,
   `app.services.reader_link.ServiceReader`) und gibt Fremdinhalt nie an ein
   eigenes Modell. Ohne `ASSIST_READER_URL` (Entwicklungsstapel, ein Prozess)
   liest der Kern wie bisher selbst.
2. **Zwei Netze, beide intern.** `assist-reader-net` ist das abgeschottete
   Netz des Manifests (`networks.isolated`, Name
   `${PAPAIA_PROJECT:-papaia}-papaia-assist-reader-net`): der Leser und
   LiteLLM, sonst nichts. `assist-reader-call` hält den Leser und `assist-core`,
   sonst nichts. Der Leser teilt kein Netz mit Gate, API, Datenbank, Zeitdienst
   oder einem Kerndienst außer LiteLLM. `assist doctor --network`
   (`app.ops.network`) prüft die Regel: jedes Netz des Lesers intern, jedes nur
   mit LiteLLM oder nur mit `assist-core`, `assist-core` auf höchstens einem.
3. **Nichts in der Hand.** Der Leser bekommt nur Gateway-Adresse,
   Modulschlüssel des Gateways, Alias, Obergrenze der Einstufung,
   Sicherheitsprofil und sein PKI-Verzeichnis (nur Serverzertifikat). Kein
   DSN, kein Client- oder Aufrufergeheimnis, keine Vollmacht, kein Volume außer
   dem PKI-Verzeichnis. Das Gate, das die Tokens hält, hat keinen Modellschlüssel.
4. **Grenze prüfen.** Der Leser nimmt genau `task`, `content` und
   `data_class`, eine bekannte Aufgabe, höchstens `READER_MAX_CHARS` Zeichen
   und eine Klasse, die genau ein Wert der Plattformskala ist; alles andere ist
   422 `ASSIST-API-INVALID`. Die Klasse ist die Obergrenze der Leser-Route, mit
   der der Kern den Text begrenzt hat; der Leser nennt sie dem Modell-Gateway
   (`x-papaia-data-class`) und lehnt eine Klasse über seiner eigenen Obergrenze
   mit 503 `ASSIST-MODEL-DATA-CLASS` ab, ohne das Modell zu fragen. Eine Antwort außerhalb des Schemas wird verworfen
   (422 `ASSIST-READER-SCHEMA`) und je Aufgabe gezählt; Zähler und Logzeile
   nennen Aufgabe und Code, nie den Inhalt.
5. **Zweimal geprüft.** Der Kern nimmt nur die Felder zurück und prüft sie mit
   `reader.accept` erneut. Eine verworfene Antwort wird im Kern zu
   `ReaderRejectedError` (das Element fällt aus dem Zug, Journal
   `turn.reader_rejected`), ein Modellfehler beim Leser, ein nicht erreichbarer
   Leser und jede Antwort außerhalb des Vertrags zu `ModelError`. Keiner trägt
   den Text.
6. **Vertragsgeneration.** Das Manifest verlangt `addon_api: [14, 16]`. Ein Kern
   unter 16 meldet das Add-on `INCOMPATIBLE` und nennt die fehlende Generation.

## Folgen

- **Positiv**: Eine eingeschleuste Anweisung erreicht nur einen Prozess ohne
  Werkzeug, ohne Geheimnis außer dem Gateway-Schlüssel und ohne Weg zu Daten
  (ASS-35-A1); die Planung sieht nur den schemageprüften Auszug (ASS-35-A2).
- **Positiv**: Der Rohtext erscheint nur noch in der Anfrage des Lesers.
- **Negativ**: Der Leser trägt denselben Modulschlüssel wie der Kern; ein
  eigener Schlüssel je Dienst braucht eine Änderung der Schlüsselvergabe des
  Kerns.
- **Negativ**: Ein Dienst und ein Netz mehr; ein Zug mit Fremdinhalt macht einen
  Sprung mehr.
- **Offen**: Die Zusammenfassung „Was habe ich verpasst?“ (ADR 0057) und die
  Sperrlistenprüfung des Gedächtnisses fragen das Modell weiter aus dem Kern.
  Gruppenraumzeilen können Fremdinhalt sein (ASS-35-A4); ihr Weg über den
  Leser ist ein eigener Schritt.

## Verworfene Alternativen

- **`assist-core` im abgeschotteten Netz** — der Leser teilte das Netz dann mit
  einem Dienst mit Datenbank- und Gate-Zugang; die Regel „nur LiteLLM“ wäre
  aufgegeben.
- **LiteLLM im Netz der Add-on-Dienste lassen** — der Leser teilte das Netz mit
  Proxy, Identitätsanbieter, Audit und Mail-Relay.
- **Der Leser holt Arbeit aus der Datenbank** — gäbe ihm einen DSN.

## Rangfolge (Heft 7)

Rechtetreue und Vertraulichkeit: Wer Fremdinhalt liest, hat nichts in der
Hand. Dann Nutzen: Der Zug läuft wie bisher.

## Verweise

- ASS-35-A1, ASS-35-A2; ADR 0016, ADR 0032, ADR 0060; Vorschlag papaia 0006;
  papaia ADR 0026 (abgeschottete Add-on-Netze, Generation 16).
