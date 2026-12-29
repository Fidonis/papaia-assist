---
adr: 0048
title: Löschjournal, Wiedereinspielen nach einer Wiederherstellung und Matrix als Schalter
status: Proposed
date: 2026-11-23
tags:
  - betrieb
  - datenschutz
requirements: [FA-52]
supersedes: null
superseded_by: null
---

# 0048. Löschjournal, Wiedereinspielen nach einer Wiederherstellung und Matrix als Schalter

## Kontext

Gedächtnis und Erinnerungen liegen in `assist-db` und kommen mit einer
Sicherung zurück (ASS-19). Das Löschprotokoll in der Datenbank
(`assist.memory_deletions`) kommt mit derselben Sicherung zurück und kennt die
Löschungen danach nicht; ein wiederhergestellter Stand brächte gelöschte
Einträge zurück (ASS-19-A2) und zeigte eine zugestellte Erinnerung ein zweites
Mal (ASS-19-A3). Die Plattform legt dafür ein Löschjournal je Modul fest
(sicherheit §4.9, RE-06, RE-47, RE-65), geschrieben nur über
`papaia_kit.erasure`. Matrix ist als Kanal SOLL (ASS-43) und nicht Teil der
ersten Lieferung; der Prozess `assist-channel-matrix` startete bisher, sobald
Adresse und Token gesetzt waren.

## Entscheidung

1. **Ein Journal `assist`.** `app.ops.erasure.Eraser` schreibt über den
   Kit-Schreiber nach `<Sicherungsziel>/erasure-journal/assist.jsonl` mit
   lokaler Kopie (Volume `papaia-erasure`) und optionalem Spiegel. Eine Zeile
   trägt nur Verweise: `memory:<id>`, `reminder:<id>`, `memory` bzw.
   `reminders` für alle Einträge einer Person und den Zustellschlüssel
   `reminder:<id>:<Fälligkeit>:<Versuch>`; die Person nur als
   `HMAC(erasure-hmac, sub)`. Einstellungen `ASSIST_ERASURE_TARGET_DIR`,
   `ASSIST_ERASURE_LOCAL_DIR`, `ASSIST_ERASURE_KEY_FILE` (alle drei oder
   keine), `ASSIST_ERASURE_MIRROR_DIR` (optional).
2. **Zeile vor der Änderung.** Löschen eines Eintrags, aller Einträge, einer
   Erinnerung oder aller Erinnerungen in Mein Bereich, „vergiss das“ im
   Gespräch und die Löschung nach dem Ausscheiden schreiben die Zeile, bevor
   die Datenbank ändert. Kann die lokale Kopie nicht geschrieben werden, wird
   nicht gelöscht (Me v2: 503 `maintenance`, `ASSIST-ERASURE-JOURNAL`). Eine
   Zustellung schreibt die Zeile `delivery`, bevor sie im Gesprächsfenster
   erscheint; scheitert das, bleibt der Auftrag fällig. Löschungen des
   Aufbewahrungslaufs schreiben keine Zeile: ein zurückgekehrter, abgelaufener
   Eintrag ist beim nächsten Lauf wieder fällig.
3. **`erasure-replay`.** `python -m app.services.main assist-erasure-replay
   <restore|rollback|recover-snapshot>` läuft einmal mit der Eigentümerrolle,
   nach dem Start der Datenbank und vor den Diensten; kein Dienst spielt aus
   eigenem Antrieb ein. Der Kit prüft Folge und Lücken des ganzen Journals vor
   der ersten Änderung. Jede Zeile nach der Position in
   `assist.erasure_state` (Migration 0025, kommt mit der Sicherung zurück)
   wird mit `assist.principal` ihrer Person angewandt; die Position wird nach
   jeder Zeile gespeichert. Eine Zeile anderer Form hält den Lauf an. Ein
   Lauf schreibt eine Zeile `erasure_replayed` (`papaia.audit/1`) ohne
   Verweise.
