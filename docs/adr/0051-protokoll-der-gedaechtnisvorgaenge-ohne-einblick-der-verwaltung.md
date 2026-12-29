---
adr: 0051
title: Protokoll der Gedächtnisvorgänge ohne Einblick der Verwaltung
status: Proposed
date: 2026-11-23
tags:
  - daten
  - sicherheit
requirements: [SE-41, SE-52, FA-52, DS-06, AR-10]
supersedes: null
superseded_by: null
---

# 0051. Protokoll der Gedächtnisvorgänge ohne Einblick der Verwaltung

## Kontext

Die Verwaltung des Assistant darf das Gedächtnis einer Person nicht still
einsehen. Die Person soll dagegen sehen, was mit ihren Einträgen geschah:
anlegen, in einer Antwort verwenden, ändern, exportieren, löschen, und jeden
Versuch einer anderen Person, eine ihrer Eintragskennungen aufzurufen, mit
Zeit und Rolle (ASS-10-A2, A3). Jede schreibende Aktion soll eine Zeile
`papaia.audit/1` mit der Korrelationskennung ergeben, die über den
Kit-Schreiber an `papaia-audit` geht (PLT-19, GV-01). Bisher gingen die
Zeilen des Moduls nur in das Log `papaia.audit` des Dienstes, und es gab
kein Protokoll der Person.

## Entscheidung

1. **Protokoll der Person.** Neue Tabelle `assist.memory_log` (Migration
   0027): Person, Zeit, Vorgang (`created`, `used`, `changed`, `exported`,
   `deleted`, `refused`), Eintragskennung oder `*` für alle, Anzahl, bei
   `refused` die Modulrolle der aufrufenden Person, Vorgangs- und
   Korrelationskennung. Kein Inhalt. Zeilenregel je Person wie bei allen
   Personentabellen; assist-api liest und schreibt, assist-core schreibt nur;
   niemand ändert oder löscht eine Zeile außer der Löschung beim Ausscheiden.
2. **Im selben Vorgang.** Jede Operation schreibt ihre Protokollzeile und
   ihre Audit-Zeile in der Transaktion der Wirkung: beide oder keine. Eine
   Zeile, die das Schema des Kits ablehnt, bricht die Operation ab.
3. **Kit-Schreiber und Ausgang.** Die Audit-Zeilen gehen mit
   `AsyncAuditWriter.write` in die Ausgangstabellen des Kits
   (`assist.audit_outbox_state`, `assist.audit_outbox`, gleich
   `outbox_ddl("postgres")`). Ein dünner Adapter setzt die Anweisungen des
   Kits auf asyncpg um (nummerierte Parameter, Tabellen im Schema
   `assist`). assist-core und assist-api hängen nur an; assist-api liest und
   löscht für die Auslieferung. Eine Auslieferschleife je Modul läuft in
   assist-api und sendet mit dem Client-Zertifikat von `PAPAIA_PKI_DIR`
   über gegenseitiges TLS an `papaia-audit` (`PAPAIA_AUDIT_INGEST_URL`, sonst
   die Adresse des Kits). Ohne PKI warten die Zeilen im Ausgang.
4. **Fremde Kennung.** Ein Aufruf eines Eintrags durch eine Person ohne
   Rolle `assist-member` (die Verwaltung) wird mit 403 abgelehnt, ein Aufruf
   einer fremden oder fehlenden Kennung mit 404, gleich für beide Fälle.
   Beide ergeben eine Audit-Zeile mit Ergebnis `denied`. Gehört die Kennung
   einer anderen Person, schreibt `assist.memory_refused` die Zeile
   `refused` mit der Rolle in deren Protokoll; die Funktion gibt nichts
   zurück. Weil die Zeilenregel der Einträge auch den Eigner der Tabellen
   bindet, hält ein Auslöser die Zuordnung Kennung zu Person in
   `assist.memory_entry_owners`; auf diese Tabelle hat kein Dienst ein Recht.
5. **Verwendung.** assist-core schreibt `used` je Eintrag, der in den
   Systemtext einer Modellanfrage ging, und `created` beim Speichern aus dem
   Gespräch; als handelndes Konto steht `assist-core`, als `sub` die Person.
6. **Anzeige.** Die Transparenzseite zeigt das Protokoll der Person mit Zeit,
   Vorgang, Eintrag und Rolle. `GET /api/v2/me/data/activity` liefert die
   Schreibvorgänge (`create`, `update`, `delete`, `delete_all`) in der Form
   `activity_response` des Kits für „Aktivität" in Mein Bereich; die
   Deklaration nennt `data.activity`.
7. **Ausscheiden.** `person_erase` löscht Protokoll und Zuordnung der Person
   mit und zählt beide im Nachweis.

