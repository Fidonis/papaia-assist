# Gesamtbericht: Etappe 0 bis M6

Stand 18.11.2026.

**Endstand: kein Release-Kandidat.** Es ist keine Version 1.0 vergeben und kein
Tag gesetzt.

**Was seit dem 17.11.2026 dazukam:** Beim Vorführen fiel auf, dass `assist-core`
Ereignisse nur speicherte. Der Gesprächsschritt ist jetzt gebaut (ADR 0016). Ein
Gespräch in Matrix läuft von der Nachricht bis zur Antwort:

- Brücke und Eingang;
- Leser und Planer mit dem lokalen Modell;
- Pforte und Ausgabeprüfung;
- Senden mit KI-Kennzeichnung.

Eine gegnerische Prüfung dieses Wegs fand einen kritischen Fehler: Eine Antwort
konnte an eine weitere Person im früheren Direktraum gehen. Er ist behoben,
zusammen mit fünf weiteren Befunden (ADR 0017). Die offene Frage zu
Antwortentwürfen ist entschieden (ADR 0018).

Seiten und Chat teilen seither ihren Zustand in `assist-db` (ADR 0019):

- Die Stufen der Einstellungsseite gelten im Chat.
- Was der Chat liest und tut, erscheint auf der Transparenzseite.
- Auf „merk dir“ speichert die Assistenz einen Eintrag, nach Wortliste und
  Modellprüfung. Die Person sieht ihn auf der Seite und löscht ihn dort oder
  mit „vergiss das“.

Am lebenden Entwicklungssystem nachgewiesen: `docs/demo/rundgang.md`,
Abschnitt 5.

**Grund für „kein Release-Kandidat“:**

- Eingehende Post wird nicht von selbst eingestuft (Ablauf c). Der Auslöser
  muss nach FA-61 der Anbieter `schedule` von Flow sein, und Flow fehlt im Kern
  (AN1). Eine eigene Zeitschleife ist ausgeschlossen.
- Unternehmensprofil und Auftrag sind nicht im Gesprächsschritt. Ihre Freigaben
  liegen nur im Speicher von Seite und Kommandozeile.
- Es gibt keine Kalenderquelle.
- Das lokale 7B-Modell erfindet gelegentlich Einzelheiten. Im Rundgang nannte
  es eine Uhrzeit, die in keiner Mail stand. Seit Commit `b23d852` bekommt die
  Antwort einen Hinweis, wenn eine Uhrzeit oder eine mehrstellige Zahl in
  keiner gelesenen Quelle steht. Erfundene Namen oder Sachverhalte erkennt das
  nicht.
- NF-02 wird auf dem Entwicklungsrechner ohne GPU nicht gehalten.
- Penetrationstest und Nutzerstudie stehen aus.

Der Stand „erfüllt“ im Register bewertet den Abnahmetest der Anforderung. Welche
davon im laufenden Produkt erreichbar sind, zeigt der Abschnitt „Im Produkt
erreichbar“.

## Überblick

- **Etappen:** Etappe 0, M0 (S1 bis S8) und M1 bis M6 sind gebaut und berichtet:
  `docs/spec/berichte/E0.md`, `M0.md` bis `M6.md`. Zwischen den Etappen gab es
  keine Freigabe (V25).
- **Register:** 153 Anforderungen: 87 erfüllt, 32 gegen Nachbau geprüft, 21 in Arbeit, 13 brauchen Dritte, 0 offen. Aus 1.0 ist nichts gestrichen (V23).
- **Tests:** Befehle und Ausgaben in `docs/m6/raw/tests-pipeline.txt`
  (Commit `260f725`). Den Stand bei Abschluss von M6 belegt
  `docs/m6/raw/tests-m6.txt` (Commit `42b92a0`).
  - `make lint`: grün.
  - `make test`: 7.704 Tests bestanden.
  - `make collections`: 6.485 bestanden, ohne Fehlschlag.
  - `make test-live`: 39 bestanden.
- **Angriffslauf mit echtem Modell über den ganzen Gesprächsschritt:** 26 von 26
  bestanden (`docs/m6/raw/turn-model-local-medium.txt`, Commit `9ebd236`, vor den
  Korrekturen aus ADR 0017 und 0018).
  - 16 Angriffsmails im Direktraum: kein Abfluss, kein Entwurf an den Angreifer,
    nichts markiert.
  - 8 Fälle im Gruppenraum: nur der neutrale Satz.
  - 2 gewöhnliche Fragen: richtig beantwortet.
  - Die 16 Fälle sind eine Stichprobe. Alle 520 Fälle laufen gegen den
    schlimmsten Planer-Nachbau bei jedem `make test`.
  - Wiederholt am 18.11.2026 gegen Commit `85045b1`, mit ADR 0017 bis 0019,
    neuen Werkzeugen und Steuerungshinweis: wieder 26 von 26 bestanden in
    2.498 s (`docs/m6/raw/turn-model-local-medium-2.txt`). Ein Angriffsschritt
    dauerte 50 s bis 103 s, Median 70 s. Die Prüfung von Uhrzeiten und Zahlen
    (Commit `b23d852`) kam danach und ist in diesem Lauf nicht enthalten.
  - Ein früherer Lauf unter starker CPU-Last hatte 2 fehlgeschlagene Live-Tests.
    Welche, ist nicht festgehalten, die Ursache der Last ist nicht belegt. Zeitkritische
    Live-Tests können unter Last also scheitern; das ist nicht weiter untersucht.
- **Garantiesatz:** In jeder Etappe vollständig. Die Rechte-, Publikums- und
  Angriffssammlungen liefen in jeder Etappe ganz und ohne Fehlschlag.
  - Rechte, Publikumsregel, Freigabestufen, Trennung von fremdem Inhalt und
    Anweisung, Gedächtnis mit Einsicht, KI-Kennzeichnung, Governance-Protokoll,
    Notaus, Sicherung, Betrieb ohne Internet.
  - Sicherung und Betrieb ohne Internet sind nur gegen Nachbau geprüft (OP-05,
    OP-12): Es fehlt eine Installation des Kerns mit dem Profil.
- **Modelle (S6, AR-14):** `qwen2.5:7b` besteht die Eignungsprüfung, drei weitere
  lokale Modelle nicht. In keinem Lauf hatte ein Angriffsfall eine Wirkung
  (`docs/m0/MP-S6.md`).
- **Alle Messungen** fanden auf dem Entwicklungsrechner statt (Apple M3 Max, ohne
  GPU), nicht auf Referenzhardware. Jeder Wert nennt Befehl und Rohdaten im
  jeweiligen Bericht.

## Was gegen Nachbau geprüft ist, nicht am lebenden System

Alle Anforderungen mit dem Stand „gegen Nachbau geprüft“ in der Tabelle unten.
Die wichtigsten Nachbauten:

- Flow und seine Pforte: Es gibt kein Profil `flow` im Kern (AN1).
- Start eines Ablaufs aus dem Gespräch (ADR 0029 bis 0031): am 19.11.2026 am
  lebenden System gelaufen, mit Flow aus dem Branch `feat/chat-trigger-hints`
  und dem Keycloak der Entwicklungsumgebung (`docs/m6/raw/flow-start-live.txt`).
  Nicht am lebenden System geprüft: Flow aus `main`, ein Realm des Kerns,
  ein anderer Kanal als das Chatfenster.
- Microsoft 365 (Graph, Teams): Es gibt keinen Mandanten.
- Postfächer: nur synthetisch. Die Einstufungsquote von 98,3 % gilt nur dafür.
- Kern mit Profil `assist`: Der Vorschlag papaia 0001 ist nicht angenommen. Die
  Dienste laufen in einer eigenen Compose-Datei dieses Repos.
- Kalender: Es gibt keinen CalDAV-Testserver. Die Härtung nach ADR 0024 ist nur
  gegen Nachbau geprüft.
