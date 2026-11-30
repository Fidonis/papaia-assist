---
adr: 0035
title: Vertrag des persönlichen Bereichs über den Einstellungen
status: Proposed
date: 2026-11-20
tags:
  - einstellungen
  - auskunft
  - anmeldung
requirements: [FA-77, DS-06, DS-07, DS-08, SE-21, SE-56, AR-15]
supersedes: null
superseded_by: null
---

# 0035. Vertrag des persönlichen Bereichs über den Einstellungen

## Kontext

Die Produktverantwortung hat am 20.11.2026 entschieden, dass jede Person ihre
Einstellungen aller Module an einer Stelle sieht und ändert: im persönlichen
Bereich der Fidonis AI Plattform, einem eigenen Modul. Jedes Modul speichert
und prüft seine Werte selbst und bietet dafür eine gemeinsame Schnittstelle an
(Vertrag Version 1: `GET {base_path}`, `PUT {base_path}/{group}` mit
`If-Match`, Übersicht und Export der eigenen Daten).

In Assist lagen die Einstellungen schon in `assist.person_settings`, mit
`GET`/`PATCH /api/v1/me/settings` ohne Schutz gegen verlorene Änderungen.
Auskunft und Export gab es nur als Datenbankfunktion `assist.export_person`,
ohne Route. Der Garantiesatz bleibt unverändert.

## Entscheidung

1. **Dünne Schicht, kein zweiter Speicher.** Neue Operationen
   `personal_settings_show` (`GET /api/v1/me/personal-settings`) und
   `personal_settings_set` (`PUT /api/v1/me/personal-settings/{group}`) lesen
   und schreiben dieselben Werte wie Seite, REST und Gesprächsschritt. Ein
   Schreiben geht durch `change_settings`: Prüfung gegen die Obergrenzen und
   ein Eintrag `settings.changed` mit den Schlüsseln, ohne Werte. Die
   bisherigen Routen bleiben unverändert.
2. **Fünf Gruppen nach dem, was eine Person heute einstellen kann:**
   - `assistant`: Name, Ton, Kontaktweg, Proaktivität;
   - `channels`: Verhalten in Gruppenräumen, aufmerksamer Modus;
   - `approvals`: Freigabeweg und die Stufe je einstellbarer Art von Aktion
     (Lesen und Verbotenes sind keine Einstellung);
   - `memory`: Lernmodus;
   - `sharing`: Offenlegung an andere Assistenzen.

   Schlüssel der Stufen ersetzen den Punkt durch einen Unterstrich
   (`mail.mark` wird `mail_mark`), weil Feldnamen des Bereichs nur
   Kleinbuchstaben, Ziffern und Unterstrich tragen.
3. **Laufzeit engt nur ein.** Je Gruppe liefert `runtime.options`, was diese
   Installation anbietet: je Stufe die Werte bis zur Obergrenze
   (`offered_levels`, wie auf der Seite), für `group_mode` und
   `attentive_mode` nur „nur wenn angesprochen“ und „aus“, solange die
   Organisation den aufmerksamen Modus nicht freigegeben hat (DS-07). Ein
   Schreiben außerhalb dieser Optionen wird je Feld abgewiesen.
4. **Fassung je Gruppe.** Der ETag ist ein Hash über Gruppe und Werte. `PUT`
   verlangt `If-Match`: fehlt er, 428 (`ASSIST-SETTINGS-IF-MATCH`); passt er
   nicht, 412 (`ASSIST-SETTINGS-STALE`) mit dem aktuellen ETag. `PUT` ersetzt
   die ganze Gruppe; fehlende und fremde Schlüssel sind Fehler. Ein Fehler
   antwortet 422 mit `errors: [{pointer, code, message}]`, Code aus dem
   Katalog, Text in der Sprache der Anfrage. Wegen `If-Match` braucht `PUT`
   keinen Idempotenzschlüssel.
