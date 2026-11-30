---
adr: 0036
title: Apps aus Studio als Fähigkeiten der Assistenz, signierter Kontext und Gruppenräume
status: Proposed
date: 2026-11-20
tags:
  - werkzeuge
  - pforte
  - zielgruppe
requirements: [SE-02, SE-10, SE-11, SE-12, SE-14, SE-26, AR-05, AR-08, AR-09, FA-73]
supersedes: null
superseded_by: null
---

# 0036. Apps aus Studio als Fähigkeiten, signierter Kontext und Gruppenräume

## Kontext

Die Assistenz ist in die Kanäle eingebettet, die Menschen ohnehin nutzen
(Chat, Gruppenräume, Mail). Studio stellt Apps, deren Verantwortliche das
erlaubt haben und deren Version geprüft ist, über einen eigenen Kanal bereit
(`/gw/v1/assistant/mcp`, Studio ADR-0072, Vorschläge ASSIST-P01 und
ASSIST-P02 im Studio-Repository). Der Kanal verlangt neben dem Token der
Person für genau eine Zielgruppe (`papaia-studio-assist`) den signierten
Kontext `X-Papaia-Assist-Context`, den ADR 0006 vorgesehen, aber noch nicht
gebaut hatte.

Die Produktverantwortung hat am 20.11.2026 entschieden:

- Gruppenräume: Die Assistenz schickt die Mitglieder mit. Eine Antwort zeigt
  den kleinsten gemeinsamen Nenner der Rechte aller Mitglieder, bis 100
  Mitglieder; darüber nur öffentliche Inhalte. Fehlt einem Mitglied ein
  Recht, wird die Antwort zusammengefasst (`group_summary`), nicht ganz
  verweigert.
- WhatsApp bleibt draußen (vielleicht später als Erweiterung).

## Entscheidung

1. **Signierter Kontext.** Die Pforte signiert für Server mit `context: true`
   im Verzeichnis (ADR 0032) jede einzelne Anfrage: kompakte JWS, ES256,
   `typ: papaia-assist-context+jwt`, `kid` = Fingerabdruck nach RFC 7638.
   Inhalt: `iss` (`ASSIST_CONTEXT_ISSUER`), `aud` (Zielgruppe des Servers),
   `sub` (aus dem Token), `act.sub` (`assist:<Kennung>`), `ty_tok`
   (SHA-256 des Tokens, base64url), `ty_room`, `iat`/`exp` (60 s) und eine
   neue `jti` je Anfrage. Der Schlüssel (`ASSIST_CONTEXT_KEY_FILE`, P-256)
   liegt nur bei der Pforte. Den öffentlichen Schlüsselsatz liefert
   `assist-gate` unter `/context/jwks.json` und
   `python -m app.services.main assist-context-jwks`. Listen für die Seiten
   tragen als handelnde Partei `assist:assist-gate`.
2. **Raum aus dem Kanal.** Der Kern bildet den Raum aus der Mitgliederliste,
   die der Kanal mit dem Ereignis meldet, nie aus Text. Kanal-Kennungen werden
   über `ASSIST_MEMBER_PERSONS` auf `person_id` abgebildet; wer nicht
   abgebildet ist (Gäste, Fremdkonten), steht mit einem festen Platzhalter
   darin, der keiner Person entspricht. Niemand wird weggelassen. Die eigene
   `person_id` der Person nimmt die Pforte aus dem getauschten Token.
3. **Mitgliederliste (`ty_participants`).** Bis 100 Mitglieder `count` und
   `person_ids` (die Person zuerst, ohne Doppelte); darüber nur `count`. Fehlt
   die eigene `person_id`, entfällt die Liste: Der Server antwortet dann nur
   öffentlich. Direktgespräche tragen keine Liste.
4. **Antwort im Gruppenraum.** Ein Server mit `group_answers: true` bewertet
   den Raum selbst. Seine Antwort darf in den Gruppenraum, wenn er sie in der
   einen Gruppenform liefert (`room`, `abstracted`, `columns`, `rows`,
   `count`, `truncated`, `link`, `data_class`) und alle Mitglieder benannt
   waren oder die Antwort öffentlich ist. Die Antwort bleibt nur dann im Raum,
   wenn jeder Lesezugriff des Zuges so bewertet wurde, keine Freigabe offen
   ist und die Klasse unter der Obergrenze des Raums liegt. Sonst gilt
   ADR 0007: neutraler Hinweis im Raum, Inhalt per Direktnachricht. Eine
   zusammengefasste Antwort bekommt per Code einen festen Satz mit dem Link
   der App (nur Links auf den Server selbst); kein Satz nennt ein Mitglied.
