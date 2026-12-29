# Betriebshandbuch Assistant

Dieses Handbuch beschreibt den Betrieb des Add-ons `papaia-assist` auf einer
papaia-Plattform: Installation, Update, Sicherung, Wiederherstellung, Not-Aus
und Schlüsseltausch. Alle Befehle laufen auf dem Host der Plattform im
Checkout des Kerns (`tools/papaia-ctl`, hier kurz `papaia-ctl`).
`$PAPAIA_CONFIG_DIR` ist das Konfigurationsverzeichnis der Plattform; die
Einstellungen des Add-ons liegen in
`$PAPAIA_CONFIG_DIR/addons/papaia-assist/.env`. Entscheidungen dazu: ADR 0050
(Schemaschritt, Sicherung) und ADR 0048 (Löschjournal, Wiederherstellung).

Der Kern startet ein Add-on als eigenes Compose-Projekt, benannt nach dem
letzten Teil des Pfads, der bei `addon install --path` angegeben wurde. Mit dem
Pfad `<Checkout>/deploy/papaia-addon` aus diesem Handbuch heißt das
Compose-Projekt `papaia-addon` (der Name `papaia-assist` in der
`docker-compose.yml` gilt dann nicht). Die Container heißen deshalb
`papaia-addon-<Dienst>-1`, die Volumes `papaia-addon_<Volume>`. Wer einen
anderen Pfad angegeben hat, findet die Namen unabhängig davon so:

```bash
docker ps -a --filter label=com.docker.compose.service=assist-migrate --format '{{.Names}}'
docker volume ls --filter label=com.docker.compose.volume=assist-delegation-key --format '{{.Name}}'
```

| Dienst | Aufgabe |
| --- | --- |
| `assist-db` | Datenbank (PostgreSQL) |
| `assist-migrate` | Einmaliger Schritt vor jedem Start: Schema und Passwörter der Dienstrollen |
| `assist-key-init` | Einmaliger Schritt vor jedem Start: legt den Versiegelungsschlüssel der Vollmachten und den Schlüssel von `assist-gate` an, wenn keiner da ist |
| `assist-writer-init` | Einmaliger Schritt vor jedem Start: übergibt die lokale Kopie des Löschjournals und den Schlüsselordner von `assist-api` an das Konto, dem die Konfiguration gehört |
| `assist-api-key-init` | Einmaliger Schritt vor jedem Start: legt den Schlüssel von `assist-api` an, wenn keiner da ist, unter dem Konto von `assist-api` |
| `assist-key-publish` | Einmaliger Schritt vor jedem Start: legt die öffentlichen Hälften der Schlüssel von `assist-api` und `assist-gate` im Konfigurationsordner des Add-ons ab, wo der Kern sie liest |
| `assist-audit-init` | Einmaliger Schritt vor jedem Start: kopiert das Audit-Zertifikat der Quelle `papaia-assist` aus dem Ordner des Kerns für das Konto von `assist-api` (ADR 0051) |
| `assist-api` | Seiten, Programmierschnittstelle und Mein Bereich |
| `assist-core` | Gespräche und Planung |
| `assist-reader` | Liest Fremdinhalt (Mails, Dokumente, Werkzeugergebnisse) und gibt nur geprüfte Auszüge an `assist-core`; ohne Datenbank, ohne Geheimnis außer dem Schlüssel des Modell-Gateways, im Netz `<Projekt>-papaia-assist-reader-net` nur mit LiteLLM (ADR 0064) |
| `assist-gate` | Hält die Vollmachten der Personen; erreicht Flow nur über dessen Modul-Relais im Netz `<Projekt>-papaia-flow-modules`, dem der Kern nur diesen Dienst beitreten lässt (ADR 0065) |
| `assist-timer` | Stellt fällige Erinnerungen zu |

## Installation

Voraussetzungen:

- Kern ab Version 1.16.0 mit Vertragsgeneration 32: darin 14 (Wiederherstellung
  spielt das Löschjournal ein), 16 (abgeschottetes Netz des Lesers) und 20 (der
  Kern stellt das Audit-Zertifikat des Add-ons vor dem Start aus). Erst 1.16.0
  legt den Schlüsselordner eines deklarierten Dienstkontos vor dem Start an.
  `papaia-ctl addon check` zeigt nach der Installation, ob Kern und Add-on
  zusammenpassen; ein älterer Kern nennt die fehlende Generation.
- Prüfen, dass der Leser nur LiteLLM erreicht:
  `docker network inspect <Projekt>-papaia-assist-reader-net` zeigt genau
  `assist-reader` und `litellm` und `"Internal": true`.
- Profil `lifecycle` des Kerns: Es legt den Installationsschlüssel
  `$PAPAIA_CONFIG_DIR/security/erasure-hmac` und das Journal von Assistant
  `$PAPAIA_BACKUP_DIR/erasure-journal/papaia-assist.jsonl` an und bindet diese
  eine Datei in `assist-api` und `assist-migrate` ein. Fehlt eines davon,
  startet Assistant nicht, denn ohne Löschjournal käme eine gelöschte Angabe
  mit der nächsten Wiederherstellung zurück.
- Me ist ein Profil des Kerns und läuft vor jedem Add-on.
- Flow ist optional. Ist Flow installiert, startet der Kern Assistant nach Flow
  (`requires.addons` mit `optional: true`). Ohne Flow fehlen nur das Starten von
  Abläufen aus dem Gespräch, Hinweise aus Abläufen und Erinnerungen zum Ende
  eines Laufs; Erinnerungen werden auch ohne Flow zugestellt. Eine Erinnerung
  zum Ende eines Laufs wird fällig, wenn Flow den Hinweis zum beendeten Lauf
  mit dessen Nummer (`data.run`) zustellt (ADR 0066).
- Der Kern braucht Vertragsgeneration 17: Er lässt `assist-gate` dem Netz
  `<Projekt>-papaia-flow-modules` beitreten, über das Flow sein Modul-Relais
  anbietet. Die Adresse kommt aus dem Katalogeintrag `flow.runs`; einzustellen
  ist nichts. Wird Flow später installiert, danach
  `papaia-ctl addon start papaia-assist` ausführen.

Schritte:

1. Add-on registrieren:

   ```bash
   papaia-ctl addon install papaia-assist --path=<Checkout>/deploy/papaia-addon
   ```

   Die Installation legt die `.env` an, erzeugt die Passwörter der Datenbank und
   die gemeinsamen Geheimnisse und fragt nach `ASSISTANT_HOST` sowie nach den
   zwei Verantwortlichen des Dienstkontos `svc-assist-notify`
   (`PAPAIA_ASSIST_NOTIFY_OWNER`, `PAPAIA_ASSIST_NOTIFY_DEPUTY`: Kennungen im
   Identitätsanbieter, zwei verschiedene Personen). Der Kern legt die
   Clients `assist-api` und `assist-gate`, die beiden Rollen und die Scopes im
   Realm an. Beide Clients haben kein Geheimnis: Sie melden sich mit einem
   eigenen Schlüssel an (`private_key_jwt`). In der Konsole des
   Identitätsanbieters ist nichts zu tun.