## Folgen

- Die Spalte „Rolle" nennt die Modulrolle (`assist-admin`,
  `assist-member`), nie den Namen der aufrufenden Person.
- Der Vertrag 2 des Kits kennt in „Aktivität" nur Schreibvorgänge und keine
  Eintragskennung. Verwenden, Exportieren und Ablehnungen erscheinen daher
  nur auf der Transparenzseite, nicht in Mein Bereich. Vorschlag an das Kit:
  Aktionen `use`, `export`, `denied` und ein Feld `item` in
  `activity_response`.
- Die Verwaltungsrouten laufen in assist-api mit derselben Datenbankrolle wie
  der persönliche Bereich. Sie setzen nie eine andere Person als die des
  Tokens, und die Zeilenregel zeigt ohne gesetzte Person nichts. Eine eigene
  Datenbankrolle ohne `SELECT` auf Inhaltstabellen für die Verwaltungsseiten
  (ASS-10-A4 in voller Strenge) braucht eine Trennung der Dienste und folgt
  in einem eigenen Ticket.
- Die übrigen Zeilen des Moduls (Anmeldung, Einstellungen, Erinnerungen,
  Freigaben) gehen weiter in das Log `papaia.audit`; sie folgen dem Ausgang
  mit den Tickets, die sie berühren.
- Erinnerungen, Einstellungen und der Gesprächsverlauf stehen noch nicht in
  „Aktivität".

## Verworfene Alternativen

- **Ablehnungen ohne Person speichern und beim Lesen zuordnen.** Eine
  Kennung, die vor dem Anlegen des Eintrags geprüft wurde, erschiene später
  im Protokoll einer Person, die zu der Zeit nichts damit zu tun hatte.
- **Zeilenregel der Einträge für den Eigner lockern.** Nähme `FORCE` für
  alle Funktionen des Eigners zurück, nicht nur für die eine Abfrage.
- **Protokoll aus der Governance-Kette lesen.** Die Kette ist für den
  Nachweis gedacht, hat keine Zeilenregel je Person und kein Leserecht für
  die Person.

## Nachtrag 2026-12-01: Audit-Zertifikat des Kerns statt der Plattform-PKI

Im Stack kam keine Zeile bei `papaia-audit` an. assist-api stellte mit seinem
Client-Zertifikat der Plattform-PKI zu (Punkt 3), `papaia-audit` nimmt aber
nur Zertifikate seiner eigenen Ausstellungsstelle an (Kern `docs/audit.md`);
die Zeilen blieben im Ausgang. Die Schreiber hießen schon
`papaia-assist/<Dienst>`, wie `papaia-audit` es verlangt: Es speichert eine
Zeile nur, wenn der Teil des Schreibers vor dem ersten `/` die Quelle des
Client-Zertifikats nennt.

8. **Zertifikat des Kerns.** Punkt 3 ändert sich: assist-api stellt mit dem
   Audit-Client-Zertifikat der Quelle `papaia-assist` zu, das der Kern aus
   der Ausstellungsstelle von `papaia-audit` ausstellt
   (`papaia-ctl audit cert papaia-assist`, bis der Kern es bei Installation
   und Start selbst ausstellt), und prüft das Zertifikat von `papaia-audit`
   gegen `ca.crt` desselben Ordners. Nur `https`; eine andere Adresse in
   `PAPAIA_AUDIT_INGEST_URL` verhindert den Start. `PAPAIA_PKI_DIR` spielt für
   die Zustellung keine Rolle mehr.
9. **Eigener Schritt für die Übergabe.** Der Kern legt `client.crt`,
   `client.key` (Modus 0600) und `ca.crt` in seinen Ordner
   `infra/audit/clients/papaia-assist`, als root oder als das Konto, dem die
   Konfiguration gehört, je nachdem, wer `papaia-ctl` aufrief. assist-api
   läuft als dieses Konto (ADR 0048) und kann den Ordner von root nicht
   lesen. Der neue Einmalschritt `assist-audit-init` bindet nur diesen Ordner
   nur lesend ein und kopiert die drei Dateien vor jedem Start in das Volume
   `assist-api-audit-client` für das Konto von assist-api
   (`ASSIST_AUDIT_CLIENT_DIR`): alle drei oder keine, nie über einen Link,
   in einem eigenen Ordner bereitgestellt und dann umbenannt. Er läuft als
   root mit `DAC_OVERRIDE`, um den Schlüssel gleich welchen Eigentümers zu
   lesen, und `CHOWN`, um die Kopie zu übergeben, ohne Netz. Die Einbindung
   legt einen fehlenden Ordner an, damit eine Installation ohne Zertifikat
   startet.