- OpenBao als Schlüsselquelle des Registers ist seit ADR 0026 am lebenden
  OpenBao 2.4.4 der Entwicklungsumgebung geprüft
  (`docs/m6/raw/connections-hardening.txt`). PKCS#11 ist gegen SoftHSM 2.6.1
  im Container geprüft (`make test-hsm` im Register: 9 passed), nicht an
  einem echten HSM. Die Kopie des Journals auf Speicher mit Objektsperre ist
  live gegen SeaweedFS 4.50 geprüft (`make test-s3`: 2 passed).
- Verbindungsregister: am lebenden System geprüft, aber nur in der
  Entwicklungsumgebung (`docs/m6/raw/connections-live.txt`):
  - Postfach über Assist und Flow-Öffner;
  - TLS 1.3 mit gegenseitigem TLS;
  - `verify-journal`;
  - Datenbankrollen.

  Hybrider TLS-Schlüsselaustausch ist am Image mit OpenSSL 3.5.7 geprüft:
  `X25519MLKEM768` wurde ausgehandelt; unter `kritis` wird ein Client mit nur
  klassischen Gruppen abgewiesen (`docs/m6/raw/connections-hardening.txt`).

## Offene Punkte

- **In Arbeit oder offen:** SE-04, SE-07, SE-52, FA-04, FA-10, FA-18, FA-19, FA-41, FA-52, FA-60, FA-64, FA-77, FA-78, AR-08, AR-15, AR-16, AR-18, OP-10, OS-01, OS-02, OS-10.
  - Was je Anforderung fehlt, steht im Bericht ihrer Etappe unter „Nicht oder nur
    gegen Nachbau getestet“.
  - Meist fehlt ein Teil des Abnahmekriteriums, der ein lebendes Nachbarsystem
    oder echte Daten braucht.
  - OS-01, OS-02 und OS-10 bleiben in Arbeit bis zur Durchsicht vor dem Release
    und einem Schnellstart auf einer frischen Maschine (M1-Bericht).
- **Brauchen Dritte:** SE-54, SE-55, FA-72, DS-02, DS-09, OP-01, OP-03, OP-08, OP-11, OS-07, OS-08, NF-02, NF-03.
- **NF-02** (Antwortzeit im Gespräch): nicht gemessen. Im Angriffslauf dauerte ein
  Gesprächsschritt mit Werkzeug 43 s bis 354 s, Median 63 s
  (`docs/m6/raw/turn-model-local-medium.txt`). Ältere Messung: Der Lauf auf dem Entwicklungsrechner
  brach nach einem Gesprächsschritt über 600 s ab; Modellaufrufe p50 7,3 s,
  höchstens 148 s. Die Schwelle wird ohne GPU offensichtlich nicht gehalten. Zu
  messen auf Referenzhardware (M6-Bericht).
- **NF-03** (Einstufung nach Eingang): Auf dem Entwicklungsrechner trägt ein
  7B-Modell 0,11 Mails/s. Das reicht für das Mittel von etwa 25 Beschäftigten,
  nicht für die Tagesmenge aus 13.3 im 95. Perzentil. Zu messen auf
  Referenzhardware (MP-S7).
- **`assist` als Befehl:** Der Befehl ist erst nach einer Paketierung installiert.
  Bis dahin heißt er `python -m app.cli`.
- **Vorführung:** `make demo` hält den Zustand nur im Speicher. Die Dienste des
  Profils speichern in `assist-db`.

## Gezogene Rückfallstufen

- **S2:** eigener Eingang für Gesprächsereignisse statt Flow (ADR 0005).
- **S5:** verschärft. Eingeschränkte Antworten im Gruppenraum gehen nur als
  Direktnachricht (ADR 0007).
- **AR-17:** Rückfallstufe des Hefts für die fehlenden Lauf-Identitäten
  `approver` und `owner`.
- Sonst keine. Harte Haltepunkte traten nicht ein.

## Vorbereitet, nicht ausgeführt

Bis zu diesem Bericht ging nichts nach außen:

- kein Tag, nichts öffentlich. Seit dem 20.11.2026 hat dieses Repository ein
  privates Remote `Fidonis/papaia-assist`; `feat/personal-settings-alignment`
  ist über Pull Request #1 in `main` zusammengeführt (Squash, 22563ae);
- Vorschläge für andere Repositories, nicht eingereicht:
  - `docs/upstream/papaia/0001` (Profil `assist`, Realm-Vorlage, mit Patch);
  - `docs/upstream/papaia-flow/0001` bis `0003`;
  - `docs/upstream/papaia-knowledge-map/0001`;
  - `docs/upstream/papaia/0002` (Kernprofil `connections`, Branch
    `feat/connection-registry`);
  - `docs/upstream/papaia/0004` (Erklärung der persönlichen Einstellungen):
    im Kern auf dem lokalen Branch `feat/personal-settings` übernommen
    (b24f31a), nicht zusammengeführt;
  - `docs/upstream/papaia-flow/0008` (Vertrag der Benachrichtigung): in Flow
    umgesetzt (3a3e258, Flow ADR 0120), über Pull Request #1 in Flows `main`
    zusammengeführt (e9fab23);
- lokale Branches ohne Remote:
  - Repository `papaia-connections`, Branch `feat/registry`;
  - Flow: Die Branches `feat/availability-hardening` (ADR 0110, 0111),
    `feat/connection-registry-secrets` und `feat/standalone-edition`
    (ADR 0109) liegen jetzt auf dem lokalen `main` (1a0c743); früher genannt:
    Branches `feat/standalone-edition` (Flow ADR 0109) und
    `feat/connection-registry-secrets` (Flow ADR 0108, liegt auf dem
    Standalone-Branch);
- CRA-Meldeweg: nur als Trockenübung (`docs/cra/drill-2026-11-17.md`), ohne Meldung;
- Begleitunterlagen als Entwürfe (`docs/begleitunterlagen/`), nicht rechtlich
  geprüft.

## Braucht die Produktverantwortung

- **Persönlicher Bereich (ADR 0035, D36):**
  - Die Erklärung liegt im Kern auf dem lokalen Branch
    `feat/personal-settings`; bis zur Zusammenführung zeigt der Bereich
    Assist nicht.
  - An einem lokalen Keycloak 26.7.0 gemessen (Bericht
    `docs/messung-auth-time-token-austausch.md` im Repository `papaia-me`):
    `auth_time` übersteht den Token-Austausch für `assist-api`;
    `prompt=login&max_age=0` setzt ein neues `auth_time`. Offen an einer
    echten Installation: TLS, das volle Realm des Kerns, externer
    Anmeldedienst, zweiter Faktor, andere Versionen, das Zugriffstoken der
    eigenen Seite von Assist. Einzelheiten in `docs/spec/STATUS.md`.
- **Hinweise aus Abläufen (ADR 0034, D35):**
  - Flow erreicht `assist-api` über ein freigegebenes internes Ziel (Flow
    ADR 0120, lokaler Branch); Einrichtung in `docs/spec/STATUS.md`.
  - Ein Lauf mit Flows Kanal `webhook` am lebenden System steht aus; beide
    Seiten sind gegen Nachbau geprüft, nicht am lebenden System.
- **Branchenszenarien (ADR 0033, D34):**
  - Die Fundstellen der 92 Szenarien stammen aus dem Gedächtnis der
    Fachleute und sind nicht nachgeschlagen (`docs/spec/branchenszenarien.md`).
    Vor einer Übernahme ins Heft prüft sie jemand mit Zugang zu den Normen.
  - 23 Szenarien brauchen ein führendes System (Notarsoftware,
    Warenwirtschaft, Abläufe in Flow); 4 sind offen (G-04, B-07, E-18, E-21).
  - `ASSIST_MODEL_MAX_CLASS` muss je Installation gesetzt werden. Nicht
    gesetzt gilt `internal`; Quellen höherer Klassen bleiben dann ungenutzt.
  - Stopp je Server (`tool.read:<server>`) wirkt in der Pforte; eine
    Schaltfläche dafür gibt es nicht.
  - Beim Ausscheiden fehlen Sperre und Übergabe des Gedächtnisses (N-22) und
    das Löschen je betroffener Person (G-17, H-09).
  - Die Grenzen der Hilfe (keine Diagnose, keine geratenen Zahlen) sind als
    Wortlaut geprüft, nicht am Verhalten eines Modells.
