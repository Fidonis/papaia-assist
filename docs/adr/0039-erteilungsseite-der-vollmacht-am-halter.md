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
   die Karte (drei Zwecke im Klartext, der dritte nicht vorbelegt, keine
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

## Folgen

- `assist-api` liest `services.json` schreibgeschützt
  (`ASSIST_PLATFORM_CATALOG`, Verzeichnis `$PAPAIA_CONFIG_DIR/platform`).
- Das eingebundene Kit 0.1.0 kennt `delegations` im Katalog noch nicht und
  lehnt die Datei sonst ab; bis zur Anhebung liest Assistant die benötigten
  Felder selbst unter denselben Grenzen. Mit dem Kit, das `resolve_from`,
  `delegation_url` und die Lebensdauer liefert, wird `app.auth.platform_catalog`
  durch dessen Funktionen ersetzt.
- Ob der Widerruf eines Offline-Tokens am Anmeldedienst andere Vollmachten
  derselben Person am selben Client unberührt lässt, ist live nachzuweisen
  (sicherheit 1.10, vor Stufe 2).
- Die Einlösung je Schritt (Erneuerung, Tausch, Audit `delegation_redeemed`)
  folgt mit den Anlassregeln.