2. Starten:

   ```bash
   papaia-ctl addon start papaia-assist
   ```

   Zuerst startet `assist-db`, dann richtet `assist-migrate` das Schema ein,
   dann legt `assist-key-init` den Versiegelungsschlüssel und die Schlüssel der
   beiden Clients an (je einmal, in `assist-api-client-key` und
   `assist-gate-client-key`); `assist-key-publish` legt deren öffentliche Hälften
   nach `$PAPAIA_CONFIG_DIR/addons/papaia-assist/keys/`. Erst danach starten die
   übrigen Dienste.
3. Schlüssel der Clients im Realm eintragen lassen:

   ```bash
   papaia-ctl realm keys apply papaia-assist
   ```

   Der Kern trägt die öffentlichen Schlüssel aus dem Manifest (`client_keys`) bei
   `assist-api` und `assist-gate` ein. `papaia-ctl start` tut das ohnehin bei
   jedem Start; der Befehl ist nur nach dem ersten `addon start` oder nach einem
   neuen Schlüssel nötig. Bis dahin schlagen Anmeldung und Vollmachtsabrufe fehl.
4. Audit-Zertifikat ausstellen lassen, solange der Kern es nicht selbst bei
   Installation und Start ausstellt:

   ```bash
   papaia-ctl audit cert papaia-assist
   papaia-ctl addon start papaia-assist
   ```

   `papaia-audit` nimmt nur Zertifikate seiner eigenen Ausstellungsstelle an,
   keines der Plattform-PKI. Der Kern legt `client.crt`, `client.key` (Modus
   0600) und `ca.crt` in `$PAPAIA_CONFIG_DIR/infra/audit/clients/papaia-assist/`;
   `assist-audit-init` kopiert sie bei jedem Start für das Konto von
   `assist-api`, das die Audit-Zeilen damit zustellt. Hat ein Start des Add-ons
   den Ordner nicht vorgefunden, hat Docker ihn leer für root angelegt: dann
   `audit cert` als root ausführen oder den leeren Ordner vorher entfernen.
   Ohne Zertifikat arbeitet Assistant wie gewohnt; die Audit-Zeilen warten im
   Ausgang, und das Protokoll von `assist-api` nennt die fehlenden Dateien
   (`audit_client_missing`).
5. Prüfen:

   ```bash
   docker logs papaia-addon-assist-migrate-1   # applied: [1, 2, …]; schema: <Stand>
   papaia-ctl addon check
   papaia-ctl doctor
   ```

   Die Seite `<ASSISTANT_HOST>/` öffnet sich für Personen mit der Rolle
   „Assistant nutzen“. Endet die Anmeldung dort mit `ASSIST-SIGNIN-FAILED` und
   zeigen die Ereignisse des Identitätsanbieters `invalid_scope`, bietet der
   Realm-Abgleich dem Client `assist-api` die Scope `aud-assist-api` noch nicht
   an: den Kern aktualisieren und den Abgleich mit `papaia-ctl start` laufen
   lassen.

Eine bestehende Plattform ohne Assistant wird genauso erweitert. Die
Installation legt nur die Dienste, Volumes und Netze des Add-ons an; Dienste und
Daten des Kerns und der anderen Module bleiben unverändert.

Werkzeugserver über https prüft `assist-gate` gegen die CA, die ihr Katalogeintrag
nennt (der Kern setzt sie nur unter `kritis`), sonst gegen den Standardspeicher und
die CA der Plattform-PKI (`ASSIST_FLOW_CA_FILE`).

## Update

Von 0.1.0 auf 0.2.0: zuerst den Kern auf 1.16.0 bringen. Das Update des Add-ons
fragt nach `PAPAIA_ASSIST_NOTIFY_OWNER` und `PAPAIA_ASSIST_NOTIFY_DEPUTY`. Ein
von Hand angelegtes Dienstkonto `svc-assist-notify` übernimmt der Realm-Abgleich
unter seinem Namen und stellt es auf die Deklaration um: Anmeldung mit Schlüssel
statt Geheimnis, Rolle `prefs-read`, Zielgruppe `papaia-prefs`, alles andere
entfällt. Danach das Client-Geheimnis des Kontos aus der `.env` des Add-ons
entfernen (Name in dessen README, Abschnitt „Upgrade, backup and restore“); nichts
liest es mehr.

Das Schema der Datenbank folgt der Version des Add-ons. `assist-migrate` läuft
vor jedem Start und bringt die Datenbank ohne Handarbeit auf den Stand der
Version:

- Alle fehlenden Migrationen laufen in **einer** Transaktion. Scheitert eine,
  bleibt die Datenbank im Zustand vor dem Update.
- Eine Sperre in der Datenbank hält zwei gleichzeitige Läufe auseinander. Der
  zweite wartet und findet dann nichts mehr zu tun.
- Ein zweiter Lauf ändert nichts und meldet `applied: []`.
- Kennt die Datenbank Migrationen einer neueren Version, bricht der Schritt vor
  jeder Änderung ab.

Scheitert der Schritt, endet `assist-migrate` mit einer Zeile, die mit
`assist-migrate:` beginnt und den Grund nennt. Die übrigen Dienste starten dann
nicht.

### Nur Assistant aktualisieren

1. Die neue Version in ein eigenes Verzeichnis auschecken (das alte bleibt für
   den Rückweg stehen).
2. Vorab prüfen:

   ```bash
   papaia-ctl addon upgrade papaia-assist --path=<neuer Checkout>/deploy/papaia-addon --dry-run
   ```

   Die Ausgabe nennt Verträglichkeit, neue und entfallene Einstellungen und die
   Änderungen der Version.
3. Aktualisieren:

   ```bash
   papaia-ctl addon upgrade papaia-assist --path=<neuer Checkout>/deploy/papaia-addon
   ```

   Der Kern legt vorher einen Wiederherstellungspunkt des Add-ons an.
4. Prüfen: `docker logs papaia-addon-assist-migrate-1` zeigt die neuen
   Migrationen (`applied: [...]; schema: <Stand>`); `papaia-ctl doctor`.
   Gedächtnis, Erinnerungen und Einstellungen sind unverändert da; geplante
   Erinnerungen werden zu ihrer Zeit zugestellt.

### Mit der ganzen Plattform aktualisieren

```bash
papaia-ctl upgrade --dry-run --version=<x.y.z>
papaia-ctl upgrade --version=<x.y.z> --addon-path=papaia-assist=<neuer Checkout>/deploy/papaia-addon
```

Assistant ist Stufe 7 (`assist`), nach Me, Data, Studio und Flow. Ohne
`--addon-path` bleibt Assistant auf seiner Version, solange der neue Kern sie
annimmt.

