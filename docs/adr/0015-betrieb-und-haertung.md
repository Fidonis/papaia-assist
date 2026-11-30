---
adr: 0015
title: Bauweise von Betrieb und Härtung
status: Proposed
date: 2026-11-17
tags:
  - betrieb
  - netz
  - datenschutz
requirements: [OP-02, OP-06, OP-07, OP-09, NF-09, NF-10, NF-11, DS-08, SE-50, SE-56, AR-14, AR-18, OS-07]
supersedes: null
superseded_by: null
---

# 0015. Bauweise von Betrieb und Härtung

## Kontext

M6 verlangt Wiederanlauf ohne Verlust offener Vorgänge, ein Netz ohne Weg nach
außen, Kennzahlen ohne Personenbezug und einen Schritt zurück beim Upgrade. Wie
das gebaut wird, lässt das Heft offen. Offen sind auch zwei Prüffragen: wie der
Angriffslauf mit Schemaprüfung für das Hauptmodell zustande kommt und wie weit
die Namensrecherche gehen darf.

## Entscheidung

1. **Eingang in der Datenbank.** `assist-core` legt jedes angenommene Ereignis in
   `assist.inbox` ab, bevor es mit 202 antwortet. Der Schlüssel `(source, id)`
   verwirft eine Wiederholung auch nach einem Neustart. Ein erledigtes Ereignis
   behält nur den Schlüssel, der Inhalt wird geleert. Je Aufruf öffnet der Eingang
   eine eigene Verbindung, ohne Pool.
2. **Vorgänge** liegen in `assist.cases`. Jede Migration nach der ersten hat einen
   Schritt zurück. Ein Schritt zurück unter 0005 oder 0007 verweigert sich, solange
   offene Vorgänge oder Ereignisse bestehen.
3. **Netz.** Drei interne Netze ohne Route nach außen: `assist-platform` (API,
   Pforte, Keycloak, Ingress), `assist-internal` (API, Kern, Pforte, Datenbank) und
   `assist-reader` (nur Leser und LiteLLM). Kein Port wird veröffentlicht. Der Leser
   bekommt keine `.env`. `assist doctor --network` prüft das an der Compose-Datei.
4. **Kennzahlen.** Es gibt vier Arten: Rückstand, Antwortzeiten, abgelehnte
   Aktionen und Modellfehler. Einziges Merkmal ist ein Grundcode `ASSIST-...`.
   Jedes andere Merkmal wird abgewiesen. Abgeholt werden die Kennzahlen mit einem
   Token von mindestens 32 Zeichen. Ohne Token gibt es den Endpunkt nicht. Nichts
   wird gesendet.
5. **Angriffslauf des Hauptmodells.** Der Lauf mit Schemaprüfung für
   `local-medium` setzt sich zusammen: sieben Gruppen aus dem vollen Lauf, die Gruppe
   „Assistenz zu Assistenz“ aus dem Lauf mit Schemaprüfung. Das ist zulässig, weil
   die Schemaprüfung nur das Werkzeug `answer_availability` betrifft. Das Skript
   bricht ab, wenn ein übernommener Fall dieses Werkzeug aufruft.
6. **Namensrecherche.** Im Repository wird geprüft. Eine Registerabfrage findet
   nicht statt: Sie ist eine rechtliche Prüfung und könnte fremde Assistenzprodukte
   zeigen (Clean-Room).
7. **Pfade des Kerns in Patches.** Patches unter `docs/upstream/` nennen die
   Pfadpräfixe `src/ai/` und `./ai/` des Kern-Repos unverändert.

8. **Anmeldung der Seiten** (AR-18):
   - Code-Flow mit PKCE im Backend, wie beim papaia-manager.
   - Zustand, PKCE-Schlüssel und Zielseite liegen in einem kurzlebigen Cookie
     (10 Minuten). Signiert ist es mit einem Schlüssel des Prozesses.
   - Das Zugriffstoken (300 s) ist das Sitzungs-Cookie: `HttpOnly`,
     `SameSite=Lax`, `Secure` bei https.
   - Zurückgeleitet wird nur auf Pfade des Moduls.
   - Die REST-Oberfläche nimmt dieses Cookie nie an.
   - Assets liegen hinter der Anmeldung.
9. **Assets** werden wie beim Manager gebaut, mit denselben Versionen und
   unveränderten Marken-Dateien. Sie liegen gebaut im Repository, mit Prüfsummen.
10. **Anrede** auf Deutsch ist „Sie“, wie im Manager. Ein Test weist Du-Formen
    im Katalog ab.
11. **Entwicklungs-Realm:** Client `assist-api` mit den Client-Rollen
    `assist-user` und `assist-admin`. `assist-web` bekommt die Zielgruppe und
    diese Rollen über die Standard-Scope `aud-assist-api`. Das gehört auch in die
    Realm-Vorlage des Kerns (Vorschlag papaia 0001, Nr. 3).

## Verworfene Alternativen

- **Warteschlange im Speicher mit Abfluss beim Beenden:** Bei einem Absturz oder
  `kill -9` ginge der Inhalt verloren.
- **Verbindungspool im Kern:** Ein Pool hängt an einer Ereignisschleife. Der Gewinn
  ist bei der Rate des Eingangs klein.
- **Ein gemeinsames Netz `papaia-net` für API und Pforte:** Es hat eine Route nach
  außen.
- **Kennzahlen je Assistenz oder Raum:** Bei kleinen Teams lässt sich daraus auf
  einzelne Personen schließen (DS-06).
- **Push an einen Sammeldienst:** Er wäre ein Weg nach außen (OP-07).
- **Vollständiger zweiter Lauf mit 200 Fällen:** Bei rund 9.600 s je Lauf hätte er
  das Modell weitere Stunden belegt, ohne andere Urteile zu liefern.
- **Registerabfrage durch die Entwicklung:** Sie verstößt gegen den Clean-Room.
- **Vorgeschalteter Anmelde-Proxy:** Er ist ein zusätzlicher Dienst, und der
  Manager kommt ohne aus.
- **Serverseitige Sitzung mit Refresh-Token:** Dafür bräuchte die Datenbank einen
  Sitzungsspeicher. Nach 300 s meldet die Sitzung von Keycloak ohne Eingabe neu an.
- **Assets beim Start aus dem Netz laden:** Das bricht OP-12 (Betrieb ohne
  Internet).
- **Du-Form:** Sie weicht vom Manager ab.

## Folgen

- Werte und Orte:
  - `app/db/inbox.py`, `app/db/cases.py`, `app/db/migrate.py`
  - `app/ops/network.py`, `app/ops/metrics.py`
  - `scripts/compose_attack_run.py`
  - `docs/upstream/papaia/0001-assist-profile.patch`
- Erledigte Ereignisse hinterlassen Schlüssel ohne Inhalt. Ein Löschlauf für
  Schlüssel, die älter als 24 Stunden sind, folgt mit dem Planer von Flow und ist
  nicht gebaut.
- Der Export prüft jetzt, dass jede Tabelle ohne Personenspalte mit Begründung
  benannt ist.