4. **Zustellquittung.** `delivery` setzt die Erinnerung des
   wiederhergestellten Stands auf „zugestellt“ (wiederkehrend: nächste
   Fälligkeit) und legt die Quittung an; der alte Auftrag endet ohne zweite
   Zeile. Damit wird R2 aus ASS-19-A3 nicht erneut zugestellt. Eine Zeile
   eines Ausweichkanals (Versuch 2) legt nur die Quittung an; der Auftrag des
   Ausweichkanals endet ebenso. Fehlt die Zeile (Journal verloren), wird sie
   höchstens einmal und als „nachgeholt“ zugestellt (Punkt 5).
5. **`post-restore`.** `python -m app.services.main assist-post-restore` setzt
   Erinnerungen nach Anlass auf „angehalten“ und entfernt ihre offenen
   Aufträge (ASS-19-A4); Erinnerungen nach Zeit bleiben geplant. Jeder offene
   Zustellauftrag (`due`, `fallback`) mit einer Fälligkeit vor der
   Wiederherstellung, der noch zustellen kann, bekommt die Markierung
   `caught_up` (Migration 0037): Seine Zustellung sagt „Nachgeholt nach einer
   Wiederherstellung“ statt „verspätet“, trägt die Markierung in die Quittung
   und plant keinen Ausweichkanal. So kommt eine Erinnerung nach einer
   Wiederherstellung höchstens einmal (ASS-19-A3). Der Fälligkeitsdienst sieht
   die Spalte nicht.
6. **Freigabe durch neue Vollmacht.** Erteilt die Person auf der Seite
   `/delegation` eine Vollmacht mit dem Zweck `assist.event`, setzt
   `assist-api` ihre angehaltenen Erinnerungen nach Anlass wieder auf
   „geplant“ und plant die nächste Prüfung ein Prüfintervall später; dazu eine
   Audit-Zeile `reminder_release` mit der Anzahl. Eine angehaltene Erinnerung
   fragt nie über ein anderes Konto; lässt sich auch die neue Vollmacht nicht
   öffnen, hält die nächste Prüfung sie wieder an (ASS-19-A4).
7. **Matrix als Schalter.** `assist-channel-matrix` startet nur mit
   `ASSIST_MATRIX_ENABLED=on`; Vorgabe `off`, andere Werte werden abgewiesen.

## Folgen

- **Positiv**: Eine gelöschte Angabe kommt mit keiner Sicherung zurück;
  zugestellte Erinnerungen erscheinen nach einer Wiederherstellung nicht
  doppelt; das Journal verrät ohne Installationsschlüssel keine Person.
- **Negativ**: Ohne beschreibbare lokale Kopie kann niemand löschen.
  Gesprächszeilen stehen noch nicht im Journal. Das Paket des Add-ons braucht
  das Profil `lifecycle` des Kerns (Installationsschlüssel und Ordner des
  Journals); ohne es startet Assistant nicht.
- **Paket**: `assist-erasure-init` übergibt vor jedem Start den
  Installationsschlüssel als Kopie (uid 10001, Modus 0400, Volume
  `assist-erasure-key`) und die lokale Kopie (Volume `papaia-erasure`) an
  uid 10001 und gibt uid 10001 per POSIX-ACL Schreibrechte auf den Ordner am
  Sicherungsziel (Modus 1770, Eigentümer und Gruppe bleiben). Eine
  Default-ACL gibt dem Eigentümer des Ordners (dem Konto, unter dem der Kern
  läuft) Leserechte auf jede Datei, die uid 10001 dort schreibt; so liest die
  Löschprobe des Kerns nach einer Wiederherstellung `assist.jsonl`. Das
  Sicherungsziel braucht deshalb ein Dateisystem mit POSIX-ACLs. `assist-api`,
  `assist-core` und `assist-migrate` tragen die Einstellungen; beide Volumes
  sind von der Sicherung ausgenommen. Das Manifest erklärt `erasure-replay`
  und `post-restore` auf `assist-migrate` (Vertragsgeneration 14); beide
  Aktionen erreichen die Datenbank mit dem Zertifikat von `assist-migrate`.