### Rückweg

Ist `assist-migrate` gescheitert, steht die Datenbank noch auf dem alten Stand.
Ein Schritt zurück auf die vorige Version genügt:

```bash
papaia-ctl addon rollback papaia-assist
```

Ist die Migration durchgelaufen und soll trotzdem zurück, braucht die vorige
Version auch die Datenbank von vorher, sonst bricht ihr `assist-migrate` ab:

```bash
papaia-ctl addon rollback papaia-assist --restore-data
```

Was seit dem Update geschrieben wurde, geht dabei verloren. Nach einem gescheiterten Update der ganzen Plattform
nennt `papaia-ctl upgrade` den einen Befehl für den Rückweg
(`papaia-ctl rollback -y`).

## Sicherung

```bash
papaia-ctl backup
```

Die Sicherung des Kerns nimmt von Assistant mit, was das Manifest erklärt
(`volumes:`, Vertragsgeneration 13):

| Was | In der Sicherung | Inhalt |
| --- | --- | --- |
| `assist-db-data` | ja | Datenbank: Gedächtnis, Erinnerungen, Räume, persönliche Einstellungen, Vollmachten (versiegelt), Governance-Kette |
| `$PAPAIA_CONFIG_DIR/addons/papaia-assist/.env` | ja (mit dem ganzen Konfigurationsverzeichnis) | Einstellungen der Installation, Passwörter der Datenbank, Geheimnisse der Dienste |
| `assist-delegation-key` | nie | Versiegelungsschlüssel der Vollmachten |
| `assist-api-client-key`, `assist-gate-client-key` | nie | Schlüssel der Clients `assist-api` und `assist-gate` |
| `assist-api-audit-client` | nie | Kopie des Audit-Zertifikats von `papaia-assist`; bei jedem Start neu aus dem Ordner des Kerns kopiert |
| `papaia-erasure` | nie | Lokale Kopie des Löschjournals |
| `$PAPAIA_BACKUP_DIR/erasure-journal/papaia-assist.jsonl` | nie (liegt am Sicherungsziel neben den Sicherungen) | Löschjournal: nur Verweise, kein Inhalt |

Jede Sicherung ist an die Empfängerschlüssel der Plattform verschlüsselt. Der
Versiegelungsschlüssel der Vollmachten liegt absichtlich nicht in der Sicherung:
Wer eine Sicherung in die Hände bekommt, kann damit keine Vollmacht öffnen.
Ebenfalls nicht in der Sicherung: die lokale Kopie des Löschjournals
(Volume `papaia-erasure`).

### Löschjournal

Jede Löschung, die eine Person auslöst (Eintrag, alle Einträge, Erinnerung,
alle Erinnerungen, „vergiss das“ im Gespräch), jede Löschung nach dem
Ausscheiden und jede Zustellung einer Erinnerung steht als eine Zeile im
Löschjournal `<Sicherungsziel>/erasure-journal/papaia-assist.jsonl`. Die Zeile nennt
nur Verweise (Nummer des Eintrags, Kennung der Erinnerung, Fälligkeit) und die
Person nur verschlüsselt über den Installationsschlüssel `erasure-hmac`; sie
enthält nie Inhalt.

Einstellungen:

| Variable | Inhalt |
|---|---|
| `ASSIST_ERASURE_TARGET_DIR` | Ordner, in den der Kern das Journal `papaia-assist.jsonl` einbindet (`/var/lib/papaia-backup/erasure-journal`) |
| `ASSIST_ERASURE_LOCAL_DIR` | lokale Kopie, Volume `papaia-erasure` |
| `ASSIST_ERASURE_KEY_FILE` | Datei mit dem Installationsschlüssel `erasure-hmac` (Hex-Text) |
| `ASSIST_ERASURE_MIRROR_DIR` | optional: zweiter Ort des Journals |

Die ersten drei gelten nur gemeinsam. Der Kern (ab 1.10.0) legt das Journal
`papaia-assist.jsonl` am Sicherungsziel an (Modus 0600, Eigentümer ist das
Konto, dem `$PAPAIA_CONFIG_DIR` gehört) und bindet diese eine Datei nur in die
schreibenden Dienste ein: `assist-api` (hinter dem Eintrag von Mein Bereich)
und `assist-migrate` (Aktion `erasure-replay`), jeweils in einen leeren Ordner
`/var/lib/papaia-backup/erasure-journal`. Kein Dienst von Assistant sieht den
Ordner am Sicherungsziel, `epoch` oder das Journal eines anderen Moduls.

- Das Paket setzt die drei Einstellungen nur für diese beiden Dienste; einen
  Spiegel bindet es nicht ein. Beide laufen unter dem Konto, dem die
  Konfiguration gehört (`UID` und `GID` der `.env` des Kerns), und lesen den
  Installationsschlüssel direkt, nur lesend.
- `assist-core` schreibt selbst keine Zeile. Für „vergiss das“ im Gespräch
  und die Löschung nach dem Ausscheiden fragt es `assist-api` nach der Zeile
  (`ASSIST_ERASURE_WRITER_URL`, signiert wie seine Antworten im Kanal) und
  löscht erst, wenn sie geschrieben ist.
- `assist-writer-init` läuft vor jedem Start und übergibt die lokale Kopie
  (Volume `papaia-erasure`, Modus 0700) und den Schlüsselordner von
  `assist-api` an dieses Konto.
- Beim Start prüfen beide Dienste, dass das Journal da und beschreibbar ist;
  sonst starten sie nicht. Prüfen:
  `papaia-ctl doctor erasure_journal` meldet die Einbindungen und die Datei.

Ist das Sicherungsziel während des Betriebs nicht erreichbar,
wird trotzdem gelöscht; die Zeile wartet in der lokalen Kopie und wird mit der
nächsten Löschung nachgereicht. Ist die lokale Kopie nicht beschreibbar, wird
nicht gelöscht: Mein Bereich zeigt dann „Wartung“ (503).

Bewahren Sie das Sicherungsziel und den Installationsschlüssel getrennt von
den Sicherungen von `assist-db` auf. Ohne das Journal kommen nach einer
Wiederherstellung Einträge zurück, die nach der Sicherung gelöscht wurden.

## Wiederherstellung

Auf demselben Host oder auf einem leeren Host mit derselben Kern-Version:

1. Auf einem leeren Host den Kern auschecken und `setup` ohne Start ausführen
   (siehe Handbuch des Kerns).
2. Wiederherstellen (der private Sicherungsschlüssel wird eingefügt und mit
   Strg-D beendet):

   ```bash
   papaia-ctl restore --restore-point=<ID> --identity=- -y
   ```

3. Prüfen: `papaia-ctl doctor` und die Ergebnisse der Modulaktionen (siehe
   „Löschjournal einspielen“).

Danach gilt:

