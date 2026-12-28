---
adr: 0053
title: Zustellung nach der Vorliebe der Person, Ausweichkanal und Ruhezeit
status: Proposed
date: 2026-11-23
tags:
  - zustellung
  - sicherheit
requirements: [FA-07, FA-41, FA-63, AR-09, SE-13, SE-52]
supersedes: null
superseded_by: null
---

# 0053. Zustellung nach der Vorliebe der Person, Ausweichkanal und Ruhezeit

## Kontext

Bis hierher landete jede fällige Erinnerung als Zeile im Gesprächsfenster
(ADR 0041). Die Plattform verlangt (ASS-16, ASS-17, ASS-42; F-ASS-15, Ä-13,
Ä-32): Kanal, Ausweichkanal, Wartezeit und Ruhezeit legt die Person einmal in
Mein Bereich fest; die Assistenz liest sie nur mit dem Dienstkonto
`svc-assist-notify` und hat keine eigene Kanaleinstellung mehr. Eine Mail trägt
nur den Text der Person und einen Verweis; eine verknüpfte Quelle wird nur als
Verweis gespeichert und bei der Zustellung mit den Rechten der Person geprüft.

## Entscheidung

1. **Vorliebe aus Mein Bereich.** `assist-api` liest
   `GET /api/v1/preferences/{sub}?fields=<die fünf Benachrichtigungsfelder>` mit
   einem Token von `svc-assist-notify` und hält jede Antwort höchstens 300 s.
   Eine Antwort mit mehr, weniger oder ungültigen Feldern wird verworfen. Ist
   die Vorliebe nicht lesbar, geht die Erinnerung nur ins Gesprächsfenster:
   ohne bekannte Vorliebe geht keine Mail hinaus. Der Kern hängt seinen Dienst
   `prefs` an das Netz des Add-ons (`attach`, Generation 8); er antwortet ohne
   TLS unter `http://prefs:8080`. Deshalb nimmt `ASSIST_PREFS_URL` http nur für
   einen Dienstnamen ohne Punkt an und nie unter dem Sicherheitsprofil
   `kritis`; jede andere Adresse muss https sein. Das Token nennt die
   Zielgruppe `papaia-prefs`; der Speicher prüft zusätzlich den Client gegen
   seine Freigabeliste.
   Das Konto steht im Manifest (`service_accounts`, Rolle `prefs-read`,
   Zielgruppe `papaia-prefs`, Wirkung `read`): Der Realm-Abgleich des Kerns legt
   es an, trägt es in die Freigabeliste ein und verwaltet seinen Schlüssel. Es
   meldet sich mit `private_key_jwt` an, nie mit einem Geheimnis. `assist-api`
   bindet den Ordner des Schlüssels
   (`$PAPAIA_CONFIG_DIR/security/service-accounts/svc-assist-notify`) nur lesend
   ein und liest ihn bei jeder Token-Anfrage: Der Schlüssel entsteht erst beim
   Abgleich nach dem ersten Start, und ein Wechsel wirkt ohne Neustart. Fehlt er,
   gilt die Vorliebe als nicht lesbar.
2. **Keine eigene Kanaleinstellung.** Die Einstellung `contact` entfällt aus
   den persönlichen Einstellungen, der Deklaration des persönlichen Bereichs
   und den Startprofilen (ASS-16-A4).
3. **Ruhezeit.** Fällt die Zustellung in die Ruhezeit, legt `assist-api` einen
   Auftrag auf ihr Ende; die Spalte `timer_jobs.serves` nennt die ursprüngliche
   Fälligkeit. Am Ende der Ruhezeit kommt genau eine Zustellung, mit dem Satz
   „Verspätet zugestellt; fällig war <Datum, Zeit>.“ Der Fälligkeitsdienst sieht
   die neue Spalte nicht.
4. **Ausweichkanal.** Nach der Zustellung im Vorzugskanal plant `assist-api`
   einen Auftrag `fallback` nach der Wartezeit. Er stellt genau einmal im
   Ausweichkanal zu, wenn die Erinnerung bis dahin weder geöffnet noch
   bestätigt, verschoben oder geändert wurde. Als geöffnet gilt, dass das
   Gesprächsfenster der Person die Zeile der letzten Zustellung zeigt, erkannt
   am Schlüssel aus Erinnerung und Fälligkeit; die Zeile einer früheren
   Zustellung derselben Erinnerung öffnet nichts. `reminders.opened_at` ist
   eine Lesemarke des Fensters, keine Handlung der Person: Sie schreibt keine
   Zeile `papaia.audit/1`. Nimmt der Vorzugskanal nicht an (Mail-Ausgang
   gestoppt, Adresse unbekannt), übernimmt der Ausweichkanal sofort.