10. **Ohne Zertifikat kein Abbruch.** Fehlen die Dateien oder taugen sie
    nicht, startet assist-api trotzdem; die Zeilen warten im Ausgang. Das
    Protokoll nennt beim Start die fehlenden Dateien, und das Kit nennt bei
    jedem Versuch `audit_client_missing` oder `audit_client_unusable`, nie
    eine Zeile oder den Inhalt einer Datei. assist-api liest die Dateien neu,
    sobald sich eine ändert; ein beim nächsten Start des Add-ons kopiertes
    oder ersetztes Zertifikat gilt ohne Neustart von assist-api.

Folgen:

- Bis der Kern das Zertifikat bei Installation und Start ausstellt, ruft der
  Betrieb einmal `papaia-ctl audit cert papaia-assist` und danach
  `papaia-ctl addon start papaia-assist` auf (Installationshinweise,
  README, Betriebshandbuch).
- Der Code des Images ändert sich; die Auslieferung wird gesondert neu
  angeheftet.

Verworfene Alternativen:

- **Kopie in `assist-writer-init`.** Der Schritt hält nur `CHOWN` und sieht
  die Volumes des Löschjournals; mit `DAC_OVERRIDE` und dem Ordner des Kerns
  sähe er beides. Ein eigener Schritt hält Fähigkeit und Schlüssel getrennt.
- **`DAC_READ_SEARCH` statt `DAC_OVERRIDE`.** Liest nur, öffnet aber
  `open_by_handle_at`, einen bekannten Weg an der Einbindung vorbei; Docker
  gibt die Fähigkeit keinem Container von sich aus.
- **Ordner direkt in assist-api einbinden.** Ginge nur, wenn `papaia-ctl`
  stets als das Konto der Konfiguration liefe; als root ausgestellt bliebe
  der Ordner für assist-api unlesbar.

## Nachtrag 2026-12-29: Auch die übrigen Zeilen erreichen Log und papaia-audit

Bis dahin schrieb nur der Gedächtnisvorgang in den Ausgang. Alle anderen Zeilen
(Vollmacht erteilt, eingelöst, verloren, entzogen; Freigabe eines Werkzeugs;
bestätigter Aufruf; Halt; Sitzungsende) gingen mit INFO an den Logger
`papaia.audit`, den kein Dienst eingerichtet hatte. Python verwirft solche Zeilen;
im Lebendtest war keine zu finden.

11. **Jeder Dienst richtet sein Log selbst ein** (`app.logs`), vor allem anderen:
    `papaia.audit` als eine JSON-Zeile je Ereignis auf der Standardausgabe,
    unabhängig von der Stufe, mit der uvicorn läuft, und nie doppelt. Eigene
    Meldungen ab INFO gehen auf die Standardfehlerausgabe. Ein Einmalschritt, dessen
    Ausgabe der Kern liest, schreibt auch die Audit-Zeilen dorthin.
12. **Derselbe Ausgang für die übrigen Zeilen** (`app.db.audit_queue`). Sie gehören
    zu keiner Transaktion von assist-db; ein Faden je Prozess hängt sie in ihrer
    Reihenfolge an. Die Anfrage wartet nicht und scheitert nicht daran. Antwortet
    assist-db nicht, warten höchstens 1000 Zeilen im Speicher; was darüber
    hinausgeht oder beim Ende noch wartet, steht nur im Log, und das Log sagt es.
    `assist_gate` darf dafür anhängen, nicht lesen oder löschen (Migration 0047).
13. **Abgelehnte Anfragen bleiben im Log.** Die kann jeder ohne Anmeldung auslösen;
    sie füllten sonst den Ausgang. Lesende Werkzeugaufrufe haben keine Zeile von
    Assistant, der angefragte Server schreibt seine eigene.

Verworfen: die Zeile vor der Antwort in einer eigenen Transaktion schreiben. Eine
Störung von assist-db machte dann jede dieser Handlungen unmöglich, auch den Entzug
einer Vollmacht.

## Nachtrag 2026-12-29: Ändern und Rückgängig auf der Karte

14. **Auch diese Schritte im selben Vorgang.** „Ändern“ (`changed`, Audit
    `memory_correct`) und „Rückgängig“ (`deleted`, Audit `memory_undo`) auf der
    Karte schreiben Protokollzeile und Audit-Zeile in der Transaktion der
    Änderung, ebenso „vergiss das“. Vorher gab es nur die Audit-Zeile danach.
15. **Rechte geprüft.** `tests/repo/test_service_rights.py` vergleicht das SQL jedes
    Dienstes mit den Rechten seiner Rolle aus den Migrationen. Dreimal fehlte ein
    Recht, das erst im Betrieb auffiel (Migrationen 0046 bis 0048).