- Datenbank und Einstellungen sind auf dem Stand des Sicherungspunkts.
  Gedächtnis, Erinnerungen nach Zeit, Räume und persönliche Einstellungen
  arbeiten sofort.
- Erinnerungen, die zwischen Sicherung und Wiederherstellung fällig waren und
  laut Löschjournal noch nicht zugestellt sind, stellt `assist-timer` nach dem
  Start höchstens einmal zu, mit dem Satz „Nachgeholt nach einer
  Wiederherstellung; fällig war <Datum, Zeit>.“ (siehe „Verhalten von
  Erinnerungen“).
- `assist-key-init` legt einen **neuen** Versiegelungsschlüssel an, weil
  `assist-delegation-key` nicht gesichert wird. Die gesicherten Vollmachten
  lassen sich damit nicht mehr öffnen; der Kern entfernt nach der
  Wiederherstellung außerdem die Zustimmungen der Personen zum Client
  `assist-gate`. Jede Person erteilt ihre Vollmacht neu unter
  `<ASSISTANT_HOST>/delegation`. Bis dahin prüft Assistant für diese Person
  nichts, was eine Vollmacht braucht (zum Beispiel anlassbezogene
  Erinnerungen).
- `assist-key-init` legt auch für `assist-api` und `assist-gate` **neue**
  Schlüssel an, weil ihre Volumes nicht gesichert werden. Nach dem Start
  `papaia-ctl realm keys apply papaia-assist` ausführen (oder `papaia-ctl start`);
  bis dahin schlagen Anmeldung und Vollmachtsabrufe fehl.
- Einträge und Erinnerungen, die Personen nach dem Sicherungspunkt gelöscht
  haben, bleiben gelöscht: `papaia-ctl restore` spielt das Löschjournal ein,
  bevor ein Dienst von Assistant startet (siehe unten).

### Löschjournal einspielen

Das erledigt die Plattform ohne Handarbeit. Nach dem Zurückschreiben der
Sicherung merkt `papaia-ctl restore` die Modulaktionen von Assistant vor und
führt sie beim nächsten Start aus, bevor ein Dienst von Assistant startet
(Vertragsgeneration 14):

1. `erasure-replay`: `assist-migrate` startet mit der Datenbank und spielt
   das Löschjournal `$PAPAIA_BACKUP_DIR/erasure-journal/papaia-assist.jsonl` ein.
   Ausgabe sind nur Zahlen: angewandte Zeilen, erreichte Position, Zeilen je
   Art und ob das Journal kürzer ist als der Stand.
2. `post-restore`: Erinnerungen nach Anlass im Archiv stehen danach auf
   „angehalten“, bis die Person ihre Vollmacht erneuert. Erinnerungen zum Ende
   eines Flow-Laufs brauchen keine Vollmacht und bleiben geplant. Erinnerungen nach Zeit bleiben
   geplant; ihre offenen Zustellaufträge mit einer Fälligkeit vor der
   Wiederherstellung werden als „nachgeholt“ markiert. Die Audit-Zeile
   `post_restore_applied` nennt die Summe beider Zahlen; die Ausgabe der
   Aktion nennt sie einzeln (`reminders_held`, `reminders_caught_up`).
3. Erst dann starten `assist-api`, `assist-core`, `assist-gate` und
   `assist-timer`. Personen erteilen ihre Vollmachten neu.

Scheitert eine Aktion, bleibt Assistant aus und die Aktion vorgemerkt; ein
beschädigtes oder lückenhaftes Journal bricht mit Fehler ab. Dann das Journal
aus der lokalen Kopie (Volume `papaia-erasure`) ergänzen und neu starten:

```bash
papaia-ctl addon start papaia-assist
```

Der Start führt die vorgemerkten Aktionen zuerst aus. Der Befehl `addon run`
des Kerns bietet sie nicht an.

Prüfen: Die Plattform startet beide Aktionen mit `docker compose run --rm`; der
Container bekommt einen eigenen Namen und wird danach entfernt, `docker logs
papaia-addon-assist-migrate-1` zeigt also nicht diese Läufe, sondern den
letzten regulären Lauf von `assist-migrate`. Stattdessen:

- die Ausgabe von `papaia-ctl restore` (bzw. `papaia-ctl addon start
  papaia-assist`): Sie enthält die Ausgabe beider Aktionen mit den
  Audit-Zeilen `erasure_replayed` und `post_restore_applied` sowie je Modul
  eine Zeile `erasure probe: assist pass|fail …`;
- das Audit-Journal des Hosts `$PAPAIA_CONFIG_DIR/audit/papaia-ctl.jsonl`:
  je Aktion eine Zeile `module_action_run` mit `exit_code`, dazu
  `erasure_probe` und `restore_applied`;
- `$PAPAIA_BACKUP_DIR/backup.log`: `module_actions=ok|pending|none` und
  `erasure_probe=pass|fail`.

Rückfallweg, nur wenn die Plattform die Aktionen nicht ausführen kann (zum
Beispiel nach einer Wiederherstellung der Datenbank von Hand): im
Paketverzeichnis, mit der `.env` des Kerns und der des Add-ons, Assistant noch
nicht gestartet:

```bash
cd <Checkout>/deploy/papaia-addon
compose="docker compose -p papaia-addon --env-file <Checkout des Kerns>/src/.env --env-file $PAPAIA_CONFIG_DIR/addons/papaia-assist/.env"
$compose run --rm assist-migrate assist-erasure-replay restore
$compose run --rm assist-migrate assist-post-restore
papaia-ctl addon start papaia-assist
```

### Verhalten von Erinnerungen

- Eine Erinnerung, die nach der Sicherung zugestellt wurde, steht nach dem
  Einspielen als „zugestellt“ da und wird nicht erneut zugestellt. Das gilt
  auch für die Zustellung im Ausweichkanal (zum Beispiel die Mail nach der
  Wartezeit).
- Fehlt ihre Zeile im Journal (Journal verloren), wird sie höchstens einmal
  erneut zugestellt, mit dem Satz „Nachgeholt nach einer Wiederherstellung;
  fällig war <Datum, Zeit>.“ In Mein Bereich steht bei ihr „Nachgeholt nach
  einer Wiederherstellung“ (Feld `caught_up`). Eine nachgeholte Zustellung
  plant keinen Ausweichkanal; die Person bekommt sie also nicht zweimal.
- Dasselbe gilt für Erinnerungen, die während der Ausfallzeit fällig wurden:
  höchstens einmal, als „nachgeholt“ gekennzeichnet. Erinnerungen mit einer
  Fälligkeit nach der Wiederherstellung kommen zu ihrer Zeit, ohne Kennzeichen.