5. **Frische Anmeldung beim Erweitern.** `approvals`, `memory` und `sharing`
   berühren den Garantiesatz (Stufen und Freigabewege, Gedächtnis mit
   Einsicht, Zielgruppe) und sind `sensitive`. Hebt ein `PUT` dort einen Wert
   an (höhere Stufe, Freigabe im Chat statt auf der Seite, mehr Lernen, mehr
   Offenlegung), verlangt Assist einen Anspruch `auth_time` von höchstens
   300 Sekunden (30 Sekunden Vorlauf der Uhr zulässig). Sonst 403 mit
   `{code: "step_up_required", max_age: 300}`. Assist prüft das selbst und
   verlässt sich nicht darauf, dass der Bereich gefragt hat. Senken und
   Gleichlassen brauchen keine frische Anmeldung, damit eine Person in Eile
   jederzeit zurücknehmen kann.
6. **Person nur aus dem Token.** Zielgruppe bleibt `assist-api`; Rolle
   `assist-user` wie bei den übrigen eigenen Einstellungen. Die Anfrage nennt
   keine Person; ein Schlüssel `person` im Rumpf ist ein fremder Schlüssel.
7. **Übersicht und Export.** `data_summary` (`GET /api/v1/me/data/summary`)
   nennt je Tabelle die Zahl der Zeilen der Person, ohne Inhalt.
   `data_export` (`GET /api/v1/me/data/export`) gibt das Ergebnis von
   `assist.export_person` für die Person des Tokens zurück, je Aufruf gebaut,
   nie gespeichert. Beide antworten mit `Cache-Control: no-store`. Ohne
   `assist-db` antworten sie 503 (`ASSIST-DATA-UNAVAILABLE`).
8. **Verweis von der Seite.** `ASSIST_ME_URL` nennt die Adresse des Bereichs
   (http oder https, mit Rechner, ohne Benutzer). Gesetzt, zeigt die Seite
   „Einstellungen“ einen Verweis dorthin; leer, keinen. Ein unbrauchbarer
   Wert hält den Start an.
9. **Kommandozeile.** Die vier Operationen stehen in der Operationstabelle;
   `assist personal set` nimmt `--if-match`.
10. **Erklärung im Kern.** Die Erklärung von Assist liegt nur im Kern, als
    `src/ai/assist/personal-settings.yaml` (Profil `assist`); der Render-Schritt
    des Kerns liest sie dort. Der Kern hat Vorschlag papaia 0004 übernommen;
    Assist hält keine eigene Abschrift (Nachtrag vom 20.11.2026, Punkt 12).
11. **Dieselben Regeln auf allen Wegen** (Nachtrag vom 20.11.2026: die alten
    Wege angeglichen):
    - `Installation.validate_settings` prüft jede Änderung, auch über
      `PATCH /api/v1/me/settings`, die Seite und die Startprofile:
      `group_mode` und `attentive_mode` nur innerhalb der Freigabe der
      Organisation, sonst `ASSIST-SETTINGS-NOT-OFFERED`. Wahrheitswerte
      gelten nur als Wahrheitswerte (`1` ist nicht `true`).
    - Ein Startprofil nimmt dort, wo die Installation einengt, den ersten
      angebotenen Wert: ohne Freigabe bleibt der aufmerksame Modus aus.
    - Anheben eines sensiblen Werts (Stufe, Freigabeweg, Lernen,
      Offenlegung) verlangt auf REST, Seite und Startprofil dieselbe frische
      Anmeldung wie der Vertrag; REST antwortet 403 `step_up_required`.
    - `GET /api/v1/me/settings` und jede Änderung tragen einen ETag über alle
      Einstellungen der Person. `PATCH` und `POST …/profile` beachten
      `If-Match`, wenn er gesendet wird (412 `ASSIST-SETTINGS-STALE` mit dem
      aktuellen ETag). Ohne `If-Match` gilt die Änderung wie bisher, damit
      vorhandene Aufrufer weiterarbeiten; die Kommandozeile sendet ihn mit
      `--if-match`.
    - Die Seite bietet nur freigegebene Gruppenmodi an und trägt die Fassung
      als verstecktes Feld in beiden Formularen. Passt sie nicht mehr, zeigt
      die Seite mit 409 den aktuellen Stand und den Hinweis, die Änderung
      erneut vorzunehmen.
    - Braucht eine Änderung auf der Seite eine frische Anmeldung, zeigt die
      Seite die Eingaben weiter, den Hinweis und eine Schaltfläche „Erneut
      anmelden und fortfahren“ als einfaches Formular (ohne Skript, per
      Tastatur bedienbar). Sie führt zu `/signin?fresh=1`; der Anmeldedienst
      wird mit `prompt=login` und `max_age=0` gefragt. Die Eingaben bleiben
      bis zu 600 Sekunden im Prozess von `assist-api` für die Person
      erhalten und werden nach der Rückkehr vorausgefüllt, mit dem Hinweis
      „Ihre Eingaben sind erhalten“. Wirksam werden sie erst mit „Speichern“.
      Diese Schaltfläche wurde gewählt statt einer selbsttätigen Weiterleitung:
      Die Person sieht zuerst, warum sie sich anmelden soll.
    - Weitere Schreiber gibt es nicht: `assist-core`, Kanäle und Chat lesen
      Einstellungen nur, die Datenbank erlaubt das Schreiben nur
      `assist_api`, die Kommandozeile geht über REST. Ein Test bindet das
      (`tests/unit/test_personal_settings.py`).