5. **Klasse.** Die Pforte übernimmt die Klasse, die ein Werkzeug und eine
   Antwort angeben (`_meta["papaia/data_class"]`, Klassen der Suite auf die
   vier Stufen abgebildet), nie unter der angekündigten. Über der Klasse des
   Servers im Verzeichnis wird ein Werkzeug nicht angeboten und eine Antwort
   abgewiesen (`ASSIST-TOOLS-CLASS`).
6. **Fingerabdruck.** Für Server mit Kontext hält die Freigabe den
   Vertrags-Fingerabdruck `_meta["papaia/contract_digest"]` mit Name, Schema
   und Hinweisen. Die Texte folgen der Sprache der Person; der Vertrag nicht.
7. **Ablehnungen.** `room_class`, `context_participants` und `unavailable`
   werden zu `ASSIST-TOOLS-ROOM`, `rate_limited` zu `ASSIST-TOOLS-BUSY`. Die
   Assistenz fragt nie mit kleineren Listen nach, um herauszufinden, wem ein
   Recht fehlt.
8. **Entwürfe.** Ein Server mit `drafts_url` bereitet private App-Entwürfe
   vor. Nur im Direktgespräch, nur nach der festen Einleitung
   („App-Entwurf:“), nur nach „ja“ auf der Karte, die die Beschreibung
   unverändert zeigt. Aktionstyp `app.draft` (eigener Bereich), Not-Aus wirkt
   in Kern und Pforte. Der Server legt nichts an: Er liefert einen Link; der
   Entwurf entsteht erst, wenn die Person ihn öffnet und dort bestätigt.
9. **Zählen statt Protokoll.** Aufrufe und Entwürfe werden wie in ADR 0032
   je Person, Tag, Werkzeug und Ergebnis gezählt; Studio führt das
   Einzelprotokoll.
10. **WhatsApp** bleibt außen vor; der Versuch unter `spikes/` ist unberührt.

## Folgen

- **Positiv**: Fragen an geprüfte Apps lassen sich im Kanal beantworten, mit
  den Rechten der Person und ohne neues Geheimnis außer dem Kontextschlüssel.
- **Positiv**: Gruppenräume bekommen gemeinsame Antworten, wo alle sie sehen
  dürfen; sonst eine Zusammenfassung mit Link statt nur eines Hinweises.
- **Negativ**: ADR 0007 gilt für solche Antworten nicht mehr vollständig.
  Wer zwischen der Meldung der Mitglieder und dem Senden beitritt, sieht eine
  Antwort, die für die vorherigen Mitglieder bewertet wurde (S5: zwei Lecks
  in 500 Läufen bei frischer Abfrage). Die Produktverantwortung trägt dieses
  Restrisiko mit der Entscheidung vom 20.11.2026; Mail und andere Server bleiben
  bei ADR 0007.
- **Negativ**: Die Abbildung Kanal-Kennung auf `person_id` ist eine Liste in
  der Installation, bis die Plattform ein Verzeichnis dafür hat. Fehlt ein
  Eintrag, wird die Antwort kleiner, nie größer.
- **Negativ**: Beim Vertrags-Fingerabdruck pinnt die Freigabe Beschreibung und
  Titel nicht. Das gilt nur für Server, die die Installation mit `context`
  als Teil der Plattform einträgt.
- **Neutral**: Offene Karten für Entwürfe leben im Prozess von `assist-core`;
  ein Neustart verwirft sie.

## Verworfene Alternativen

- **Ein Kontext je Gespräch statt je Anfrage** — Studio nimmt jede `jti` nur
  einmal an; eine MCP-Sitzung braucht mehrere Anfragen.
- **Mitglieder weglassen, die keine `person_id` haben** — die Antwort würde
  größer als erlaubt.
- **Schreibende Studio-Werkzeuge direkt** — Wirkung auf andere bleibt ein
  Ablauf in Flow (AR-09); Entwürfe sind privat und entstehen erst in Studio.

## Rangfolge (Heft 7)

Rechtetreue und Vertraulichkeit (kleinster gemeinsamer Nenner, nichts ohne
Liste über öffentlich), dann Nutzen.

## Verweise

- ADR 0006, 0007, 0016, 0032; Studio ADR-0072, ASSIST-P01, ASSIST-P02,
  CORE-P03 (Realm-Client, Sache des Kerns).
- Nachweis gegen Nachbau, nicht am lebenden System:
  `tests/unit/test_suite_context.py`, `tests/guarantee/test_room_answers_turn.py`,
  `tests/unit/test_core_worker.py`.