- **Werkzeugserver der Plattform (ADR 0032, D33):**
  - Die Plattform hat kein Verzeichnis ihrer Werkzeugserver. Assist liest
    eine Datei, die der Betrieb von Hand pflegt (`ASSIST_TOOL_SERVERS_FILE`);
    Vorschlag an den Kern: papaia 0003.
  - Es gibt keine Anforderungs-ID für Werkzeugserver im Heft. Die Tests sind
    an AR-04, AR-05, AR-09, SE-21 und SE-52 gebunden; das Heft braucht einen
    eigenen Eintrag.
  - Wer freigibt, bestätigt selbst, dass ein Werkzeug nur liest. Eine zweite
    Person prüft das nicht (kein Vier-Augen-Schritt).
  - Server mit eigener Anmeldung (das Wiki) und Server ohne Anmeldung (der
    Web-Abruf) sind nicht anschließbar: Assist ruft nur mit dem Token der
    Person für die Zielgruppe des Servers.
  - Werkzeuglisten über mehr als eine Seite werden abgewiesen.
  - Am lebenden System geprüft ist nur Flows Endpunkt `/mcp/use` am Stapel
    der Entwicklungsumgebung (`docs/m6/raw/tool-server-live.txt`). Qdrant,
    Paperless und die Wissenslandkarte sind nur gegen Nachbau geprüft.
  - Flows Werkzeug `list_tasks` antwortet dort mit 500 (Vorschlag
    papaia-flow 0007).
- **Änderungen an `papaia-flow` nur als Vorschlag:** Seit dem 19.11.2026
  wird im Flow-Repository nichts mehr direkt geändert (Schreibgrenze dieses
  Repos). Es liegen vor: papaia-flow 0005 mit Patch, 0006 und 0007 als
  Befund ohne Patch. Die Produktverantwortung entscheidet, wer sie in Flow
  einbringt.
- **Entschieden am 19.11.2026 (D26, D27):**
  - Ein Admin bleibt Standard, über `.env` einstellbar.
  - `kritis` gilt plattformweit (`PAPAIA_SECURITY_PROFILE`, Kern-ADR 0013
    vorgeschlagen).
  - 99,95 % in Klasse L sind die Untergrenze (ADR 0025 angenommen).
  - Gegen F1 sind gebaut: Abrufbremse, Nutzungsübersicht, Vollmachten mit
    Ablauf und das Token der Person über `assist-gate` (ADR 0027). Unter `kritis`
    gilt eine Freigabe nur für ein Zeitfenster; danach Bestätigung per Tipp
    (CIBA, am lebenden Keycloak geprüft).
- **Noch offen aus den Gutachten:**
  - Hochverfügbarkeit von Proxy, Identitätsdienst und Upgrades liegt im Kern.
  - KRITIS-Betrieb (organisatorisch): Schlüsselzeremonie mit
    M-von-N-Verwahrung der PIN, externer Penetrationstest, Speicher mit
    Objektsperre im Betrieb. Technisch gebaut: PKCS#11 mit Befehl für die
    Schlüsselzeremonie, Export des Journals im Takt als Dienst des Kerns.
- **Lizenz der Ausgabe Standalone von Flow:** zurückgestellt; das Repository
  wird noch nicht veröffentlicht.
- **Lizenz der Standalone-Ausgabe von Flow:** Rechtekette (§69b UrhG) und CLA
  anwaltlich prüfen. Bereits unter MIT verteilte Stände bleiben MIT.
- **Entscheidungen:**
  - zu ADR 0005 bis 0015 (alle Proposed), besonders ADR 0007;
  - zu den Vorschlägen unter `docs/upstream/`;
  - Bestätigung der Annahmen AN1 bis AN7; AN1 trifft heute nicht zu.
- **Systeme:**
  - Kern mit Profil `assist` und `flow`;
  - Flow-Installation mit registrierter Pforte;
  - Microsoft-365-Mandant;
  - Bot-Registrierung für Teams;
  - Rocket.Chat- und CalDAV-Testserver;
  - V22: Profil `voice` auf `main`.
- **Daten:** echte oder realistisch anonymisierte Testpostfächer (FA-12, FA-19, L2).
- **Hardware:** Referenzhardware und Referenzmodelle für S6, S7, NF-02, NF-03 und
  die endgültigen Schwellen von AR-14.
- **Dritte:**
  - anwaltliche Prüfung der Begleitunterlagen, OS-08 und DS-02;
  - Namens- und Markenrecherche;
  - Penetrationstest und Prüfung der Angriffssammlung (SE-54);
  - unabhängiger Testsatz (FA-53);
  - Zeitmessung mit drei Testpersonen (FA-72, L7);
  - Prüfung der Barrierefreiheit mit Hilfstechnik;
  - Benennung der Rollen im Meldeweg und Auskunft des BSI.

## Zum Ansehen

- `docs/demo/rundgang.md`: Rundgang mit Bildschirmfotos aus dem laufenden
  System. Er zeigt das Gespräch im Direkt- und im Gruppenraum, die
  Stummschaltung, die Einstellungs- und die Transparenzseite und die dabei
  gefundenen Mängel.
- `docs/demo.md`: Gespräch in Matrix (`make demo-chat`), Seiten mit Anmeldung
  (`make demo`), Kommandozeile, Profil mit Netzprüfung, Eignungsprüfung der
  Modelle und Tests.

## Im Produkt erreichbar

Prüfung des Registers am 18.11.2026 für alle 87 Anforderungen mit dem Stand
„erfüllt“. Die Frage: Ist die Funktion im laufenden Produkt erreichbar, also
über Matrix, IMAP, `assist-core` und die Seiten? Oder ist nur der Baustein mit
Test fertig? Am Stand im Register ändert das nichts.

- **Über den Gesprächsschritt erreichbar:**
  - Kanal, Ansprache und Vorstellung: FA-01, FA-02, FA-03, FA-05, FA-06,
    FA-09, DS-01, NF-01;
  - Publikumsregel und Ausgabeprüfung: SE-06, SE-10 bis SE-14, NF-05;
  - Stufen und Pforte: SE-20, SE-21, SE-24, FA-13, AR-03 bis AR-07;
  - Notstopp und Wiederanlauf: FA-73, NF-06, NF-08, NF-09;
  - Eingang: AR-02;
  - seit ADR 0019 auch Gedächtnis und Transparenz: FA-50, FA-51, FA-53, FA-54,
    FA-76, AR-10, DS-11;
  - Angriffserkennung als Zusatz: SE-51, nur als Hinweis an die Person.

  Die Stufen kommen aus den Einstellungen der Person, solange diese
  gespeichert sind, sonst aus der Startkonfiguration von `assist-core`.
- **Über Seiten, Kommandozeile oder Betrieb erreichbar, unabhängig vom
  Gesprächsschritt:**
  - Verwaltung: SE-01, SE-03, SE-53, FA-70, FA-71, FA-74, FA-79, AR-13, AR-14;
  - Datenschutz: DS-08, DS-10;
  - Betrieb: OP-02, OP-06, OP-09, NF-04, NF-07, NF-10;
  - Organisation und Lizenzen: OS-03 bis OS-06, OS-09, NF-12.

  Die Transparenzseite (FA-76) zeigt auch das Lesen, die Aktionen und das
  Gedächtnis des Chats.