- **Bekannte Grenze bis CORE-062**: Der Ordner am Sicherungsziel ist für alle
  Module gemeinsam eingebunden. Jeder Container mit uid 10001, der ihn
  einbindet (auch Flow), kann dort schreiben und Dateien von uid 10001
  ersetzen oder ergänzen, also auch `assist.jsonl` (etwa eine eingeschleuste
  Zeile `erase`). Das Sticky-Bit trennt nur verschiedene Eigentümer; die
  Dateien des Kerns bleiben geschützt. CORE-062 bindet je Modul nur die
  eigene Journaldatei ein; dann ersetzt eine Dateieinbindung die
  Ordnereinbindung des Pakets.

## Verworfene Alternativen

- **Löschprotokoll in `assist-db`** — kommt mit derselben Sicherung zurück
  und kennt die Löschungen danach nicht.
- **Inhalt oder `sub` im Journal** — das Journal läge neben jeder Sicherung
  und wäre eine zweite Kopie der gelöschten Daten.
- **Einspielen beim Start der Dienste** — mehrere Dienste spielten
  gleichzeitig ein; die Plattform ruft die Aktion genau einmal.

## Rangfolge (Heft 7)

Datenschutz vor Verfügbarkeit: lieber keine Löschung als eine, die mit der
nächsten Wiederherstellung zurückkommt.

## Verweise

- ASS-19, ASS-43, RE-06, RE-47, RE-65, ISB-P05, ISB-P06; ADR 0019
  (gemeinsamer Zustand), ADR 0041 (Fälligkeitsdienst), ADR 0043 (Mein
  Bereich), ADR 0044 (Erinnerungen verwalten).
- Betriebshandbuch: `docs/operations.md`.

## Nachtrag 2026-11-30: ein Journal je Modul ab Kern 1.10.0 (CORE-062)

Der Kern 1.10.0 gibt keinem Add-on mehr den Ordner am Sicherungsziel. Er legt
das Journal des Moduls `papaia-assist.jsonl` selbst an (leer, Modus 0600,
Eigentümer ist das Konto, dem die Konfiguration gehört) und bindet nur diese
Datei schreibbar in die schreibenden Dienste ein: die Dienste der Aktionen
`erasure-replay` und `person-erase` und den Dienst hinter dem Eintrag von Mein
Bereich, bei Assist also `assist-migrate` und `assist-api`, jeweils in einen
leeren Ordner `/var/lib/papaia-backup/erasure-journal`. Ein Add-on, dessen
Compose-Datei `PAPAIA_BACKUP_DIR` oder etwas unter `erasure-journal` einbindet,
weist die Kompatibilitätsprüfung ab, auch mit `--force`.

1. **Name.** Das Journal heißt wie das Add-on: `MODULE = "papaia-assist"`,
   Dateiname und Feld `module` jeder Zeile. Die Position in
   `assist.erasure_state` behält ihren Schlüssel `assist`; Migration 0025
   bleibt.
2. **Schreibende Dienste.** Nur `assist-api` und `assist-migrate` tragen
   `ASSIST_ERASURE_*`. Sie laufen unter dem Konto, dem die Konfiguration und
   die Datei gehören (`${UID:-1000}:${GID:-1000}` aus der `.env` des Kerns),
   und lesen `security/erasure-hmac` direkt, nur lesend. Ihre Zertifikate der
   PKI nennen keine uid und gehören damit dem Konto, unter dem `papaia-ctl`
   läuft. Beim Start prüfen beide, dass das Journal da, eine reguläre Datei und
   beschreibbar ist; sonst starten sie nicht, damit keine Zeile im leeren
   Ordner des Containers landet.
