---
adr: 0069
title: Hinweise aus Studio im Chatfenster
status: Proposed
date: 2026-11-23
tags:
  - studio
  - chatfenster
  - fremdinhalt
  - zustellung
requirements: [AR-02, AR-03, AR-08, SE-10, SE-52, FA-63, FA-73, DS-08, NF-09, OP-09]
supersedes: null
superseded_by: null
---

# 0069. Hinweise aus Studio im Chatfenster

Früher unter der Nummer 0055 geführt, die doppelt vergeben war.

## Kontext

Studio benachrichtigt Personen über das Ergebnis einer Prüfung und über eine
mit ihnen geteilte App (F-ASS-15 Nr. 3, RE-74, UXA-S02; modul-studio S-14
Nr. 5/6). Studio liest die Vorliebe der Person selbst mit dem Dienstkonto
`svc-studio-notify` (W-16) und sendet Mails selbst über den Mail-Ausgang der
Plattform (W-24). Ist das Chatfenster der gewählte Kanal, übergibt Studio den
Hinweis an `assist-api /hooks/studio` (W-30). Der Hinweis soll erscheinen wie
ein Hinweis aus Flow (ADR 0034), mit der ersten Zeile „Aus Studio“
(PLT-78 in der Fassung Ä-32).

## Entscheidung

1. **Eingang wie bei Flow.** `POST /hooks/studio` in `assist-api`, geprüft wie
   `/hooks/flow`: HMAC-SHA256 im Stil Standard Webhooks über
   `<webhook-id>.<webhook-timestamp>.<body>`, Vergleich in konstanter Zeit,
   Zeitfenster fünf Minuten (beides 401), Rumpf höchstens 16 kB (413), die `id`
   des Umschlags ist die signierte `webhook-id` (sonst 422).
2. **Eigener Schlüssel.** `ASSIST_STUDIO_NOTICE_SECRET` (base64, mindestens 32
   Bytes, mit oder ohne `whsec_`). Leer oder `CHANGE_ME`: die Adresse fehlt
   (404). Ein unbrauchbarer Wert oder derselbe Schlüssel wie
   `ASSIST_FLOW_NOTICE_SECRET` hält den Start an: Jeder Absender hat seinen
   eigenen Schlüssel (W-30); mit Flows Schlüssel signierte Hinweise werden
   abgewiesen.
3. **Nur intern.** Studio erreicht `assist-api` über das interne Netz
   (`http://assist-api:8080/hooks/studio`). Ein Aufruf, den der Proxy des
   öffentlichen Rechners weitergereicht hat (Weiterleitungsköpfe), findet
   keine Adresse (404), wie `/internal/due`. Es entsteht weder Netz noch
   Client, Rolle oder Volume.
4. **Geschlossener Vertrag.** Umschlag CloudEvents 1.0, Typ
   `studio.notification`, nur die Attribute `specversion`, `id`, `type`,
   `data` und wahlweise `source`, `time`, `datacontenttype`. `data` enthält
   genau `person`, `kind`, `title` und wahlweise `link`. `kind` ist
   `review_result` oder `app_shared`. Ein unbekanntes Feld, eine unbekannte
   Art oder ein nach der Bereinigung leerer Titel weist den Umschlag ab (422).
   Anders als bei Flow, dessen Vertrag offen ist, gibt es hier keinen
   Bestandsabsender, der Felder ergänzen könnte.
5. **Vorliebe beim Absender.** Kanal, Ausweichkanal und Ruhezeit entscheidet
   Studio nach der Vorliebe der Person (modul-studio S-14 Nr. 5/6). Der
   Eingang ist die Zustellung im Kanal Chatfenster; `assist-api` sendet für
   einen Hinweis aus Studio keine Mail. So kommt je Anlass genau eine
   Benachrichtigung (UXA-N01-A1), und es gibt keinen zweiten Weg an der
   Vorliebe vorbei.
6. **Fester Hinweis statt Anweisung.** Wie ADR 0034 Punkt 6 bis 8: Der Titel
   wird eine Zeile ohne Steuerzeichen, höchstens 200 Zeichen, als Text
   ausgegeben; nichts geht an `assist-core`; der Verweis bleibt nur, wenn er
   auf den Ursprung `ASSIST_STUDIO_CONSOLE_URL` zeigt; nur die Person selbst
   sieht den Hinweis. Das Fenster zeigt als erste Zeile „Aus Studio“, darunter
   den Titel und „In Studio öffnen“.
7. **Wiederholung je Modul.** Die Kennungen gezeigter Zustellungen stehen in
   `assist.flow_notices`, jetzt mit der Spalte `origin` (`flow`, `studio`) und
   dem Schlüssel `(origin, delivery)` (Migration 0031). Die Zeile des
   Gesprächs trägt den Schlüssel `studio:<id>`. Eine erneute Zustellung
   derselben Kennung wird mit 200 beantwortet und nicht noch einmal gezeigt;
   dieselbe Kennung aus Flow ist eine andere Zustellung. Frist 30 Tage wie
   bisher.
8. **Notstopp, Protokoll, Auskunft.** Stopps von Installation, Kanal `web`,
   Assistenz und Aktion `studio.notice` halten den Eingang an (503). Die
   Governance-Kette erhält `studio.notice` mit Kennung, Art und ob ein Verweis
   gezeigt wurde; jede gezeigte Zeile schreibt eine Zeile `papaia.audit/1`
   (`studio_notice`, Wirkung `send`, Dienstkonto `papaia-studio`, mit der
   Korrelationskennung); nie der Titel. Auskunft und Export führen die Zeilen
   unter „Hinweise aus Abläufen und Studio“.

## Folgen

- **Positiv**: Hinweise aus Studio erreichen das Chatfenster ohne neuen
  Sendeweg und ohne dass ein Modell sie liest; ohne Schlüssel ändert sich
  nichts.
- **Negativ**: Wie bei Flow gilt eine Person ohne Gespräch und ohne
  gespeicherte Einstellungen als unbekannt (404); Studio fällt dann auf den
  Ausweichkanal oder den Eintrag in „Meine Aufgaben“ zurück. *Aufgehoben durch ADR 0063.*
- **Negativ**: Die Tabelle heißt weiter `flow_notices`, obwohl sie beide
  Module führt; eine Umbenennung hätte Löschung und Auskunft in mehreren
  Funktionen geändert.
- **Offen**: Die Verdrahtung im Add-on (Schlüssel für Studio und Assist,
  Netz-Attach von Studio) folgt mit dem Absender in Studio.

## Verworfene Alternativen

- **Zustellung nach Vorliebe in Assist** (Mail aus `assist-api` für Hinweise
  aus Studio) — Studio liest die Vorliebe und sendet Mails selbst; ein zweiter
  Weg brächte doppelte Benachrichtigungen.
- **Gemeinsamer Schlüssel mit Flow** — widerspricht W-30.
- **Eigene Tabelle `studio_notices`** — mehr Funktionen für Löschung und
  Auskunft ohne Gewinn an Trennung.

## Verweise

- F-ASS-15 Nr. 3, RE-74, UXA-S02, W-30, PLT-78 (Ä-32)
- ADR 0034 (Hinweise aus Abläufen), ADR 0053 (Zustellung nach Vorliebe)