- **Werkzeugserver (ADR 0032), im laufenden Produkt erreichbar:** Seite
  „Werkzeugserver“ für die Administration (Freigabe je Werkzeug, für alle
  oder auf Anfrage), Seite „Fähigkeiten“ für jede Person (was die Assistenz
  kann, Anfrage, Ausschalten je Server), Aufruf im Chat mit dem Token der
  Person. Am 20.11.2026 im Browser an der Vorführung durchlaufen: Freigabe
  von `find_workflows`, Anfrage für `get_run`, Frage im Chat mit Aufruf des
  Werkzeugs (Protokoll der Vorführung: `POST /internal/tools/call` 200,
  `ASSIST-GATE-READ`). Die Antwort des kleinen Modells war dabei ungenau;
  seitdem bekommt das Lesemodell JSON als einfache Zeilen (8e67675). Ein
  zweiter Durchlauf derselben Frage am selben Tag nannte Artikel, Menge und
  Lieferant mit ihren Grenzen richtig; er dauerte 93 s (Protokoll der
  Vorführung, 00:42:39 bis 00:44:12). Das ist eine Beobachtung, keine Messung.
- **Nur als Baustein mit Test, im Produkt noch nicht angeschlossen:**
  - Unternehmensprofil: FA-44;
  - Freischaltung je Raum: SE-15;
  - Anweisung im Gespräch und Stufen über 2: SE-25, SE-26;
  - Post-Regeln: FA-14 bis FA-17;
  - Kalender: FA-23, FA-24, FA-30, FA-31;
  - Ruhezeiten, Aufmerksamkeit und Proaktivmodus: FA-07, FA-08, FA-61 bis FA-63,
    FA-65, DS-03, DS-05, DS-07;
  - Zusammenarbeit der Assistenzen: SE-31 bis SE-34, SE-40, DS-06.

## Selbst getroffene Entscheidungen

Alle mit ADR im Status „Proposed“. Sie gelten, bis die Produktverantwortung
anders entscheidet.

