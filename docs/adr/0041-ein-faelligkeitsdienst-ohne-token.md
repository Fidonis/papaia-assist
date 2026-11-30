---
adr: 0041
title: Ein Fälligkeitsdienst ohne Token
status: Proposed
date: 2026-11-22
tags:
  - betrieb
  - sicherheit
requirements: [FA-61, FA-24, AR-10]
supersedes: null
superseded_by: null
---

# 0041. Ein Fälligkeitsdienst ohne Token

## Kontext

FA-61 verlangte, dass zeitgesteuerte Arbeit nur über den Anbieter `schedule`
von Flow läuft. Ein Repo-Test verbot jeden Zeitgeber im Produktcode.
Erinnerungen nach Zeit (ASS-13) brauchen aber eine Zustellung, die einen
Neustart übersteht, genau einmal zustellt und auch ohne Flow funktioniert
(ASS-14-A2, A3, A6). Die Spezifikation legt dafür einen eigenen Dienst
`assist-timer` fest (F-ASS-14, d&a 2.7, Entscheidung E-03). Er darf weder
Token noch Modellzugang haben (KE-03). Das Spezifikationsdokument nennt diese
ADR „0038“; die Nummer war im Repo schon vergeben.

## Entscheidung

1. **Ein benannter Dienst.** `assist-timer` läuft als eigener Container aus
   demselben Image, Einstieg `src/app/timer/main.py`. Nur dieses Modul darf in
   einer Schleife warten. `tests/repo/test_no_scheduler.py` hat dafür eine
   Positivliste mit genau diesem Modul; ein zweiter Zeitgeber lässt den Test
   scheitern. FA-61 ist damit für Erinnerungen abgelöst. Andere zeitgesteuerte
   Abläufe bleiben bei Flow.
2. **Nur Aufträge, keine Inhalte.** Die Datenbankrolle `assist_timer` liest von
   `assist.timer_jobs` nur `job_id`, `kind`, `due_at` und `fired_at` und ändert
   nur `fired_at`. Text, Eigner und Erinnerungskennung sieht sie nicht. Auf
   `reminders`, `memory_entries` und das Gespräch hat sie keinen Zugriff
   (ASS-14-A5).
3. **Signiertes Ereignis an assist-api.** Alle 15 s nimmt der Dienst fällige
   Aufträge mit `FOR UPDATE SKIP LOCKED`. Für jeden Auftrag sendet er
   `POST /internal/due` mit genau `{job_id, kind, due_at}`. Signiert wird nach
   Standard Webhooks (HMAC-SHA256, `ASSIST_DUE_SECRET`). Den Auftrag markiert er
   erst, wenn assist-api ihn angenommen hat. Eine zweite Instanz überspringt
   gesperrte Aufträge (ASS-14-A3).
4. **assist-api prüft und stellt zu.** Geprüft werden Signatur, Zeitfenster
   ±300 s, Wiederholung (`webhook-id` 24 Stunden in `assist.inlet_seen`), Größe
   ≤ 1 MiB und genau diese drei Felder. Den Eigner liest assist-api aus dem
   Auftrag, die Erinnerung unter diesem Eigner, nie aus dem Ereignis. Die Zeile
   im Chatfenster trägt den Schlüssel aus Erinnerung, Fälligkeit und Versuch;
   `assist.reminder_deliveries` hält denselben Schlüssel eindeutig. Kommt ein
   Ereignis nach einem Neustart noch einmal, entsteht keine zweite Zeile. Mehr
   als 120 s nach Fälligkeit steht dabei „Verspätet zugestellt; fällig war
   <Datum, Zeit>.“
5. **Not-Aus hält die Zustellung an.** Nach dem Laden des Eigners aus dem
   Auftrag prüft assist-api den Not-Aus der Organisation (`installation`) und
   den der Person (`person`, neuer Bereich in `assist.stops`), im Speicher des
   Prozesses und in assist-db (F-ASS-29). Ein Not-Aus, der sich nicht lesen
   lässt, gilt als gesetzt. Solange einer greift, antwortet assist-api mit 503
   `ASSIST-DUE-STOPPED`, und der Auftrag bleibt offen. Nach dem Aufheben sendet
   der Dienst ihn erneut; die Erinnerung kommt genau einmal und als verspätet
   (ASS-34-A2). Der Not-Aus einer Person hält nur deren Erinnerungen (ASS-34-A4).
   Setzen kann den Bereich `person` bis ASS-34 nur die Verwaltung über
   `POST /api/v1/stops`.
6. **Audit je Zustellung.** Jede gezeigte Zeile schreibt eine Zeile
   `papaia.audit/1`: `sub` ist der Eigner, `identity_kind` `service`,
   `service_account` und `azp` `assist-timer`, Operation `reminder_deliver`,
   Wirkung `send`, mit der Korrelationskennung der Anfrage, ohne Text. Eine
   Wiederholung ohne neue Zeile schreibt keine.
7. **Eigenes Netz.** `assist-timer` hängt nur an `assist-db` und am Netz
   `assist-timer-net`, das er nur mit assist-api teilt. Kein Netz zu LiteLLM, zu
   Werkzeugservern oder zur Plattform. Mit einem Modellschlüssel oder einem
   Client-Geheimnis in der Umgebung startet der Dienst nicht.
   `/internal/due` antwortet nur aus diesem Netz: Ein Aufruf, den der Proxy
   des öffentlichen Hosts weitergereicht hat (er trägt `X-Forwarded-For`,
   `X-Real-IP`, `X-Forwarded-Host` oder `Forwarded`), bekommt 404, noch bevor
   der Inhalt gelesen wird, auch mit gültiger Signatur. `ASSIST_DUE_SOURCES`
   engt die Absenderadresse zusätzlich auf die Teilnetze des Timer-Netzes ein.
8. **Prüfuhr nur im Testprofil.** `ASSIST_TEST_CLOCK` stellt die Uhr von Timer
   und assist-api auf einen Startzeitpunkt, ab dem sie weiterläuft. Das Image
   setzt `ASSIST_BUILD=release`; dort bricht die Variable den Start ab.

## Abweichung von der Spezifikation

Nach F-ASS-14 reicht assist-api das Ereignis an `/inlet` von assist-core weiter,
und assist-core unterdrückt die Zustellung bei Not-Aus (F-ASS-29). Hier stellt
assist-api selbst zu und prüft deshalb den Not-Aus selbst (Entscheidung 5). Das Chatfenster gehört assist-api und wird
nur dort geschrieben (ADR 0020, ADR 0040), und eine Zustellung braucht kein
Modell. Die Weiterleitung an assist-core kommt mit den Zustellkanälen Mail und
Arbeitsplatz, sobald ein Kanal außerhalb des Fensters dazukommt.

## Folgen

- Erinnerungen werden auch ohne Flow fällig (ASS-14-A6).
- Ein weiterer Container und eine weitere Datenbankrolle. Das Geheimnis
  `PAPAIA_ASSIST_DUE_SECRET` teilen nur Timer und assist-api.
- Die Höchstzahl offener Erinnerungen je Person ist 200
  (`ASSIST_REMINDERS_MAX_ACTIVE`, 1 bis 500). Der Hinweis bei Erreichen ist
  der feste Text der Meldungstabelle (Zeile 7) mit der eingestellten Zahl.
- Die Zeitzone kommt bis zur Vorliebe der Person (D-02, PLT-84-A7) aus der
  Installation (`ASSIST_TIMEZONE`, Vorgabe `Europe/Berlin`).
