---
adr: 0039
title: Erteilungsseite der Vollmacht am Halter mit Rücksprung
status: Proposed
date: 2026-11-22
tags:
  - sicherheit
  - oberflaeche
requirements: [SE-03, SE-04, SE-56]
supersedes: null
superseded_by: null
---

# 0039. Erteilungsseite der Vollmacht am Halter mit Rücksprung

## Kontext

Eine Vollmacht ist das Offline-Token einer Person am Client `assist-gate` mit
erklärten Zwecken (`assist.event`, `assist.tools`, `assist.room-check`). Sie
wird nur an einer Stelle erteilt: am Halter, Ziel `assistant:delegation`. Die
Karte im Gespräch, „Vollmacht erteilen“ und „Erneuern“ in Mein Bereich führen
alle dorthin, mit `return_to=<from>`. Die Person gibt ihr Kennwort genau
einmal ein. Die Quittung nennt das Ablaufdatum aus der geltenden Lebensdauer
der Plattform (Vorgabe 180 Tage, je Installation einstellbar), nie eine Zahl
im Code. Zwecke beim selben Halter werden einzeln entzogen, nie über die
Einwilligung des Clients.

## Entscheidung

1. **Seite in assist-api, Einlösung in assist-gate.** `GET /delegation` zeigt
   die Karte (drei Zwecke im Klartext, nur der erste vorbelegt, keine
   Zeile für Flow, Hinweis „Die Vollmacht für Ihre Abläufe erteilen Sie in
   Flow.“ mit Verweis auf `flow:delegation`). `POST /delegation` startet den
   Code-Fluss mit PKCE am Client `assist-gate` mit `prompt=login` und
   `max_age=300`. Den Code löst nur das Tor mit seinem Client-Geheimnis ein;
   es prüft Person und `auth_time` (höchstens 300 s alt) und beendet ein
   Token, das die Regeln nicht erfüllt, sofort.
2. **Rücksprung nur im Katalog.** `return_to` ist ein `from`-Wert; aufgelöst
   wird er nur über `public_url` und die Zielmuster aus `services.json`
   (Regeln und Testvektoren wie `resolve_from` des Kits). Alles andere wird
   ohne Meldung verworfen; dann führt der Rücksprung auf die Startseite von
   Assistant. Nach der Erteilung und beim Abbruch antwortet die Seite mit
   `303` auf diese Adresse; Mein Bereich behält seine Eingaben selbst.
3. **Quittung.** Der Rücksprung trägt `delegation_until=<JJJJ-MM-TT>`, das
   Ende, das das Tor ablegt: Erteilung plus `delegations.max_days` aus dem
   Katalog (sonst Vorgabe des Sicherheitsprofils, 180 bzw. 30 Tage). Die
   Seiten von Assistant zeigen daraus „Vollmacht erteilt bis <Datum>.“, Mein
   Bereich ebenso. Fehlt der Katalog, beginnt keine Erteilung.
4. **Ablage.** Tabelle `assist.delegations` (nur `assist_gate`); das Token
   versiegelt wie die Registerfreigabe, die zugeordneten Daten binden Kennung,
   Person und die sortierten Zwecke, ein erweitertes `purposes` öffnet nicht.
   Eine neue Erteilung derselben Zwecke ersetzt die alte und beendet deren
   Token.
5. **Entzug je Zweck.** `DELETE /api/v1/me/delegations/{id}/{purpose}` mit dem
   Token der Person, ohne frische Anmeldung. Das Tor nimmt den Zweck heraus
   und versiegelt neu; der letzte Zweck widerruft das Token am Anmeldedienst
   (RFC 7009, `revoke`) und löscht das versiegelte Material. Die Einwilligung
   des Clients bleibt unberührt.
6. **Audit.** Erteilung und Entzug schreiben je eine Zeile
   `delegation_granted` bzw. `delegation_revoked` (`papaia.audit/1`) mit der
   Korrelationskennung, Kennung der Vollmacht, ohne Token und ohne Code.

7. **Was die Anmeldung verlangt.** Nur `openid offline_access`. Der Realm des
   Kerns gibt keinem Client, der Token tauscht, eine eigene Zielgruppe
   (`aud-assist-gate` gibt es dort nicht). Keycloak tauscht ein Token für den
   Client, dem es ausgestellt wurde. Das Tor prüft deshalb nach jeder Erneuerung
   `azp` (es selbst) und `sub` (die Person der Vollmacht), bevor es tauscht.
   Lehnt der Anmeldedienst die Anmeldung ab, sagt die Seite, dass nichts erteilt
   wurde; nur der Abbruch durch die Person führt ohne Meldung zurück.