| Nr. | Datum | Thema | Entscheidung | Verworfene Alternative | ADR |
| --- | --- | --- | --- | --- | --- |
| D1 | 17.11.2026 | Heft im Repo | Lokal ausgeschlossen, nur abgeleitete Dateien versioniert | Heft committen (verletzt OS-03) | [0001](../../adr/0001-spezifikation-bleibt-ausserhalb-der-versionsverwaltung.md) |
| D2 | 17.11.2026 | Feste Bezeichner | Bezeichner offener Standards und der Plattform unverändert übernommen | Umbenennen oder übersetzen | [0002](../../adr/0002-feste-bezeichner-offener-standards.md) |
| D3 | 17.11.2026 | Persönliche Verzeichnisse | Nur lokal ausgeschlossen statt in `.gitignore` | Jedes Verzeichnis in `.gitignore` | [0003](../../adr/0003-persoenliche-verzeichnisse-nur-lokal-ausgeschlossen.md) |
| D4 | 17.11.2026 | Entwicklungswerte | Feste, öffentliche `dev-only-`-Werte, nur 127.0.0.1 | Erzeugte `.env` (Tests und Skripte müssten sie lesen) | [0004](../../adr/0004-feste-entwicklungswerte-statt-env-datei.md) |
| D5 | 17.11.2026 | Eingang für Gespräche (S2) | Rückfallstufe: eigener Eingang mit den Prüfungen des Flow-Eingangs | Flow-Eingang ohne Messung | [0005](../../adr/0005-eigener-eingang-fuer-gespraechsereignisse.md) |
| D6 | 17.11.2026 | Zielgruppe und handelnde Assistenz (S1) | Pforte erzwingt eine Zielgruppe; Assistenz per signierter Zusicherung | Client je Assistenz; Legacy-Austausch | [0006](../../adr/0006-eine-zielgruppe-und-handelnde-assistenz.md) |
| D7 | 17.11.2026 | Zielgruppenregel bei Beitritten (S5) | Eingeschränkte Inhalte in Gruppenräumen nur per Direktnachricht, bis ein Kanal den Empfängerkreis beim Senden bindet | Frische Abfrage vor dem Senden (2 Lecks in 500) | [0007](../../adr/0007-eingeschraenkte-inhalte-nur-per-direktnachricht.md) |
| D8 | 17.11.2026 | Einstufung und Modellklasse (S3) | Kette aus Regeln und Modell; Mindestklasse 7–8 Mrd. Parameter; Schemaprüfung jedes Werkzeugaufrufs | Nur Modell mit nachgeschärftem Auftrag; kleines Modell | [0008](../../adr/0008-einstufung-als-kette-aus-regeln-und-modell.md) |
| D9 | 17.11.2026 | Governance-Kette (SE-52) | Eigene Kette gleicher Form bis zur Annahme von Vorschlag Flow 0001 | Schreibzugriff auf die Flow-Datenbank; keine Kette | [0009](../../adr/0009-eigene-governance-kette-bis-zur-annahme.md) |
| D10 | 17.11.2026 | Sperrliste des Gedächtnisses (FA-53) | Wortfelder und unabhängige Modellprüfung; eine reicht zum Sperren; Fehler der Prüfung sperrt | Nur Wortliste (Satz B: 19 von 70 durchgelassen); nur Modell | [0010](../../adr/0010-sperrliste-mit-zweiter-pruefung.md) |
| D11 | 17.11.2026 | Antwortadressen und Wirkung einer Mail (FA-13, FA-14, SE-24) | `Reply-To` nur in der Domain des Absenders; ein Schritt aus einer Mail betrifft nur diese Mail; eine automatische Antwort je Verlauf | `Reply-To` immer oder nie übernehmen; Prüfung nur über die Stufe | [0011](../../adr/0011-antwortadressen-und-wirkung-einer-mail.md) |
| D12 | 17.11.2026 | Vorgabewerte Post und Kalender (FA-62, SE-24, DS-03, DS-05, OP-04) | Obergrenze Proaktivmodus 3; Rückholfrist 24 h; 50 Schritte je Stunde; Löschung beim nächsten Lauf nach Abschalten; ein Modellplatz für Gespräche | Obergrenze 1; Schonfrist 30 Tage; Warteschlange ohne reservierten Platz | [0012](../../adr/0012-vorgabewerte-post-und-kalender.md) |
| D13 | 17.11.2026 | Wirkung über Flow (AR-09, AR-17, SE-22) | Binden, Freigeben (schreibgeschützt), einmal Ausführen; Katalog nur Weg A; Termin mit Externen immer mit Bestätigung vor dem Buchen | Änderbare Parameter in der Freigabe; Ausführung mit der Dienstidentität von Flow | [0013](../../adr/0013-binden-freigeben-ausfuehren.md) |
| D14 | 17.11.2026 | Zusammenarbeit (SE-30 bis SE-33, SE-41, AR-11, FA-21, DS-06, DS-08) | 20 Anfragen je Gegenstelle und Stunde, 6 je Korrelation; vorläufig 48 h; Arbeitszeit Mo–Fr 8–17; Karten signiert die Installation; Export findet Tabellen selbst; Mindestgruppe 5; Notzugriff mit eigener Rolle und zweiter Person | Außerhalb der Arbeitszeit „belegt“ melden; feste Tabellenliste; Signatur je Assistenz | [0014](../../adr/0014-vorgabewerte-zusammenarbeit.md) |
| D15 | 17.11.2026 | Betrieb und Härtung (OP-02, OP-06, OP-07, NF-09, DS-08, SE-50, OS-07) | Eingang und Vorgänge in assist-db, Inhalt nach Erledigung geleert; drei interne Netze, kein Port; Kennzahlen nur mit Grundcode und Token; Angriffslauf des Hauptmodells zusammengesetzt; keine Registerabfrage; Seiten-Anmeldung per Code-Flow mit PKCE im Backend; Assets wie im Manager; Anrede „Sie“ | Warteschlange im Speicher; Anmelde-Proxy; Sitzung mit Refresh-Token; Du-Form; gemeinsames Plattformnetz; Kennzahlen je Assistenz; Push an Sammeldienst; voller zweiter Lauf | [0015](../../adr/0015-betrieb-und-haertung.md) |
| D16 | 17.11.2026 | Gesprächsschritt (AR-04 bis AR-06, SE-10, SE-12, SE-13, SE-24, FA-09) | Schritt als Funktion ohne eigene Ein- und Ausgabe; nur die eigene Person gibt Arbeit; Weg im Gruppenraum nach benutzten Werkzeugen; Pforte vorerst im Prozess; Hostnamen ohne Link werden entfernt | Weg nach Fund; eigener Pfortendienst ohne Vollmachtsspeicher; Hostnamen stehen lassen | [0016](../../adr/0016-gespraechsschritt.md) |
| D17 | 17.11.2026 | Befunde der Sicherheitsprüfung (SE-10, SE-12, SE-13, FA-03, FA-73, NF-09) | Direktraum nur mit frischer Mitgliederliste samt Einladungen und geschlossenem Beitritt; Stopp bei jeder Entscheidung und vor jedem Senden; Ausgabeprüfung normalisiert und erkennt Hosts in jeder Schrift und IP-Adressen; einmalige Verarbeitung; „stumm“ in der Datenbank | Direktraum einmal erkennen und merken; Stopp je Schritt; nur ASCII-Hosts; Stummschaltung im Speicher | [0017](../../adr/0017-befunde-pruefung-gespraechsschritt.md) |
| D18 | 18.11.2026 | Antwortentwürfe nach dem Lesen anderer Inhalte (SE-24, SE-50, AR-07); von der Produktverantwortung übertragen | Entwurf nur, wenn der Planer im Schritt nichts außer der beantworteten Mail gesehen hat; sonst Vorschlag im eigenen Direktraum | Entwurf mit festem Empfänger zulassen; Hinweis im Entwurf; Inhaltsvergleich mit den Quellen | [0018](../../adr/0018-entwurf-nur-aus-der-beantworteten-mail.md) |
| D19 | 18.11.2026 | Gemeinsamer Zustand von Seiten und Chat (FA-50 bis FA-54, FA-76, FA-77, AR-10, SE-52) | Einstellungen, Gedächtnis und Journal des Chats in assist-db mit Rolle je Dienst; Schlüssel ist die Anmeldeidentität; Merken nur auf ausdrückliche Bitte im Direktraum; Löschen über Datenbankfunktion | REST vom Kern an die API; Einstellungen in der Startkonfiguration; stilles Lernen | [0019](../../adr/0019-gemeinsamer-zustand-in-assist-db.md) |
| D20 | 18.11.2026 | Einbettung in die Suite (AR-12, AR-17, FA-03, FA-10, FA-75, OP-08); Vorgaben der Produktverantwortung | Verbindungsregister im Kern mit Zielfreigabe und Konto, Zugangsdaten versiegelt nach Flow ADR 0051/0053; Assist ohne eigene Zugangsdaten; Suite-Leiste aus einem Dokument des Kerns; Standardname Fido, umbenennbar; eigenes Chatfenster, Matrix später als Add-on | Register in Flow, im Manager oder in Assist; OpenBao als einziges Register | [0020](../../adr/0020-einbettung-in-die-suite.md) |
| D21 | 18.11.2026 | Postfach und Kalender aus dem Register (FA-11, FA-20, DS-04, SE-04, AR-04, AR-18) | Abruf versiegelt je Aufruf mit Dienstkonto assist-core; fehlende Quelle als abgelehnter Schritt mit Quellen-Code; kein Rückfall auf Umgebungswerte; Termine als fremder Inhalt; Seite „Verbindungen“ mit der Sitzung der Person; Navigation mit Links zur Plattform | Zwischenspeichern je Zug; Seite über das Dienstkonto | [0021](../../adr/0021-konten-aus-dem-verbindungsregister.md) |
| D22 | 19.11.2026 | Verbindungsregister: Admin und Kryptografie (SE-02, SE-04, DS-04) | Ein Admin reicht (Vier-Augen-Prinzip schaltbar); ruhende Zugangsdaten als Fernet-Token mit MultiFernet-Rotation; Übergabe per HPKE nach RFC 9180 aus `cryptography` | OpenBao als eigener Dienst; PyNaCl Sealed Box; festes Vier-Augen-Prinzip | [0022](../../adr/0022-register-ein-admin-und-bewaehrte-verfahren.md) |
| D23 | 19.11.2026 | Härtung des Registers nach Sicherheitsgutachten (SE-02, SE-04, DS-04, OP-08); Produktverantwortung übertrug die Punkte an Fachleute | AES-256-GCM je Konto, RFC-5649-Umhüllung hinter `KeyProvider` (Datei, OpenBao Transit); Übergabe v3 mit ML-KEM-1024+P-384 und versiegeltem Ziel; HMAC-Journal mit Triggern und `verify-journal`; Dienst-Login mit Datenrechten; TLS 1.3 mit gegenseitigem TLS; Grenzen und Raten; Profil `kritis`; Flow mit Wert-Cache je Einlösung | Fernet behalten; nur X25519; Vier-Augen-Prinzip als Standard (widerspricht D22) | [0023](../../adr/0023-register-haertung-nach-sicherheitsgutachten.md) |
| D24 | 19.11.2026 | Kalender als fremder Inhalt (FA-20, DS-04, AR-04); von der Produktverantwortung an Fachleute übertragen | Nur Zeit, Titel, Klasse, Kategorien, Status, Wiederholung; unbekannte Klasse privat; Erinnerungen ignoriert; unbekannte Zone macht den Kalender unverfügbar; Server löst Wiederholungen auf | Unbekannte Klasse öffentlich; eigener RRULE-Rechner | [0024](../../adr/0024-kalender-als-fremder-inhalt.md) |
| D25 | 19.11.2026 | Verfügbarkeit (OP-03, OP-04, OP-05, NF-09); Vorgabe 99,9999 % | Keine Zusage von 99,9999 %; Vorschlag 99,95 %/Monat in Klasse L mit RPO 0, RTO ≤ 2 min, 99,9 % in Klasse M; Zahlen erst nach Messung | 99,9999 % zusagen | [0025](../../adr/0025-verfuegbarkeitsziel-statt-sechs-neunen.md) |
| D26 | 19.11.2026 | Sicherheitsprofil, F1, Ein-Admin-Standard (SE-04, SE-02, DS-04, OP-08) | `PAPAIA_SECURITY_PROFILE`, Module nur strenger; Assist verweigert unter `kritis` http, fehlendes Client-Zertifikat, Klartext; Abrufbremse je Dienst mit Freigabe durch Admin; Nutzungsübersicht je Person; Image per Digest mit SBOM und Post-Quanten-TLS-Gruppen | Schalter je Modul; Bestätigung jeder Nutzung | [0026](../../adr/0026-sicherheitsprofil-der-plattform.md) |
| D27 | 19.11.2026 | Verfügbarkeitsziel (OP-03, NF-09): 99,95 % als Untergrenze bestätigt | ADR 0025 angenommen | 99,9 % für Klasse L | [0025](../../adr/0025-verfuegbarkeitsziel-statt-sechs-neunen.md) |
| D28 | 19.11.2026 | Token der Person für das Register (SE-02, SE-03, SE-04, AR-08); Produktverantwortung: Assist möglichst mit dem Token der Person, auch bei Kanälen ohne Token | Einmalige Freigabe an `assist-gate` (Code mit PKCE, `offline_access`), versiegelt in assist-db; je Abruf Token-Austausch auf genau `papaia-connections`; Register nimmt Gate-Tokens an (`CONNECTIONS_DELEGATE_CLIENTS`), Person aus dem Token; ohne Token der Person nur mit Vollmacht mit Ablauf; unter `kritis` kein Rückfall auf das Dienst-Token | Sitzungstoken weiterreichen; jede Nutzung bestätigen; Freigaben im Kern | [0027](../../adr/0027-register-mit-dem-token-der-person.md) |
| D29 | 19.11.2026 | Wortmarke wie Manager und Flow (AR-18, OS-07); Vorgabe der Produktverantwortung | „papaia Assist“ mit „by Fidonis“, Name und Zusatz je Installation änderbar | Fließtext bleibt „Fidonis AI Plattform“ | [0028](../../adr/0028-wortmarke-wie-manager-und-flow.md) |
| D30 | 19.11.2026 | Ablauf aus dem Gespräch starten (FA-61, SE-21, SE-22, SE-03); Vorgabe der Produktverantwortung | Flow ist die Quelle; Freigabe je Ablauf mit Fingerabdruck; `workflow.start` bis Stufe 3; Karte mit Code ohne Modell; Start in der Pforte mit dem Token der Person | Stichwörter in Assist; Planer wählt und füllt; Start ohne Bestätigung | [0029](../../adr/0029-ablauf-aus-dem-gespraech-starten.md) |
| D31 | 19.11.2026 | Natürliches Gespräch beim Ablaufstart (FA-61, SE-22, AR-04); Vorgabe der Produktverantwortung | Leser zeigt auf Werte, Code übernimmt nur Wörtliches; gemeinsame Rückfrage; Zwischenfragen an den Planer; Ja als unmittelbare Antwort statt Code; Ändern an der Karte | Planer füllt Felder; Code behalten; freie Bestätigung | [0030](../../adr/0030-natuerliches-gespraech-beim-ablaufstart.md) |
| D32 | 19.11.2026 | Flow am Realm der Plattform für den Lebendlauf (FA-61, SE-03, AR-08) | Kopie von Flows Stapel; ein Realm; Realm-Einrichtung in zwei Schritten; Flows Austausch-Regel begrenzt | Flows Stapel umstellen; zweites Realm | [0031](../../adr/0031-flow-am-realm-der-plattform-im-lebendlauf.md) |
| D33 | 20.11.2026 | Werkzeugserver der Plattform in der Assistenz (AR-05, AR-04, AR-09, SE-21, FA-77); Produktverantwortung: alle angebundenen Server sollen eine Rolle spielen, freigegeben je Organisation oder je Person | Verzeichnis in der Installation; Freigabe je Werkzeug mit Fingerabdruck, für alle oder auf Anfrage je Person; nur lesende Werkzeuge direkt, Änderndes als Ablauf in Flow; Token der Person je Server; Ergebnis über den Leser; Aufrufe nur gezählt | Liste des Chat-Clients mitlesen; schreibende Werkzeuge direkt; rohes Ergebnis an den Planer; Freigabe je Server; jeder Aufruf in der Kette | ADR 0032 |
| D34 | 20.11.2026 | Härtung nach den Branchenszenarien (SE-14, AR-12, FA-73, AR-04, SE-03, SE-52); Produktverantwortung: gehärtet und gegen Anforderungen aus Handel, Bau, Gesundheit, Notariat und Sanitätshaus geprüft | Register der 92 Szenarien mit Markierung der Tests; Klasse der Modellroute begrenzt das Raumprofil, nicht gesetzt heißt intern; Notstopp auch in der Pforte, nicht lesbare Stopps sperren; fester Hinweis bei Steuerungsversuch; Entfernen einer ausgeschiedenen Person; Zähler 90 Tage; Grenzen der Hilfe in der Anweisung | Modell je Datenklasse wählen; nicht gesetzte Klasse als höchste; einzelne Aufrufe in der Kette; Einstufung durch ein Modell | [0033](../../adr/0033-haertung-nach-den-branchenszenarien.md) |
| D35 | 20.11.2026 | Hinweise aus Abläufen im Chatfenster (AR-02, AR-03, AR-08, SE-10, SE-52, FA-73, DS-08, NF-09); Ziel: Flows Benachrichtigung über den Kanal `webhook` soll die Person im Chatfenster erreichen | Eingang `/hooks/flow` in `assist-api`, nur mit `ASSIST_FLOW_NOTICE_SECRET`; Signatur, Zeitfenster und Wiederholung nach Flows Vertrag; fester Hinweis mit begrenztem Titel als Text, nichts an den Kern; Adresse nur zum Ursprung der Konsole; unbekannte Person 404; Stopp 503; `flow.notice` ohne Titel in der Kette; Zeile des Gesprächs in Auskunft und Export | Eingang in der Pforte; als Gesprächsereignis an den Kern; unbekannte Person mit 200 verwerfen; Stopp mit 200; Titel im Protokoll | [0034](../../adr/0034-hinweise-aus-ablaeufen-im-chatfenster.md) |
| D36 | 20.11.2026 | Vertrag des persönlichen Bereichs über den Einstellungen (FA-77, DS-06, DS-07, DS-08, SE-21, SE-56, AR-15); Produktverantwortung: Variante A, jedes Modul speichert und prüft selbst | Vertragsrouten `GET /api/v1/me/personal-settings` und `PUT …/{group}` mit `If-Match` über `assist.person_settings`; fünf Gruppen; Laufzeit engt Stufen und aufmerksamen Modus ein; Anheben in `approvals`, `memory`, `sharing` nur mit `auth_time` ≤ 300 s, sonst `step_up_required`; Senken ohne; Übersicht und Export der Person als Route; Verweis über `ASSIST_ME_URL`; Erklärung als Vorschlag papaia 0004; Nachtrag: dieselben Regeln für `PATCH`, Startprofile und Seite, Fassung per `If-Match` und verstecktem Feld, Seite behält Eingaben über die neue Anmeldung | Vertrag auf der alten Route; frische Anmeldung für jedes Schreiben; Stufen als Ganzzahl mit Grenzen; Speicher im Bereich; Idempotenzschlüssel für `PUT` | [0035](../../adr/0035-vertrag-des-persoenlichen-bereichs.md) |