- Erinnerungen nach Anlass stehen auf „angehalten“, bis die Person unter
  `<ASSISTANT_HOST>/delegation` die Vollmacht für Anlässe neu erteilt. Diese
  Erteilung setzt ihre angehaltenen Erinnerungen wieder auf „geplant“; die
  nächste Prüfung folgt nach einem Prüfintervall. Bis dahin fragt Assistant
  das Archiv für sie nicht, auch nicht über ein Dienstkonto: Es gibt dafür
  kein Dienstkonto. Je Freigabe entsteht eine Audit-Zeile `reminder_release`
  mit der Anzahl.
- Abgelaufene Gedächtniseinträge, die mit der Sicherung zurückkommen, löscht
  der nächste Aufbewahrungslauf wieder; sie stehen deshalb nicht im Journal.

## Lokaler Betrieb und Betriebsprotokolle

Assistant braucht keinen Dienst außerhalb der Installation. Alle Netze des
Add-ons sind intern; kein Dienst veröffentlicht einen Port oder nutzt das
Netz des Hosts. Der einzige Weg nach außen ist der Mail-Ausgang: assist-api
schickt Benachrichtigungen über das Mail-Relay `smtp-relay` des Kerns, und
nur dann, wenn `PAPAIA_ASSIST_SMTP_HOST` und `PAPAIA_ASSIST_ME_URL` gesetzt
sind (die Mail verweist auf die Benachrichtigungen in Mein Bereich). Die Seiten laden
Schriften, Skripte, Stile und Bilder nur von der eigenen Adresse; jede Seite
sagt dem Browser das mit einer Inhaltsrichtlinie (`Content-Security-Policy`),
sodass er auch eine eingeschleuste fremde Adresse nicht lädt.

Die Betriebsprotokolle der Dienste (`docker compose logs`) enthalten Art,
Codes, Zahlen und Kennungen, aber keinen Nachrichtentext, keinen Auszug aus
Post oder Dokumenten und keinen Gedächtnisinhalt. Wer Protokolle an Dritte
weitergibt, gibt damit keine Inhalte der Personen weiter.

Abhängigkeiten und Images prüft die CI bei jeder Änderung und jede Nacht auf
bekannte Schwachstellen; eine behebbare Schwachstelle der Stufe „hoch“ oder
„kritisch“ hält die Auslieferung an, bis sie behoben oder in
`security/exceptions.yaml` mit Grund und Ablaufdatum angenommen ist.

## Freigaben und Vier-Augen-Prinzip

Ob eine Freigabe eine zweite Person braucht, entscheidet allein die Einstellung
`approvals.four_eyes` der Plattform im Katalog (ADR 0071). Sie gilt ohne
Ausnahme für jede Freigabe in Assistant: Prüfung geteilter Inhalte, Version
eines Auftrags oder des Unternehmensprofils, Rolle einer Dienstidentität und
Bestätigung eines Notzugriffs. Assistant hat keine eigene Einstellung.

| Einstellung | Wirkung |
| --- | --- |
| `off` (Vorgabe) | Die anfragende Person darf selbst freigeben. Audit-Zeile oder Governance-Kette vermerken `selbstfreigabe`. |
| `on` | Eine zweite Person gibt frei. |
| Profil `kritis` | Immer wie `on`. |

Fehlt der Katalog oder ist er nicht lesbar, gilt `on`. Rolle, Begründung, Frist
und Protokoll prüft Assistant in jedem Fall.

Stand dieser Version: Die Regel steht im Code der Freigaben, die laufenden
Dienste übergeben ihr den Katalog aber noch nicht. Die Einstellung zu ändern
wirkt sich in Assistant deshalb noch nicht aus.

## Not-Aus

Sofort und vollständig anhalten:

```bash
papaia-ctl addon stop papaia-assist
```

Alle Dienste des Add-ons halten an. Assistant antwortet nicht, stellt keine
Erinnerungen zu und führt nichts aus. Daten und Einstellungen bleiben erhalten;
die Seiten von Assistant sind bis zum Neustart nicht erreichbar, Kern und andere
Module laufen weiter.

Aufheben:

```bash
papaia-ctl addon start papaia-assist
```

Erinnerungen, die während des Not-Aus fällig waren, werden nach dem Start genau
einmal verspätet zugestellt.

## Hinweise an Personen ohne Anmeldung

Flow und Studio dürfen Hinweise an Personen schicken, die Assistant noch nie
geöffnet haben. Assistant nimmt jede Kennung des Anmeldedienstes an (UUID in
kleiner Schreibweise, der Anspruch `sub`), legt beim ersten Hinweis die Kennung
im Personenregister `assist.persons` an und zeigt den Hinweis bei der ersten
Anmeldung im Chatfenster. Das Register enthält nur Kennung und Zeitpunkt, keine
Profildaten. Jeder neue Eintrag erzeugt eine Protokollzeile `person_register`.

Scheitert eine Zustellung in Flow oder Studio mit 422 `ASSIST-NOTICE-PERSON`,
hat der Absender keine Kennung des Anmeldedienstes geschickt (etwa den
Benutzernamen). Dann die Zuordnung `person_id` im Absender prüfen; Assistant
hält von einer solchen Meldung nichts fest.

## Zustellung ins offene Chatfenster

Ein offenes Chatfenster hält eine Verbindung `GET /chat/events` (Server-Sent
Events) zu assist-api offen und zeigt neue Zeilen, etwa fällige Erinnerungen,
ohne Neuladen (ADR 0067). Die Verbindung endet nach 25 Sekunden und wird vom
Browser neu geöffnet. Der Proxy des Kerns muss den Pfad ungepuffert
durchreichen; assist-api setzt dafür `X-Accel-Buffering: no` und
`Cache-Control: no-store`. Puffert ein vorgeschalteter Proxy dennoch, erscheint
die Zeile mit dem nächsten regelmäßigen Abruf des Fensters (höchstens 20
Sekunden später).

Antworten auf Erinnerungsmails werden nicht gelesen: Mail ist im ersten Release
nur ein Ausgang. Das Postfach der Absenderadresse (`PAPAIA_ASSIST_MAIL_FROM`)
wird von keinem Dienst von Assistant abgerufen.

### Testnachricht aus Mein Bereich

Mein Bereich ruft für „Testnachricht über Gespräch mit der Assistant senden“
`POST /api/v1/channels/chat_window/test` an assist-api auf. Assistant legt eine
Karte „Dies ist eine Testnachricht von <Name der Installation>.“ in das Gespräch
„Zugestellte Erinnerungen“ der angemeldeten Person; der Name kommt aus
`PAPAIA_ASSIST_INSTALLATION_NAME` (leer: papAIa). Ruhezeiten und Vorzugskanal
gelten dafür nicht, eine Mail geht nicht hinaus. Höchstens 3 je Person in 10
Minuten; die Zählung steht in assist-db (`assist.channel_tests`, nur ein
Hashwert der Person und die Zeit, nach 10 Minuten gelöscht) und übersteht einen
Neustart. Die vierte Anfrage erhält 429 `ASSIST-TEST-RATE-LIMITED`. Bei
Not-Aus oder Plattform-Halt antwortet assist-api mit 503
`ASSIST-TEST-STOPPED`. Jede Anfrage schreibt eine `papaia.audit/1`-Zeile
(`channel.test`) ohne Text.