8. **Erneuerung.** Der Realm des Kerns nimmt ein Offline-Token nur einmal an
   (`revokeRefreshToken`, Wiederverwendung 0): Jede Erneuerung bringt das nächste,
   ein zweimal vorgelegtes Token beendet die Sitzung. Für Vollmacht und
   Registerfreigabe gilt deshalb (`app.auth.renewal`):
   - Eine Sperre je Person in der Datenbank ordnet alle Prozesse des Tors. Unter
     ihr laufen auch Erteilung, Ersatz und Entzug. Erneuerungen haben eigene
     Verbindungen: Hängt der Anmeldedienst, sehen, erteilen und entziehen andere
     Personen weiter. Anfrage, Ablage und Warten auf die Sperre haben je eine
     Frist; wer zu lange wartet, bekommt `ASSIST-GRANT-IDP`, die Vollmacht bleibt.
   - Das neue Token ersetzt das alte, bevor das Zugriffstoken verwendet wird.
   - Nach `invalid_grant` gilt die Vollmacht als verloren, auch nach dem Einspielen
     einer Sicherung von vor der letzten Erneuerung, ebenso wenn das neue Token
     nicht abgelegt werden kann. Eine
     verlorene Vollmacht wird sofort entfernt, die Person sieht
     `ASSIST-GRANT-MISSING` mit dem Weg zur neuen Erteilung.
   - Kommt keine Antwort oder sagt sie nichts über die Vollmacht (Zeitablauf,
     Serverfehler, abgelehnter Client, falsche Adresse), bleibt sie bestehen, ebenso
     wenn der Prozess mitten in der Erneuerung stirbt. Jede weitere Nutzung legt das
     gespeicherte Token erneut vor, bis eine Antwort ankommt; danach nie wieder.
     Hatte der Anmeldedienst es für eine verlorene Antwort schon verbraucht, lehnt er
     ab, und die Vollmacht ist verloren, wie sie es bei sofortiger Aufgabe auch wäre.
     Hatte er nicht, bleibt sie erhalten; ein Neustart des Anmeldedienstes oder des
     Tors kostet so niemanden die Vollmacht. Ein Vermerk „wird erneuert“ in der
     Datenbank schützt nichts darüber hinaus und entfällt deshalb.
   - Ende und Zwecke ändert eine Erneuerung nicht. Erinnerungen bei Eingang werden
     bei einem stummen Anmeldedienst nicht angehalten, sie warten.

9. **Werkzeuge und Abläufe im Gespräch.** Der Zweck `assist.tools` gilt für
   Werkzeuge und Abläufe im Gespräch, die Personensuche und die Prüfung von
   Verweisen in Erinnerungen; der Text der Seite nennt Funktionen (so heißen
   Werkzeuge in der Oberfläche), Abläufe und Verweise und sagt, dass Assistant mit den Rechten der Person handelt. Bis
   0.1.0 nannte er nur die Verweise, und Werkzeuge verlangten die
   Registerfreigabe (ADR 0027), die ohne Verbindungsregister niemand erteilen
   kann. Es gilt:
   - Jeder Zweck dient nur seiner Nutzung. Die Zielgruppen bleiben die der
     freigegebenen Werkzeugserver, von Flow und der Personensuche, eine je
     Tausch; das Register selbst erreicht eine Vollmacht nie. Freigabe je
     Werkzeug, Bestätigung beim Schreiben, Grenzen und Raumregeln gelten
     unverändert.
   - Eine Registerfreigabe geht vor. Die Vollmacht tritt nur ein, wenn die Person
     nie eine erteilt hat: Es gibt weder eine Zeile in `assist.sealed_grants`, auch
     keine abgelaufene, noch ein vermerktes Ende in `assist.grant_revocations`. Das
     Tor vermerkt dort seit Migration 0046 jedes Ende, auch einen Verlust.
   - `wording` hält fest, unter welchem Text die Vollmacht erteilt wurde, und ist
     mit versiegelt. Eine ältere gilt für Werkzeuge als nicht erteilt; ihre anderen
     Zwecke bleiben.
   - Wo eine Freigabe nur Stunden gilt (`kritis`, `ASSIST_APPROVAL_WINDOW_HOURS`),
     gilt die Vollmacht für Werkzeuge ebenfalls nur so lange ab der Erteilung.
   - Nach einem Entzug entsteht kein neues Token, und das Tor gibt auch das im
     Speicher nicht mehr heraus. Ein Token, das ein Werkzeugserver schon hat,
     gilt dort bis zu seinem Ende, im Realm des Kerns höchstens 240 s.
