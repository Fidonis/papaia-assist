---
adr: 0034
title: Hinweise aus Abläufen im Chatfenster
status: Proposed
date: 2026-11-20
tags:
  - flow
  - chatfenster
  - fremdinhalt
  - notstopp
requirements: [AR-02, AR-03, AR-08, SE-10, SE-14, SE-52, FA-73, DS-05, DS-08, NF-09, OP-09]
supersedes: null
superseded_by: null
---

# 0034. Hinweise aus Abläufen im Chatfenster

## Kontext

Flow benachrichtigt Personen über Nachrichten aus Abläufen und über Freigaben.
Ein Kanal der Art `webhook` übergibt jede Zustellung als ein signiertes
Ereignis an ein anderes Modul (Flow ADR 0119; Vertrag der empfangenden Seite:
`docs/providers/notification-webhook.md` im Repository von Flow). Das Ereignis
trägt nur einen Verweis: Person, Titel, Dringlichkeit und eine Adresse in
Flows Konsole.

Die Person soll einen solchen Hinweis dort sehen, wo sie mit ihrer Assistenz
arbeitet: im Chatfenster. Bisher rief Flow die Assistenz nie von sich aus an;
die Pforte fragt Flow, nicht umgekehrt.

Grenzen: Der Garantiesatz bleibt unverändert. Der Umschlag ist fremder Inhalt
und darf nie als Anweisung an die Assistenz wirken. Notstopp, Zielgruppenregel
und Governance-Kette gelten.

## Entscheidung

1. **Eingang in `assist-api`.** `POST /hooks/flow` liegt im Dienst, der das
   Chatfenster als Kanal führt. Nur er schreibt das Gespräch in `assist-db`,
   und nur er ist unter der öffentlichen Adresse per TLS erreichbar; Flows
   Anbieter `http` sendet nur an solche Adressen. Der Aufruf trägt keine
   Anmeldung einer Person, sondern die Signatur mit dem gemeinsamen Geheimnis,
   wie die Antworten des Kerns (`/channel/send`) und die Meldungen des
   Anmeldedienstes (`/ciba/notify`).
2. **Ohne Geheimnis kein Eingang.** `ASSIST_FLOW_NOTICE_SECRET` trägt das
   Geheimnis (base64, mindestens 32 Bytes, mit oder ohne `whsec_`). Leer oder
   der Platzhalter `CHANGE_ME`: Die Adresse ist nicht angelegt und antwortet
   404. Ein gesetzter, aber unbrauchbarer Wert hält den Start an.
3. **Prüfung wie im Vertrag.** HMAC-SHA256 über
   `<webhook-id>.<webhook-timestamp>.<body>`, Vergleich in konstanter Zeit,
   eine passende Signatur unter mehreren genügt; ein Zeitstempel weiter als
   fünf Minuten von der eigenen Uhr wird abgewiesen (beides 401). Der Rumpf
   ist höchstens 16 kB groß (413). Die `id` des Umschlags muss die signierte
   `webhook-id` sein, der Typ `flow.notification` (sonst 422).
4. **Wiederholung.** Die Kennung der Zustellung wird beim Anzeigen
   festgehalten, zusammen mit Zeile und Protokolleintrag in einer Transaktion,
   und 30 Tage aufbewahrt (der Vertrag verlangt mindestens sieben). Eine
   erneute Zustellung derselben Kennung wird mit 200 beantwortet und nicht
   noch einmal gezeigt.
5. **Person.** `data.person` ist die Kennung der Person beim Anmeldedienst
   (Anspruch `person_id` in Flow, Flow ADR 0069). Die Assistenz führt
   Gespräch und Einstellungen unter derselben Kennung (`sub`). Bekannt ist
   eine Person, wenn unter dieser Kennung ein Gespräch im Chatfenster oder
   gespeicherte Einstellungen vorliegen. Eine unbekannte Person wird mit 404
   beantwortet und nicht festgehalten: Flow wiederholt bei 4xx nicht, der
   Betrieb von Flow sieht die gescheiterte Zustellung, und die Person findet
   die Nachricht weiter auf ihrer Aufgabenliste in Flow. Niemand anderes sieht
   etwas. *Ersetzt durch ADR 0063:* Jede Kennung im Format des
   Anmeldedienstes wird angenommen; eine Kennung anderen Formats mit 422
   beantwortet.
6. **Fester Hinweis statt Anweisung.** Der Code schreibt eine Zeile der Art
   „Hinweis“ in das Gespräch der Person; die Seite zeigt sie als
   „Hinweis aus einem Ablauf: <Titel>“ in der Sprache der Person. Der Titel
   wird auf eine Zeile ohne Steuer- und Formatzeichen und auf 200 Zeichen
   begrenzt und als Text ausgegeben. Art und Dringlichkeit werden nur aus
   festen Listen gelesen; unbekannte Felder entfallen. Nichts aus dem Umschlag
   geht an `assist-core`: kein Gesprächsschritt, kein Planer, kein Werkzeug.
   Als Inhalt gilt der Titel als nicht vertrauenswürdig, mit Herkunft `flow`
   und unbekannter, also höchster Datenklasse (AR-03). Vorbild ist der feste
   Hinweis bei einem Steuerungsversuch (ADR 0033).
7. **Adresse nur zur Konsole.** `ASSIST_FLOW_CONSOLE_URL` nennt den Ursprung
   von Flows Konsole. Eine Adresse im Umschlag wird nur gezeigt, wenn Schema,
   Rechner und Port genau diesem Ursprung entsprechen; sonst entfällt sie, der
   Hinweis bleibt. Ohne Einstellung wird keine Adresse gezeigt.