## Rechteprüfungen in Gruppenräumen

Fragt eine Person in einem Gruppenraum und liest Assistant dafür eine Quelle mit
`rights_check: server_and_check_access`, prüft `assist-gate` für jedes weitere
Mitglied mit dessen eigener Vollmacht `assist.room-check` einmal je Frage und
Quelle über `check_access`, welche Treffer es sehen darf (ASS-22).

**Obergrenze je Raum und Minute.** Die Einstellung
`PAPAIA_ASSIST_ROOM_CHECKS_PER_MINUTE` (Vorgabe 240, erlaubt 1 bis 10000)
begrenzt diese Prüfungen je Raum über eine gleitende Minute. Gezählt wird in der
Tabelle `assist.room_checks` für alle Arbeitsprozesse von `assist-gate`
gemeinsam; sie hält nur Raumschlüssel, Zeitpunkt und Anzahl. Eine Frage, die
die Grenze überschreiten würde, prüft niemanden: Die Antwort im Raum nutzt nur
öffentliche Inhalte (Verfahren 3), keine Vollmacht eines Mitglieds wird
eingelöst, und der Raum erhält den festen Hinweis `ASSIST-ROOM-CHECK-LIMIT`:

> Viele Fragen in diesem Raum in kurzer Zeit: Diese Antwort nutzt nur Inhalte,
> die alle sehen dürfen. Fragen Sie in einer Minute erneut, um die vollständige
> Antwort zu erhalten.

Eine volle Frage in einem Raum mit 25 Mitgliedern braucht 24 Prüfungen je
Quelle; die Vorgabe 240 erlaubt damit zehn solche Fragen je Minute. Fehlt der
Wert, ist er keine ganze Zahl oder liegt er außerhalb des Bereichs, startet
`assist-gate` nicht und meldet:

```text
ASSIST_ROOM_CHECKS_PER_MINUTE: Bitte eine ganze Zahl von 1 bis 10000 angeben (Rechteprüfungen je Raum und Minute).
```

Nach einer Änderung in `$PAPAIA_CONFIG_DIR/addons/papaia-assist/.env`:
`papaia-ctl addon start papaia-assist`.

**Prüfungen einer Frage finden.** `assist-core` vergibt je Frage eine
Korrelationskennung. Sie steht am eigenen Lesezugriff der fragenden Person und
an jedem `check_access` der weiteren Mitglieder, als Kopfzeile
`X-Papaia-Correlation-Id` und als `_meta.correlation_id`; die Prüfungen tragen
zusätzlich `_meta.purpose: rights_check`. Je Frage in einem Gruppenraum
schreibt `assist-core` eine Zeile in `papaia.audit/1`:

| Feld | Inhalt |
| --- | --- |
| `operation`, `effect` | `room_rights_check`, `check` |
| `correlation_id` | Kennung der Frage |
| `sub` | die fragende Person |
| `object_ref` | `{"type": "room", "id": "<Raumschlüssel>"}`: Kanal und Raum, bei anderen Zeichen ein Hashwert (`<Kanal>:sha256-…`) |
| `detail.count` | geprüfte Mitglieder |
| `detail.rows` | Aufrufe von `check_access` |
| `result`, `error_code` | `allowed`; `denied` mit `ASSIST-ROOM-CHECK-LIMIT`, wenn die Obergrenze griff |

Die Zeile nennt keine weiteren Mitglieder, keinen Treffer und keinen Inhalt.
Mit der Kennung der Zeile findet die Prüfrolle von `papaia-audit` die
Ereignisse der Werkzeugserver zu derselben Frage. Die Anzeige der Prüfungen in
„Was in meinem Namen geschah“ der Mitglieder gehört zur Plattform (PLT-48-A2).

## Modellklassen-Obergrenze

Welche Datenklasse ein Modell sehen darf, legt die Plattform je Modellalias im
Plattformkatalog fest (`models[].max_class` in
`$PAPAIA_CONFIG_DIR/platform/services.json`). **Die Klasse im Katalog ist die
Obergrenze. `PAPAIA_ASSIST_MODEL_MAX_CLASS` kann sie nur senken, nie
anheben.** Wirksam ist je Alias die niedrigere der beiden Klassen, abgerundet
auf die Stufen von Assistant; die Klasse des Raums senkt sie im Gespräch
weiter. `papaia-chat` (Planung) begrenzt alles, was ein Modell im Gespräch
sieht; `papaia-structured` (Leser) begrenzt zusätzlich, welche Fremdinhalte
der Leser bekommt. Ein Test-Backend zählt höchstens als `internal`.

Beispiel: Der Katalog führt `papaia-chat` mit `internal`, die Einstellung steht
auf `confidential`. Assistant gibt nur Inhalte bis `internal` an das Modell;
für den Rest erhält die Person den festen Hinweis mit der Quelle.

`assist-core` liest den Katalog in jedem Gesprächszug neu. Eine im Katalog
gesenkte Klasse gilt ab dem nächsten Zug, ohne Neustart.

**Kein Modellaufruf ohne gültige Klasse.** Fehlt der Katalog oder ist er
ungültig, ist der Block `models` leer oder fehlt er, fehlt ein Alias oder hat
er keine Klasse, die genau einem Wert der Plattformskala entspricht (Kleinschreibung,
etwa `internal`, nicht `Internal`), ruft `assist-core` für diesen Alias kein
Modell auf. Die Einstellung tritt nie an die Stelle der Katalogklasse. Die
Person erhält den festen Hinweis `ASSIST-MODEL-ROUTE-CLASS`:

> Für das eingesetzte Modell nennt die Plattform keine gültige Datenklasse,
> deshalb verwendet Assistant es nicht. Bitte wenden Sie sich an die Verwaltung.

Abhilfe: Mit `papaia-ctl start` den Katalog neu erzeugen lassen und prüfen,
dass das Modell-Gateway beide Aliasse mit einer Klasse führt. Je verweigertem
Zug und Alias schreibt `assist-core` eine Zeile in `papaia.audit/1`:

| Feld | Inhalt |
| --- | --- |
| `operation`, `effect` | `model_call`, `send` |
| `sub` | die fragende Person |
| `object_ref` | `{"type": "model_route", "id": "<Alias>"}` |
| `detail.objects` | `catalog_class.<Klasse>` (`none`, wenn der Katalog keine gültige nennt), `env_class.<Klasse>`, `room_class.<Klasse>`, `reason.<Grund>` |
| `result`, `error_code` | `denied`, `ASSIST-MODEL-ROUTE-CLASS` |