10. **Audit der Einlösung.** Jede Erneuerung für einen Zweck schreibt eine Zeile
    `delegation_redeemed` mit dem Zweck als `catalog_id` und der Kennung der
    Vollmacht, ohne Token. Aufrufe, die das Token im Speicher nutzen, lösen nichts
    ein und schreiben keine. Geht eine Vollmacht verloren, steht das als
    `delegation_revoked` mit der Operation `delegation.lost` im Protokoll; ein
    eigenes Ereignis kennt `papaia.audit/1` dafür nicht.

## Folgen

- `assist-api` liest `services.json` schreibgeschützt
  (`ASSIST_PLATFORM_CATALOG`, Verzeichnis `$PAPAIA_CONFIG_DIR/platform`).
- Das eingebundene Kit 0.1.0 kennt `delegations` im Katalog noch nicht und
  lehnt die Datei sonst ab; bis zur Anhebung liest Assistant die benötigten
  Felder selbst unter denselben Grenzen. Mit dem Kit, das `resolve_from`,
  `delegation_url` und die Lebensdauer liefert, wird `app.auth.platform_catalog`
  durch dessen Funktionen ersetzt.
- Vollmachten und Registerfreigaben aus derselben Browser-Sitzung teilen am
  Anmeldedienst eine Offline-Sitzung (`sid`), nachgewiesen am 29.12.2026 an
  Keycloak 26.7.0 mit dem Realm des Kerns 1.16.0 (sicherheit 1.10). Sie erneuern
  unabhängig voneinander, aber das Ende eines ihrer Tokens beendet alle.
  - Ein Entzug wirkt in Assistant sofort (Zeile und Token sind weg), am
    Anmeldedienst mit der letzten Erteilung dieser Sitzung. Sonst nähme ein Ersatz
    oder Entzug die anderen mit. Prüfung und Entfernen laufen unter einer Sperre je
    Person über beide Tabellen.
  - Lässt sich nicht feststellen, ob noch jemand die Sitzung braucht, wird sie
    beendet. Ausnahme ist der Ersatz durch eine neue Erteilung, die das träfe: Dann
    läuft die alte Sitzung aus, das Tor protokolliert es.
  - Lehnt der Anmeldedienst ein Token ab (Punkt 8), ist die Sitzung für alle
    Erteilungen daraus vorbei. Das Tor entfernt sie sofort mit, damit die Person
    sieht, welche sie neu erteilen muss. Aus demselben Browser geht das sofort.
  - Eine entzogene Erteilung, die eine Sicherung zurückbringt, fängt nicht das Tor ab,
    sondern der Kern: Er macht nach jeder Wiederherstellung die älteren Sitzungen und
    Zustimmungen ungültig.
  - Wird eine ausgeschiedene Person gelöscht oder auf der Seite „Werkzeugserver“
    entfernt, beendet das Tor erst jede ihrer Sitzungen
    am Anmeldedienst, dann löscht es die Zeilen. Als erledigt zählt auch, dass er
    das Token nicht kennt oder keinen Widerruf anbietet (404, 405). Antwortet er nicht
    oder lehnt er das Tor als Client ab, wartet die Löschung dieser Person auf den nächsten
    Lauf (`retention.held` mit dem Grund), höchstens sieben Tage; danach wird gelöscht und die
    Sitzung läuft von selbst aus (`retention.sessions_left`).

## Nachtrag 2026-12-29: Ende der Sitzung über die interne Adresse

10. **Adressen.** Jeder Aufruf eines Dienstes geht an die Endpunkte neben
    `ASSIST_OIDC_TOKEN_URL` (`app.auth.endpoints.back_channel`), auch `revoke` und
    die Anfrage einer Freigabe (CIBA). Vorher gingen diese beiden an den Issuer,
    also die Adresse des Browsers; ein Container erreicht sie nicht überall, und
    die Sitzung aus Punkt 5 blieb am Anmeldedienst stehen. Seiten für den Browser
    und die Prüfung von `iss` und `aud` bleiben beim Issuer.
11. **Neuer Versuch.** Endet die Sitzung nicht, versucht das Tor es einen Tag lang
    erneut (`END_AGAIN_S`). Der Zweck ist sofort entzogen. Vor jedem Versuch prüft
    das Tor unter der Sperre der Person, dass keine neue Vollmacht dieselbe Sitzung
    nutzt. Das Token wartet nur im Arbeitsspeicher; nach einem Neustart des Tors hält
    es niemand mehr, und die Sitzung läuft am Anmeldedienst ab. Eine Ablage in
    `assist-db` wäre dauerhaft, hielte aber ein entzogenes Token vor.