3. **`assist-core` fragt `assist-api`.** Die Löschungen des Kerns („vergiss
   das“ im Gespräch, Ausscheiden nach der Frist) schreiben ihre Zeile nicht
   mehr selbst. `assist-core` fragt `assist-api` unter
   `ASSIST_ERASURE_WRITER_URL` (`/channel/erasure`), signiert wie seine
   Antworten im Kanal (CloudEvents 1.0, Standard Webhooks mit
   `ASSIST_INLET_SECRET`), und löscht erst nach `ASSIST-ERASURE-WRITTEN`
   (`ASSIST-ERASURE-OFF`, wenn die Installation kein Journal führt). Jede andere
   Antwort lässt die Daten stehen: Der Zug endet ohne Antwort, und die Person
   kann erneut fragen; der Aufbewahrungslauf versucht es beim nächsten Mal.
   Eine Kennung gilt nur
   einmal; eine Wiederholung wird abgewiesen, nie als geschrieben gezählt.
4. **Übergabe.** `assist-erasure-init`, `journal_acl.py`, die Schlüsselkopie
   (Volume `assist-erasure-key`) und die POSIX-ACLs am Sicherungsziel
   entfallen. `assist-writer-init` (root, nur `CHOWN`, ohne Netz) übergibt vor
   jedem Start die lokale Kopie `papaia-erasure` (frisch: Modus 0700) und den
   Schlüsselordner von `assist-api` an das Konto, wie der Kern es für seine
   eigenen Dienste tut. Der Schlüssel von `assist-api` entsteht in
   `assist-api-key-init` unter demselben Konto; `assist-key-init` macht nur
   noch die Schlüssel von `assist-gate` (uid 10001).
5. **Prüfung der Images.** Die Regel `config-owner` in `docker/images.toml`
   erlaubt genau `${UID:-1000}:${GID:-1000}`, nur für die dort genannten
   Dienste.

Verworfen:

- **Löschungen des Kerns in die Aktion `person-erase`.** Sie ist für
  `papaia-ctl person erase` da, nicht für eine Bitte im Gespräch, und hätte das
  Löschen aus dem Gespräch zu einem Lauf der Verwaltung gemacht.
- **`assist-core` als weiterer Schreiber.** Der Kern bindet die Datei nur in die
  Dienste ein, die das Manifest dafür nennt; ein Ordner für den Kern hieße
  wieder, das Sicherungsziel selbst einzubinden.
- **`assist-api` als uid 10001 mit Gruppenrecht.** Der Kern legt die Datei mit
  Modus 0600 an; nur ihr Eigentümer kann schreiben.

Folgen:

- **Positiv**: Kein Container von Assistant sieht den Ordner am
  Sicherungsziel, `epoch` oder das Journal eines anderen Moduls; die bekannte
  Grenze bis CORE-062 entfällt. Das Sicherungsziel braucht keine POSIX-ACLs
  mehr, und der Schritt vor dem Start braucht nur noch `CHOWN`.
- **Negativ**: `assist-api` und `assist-migrate` laufen unter dem Konto des
  Kerns statt unter uid 10001; hat der Kern `setup` als root ausgeführt
  (`UID=0`), laufen sie als root. Jede Löschung des Kerns kostet einen Aufruf
  von `assist-api`; antwortet `assist-api` nicht, löscht der Kern nicht.
- **Neutral**: Eine geänderte `UID`/`GID` übernimmt `assist-writer-init` für
  die Ordner beim nächsten Start; Dateien, die unter der alten uid entstanden,
  behalten ihren Eigentümer.

## Nachtrag 2026-12-29: Karte des Gedächtnisses

Punkt 2 gilt auch für „Löschen“ und „Rückgängig“ auf der Karte eines
Gedächtniseintrags (ADR 0049). Beide löschten ohne Zeile; eine Wiederherstellung
hätte den Eintrag zurückgebracht. Ohne Zeile wird nicht gelöscht, und die Person
erfährt, dass der Schritt fehlgeschlagen ist.