Gründe: `catalog_absent`, `catalog_invalid`, `models_missing`, `models_empty`,
`alias_missing`, `alias_duplicate`, `entry_invalid`, `class_missing`,
`class_unknown`. Die Zeile nennt keinen Inhalt des Gesprächs und keinen Wert
aus dem Katalog, der keine Klasse der Skala ist.

Fehlt `PAPAIA_ASSIST_MODEL_MAX_CLASS` oder ist der Wert keine Klasse der
Plattformskala, starten `assist-core` und `assist-reader` nicht und melden:

```text
Modellklassen-Obergrenze fehlt oder ist ungültig. Assistant startet nicht. Setzen Sie `ASSIST_MODEL_MAX_CLASS` nach Betriebshandbuch und starten Sie neu.
```

### Klasse jeder Modellanfrage und Ablehnung am Modell-Gateway

Das Manifest erklärt für beide Aliasse `max_class: confidential`, den
höchsten Wert, den `PAPAIA_ASSIST_MODEL_MAX_CLASS` annehmen kann. Höher
steigt die wirksame Obergrenze nie, auch nicht bei einem höheren Wert in der
Umgebung. Jede Modellanfrage nennt im Kopf `x-papaia-data-class` die wirksame
Klasse ihres Alias (Katalog, Einstellung und erklärte Klasse, abgerundet auf
die Stufen von Assistant): `public`, `internal`, `confidential`. Ohne
gültige Klasse geht keine Anfrage hinaus. Der Wert kommt nur aus der
Obergrenze, nie aus einer Nachricht. `assist-reader` bekommt die Klasse mit
jedem Text von `assist-core` und lehnt eine Klasse über seiner eigenen
Obergrenze ab, ohne das Modell zu fragen.

Das Modell-Gateway prüft den Kopf ein zweites Mal gegen die Klasse der Route.
Seine Ablehnungen ordnet Assistant über den Code zu (`x-papaia-error-code`,
sonst `error.provider_specific_fields.error.code`), nie über den Text:

| Gateway | Code bei Assistant | Fehlerklasse | Hinweis an die Person |
| --- | --- | --- | --- |
| 403 `class_exceeded` | `ASSIST-MODEL-DATA-CLASS` | `class_exceeded` | „Dieses Modell darf Daten dieser Klasse nicht sehen.“ |
| 400 `invalid_data_class` | `ASSIST-MODEL-REQUEST` | `invalid_input` | „Diese Anfrage an das Modell ist nicht erlaubt.“ |
| 503 `route_class_unknown` | `ASSIST-MODEL-ROUTE-CLASS` | `upstream_unavailable` | fester Hinweis wie oben |

Ein 401 bleibt `ASSIST-MODEL-KEY` (`unauthenticated`), ebenso ein 403 ohne
Code. Ein anderer Code ändert nichts an der Zuordnung nach Status. Tritt
`class_exceeded` auf, liegt die Klasse der Route am Gateway unter der im
Katalog: Mit `papaia-ctl start` Katalog und Gateway neu erzeugen lassen. Die
Ablehnung protokolliert das Gateway selbst (`papaia.audit/1`, Schreiber
`litellm/class-guard`).

### Wissen des Unternehmens in Antworten

`PAPAIA_ASSIST_COMPANY_MEMORY=on` (Vorgabe `off`) lässt Antworten verwenden, was
das Unternehmen im Gedächtnis der Plattform hinterlegt hat (ADR 0072). Lassen
Sie die Einstellung aus, wenn Personen außerhalb des Unternehmens diesen
Assistenten nutzen. Das Modell-Gateway ergänzt die Einträge bis zur Klasse der
Anfrage; Assistant bekommt sie nicht. Was eine Antwort daraus nennt, steht wie
jede Antwort im Verlauf. Ohne Gedächtnis im Kern hat
die Einstellung keine Wirkung.

In einem Raum mit einer unbekannten Person oder mit einer Obergrenze unter der
Klasse des Modells fragt Assistant nie danach. Ein Gastkonto im Realm zählt als
Person der Organisation. Nennt eine Antwort eine Zeit oder einen Betrag aus dem
Gedächtnis, steht darunter der Hinweis, dass Assistant ihn in keiner gelesenen
Quelle fand. Jeder andere Wert als `on` oder `off` verhindert den Start.

Assistant kennt heute nur die fragende Person: Ein Raum mit weiteren Mitgliedern
zählt deshalb als Raum mit Unbekannten, die Einträge erreichen nur Antworten im
Direktraum.

## Nutzungsauswertung

Die Verwaltung (Rolle assist-admin) liest die Nutzung nur als Summen je Tag oder
Monat und Funktion: beantwortete Gesprächsschritte, Werkzeugaufrufe je
Katalogeintrag, gespeicherte Erinnerungen (`GET /api/v1/usage`, Befehl
`assist usage show`). Eine Zelle mit weniger als fünf verschiedenen Personen
steht als „< 5“ da; ob ein Tag verborgen ist, entscheidet nur dieser Tag. Ein
Monat, in dem ein Tag derselben Funktion und desselben Eintrags verborgen ist,
steht ganz als „< 5“ da, damit der Monat minus die sichtbaren Tage keinen
verborgenen Wert ergibt, auch nicht zusammen mit früheren Lesungen
(ADR 0056). Eine Auswertung für einen Eintrag oder eine Funktion mit
weniger als fünf Personen wird mit „Zu wenige Personen für eine Auswertung.“
abgelehnt. Werte je Person gibt es über keine Operation.

Gelesen werden nur abgeschlossene Zeiträume nach dem UTC-Datum des Servers:
Tage bis gestern und Monate, die zu Ende sind. Ohne `to` endet die Auswertung
dort (die Antwort nennt den Tag als `closed_until`); ein `to` im laufenden Tag
oder, bei `per=month`, im laufenden Monat wird mit `ASSIST-API-INVALID`
abgelehnt. Ein offener Zeitraum ändert sich beim Lesen: Wiederholtes Lesen
würde einzelne Aufrufe zeigen und als Differenz zweier Lesungen verborgene
Werte unter fünf Personen preisgeben (ADR 0056).

assist-api liest und schreibt die Summen in `assist.usage_daily`, sobald
`ASSIST_DB_DSN` gesetzt ist, auch zusammen mit `ASSIST_CORE_URL` und
`ASSIST_INLET_SECRET`; so zeigt die Auswertung die Werte von assist-core und
assist-gate und verliert nach einem Neustart nichts. Nur ohne Datenbank zählt
assist-api im Arbeitsspeicher.

Die Tabelle `assist.usage_daily` enthält keine Personenkennung. Damit eine
Person je Zeile nur einmal zählt, hält `assist.usage_seen` einen Hashwert aus
Tag, Funktion, Eintrag und Person für den laufenden und den vorigen Tag; ältere
Werte löscht der Zähler selbst. Wer die Datenbank am Host lesen kann, kann
diese Hashwerte mit bekannten Kennungen nachrechnen; das gehört zu den
Restwegen der Betriebsvereinbarung und ist als Restrisiko angenommen
(ADR 0056). Das Sicherheitsprotokoll (Not-Aus, abgewiesene Zugriffe, Schreiben)
liegt getrennt davon in `papaia-audit` und ist nur mit dessen Prüfrolle lesbar;
Assistant hat keine Route, die es liest.