12. **Angleichung an den Vertrag des Kerns** (Nachtrag vom 20.11.2026; der
    Vertrag ist `docs/personal-settings-contract.md` im Kern, ADR 0015 dort):
    - Laufzeitoptionen stehen als Objekte `{"value": …}`, nie als bloße Werte;
      der Wert behält seinen Typ (Stufen als Ganzzahl 0 bis 5, der aufmerksame
      Modus als Wahrheitswert). Die Titel stehen in der Erklärung des Kerns.
      Seite, REST und Startprofile prüfen weiter gegen dieselben Werte.
    - Die Übersicht `data_summary` antwortet
      `{contract, categories: [{id, title: {de, en}, count}], erasure: "request"}`.
      Jede Tabelle aus `assist.export_person` hat einen festen Titel in Klartext
      (`CATEGORY_TITLES`); eine später hinzugekommene Tabelle ohne Titel
      erscheint als „Weitere Daten“, nie unter ihrem Tabellennamen. Ein Test
      prüft, dass jede Tabelle der Migrationen einen Titel hat.
    - Fehler der Vertragsrouten behalten den Code von Assist in `code` und
      nennen den Code des Vertrags in `contract_code`: `stale` (412, mit ETag),
      `precondition_required` (428), `invalid` (422), `step_up_required` (403,
      mit `max_age`), `unknown_group` (404), `malformed_request` (400, Rumpf
      ist kein Objekt; bisher 422), `unauthorized` (401), `forbidden` (403).
      Die Routen außerhalb des Vertrags antworten unverändert.
    - 422 trägt `code: ASSIST-SETTINGS-INVALID` und je Feld
      `{pointer, code, module_code, message}`: `code` ist der Eintragscode des
      Vertrags (`required`, `unknown_key`, `wrong_type`, `not_an_option`,
      `too_long`, `not_allowed`), `module_code` der Code von Assist. Obergrenzen,
      Höchstwerte der Wirkungsklasse und die Regeln für Namen gelten als
      `not_allowed`; ein Name über 24 Zeichen als `too_long`.
    - Assist hat kein Feld vom Typ `person` und deshalb keine Route
      `…/{group}/persons`.
    - Aufgezeichnete Antworten der Vertragsrouten liegen unter
      `tests/golden/personal-settings/` (Test
      `tests/api/test_personal_settings_golden.py`); der Bereich spielt sie in
      seinen Tests ab. Aufgezeichnet gegen Nachbau des Anmeldedienstes und des
      Exports, nicht am lebenden System.

## Folgen