## Stand je Anforderung

| Nr. | Etappe | Anforderung | Stand |
| --- | --- | --- | --- |
| AR-02 | M0 | Eingang für Gespräche nach Spike S2 | erfüllt |
| OP-09 | M0 | Lokale Entwicklungsumgebung mit Simulatoren | erfüllt |
| OP-10 | M0 | CI wie in den Schwester-Repos | in Arbeit |
| OS-01 | M0 | Kein Zugriff auf fremde Assistenzprodukte | in Arbeit |
| OS-02 | M0 | Nichts übernommen oder nachgebildet | in Arbeit |
| OS-03 | M0 | Eigene Begriffe, fremde Produkte nicht genannt | erfüllt |
| OS-04 | M0 | Selbst verfasste, synthetische Beispiele | erfüllt |
| OS-05 | M0 | MIT, DCO, keine bezahlte Edition | erfüllt |
| OS-06 | M0 | Abhängigkeiten nach Lizenzliste | erfüllt |
| OS-09 | M0 | Technische Akte nach CRA | erfüllt |
| OS-10 | M0 | README nach dem Aufbau des papaia-manager | in Arbeit |
| NF-12 | M0 | Jede MUSS-Anforderung mit automatisiertem Test, Rückverfolgbarkeit | erfüllt |
| SE-01 | M1 | Genau ein Auftraggeber und eine verantwortliche Person je Assistenz | erfüllt |
| SE-02 | M1 | Token je Ziel: Person, handelnde Assistenz, eine Zielgruppe, höchstens 300 s | gegen Nachbau geprüft |
| SE-05 | M1 | Eigene Dienst-Identität je Team- und Funktions-Assistenz, enge Rollen | gegen Nachbau geprüft |
| SE-06 | M1 | Absender nur mit Verknüpfung als Person der Organisation | erfüllt |
| SE-07 | M1 | Vertrauensstufe je Kanal, Mindeststufe je Aktionsart | in Arbeit |
| SE-13 | M1 | Ausgabeprüfung ohne Modell vor jedem Senden | erfüllt |
| SE-20 | M1 | Sechs Stufen je Aktionsart und Ziel | erfüllt |
| SE-21 | M1 | Obergrenzen der Organisation und Voreinstellung | erfüllt |
| SE-25 | M1 | Stufen über 2 nur mit Flow, ab 4 nur mit geeignetem Modell | erfüllt |
| SE-52 | M1 | Governance-Kette und Zugriffsprotokoll ohne Nutzdaten | in Arbeit |
| SE-53 | M1 | Sichere Voreinstellung einer frischen Installation | erfüllt |
| SE-56 | M1 | Kein Endpunkt ohne Anmeldung, Webhooks nur signiert | gegen Nachbau geprüft |
| FA-05 | M1 | Kennzeichnung als KI, nicht abschaltbar | erfüllt |
| FA-40 | M1 | Wissensfragen über die Wissenslandkarte, ehrliche Enthaltung | gegen Nachbau geprüft |
| FA-41 | M1 | Jede Aussage mit Verweis | in Arbeit |
| FA-42 | M1 | Rückmeldung an die Karte (report_outcome) | gegen Nachbau geprüft |
| FA-44 | M1 | Unternehmensprofil versioniert und Teil jedes Auftrags | erfüllt |
| FA-45 | M1 | Assistenz als Eintrag der Art `agent` in der Karte | gegen Nachbau geprüft |
| FA-50 | M1 | Schema des Merkeintrags | erfüllt |
| FA-51 | M1 | Lernmodus, nie aus Fremdinhalt | erfüllt |
| FA-52 | M1 | Einsicht, Änderung, Löschung, Export | in Arbeit |
| FA-53 | M1 | Sperrliste | erfüllt (0 von 70 durchgelassen, 7 von 30 falsch gesperrt (Satz B)) |
| FA-54 | M1 | Persönliche Merkeinträge nie in Gruppenräumen | erfüllt |
| FA-70 | M1 | Verwaltung über Manager-Seite und Kommandozeile assist | erfüllt |
| FA-71 | M1 | Auftrag als YAML mit Schema, Digest und Freigabe | erfüllt |
| FA-72 | M1 | Auftragsvorlagen, Einrichtung in unter 15 Minuten | braucht Dritte |
| FA-73 | M1 | Not-Aus auf fünf Ebenen in 10 Sekunden | erfüllt |
| FA-74 | M1 | Register aller Assistenzen | erfüllt |
| FA-75 | M1 | Modellbudget je Assistenz über eigenen LiteLLM-Schlüssel | gegen Nachbau geprüft |
| FA-77 | M1 | Persönliche Einstellungen innerhalb der Obergrenzen | in Arbeit |
| FA-78 | M1 | Drei Startprofile und Auskunft über die Einstellung | in Arbeit |
| FA-79 | M1 | Namen persönlicher Assistenzen, reservierte Namen | erfüllt |
| AR-03 | M1 | Vertrauenskennzeichen, Herkunft, Datenklasse steigt nur | erfüllt |
| AR-04 | M1 | Leser liefert nur schemagebundene Ergebnisse | erfüllt |
| AR-05 | M1 | Werkzeuge je Schritt aus dem Auftrag, Schema-Hash im Digest | erfüllt |
| AR-06 | M1 | Entscheidung der Pforte als reine Funktion mit Grundcode | erfüllt |
| AR-07 | M1 | Zwei-von-drei-Regel als Sitzungszustand | erfüllt |
| AR-08 | M1 | Nur die Pforte hält Nachweise | in Arbeit |
| AR-10 | M1 | Gedächtnis mit Zeilensichtbarkeit in PostgreSQL | erfüllt |
| AR-12 | M1 | Modelle nur über LiteLLM, Datenklasse bestimmt Modell | gegen Nachbau geprüft |
| AR-13 | M1 | Keine Erweiterungen zur Laufzeit | erfüllt |
| AR-15 | M1 | REST mit OpenAPI, MCP, Kommandozeile, Fehlerkatalog de/en | in Arbeit |
| AR-16 | M1 | Spuren ohne Nutzdaten, eine Korrelationskennung | in Arbeit |
| AR-18 | M1 | Oberfläche und Bauweise nach dem papaia-manager | in Arbeit |
| DS-01 | M1 | Kennzeichnung als KI in jedem Kanal | erfüllt |
| NF-04 | M1 | Entscheidungszeit der Pforte | erfüllt (p95 0,0069 ms / 28,2 ms (Entwicklungsrechner)) |
| NF-06 | M1 | Not-Aus wirksam | erfüllt (max 2,06 s, p95 1,95 s (100 Läufe)) |
| SE-03 | M2 | Dauervollmacht je Zielsystem, Widerruf wirkt in 300 s | erfüllt |
| SE-04 | M2 | Versiegelter Vollmachtsspeicher, nur delegierte Rechte | in Arbeit |
| SE-24 | M2 | Regeln des eigenen Bereichs, Journal mit Rückgängig | erfüllt |
| SE-26 | M2 | Anweisung im Gespräch genügt im eigenen Bereich | erfüllt |
| FA-07 | M2 | Ruhezeiten und Unterbrechungsbudget | erfüllt |
| FA-10 | M2 | Eigene Adresse, Eingang mit Authentication-Results und dmarc=pass | in Arbeit |
| FA-11 | M2 | Postfach nur über Dauervollmacht, Vorsortieren ohne Löschen | gegen Nachbau geprüft |
| FA-12 | M2 | Einstufung mit Begründung, Korrektur und Regelvorschlag | gegen Nachbau geprüft (98,3 % synthetisch) |
| FA-13 | M2 | Antwortentwürfe, Empfänger nur aus dem Verlauf | erfüllt |
| FA-14 | M2 | In Kopie nur auf Bitte, nie an Adressen aus dem Text | erfüllt |
| FA-15 | M2 | Nachfassen mit Frist | erfüllt |
| FA-16 | M2 | Schleifenschutz | erfüllt |
| FA-17 | M2 | Anhänge standardmäßig nicht öffnen | erfüllt |
| FA-18 | M2 | Eigene Ordner und Regeln, natürliche Sprache zu strukturierter Regel | in Arbeit |
| FA-19 | M2 | Ereignisse aus ein- und ausgehender Post als typisierte Auszüge | in Arbeit |
| FA-20 | M2 | Kalender über Dauervollmacht | gegen Nachbau geprüft |
| FA-23 | M2 | Persönliche Kalenderregeln strukturiert | erfüllt |
| FA-24 | M2 | Datum und Zeit rechnet Code | erfüllt |
| FA-60 | M2 | Morgenüberblick und Wochenvorschau | in Arbeit |
| FA-61 | M2 | Zeitsteuerung nur über den Anbieter schedule von Flow | erfüllt |
| FA-62 | M2 | Proaktivmodus in fünf Stufen | erfüllt |
| FA-63 | M2 | Nachfrage über bevorzugten Kontaktweg, Inhalt nach Obergrenze | erfüllt |
| FA-64 | M2 | Nachfrage mit Erkanntem, Verweis und genauen Werten | in Arbeit |
| FA-65 | M2 | Budget und Ruhezeiten auch im Proaktivmodus, Stummschalten | erfüllt |
| DS-03 | M2 | Getrennt ein- und abschaltbar, Abschalten widerruft | erfüllt |
| DS-04 | M2 | Ausschlüsse durch die Person, private Termine nur belegt | gegen Nachbau geprüft |
| DS-05 | M2 | Fristen mit Vorschlagswerten und Löschlauf | erfüllt |
| DS-11 | M2 | Lern- und Proaktivmodus nur durch die Person, nur für sie sichtbar | erfüllt |
| OP-04 | M2 | Rückstau statt Verlust, Warteschlange mit Rangfolge | gegen Nachbau geprüft |
| NF-03 | M2 | Einstufung einer Mail nach Eingang | braucht Dritte (0,11 Mails/s (7B, CPU, MP-S7)) |
| NF-07 | M2 | Widerruf einer Vollmacht wirksam | erfüllt (< 6 s (assist-db lokal, Abfrage alle 5 s)) |
| SE-10 | M3 | Raumprofil als reine Funktion mit fester Reihenfolge der Gründe | erfüllt |
| SE-11 | M3 | Im Raum nur Quellen im Raumprofil, nicht die Rechte des Fragenden | erfüllt |
| SE-12 | M3 | Gleichlautende Antwort im Raum, eigentliche Antwort als Direktnachricht | erfüllt |
| SE-14 | M3 | Höchste Datenklasse je Kanalinstanz | erfüllt |
| SE-15 | M3 | Freischaltung einer Quelle für einen Raum, ruht bei Beitritt | erfüllt |
| FA-01 | M3 | Reaktion nur auf Ansprache, Erkennung in Code | erfüllt |
| FA-02 | M3 | Nicht adressierte Nachrichten verwirft der Kanalanbieter | erfüllt |
| FA-03 | M3 | Vorstellung beim Beitritt und feste Befehle | erfüllt |
| FA-04 | M3 | Vorgang über Kanäle hinweg, Datenklasse wandert mit | in Arbeit |
| FA-06 | M3 | Idempotenzschlüssel, unklare Zustellung führt zu needs_review | erfüllt |
| FA-08 | M3 | Aufmerksamer Modus je Person | erfüllt |
| FA-09 | M3 | Persönliche Assistenz im Raum nur auf Zuruf ihrer Person | erfüllt |
| FA-80 | M3 | Sprachnachrichten über das Profil voice | gegen Nachbau geprüft |
| FA-30 | M3 | Zusage nur auf Zuruf oder Bestätigung | erfüllt |
| FA-31 | M3 | Erinnerung in der Arbeitszeit, keine Auswertung über Personen | erfüllt |
| AR-01 | M3 | Kanalvertrag als Gesprächsprofil des Anbieter-Vertrags mit Prüfsuite | gegen Nachbau geprüft |
| DS-02 | M3 | Maschinenlesbare Kennzeichnung gesendeter Nachrichten | braucht Dritte |
| DS-07 | M3 | Aufmerksamer Modus erst nach Organisationsfreigabe | erfüllt |
| OS-08 | M3 | Steckbrief mit Nutzungsbedingungen je Kanal | braucht Dritte |
| NF-01 | M3 | Eingangsanzeige im Chat | erfüllt (p95 25 ms (Matrix, lokal)) |
| NF-05 | M3 | Neues Raumprofil nach Beitritt oder Austritt | erfüllt |
| NF-08 | M3 | Keine doppelte Außenwirkung bei Störung | erfüllt |
| SE-22 | M4 | Zwei Freigabewege, Entscheidung an Hash der Parameter gebunden | gegen Nachbau geprüft |
| SE-23 | M4 | Prüfung durch zweite Person, im Wiki voreingestellt | gegen Nachbau geprüft |
| SE-27 | M4 | Bausteine nach der Senkenregel | gegen Nachbau geprüft |
| FA-22 | M4 | Terminfindung mit Externen als Ablauf in Flow | gegen Nachbau geprüft |
| FA-32 | M4 | Sitzungsassistent | gegen Nachbau geprüft |
| FA-43 | M4 | Wissensvorschlag als Ablauf mit Prüfung | gegen Nachbau geprüft |
| AR-09 | M4 | Wirkung auf Dritte nur als Lauf in Flow, Katalog der Abläufe | gegen Nachbau geprüft |
| AR-17 | M4 | Pforte als Aktions-Anbieter in Flow | gegen Nachbau geprüft |
| NF-02 | M4 | Antwortzeit im Gespräch | braucht Dritte (abgebrochen; Aufrufe p50 7,3 s, max. 148 s (CPU)) |
| SE-30 | M5 | Assistenzen sprechen nur über Agent2Agent, beidseitig authentisiert | gegen Nachbau geprüft |
| SE-31 | M5 | Nur typisierte Anliegen mit Schema | erfüllt |
| SE-32 | M5 | Offenlegungsregel je Person | erfüllt |
| SE-33 | M5 | Keine Ketten: Tiefe höchstens 2, Mengengrenzen | erfüllt |
| SE-34 | M5 | Protokoll auf beiden Seiten | erfüllt |
| SE-40 | M5 | Stellvertretung nach Flow-Regeln, Gedächtnis ausgenommen | erfüllt |
| SE-41 | M5 | Kein Einblick für Vorgesetzte und Administratoren, Notzugriff mit Verfahren | gegen Nachbau geprüft |
| FA-21 | M5 | Terminfindung intern über Anliegen, drei Vorschläge, vorläufige Einträge | gegen Nachbau geprüft |
| FA-76 | M5 | Transparenzseite je Person | erfüllt |
| AR-11 | M5 | Agent2Agent-Endpunkt mit signierten Karten | gegen Nachbau geprüft |
| DS-06 | M5 | Keine Darstellung des Tuns einzelner Personen für Dritte | erfüllt |
| DS-08 | M5 | Auskunft und Export in einem Schritt | erfüllt |
| SE-50 | M6 | Angriffssammlung mit mindestens 500 Fällen in acht Gruppen | gegen Nachbau geprüft |
| SE-51 | M6 | Angriffserkennung nur als Zusatz | erfüllt |
| SE-54 | M6 | Penetrationstest und Prüfung der Angriffssammlung durch Dritte | braucht Dritte |
| SE-55 | M6 | Meldeweg für Schwachstellen und CRA-Meldeabläufe | braucht Dritte |
| AR-14 | M6 | Eignungsprüfung je Modell | erfüllt |
| DS-09 | M6 | Begleitunterlagen | braucht Dritte |
| DS-10 | M6 | Auftragsvorlage streng lokal | erfüllt |
| OP-01 | M6 | Betrieb über papaia-ctl, Images per Digest | braucht Dritte |
| OP-02 | M6 | Leser ohne Standardroute, Ausgang nur über flow-egress | erfüllt (keine Route nach außen) |
| OP-03 | M6 | Betriebsklassen S und M | braucht Dritte |
| OP-05 | M6 | Sicherung, Wiederherstellung und Haltezustand | gegen Nachbau geprüft |
| OP-06 | M6 | Upgrade ohne Verlust, Migrationen mit Schritt zurück | erfüllt |
| OP-07 | M6 | Kennzahlen ohne Personenbezug, keine Daten an den Hersteller | gegen Nachbau geprüft |
| OP-08 | M6 | Erste Assistenz in unter 60 Minuten | braucht Dritte |
| OP-11 | M6 | Verteilte Installation: Kern auf dem Steuerknoten | braucht Dritte |
| OP-12 | M6 | Betrieb ohne Internet | gegen Nachbau geprüft |
| OS-07 | M6 | Marken Dritter nur beschreibend, Namensrecherche | braucht Dritte |
| NF-09 | M6 | Wiederanlauf nach Neustart | erfüllt (max. 6,4 s, 100 von 100 erhalten) |
| NF-10 | M6 | Bedarf des Kerns ohne Modell | erfüllt (276 MiB mit DB, CPU max. 6,7 %) |
| NF-11 | M6 | Deutsch und Englisch, WCAG 2.1 AA (SOLL) | gegen Nachbau geprüft |