## Schlüsseltausch

Alle Werte liegen in `$PAPAIA_CONFIG_DIR/addons/papaia-assist/.env`. Ein neuer
Zufallswert hat mindestens 32 Zeichen, zum Beispiel aus `openssl rand -hex 32`.
Werte nie in Tickets, Protokolle oder Chats kopieren.

### Passwörter der Dienstrollen

`PAPAIA_ASSIST_DB_API_PASSWORD`, `PAPAIA_ASSIST_DB_CORE_PASSWORD`,
`PAPAIA_ASSIST_DB_READER_PASSWORD`, `PAPAIA_ASSIST_DB_GATE_PASSWORD`,
`PAPAIA_ASSIST_DB_TIMER_PASSWORD`:

1. Neue Werte in die `.env` eintragen.
2. `papaia-ctl addon start papaia-assist`. `assist-migrate` setzt die neuen
   Passwörter in der Datenbank, danach starten die Dienste mit ihnen.

### Passwort des Datenbankeigentümers

`PAPAIA_ASSIST_DB_PASSWORD` wirkt nur beim ersten Anlegen der Datenbank. Zum
Tausch erst in der Datenbank, dann in der `.env`:

1. ```bash
   docker exec -it papaia-addon-assist-db-1 psql -U assist_owner -d assist
   ```

   und dort `\password assist_owner` eingeben (neues Passwort zweimal), dann `\q`.
2. Denselben Wert als `PAPAIA_ASSIST_DB_PASSWORD` in die `.env` eintragen.
3. `papaia-ctl addon start papaia-assist`.

### Schlüssel der Clients

Die Clients `assist-api` und `assist-gate` haben je einen eigenen Schlüssel
(EC P-256) in ihrem Volume. Ein neuer Schlüssel, zum Beispiel für
`assist-gate`:

1. ```bash
   papaia-ctl addon stop papaia-assist --clean-up
   docker volume rm papaia-addon_assist-gate-client-key
   ```

2. `papaia-ctl addon start papaia-assist` – `assist-key-init` legt den neuen
   Schlüssel an, `assist-key-publish` legt seine öffentliche Hälfte ab.
3. `papaia-ctl realm keys apply papaia-assist` – der Kern trägt den neuen
   Schlüssel ein; der alte wird ab dann abgelehnt.

Zwischen Schritt 1 und 3 schlagen Anmeldungen bzw. Vollmachtsabrufe fehl. Ein
Geheimnis gibt es nicht; ein altes `ASSIST_*_CLIENT_SECRET` in der Umgebung
verhindert den Start.

### Audit-Zertifikat

`papaia-ctl audit cert papaia-assist` stellt ein neues Zertifikat aus; das alte
nimmt `papaia-audit` ab der nächsten Anfrage nicht mehr an. Danach
`papaia-ctl addon start papaia-assist`: `assist-audit-init` kopiert die neuen
Dateien, und `assist-api` liest sie bei der nächsten Zustellung, ohne Neustart.
Bis dahin warten die Audit-Zeilen im Ausgang; verloren geht keine.

### Gemeinsame Geheimnisse der Dienste

`PAPAIA_ASSIST_INLET_SECRET`, `PAPAIA_ASSIST_GATE_API_SECRET`,
`PAPAIA_ASSIST_GATE_CORE_SECRET`, `PAPAIA_ASSIST_DUE_SECRET`: neue Werte
eintragen, dann `papaia-ctl addon start papaia-assist`. Alle Dienste starten mit
den neuen Werten neu; keine Person muss etwas tun.

### Versiegelungsschlüssel der Vollmachten

Ein neuer Versiegelungsschlüssel macht alle bestehenden Vollmachten unbrauchbar;
jede Person erteilt ihre Vollmacht danach neu (wie nach einer
Wiederherstellung).

1. Das Add-on anhalten und seine Container entfernen (die Volumes bleiben;
   ohne `--clean-up` bleiben die Container stehen, halten das Volume fest und
   der nächste Schritt scheitert mit „volume is in use“):

   ```bash
   papaia-ctl addon stop papaia-assist --clean-up
   ```

2. Das Volume mit dem alten Schlüssel entfernen:

   ```bash
   docker volume rm papaia-addon_assist-delegation-key
   ```

3. `papaia-ctl addon start papaia-assist`. `assist-key-init` legt einen neuen
   Schlüssel an.
4. Die Personen bitten, ihre Vollmacht unter `<ASSISTANT_HOST>/delegation` neu
   zu erteilen.

### Sitzungen der Seiten

Das Cookie des Browsers trägt nur eine zufällige Kennung der Sitzung, nie ein
Token. Die Tokens liegen versiegelt in `assist.web_sessions`; den Schlüssel
dazu hält `assist-api` nur im Speicher (ADR 0061). Daraus folgt:

- Ein Neustart von `assist-api` beendet alle Sitzungen der Seiten. Die Personen
  werden zur Anmeldung geleitet; solange ihre Sitzung beim Identitätsanbieter
  läuft, ohne Passwort. Ein Schlüsseltausch ist damit jeder Neustart.
- Die Tabelle muss nicht gesichert werden. Nach einer Wiederherstellung öffnen
  sich die alten Zeilen nicht mehr und werden beim nächsten Aufruf gelöscht.
- Abmelden, die Abmeldung beim Identitätsanbieter, ein deaktiviertes Konto
  (spätestens bei der nächsten Erneuerung, also nach höchstens 300 s) und das
  Ende der Sitzungsdauer löschen die Zeile. Jede Änderung steht mit
  `session_start`, `session_refresh`, `session_end` oder `session_purge` im
  Protokoll.

Die Schlüssel der Sicherung (Empfänger) und der internen Zertifikate verwaltet
der Kern; siehe dessen Handbuch.

## Kanal Matrix

Der Kanal Matrix ist ausgeschaltet. Der Prozess für Matrix
(`python -m app.services.main assist-channel-matrix`) startet nur mit
`ASSIST_MATRIX_ENABLED=on`.

Restrisiko: In einem Matrix-Raum, dessen Verlauf für neue Mitglieder sichtbar
ist, sieht eine Person, die während einer Antwort beitritt, diese Antwort,
obwohl sie bei der Prüfung der Mitglieder noch nicht dabei war. Solche Räume
dürfen nur öffentliche Inhalte erhalten; diese Einschränkung für Matrix ist
noch nicht umgesetzt, deshalb bleibt der Kanal in dieser Version aus. Wer ihn
einschaltet, schaltet den Verlauf für neue Mitglieder in jedem Raum aus.