- **Positiv**: Der Bereich kann Assist ohne Umbau bedienen; zwei Tabs
  überschreiben einander nicht mehr still. Die Person bekommt Auskunft und
  Export selbst, nicht nur über die Datenschutzbeauftragten.
- **Negativ**: Ein Startprofil braucht jetzt eine frische Anmeldung, wenn es
  mehr erlaubt (ausgewogen und vorausschauend gegenüber der Vorgabe), und
  ein Aufrufer, der `PATCH` mit Wahrheitswerten als Zahl sendete, bekommt
  422. Beides ist gewollt.
- **Negativ**: Die Eingaben, die auf eine frische Anmeldung warten, liegen
  nur im Prozess; nach einem Neustart oder bei mehreren Instanzen von
  `assist-api` sind sie weg, und die Person gibt sie erneut ein. Nach einer
  Annahme über die Seite wird `settings.changed` statt `settings.profile`
  protokolliert.
- **Negativ**: Ohne `If-Match` überschreibt `PATCH` weiterhin still; erst
  ein Aufrufer, der die Fassung mitsendet, ist geschützt.
- **Negativ**: Fehlt `auth_time` im ausgetauschten Token, kann über den
  Bereich nichts angehoben werden, nur gesenkt. Nachtrag vom 20.11.2026: An
  einem lokalen Keycloak 26.7.0 trägt das ausgetauschte Token für
  `assist-api` das `auth_time` des ID-Tokens, nach `prompt=login&max_age=0`
  das neue (Bericht `docs/messung-auth-time-token-austausch.md` im
  Repository `papaia-me`). An einer echten Installation ist das nicht
  geprüft (siehe `docs/spec/STATUS.md`).
- **Negativ**: Der Export liefert die Zeilen der Tabellen roh; eine
  Beschreibung der Kategorien für Laien fehlt.
- **Stand der Prüfung**: gegen Nachbau des Anmeldedienstes und des Exports
  geprüft (`tests/api/test_personal_settings.py`,
  `tests/api/test_settings_rules.py`, `tests/api/test_settings_page_rules.py`),
  die Prüfung von
  `auth_time` gegen ein lokal signiertes Token
  (`tests/unit/test_personal_settings.py`). Nicht am lebenden System. Die
  Datenbankfunktion selbst prüft `tests/guarantee/test_export_live.py`.

## Verworfene Alternativen

- **Vertrag auf `/api/v1/me/settings` selbst** — die bisherige Antwort hat
  eine andere Form; Leser der alten Route brächen.
- **Frische Anmeldung für jedes Schreiben einer sensiblen Gruppe** — eine
  Person müsste sich anmelden, um weniger zu erlauben.
- **Stufen als `integer` mit Grenzen** — die Stufen tragen Namen; eine
  Auswahl zeigt sie.
- **Eigener Speicher oder Zwischenspeicher für den Bereich** — eine zweite
  Quelle der Wahrheit (ADR 0019).
- **Idempotenzschlüssel auch für `PUT`** — `If-Match` macht eine Wiederholung
  bereits wirkungslos; der Bereich müsste sonst zwei Mechanismen bedienen.

## Rangfolge (Heft 7)

Rechtetreue zuerst: Obergrenzen, Freigabe der Organisation und frische
Anmeldung beim Erweitern gelten im Modul. Danach Nachvollziehbarkeit
(Protokoll ohne Werte, Auskunft) und Bedienbarkeit.

## Verweise

- Anforderungen FA-77, DS-06, DS-07, DS-08, SE-21, SE-56, AR-15.
- ADR 0019 (gemeinsamer Zustand), ADR 0006 (eine Zielgruppe).
- Vorschlag `docs/upstream/papaia/0004-personal-settings-of-assist.md`.
- Tests: `tests/api/test_personal_settings.py`,
  `tests/api/test_settings_rules.py`, `tests/api/test_settings_page_rules.py`,
  `tests/unit/test_personal_settings.py`, `tests/unit/test_services.py`,
  `tests/api/test_cli.py`.