8. **Zielgruppenregel.** Der Hinweis geht nur in einen Raum, dem die Person
   allein angehört und dessen Obergrenze die Datenklasse trägt. Das
   Chatfenster der angemeldeten Person erfüllt das. Ein Kanal außer Haus
   scheidet wegen der unbekannten Klasse aus. Andere Kanäle werden deshalb
   und mangels Sendeweg aus `assist-api` nicht bedient.
9. **Notstopp.** Vor dem Anzeigen fragt der Eingang die Stopps: Installation,
   Kanal `web`, die Assistenz und die Aktion `flow.notice`, im eigenen Prozess
   und in `assist-db`. Unter einem Stopp und bei nicht lesbaren Stopps
   antwortet er 503 und zeigt nichts. Flow versucht es dann bis zu fünfmal;
   danach kann der Betrieb von Flow erneut zustellen.
10. **Protokoll, Auskunft, Frist.** Die Governance-Kette erhält `flow.notice`
    mit Person, Kennung der Zustellung, Art, Dringlichkeit und ob eine Adresse
    gezeigt wurde; nie den Titel, denn die Kette hält keine Nutzdaten (SE-52).
    Der Hinweis ist eine Zeile des Gesprächs (Migration 0015): Er steht mit
    der Kennung der Zustellung in Auskunft und Export der Person und geht wie
    jede andere Zeile, sobald 200 neuere vorliegen.

## Folgen

- **Positiv**: Die Person erfährt im Chatfenster von Freigaben und
  Nachrichten, ohne dass ein Modell den Umschlag liest. Der Weg ist additiv:
  Ohne Geheimnis ändert sich nichts.
- **Positiv**: Das Fenster erkennt eine neue Zeile jetzt an der Nummer der
  jüngsten Zeile statt an der Anzahl; ein Hinweis erscheint auch dann, wenn
  das Gespräch schon 200 Zeilen hat.
- **Negativ**: Wer das Chatfenster nie geöffnet und keine Einstellungen
  gespeichert hat, gilt als unbekannt; die Zustellung scheitert in Flow mit
  `not_found`. *Aufgehoben durch ADR 0063.*
- **Negativ**: Der Hinweis erscheint spätestens nach 20 Sekunden (Takt der
  Seite), nicht sofort, und nur im Chatfenster. Die Dringlichkeit wird nicht
  hervorgehoben.
- **Negativ**: Die Frist nach DS-05 für Zeilen des Gesprächs fehlt weiterhin
  (seit Migration 0010); Hinweise teilen diese Lücke.
- **Nachtrag vom 20.11.2026**: Die Begründung in Punkt 1, Flows Anbieter
  `http` sende nur an öffentliche Adressen, gilt für Flow ADR 0120 nicht
  mehr (Flow, seit Pull Request #1 auf `main`, e9fab23). Ein Kanal
  kann `assist-api` jetzt innerhalb der Installation über ein internes Ziel
  erreichen, das eine zweite Person freigibt. Die Entscheidung für
  `assist-api` als Empfänger bleibt; sie stützt sich weiter darauf, dass nur
  dieser Dienst das Gespräch schreibt. Einrichtung in `docs/spec/STATUS.md`.
- **Stand der Prüfung**: gegen Nachbau geprüft, nicht am lebenden System. Der
  Nachbau von Flows Absender (`tests/standins/flow_notify.py`) bildet
  Umschlag und Signatur nach. Die Ablage ist am Entwicklungs-Stapel geprüft
  (`docs/m6/raw/flow-notice-live.txt`). Ein Lauf mit Flows Kanal `webhook`
  steht aus.

## Verworfene Alternativen

- **Eingang in `assist-gate`** — die Pforte hält Nachweise und ruft Flow mit
  dem Token der Person; sie schreibt kein Gespräch und ist von außen nicht
  erreichbar.
- **Als Gesprächsereignis an `assist-core`** — dann läse ein Modell fremden
  Inhalt als Nachricht der Person; genau das soll nicht geschehen.
- **Unbekannte Person mit 200 verwerfen** — der Betrieb von Flow sähe eine
  zugestellte Nachricht, die niemand gesehen hat.
- **Stopp mit 200 oder 4xx beantworten** — die Zustellung wäre beendet, ohne
  dass die Person sie nach dem Stopp noch bekäme.
- **Wiederholte Kennung als Angriff abweisen** (wie am Eingang des Kerns) —
  der Vertrag verlangt 2xx, weil der Betrieb von Flow dieselbe Kennung erneut
  sendet.
- **Titel im Protokoll** — die Kette hält keine Nutzdaten.
- **Datenklasse aus dem Umschlag annehmen** — der Umschlag nennt keine; eine
  Einstellung dafür hieße, Flows Obergrenze ungeprüft zu übernehmen.

## Rangfolge (Heft 7)

Rechtetreue und Vertraulichkeit: nur die genannte Person, keine Wirkung auf
die Assistenz. Danach Nachvollziehbarkeit (Protokoll ohne Inhalt, Auskunft)
und Verlässlichkeit (Wiederholung, Notstopp). Der Nutzen weiterer Kanäle
steht dahinter zurück.

## Verweise

- Anforderungen AR-02, AR-03, AR-08, SE-10, SE-14, SE-52, FA-73, DS-05,
  DS-08, NF-09, OP-09.
- ADR 0020 (Chatfenster), ADR 0029 (Abläufe aus dem Gespräch), ADR 0033
  (fester Hinweis, Notstopp).
- Tests: `tests/api/test_flow_notice.py`, `tests/unit/test_flow_notice.py`,
  `tests/unit/test_services.py`, `tests/live/test_flow_notice_live.py`.
- Befund an Flow: `docs/upstream/papaia-flow/0008-notification-webhook-contract.md`.
