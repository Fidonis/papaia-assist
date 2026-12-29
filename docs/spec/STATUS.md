# Status

Ausgelieferter Stand: Version 0.2.0 des Add-ons `papaia-assist`
(`deploy/papaia-addon/`), Vertragsgeneration 32 des Kerns. Flow ist ein
optionaler Nachbar; ohne Flow läuft Assistant ohne Abläufe.

Die Anforderungen stehen in der Anforderungsliste der Plattform (`ASS-01` bis
`ASS-47`). Jedes MUSS-Kriterium ist durch Tests belegt, die die Kennung des
Kriteriums nennen und in `make test` laufen (CI-Job `Tests`). Die Spalte
„Bedingung“ nennt, was eine Funktion über die Standardinstallation hinaus
braucht.

## Lieferumfang

- Dienste: `assist-api` (Seiten, Chatfenster, Modul-API), `assist-core`
  (Planer, Gedächtnis), `assist-reader` (Fremdinhalt, abgeschottetes Netz),
  `assist-gate` (Werkzeuge, Token-Austausch), `assist-timer` (Fälligkeiten),
  `assist-db` (PostgreSQL 18) und die einmaligen Schritte `assist-migrate`,
  `assist-key-init`, `assist-api-key-init`, `assist-key-publish`,
  `assist-writer-init`, `assist-audit-init`.
- Kanäle: Chatfenster (Direktgespräch und Gruppenräume) und Mail-Ausgang für
  Benachrichtigungen.
- Image `ghcr.io/fidonis/papaia-assist:0.2.0` für amd64 und arm64, mit Digest
  gepinnt, signiert, mit CycloneDX-Liste (`docs/images.md`).
- Betriebshandbuch: `docs/operations.md`.

## Stand je Anforderungsbereich

### A Mehrpersonenbetrieb

| Anforderung | Stand | Bedingung |
|---|---|---|
| ASS-01 Eine Installation bedient alle Personen | geliefert | – |
| ASS-02 Strikte Trennung je Person | geliefert | – |
| ASS-03 Personenkennung und Rollen aus dem Anmeldedienst | geliefert | – |
| ASS-04 Gesprächsverlauf am Modell | geliefert | – |

### B Gedächtnis

| Anforderung | Stand | Bedingung |
|---|---|---|
| ASS-05 Merken in natürlicher Sprache mit Bestätigung | geliefert | – |
| ASS-06 Datenmodell des Eintrags | geliefert | – |
| ASS-07 Verwendung nur, wo die Quelle sichtbar wäre | geliefert | Werkzeugserver der Quelle mit `check_access` im Katalog; sonst bleibt der Eintrag im Schritt draußen |
| ASS-08 Einsehen, Berichtigen, Löschen | geliefert | Bereich „Mein Bereich“ des Kerns |
| ASS-09 Auskunft und Export | geliefert | – |
| ASS-10 Kein stiller Admin-Einblick, Protokoll der Gedächtnisvorgänge | geliefert | Zustellung an `papaia-audit` mit dem Audit-Zertifikat, das der Kern für `papaia-assist` ausstellt (`papaia-ctl audit cert papaia-assist`, bis er es bei Installation und Start ausstellt); ohne es warten die Zeilen im Ausgang |
| ASS-11 Zweckbindung, „nicht merken“, Aufbewahrung, Ausscheiden | teilweise | Zweckbindung und „nicht merken“ geliefert; ein abgelaufener Eintrag wird nicht mehr verwendet. Offen: Kein Dienst trägt ein deaktiviertes Konto als ausgeschieden ein, nichts startet den Löschlauf im Betrieb, und nach einem Neustart erreicht er niemanden. Daten Ausgeschiedener und abgelaufene Einträge bleiben gespeichert, bis der Betreiber sie löscht (`deploy/papaia-addon/README.md`, „Erase a person who left“) |
| ASS-12 Vorschlag zu merken (KANN) | geliefert, abgeschaltet | `PAPAIA_ASSIST_MEMORY_SUGGESTIONS=on`, Lernmodus `ask` |

### C Erinnerungen

| Anforderung | Stand | Bedingung |
|---|---|---|
| ASS-13 Erinnerung in natürlicher Sprache anlegen | geliefert | – |
| ASS-14 Fälligkeitsdienst | geliefert | – |
| ASS-15 Anlassbezogene Erinnerungen | geliefert | Dokumenteingang: Archiv-Werkzeugserver im Katalog, benannt in `PAPAIA_ASSIST_OCCASION_ARCHIVE`. Ende eines Flow-Laufs: Flow und das Geheimnis `ASSIST_FLOW_NOTICE_SECRET` an `assist-api`; das Paket des Add-ons reicht es in 0.2.0 nicht durch |
| ASS-16 Zustellung über Vorzugskanal, Ausweichkanal, Ruhezeiten | geliefert | Mail als Ausweichkanal: `PAPAIA_ASSIST_SMTP_HOST` und `PAPAIA_ASSIST_MAIL_FROM` |
| ASS-17 Verweise statt Inhalte, Rechteprüfung bei Zustellung | geliefert | – |
| ASS-18 Auflisten, Ändern, Verschieben, Absagen | geliefert | – |
| ASS-19 Gedächtnis und Erinnerungen überstehen Sicherung und Wiederherstellung | geliefert | Sicherung und Wiederherstellung des Kerns |
| ASS-20 Wiederkehrende Erinnerungen und Tagesüberblick (SOLL) | teilweise | Wiederkehrende Erinnerungen geliefert (`PAPAIA_ASSIST_REMINDERS_RECURRING`, Vorgabe an). Offen: Tagesüberblick; der Baustein ist nicht an einen Auslöser angeschlossen |