5. **Mail.** Nur über den Ausgang der Plattform (`smtp-relay`), nur an die
   Adresse, die der Anmeldedienst als bestätigt markiert (`email_verified`), nur
   `text/plain`: Absender der Installation, Betreff „Erinnerung: <erste 60
   Zeichen>“, erste Zeile „Aus Assistant“, Text der Person, Fälligkeit, Verweis
   ins Gespräch, Fuß mit dem Weg zu ‚Benachrichtigungen‘, Kopf
   `Auto-Submitted: auto-generated`. Nie Titel oder Inhalt einer verknüpften
   Quelle. Die Prüfung „kein Sendeweg außerhalb von Flow“ (AR-09) erlaubt
   genau dieses Modul (`app/services/notify.py`); sie prüft dazu auch
   asynchrone `send`. Diese Ausnahme von AR-09 muss das Pflichtenheft noch
   aufnehmen.
   Jede Mail wird vor der Übergabe an den Ausgang beansprucht, als Zeile mit
   eigenem Schlüssel `<Zustellschlüssel>:mail` und Zustand `versand` in
   `reminder_deliveries`. Ein zweiter Versuch derselben Zustellung, etwa nach
   einem verlorenen Eintrag der Zustellung, sendet keine zweite Mail. Weist der
   Ausgang die Mail ab, wird der Anspruch `abgewiesen` und darf erneut genommen
   werden. Bricht der Prozess zwischen Anspruch und Übergabe ab, geht diese
   Mail nicht hinaus; ein gewählter Ausweichkanal folgt wie bei einer
   ungeöffneten Zustellung. Als Zustellung zählt nur `zugestellt`.
6. **Verweise.** Eine Erinnerung speichert höchstens drei Verweise
   `{catalog_id, resource_type, resource_id}`. Bei der Zustellung im
   Gesprächsfenster wird jeder mit den Rechten der Person geprüft; was sie nicht
   mehr öffnen kann, ersetzt der feste Satz „Eine verknüpfte Quelle ist für Sie
   nicht mehr zugänglich.“ Ohne Prüfstelle gilt jeder Verweis als nicht
   zugänglich.
   Die Prüfstelle ist `assist-gate` (`POST /internal/refs/check`, nur für
   `assist-api`, signiert wie alle internen Aufrufe): Das Tor sucht den
   Werkzeugserver des Katalogeintrags `catalog_id` und ruft nur dessen
   `check_access` mit dem getauschten Token der Person auf (ISB-P14); hinaus
   geht die Kennung, zurück kommt erlaubt oder nicht, nie Titel oder Inhalt.
   Den Link baut `assist-api` allein aus dem Plattformkatalog: `public_url`
   einer laufenden Oberfläche desselben Eintrags oder desselben Add-ons mit
   deren Ziel `targets.<resource_type>` (ein Platzhalter, Kennung als ein
   kodiertes Pfadsegment). Ohne solches Ziel wird das Tor nicht gefragt.
   Ablehnung, nicht erreichbares Tor oder keine Antwort binnen 5 s zählen als
   nicht zugänglich (fail closed).
7. **Protokoll.** Jede Zeile und jede Mail schreibt eine Zeile `papaia.audit/1`
   (`reminder_deliver`, `reminder_mail`, Wirkung `send`), das Verschieben in
   die Ruhezeit eine Zeile `reminder_defer` (Wirkung `write`); nie Text oder
   Adresse.

## Folgen

- **Positiv**: Eine Vorliebe für alle Module; Mails tragen keine Inhalte;
  der Fälligkeitsdienst bleibt ohne Token und ohne Inhalte.
- **Negativ**: Die bestätigte Adresse kennt `assist-api` nur aus Anmeldungen seit
  dem letzten Start; bis dahin übernimmt das Gespräch. Die Zustellung zeigt
  den Link, nicht den aktuellen Titel der Quelle: Ein Titel bräuchte einen
  lesenden Aufruf, die Prüfung bleibt nach ISB-P14 bei `check_access`. Die
  Sprache der Mail ist Deutsch, weil das Dienstkonto die Sprache der Person
  nicht lesen darf.

## Verworfene Alternativen

- **Lesen der Vorliebe in `assist-gate`** (F-ASS-15 Nr. 1) — die Zustellung
  liegt nach ADR 0041 in `assist-api`; ein zusätzlicher Weg über den Halter
  brächte nur einen weiteren signierten Aufruf ohne Gewinn an Trennung, denn
  das Dienstkonto darf nur die fünf Felder lesen.
- **Eigene Kanalwahl im Assistant** — widerspricht ASS-16-A4.
- **Adresse in assist-db speichern** — weitere personenbezogene Tabelle mit
  Export und Löschung; zurückgestellt, bis der Kern eine Adressabfrage für
  Dienstkonten anbietet.

## Rangfolge (Heft 7)

Rechtetreue und Vertraulichkeit: Mails ohne Inhalte, Verweise erst nach
Prüfung, keine Mail ohne bekannte Vorliebe und bestätigte Adresse.

## Verweise

- F-ASS-15, ASS-16, ASS-17, ASS-42, Ä-13, Ä-32, PLT-84
- ADR 0041 (Fälligkeitsdienst), ADR 0035 (persönlicher Bereich)