### D Gruppenräume

| Anforderung | Stand | Bedingung |
|---|---|---|
| ASS-21 Gruppenräume im Chatfenster | geliefert | – |
| ASS-22 Rechte-Schnittmenge aller Anwesenden | geliefert | Quelle mit `server_and_check_access`; sonst nur öffentliche Inhalte. Höchstens `PAPAIA_ASSIST_ROOM_CHECKS_PER_MINUTE` Prüfungen je Raum und Minute (Vorgabe 240) |
| ASS-23 Mitgliederwechsel im laufenden Gespräch | geliefert | – |
| ASS-24 Hinweis auf Zurückgehaltenes ohne Leck | geliefert | – |
| ASS-25 Aufholen mit Beleg je Aussage | geliefert | – |
| ASS-26 Raumgedächtnis mit Mitgliedschaftsprüfung (SOLL) | geliefert | – |
| ASS-27 Raum-Erinnerungen (SOLL) | geliefert | – |

### E Katalog und Handeln

| Anforderung | Stand | Bedingung |
|---|---|---|
| ASS-28 Werkzeugserver aus dem Katalog, Freischalten je Organisation und Person | geliefert | Werkzeugserver im Katalog der Installation |
| ASS-29 Identität und Rechte der Person an jedem Werkzeug | geliefert | wie ASS-28; Paperless und Qdrant mit ihren rechteprüfenden MCP-Servern |
| ASS-30 Schreibende Werkzeuge mit Bestätigung und Protokoll | geliefert | wie ASS-28 |
| ASS-31 Ablauf in Flow aus dem Gespräch starten | geliefert | Flow installiert und aktiv |
| ASS-32 Studio: App-Auskunft und App-Entwurf aus dem Gespräch (SOLL) | offen | Hinweise aus Studio sind in `assist-api` gebaut, aber im Paket nicht verdrahtet; App-Entwurf aus dem Gespräch ist nicht nachgewiesen |
| ASS-33 Frage an Data aus dem Gespräch (SOLL) | offen | Data bietet noch keine Schnittstelle dafür an |

### F Sicherheit, Betrieb, Oberfläche

| Anforderung | Stand | Bedingung |
|---|---|---|
| ASS-34 Wirksamer Not-Aus | geliefert | – |
| ASS-35 Fremdinhalte und eingeschleuste Anweisungen | geliefert | – |
| ASS-36 Modellklassen-Obergrenze und Fähigkeitsprüfung | geliefert | Klasse je Alias aus dem Plattformkatalog (`models[].max_class`), `PAPAIA_ASSIST_MODEL_MAX_CLASS` (Vorgabe `internal`) senkt sie nur; ohne gültige Klasse kein Modellaufruf; jede Modellanfrage nennt die wirksame Klasse in `x-papaia-data-class`, Ablehnungen des Gateways nach Code |
| ASS-37 Betriebsratsfeste Nutzungsauswertung | geliefert | – |
| ASS-38 Vollständig lokaler Betrieb | geliefert | – |
| ASS-39 Verdrahtung in Kern, Manager und Katalog | geliefert | – |
| ASS-40 Images, Versionen, grüne CI | geliefert | Schutzregel für `main` wird bei der Veröffentlichung des Repositorys angewendet |
| ASS-41 Installation, Update, Sicherung, Wiederherstellung | geliefert | – |
| ASS-42 Kanäle: Chatfenster und Mail-Ausgang | geliefert | Mail wie ASS-16 |
| ASS-43 Matrix als erster Messenger (SOLL) | offen | Kanal gebaut, aber ausgeschaltet: In Räumen mit sichtbarem Verlauf sähe eine Person, die während einer Antwort beitritt, diese Antwort; die Beschränkung solcher Räume auf öffentliche Inhalte fehlt (`docs/operations.md`, „Kanal Matrix“) |
| ASS-44 Navigation, Gestaltung, Begriffe, Sprache | geliefert | – |
| ASS-45 Übergabe an die Nachfolge beim Ausscheiden (KANN) | offen | nicht gebaut |
| ASS-46 Erst-, Leer- und Fehlerzustände | geliefert | – |
| ASS-47 Merken und Erinnern ohne Sprachverständnis des Modells | geliefert | – |

## Nicht Teil von 0.2.0

Benannte Team- und Funktionsassistenzen mit eigener Dienstidentität,
Mail-Eingang und Kalenderregeln, weitere Messenger, selbstständiges Handeln
mit Wirkung auf Dritte (Stufen 4 und 5) und die Zusammenarbeit von
Assistenzen gehören nicht zum Lieferumfang. Die Seite „Meine Zugangskonten“
braucht das Verbindungsregister papaia-connect des Kernprofils `connect`
(`ASSIST_CONNECT_URL`), das das Paket in diesem Release nicht anbindet; ohne
Register gibt es die Seite nicht (404), die Navigation führt
nicht zu ihr, und weder die Übersicht noch die Seite „Fähigkeiten“ bieten
Postfach und Kalender an.

## Prüfung dieses Dokuments

`make check-delivered-state` (Teil von `make lint`) prüft README und dieses
Dokument: keine Etikettenbezeichnungen der Bauphase, keine überholten Sätze,
dieselbe Vertragsgeneration wie das Manifest (ASS-40-A6).
