---
adr: 0060
title: Ein assist-core für alle Personen
status: Proposed
date: 2026-11-23
tags:
  - kern
  - identitaet
  - betrieb
requirements: [AR-02, SE-06, SE-10, SE-56, NF-02, OP-01, OP-04]
supersedes: null
superseded_by: null
---

# 0060. Ein assist-core für alle Personen

## Kontext

`assist-core` baute seinen Gesprächsarbeiter nur mit `ASSIST_CHANNEL_URL` und
nahm Person und Rollen aus der Umgebung (`ASSIST_PRINCIPAL`, `ASSIST_PERSON`,
`ASSIST_LINKED`). Das Add-on setzt nichts davon: Der Kern speicherte Ereignisse
und beantwortete keines. Eine Installation muss aber jede angemeldete Person
bedienen, ohne Einrichtungsschritt und ohne Neustart (ASS-01).

## Entscheidung

1. **Person und Rollen kommen aus dem signierten Ereignis.** `assist-api` legt
   in jedes Gesprächsereignis `person: {id, roles}` aus dem geprüften Token der
   Sitzung. Rollen anderer Form lässt es weg; das engt nur ein.
2. **Ein Arbeiter, eine Laufzeit je Person.** `PersonRuntimes` wählt für jedes
   Ereignis die Laufzeit der genannten Person und baut sie beim ersten
   Ereignis. Gemeinsam sind nur Assistent, Konto im Kanal und Obergrenzen.
   Höchstens 1024 Laufzeiten bleiben im Speicher; die am längsten unbenutzte
   geht zuerst. Andere Rollen derselben Person ergeben eine neue Laufzeit.
3. **Verworfen mit Prüfzeile.** Ein Ereignis aus unbekannter Quelle, ohne
   gültige Person oder mit einer anderen Person als dem Absender wird nicht
   bearbeitet. Es entsteht eine `papaia.audit/1`-Zeile `denied` mit dem Code
   (`ASSIST-CORE-EVENT-SOURCE`, `-PERSON`, `-FOREIGN`), ohne Person, Raum
   oder Text. Das Chatfenster bekommt das Ende der Tippanzeige.
4. **Räume nebeneinander, Reihenfolge je Raum.** Der Arbeiter führt je Raum
   eine Spur; höchstens acht Gespräche rechnen gleichzeitig. Eine langsame
   Antwort an eine Person hält eine andere nicht auf.
5. **Mail und Kalender nur aus dem Verbindungsregister**, mit den Konten der
   Person des Ereignisses. Ohne Register ist nichts verbunden und dem Planer
   wird kein Werkzeug dafür angeboten. Das IMAP-Postfach der Entwicklung aus der
   Umgebung entfällt: Es gehörte keiner Person.
6. **Add-on:** `assist-core` erhält `ASSIST_CHANNEL=web`,
   `ASSIST_CHANNEL_URL` (Kanal von `assist-api`) und `ASSIST_ASSISTANT_ID`,
   gleich wie bei `assist-api`.
7. **Werkzeuge und Abläufe je Zug über das Gate.** `assist-core` hält eine
   signierte Verbindung zu `assist-gate` (`PersonGate`) für alle Personen.
   Die Laufzeit einer Person bekommt `GateTools` und, mit Flow,
   `GateWorkflows` mit der Person des Ereignisses; die freigegebenen
   Werkzeuge fragt jeder Zug neu beim Gate ab. Das Gate prüft die Signatur
   von `assist-core` und entscheidet bei jedem Aufruf für diese Person. Im
   Add-on erhält `assist-core` dafür `ASSIST_GATE_URL` und
   `ASSIST_GATE_CORE_SECRET`, sonst nichts: Katalog und Freigaben bleiben
   beim Gate.
8. **Keine Person aus Einstellungen.** `ASSIST_PRINCIPAL`, `ASSIST_PERSON`,
   `ASSIST_LINKED` und `ASSIST_MEMBER_PERSONS` entfallen in Code, Images,
   Paket und `.env.example` (ASS-01-A2); `ASSIST_PERSON_TOKEN_ONLY` heißt
   `ASSIST_OWN_TOKEN_ONLY`. Das Umschlüsseln alter Kanal-Kennungen als
   Eigentümer von Merkeinträgen (ASS-06-A3) liest nur der einmalige Schritt
   `assist-migrate`, aus `ASSIST_MIGRATE_OWNERS`.

## Folgen

- Der Aufbewahrungslauf (ASS-11) erfasst die Personen, deren Laufzeit der
  Prozess hält. Ein Lauf über alle Personen der Datenbank folgt mit dem
  Personenregister.
- Eine Frage im Gruppenraum, die nach einer Antwort neu berechnet wird, trägt
  keine Rollen: Das Token der Fragenden liegt dann nicht vor.
- Chat-Brücken müssen die Person im Ereignis nennen. Ein Konto im Kanal gehört
  einer Person nur über eine Verknüpfung, die die Plattform hält (ASS-43);
  diese Version hält keine. Der Prozess für Matrix startet deshalb auch mit
  `ASSIST_MATRIX_ENABLED=on` nicht (`ASSIST-MATRIX-NO-LINKS`), statt Räume
  beliebiger Konten anzunehmen.
- Abläufe von Flow bietet der Kern nur an, wenn er Flow kennt
  (`ASSIST_FLOW_URL`); die Verdrahtung von Flow im Add-on folgt gesondert.
- Ohne Benutzernamen der Person entfällt die Bitte um Antippen bei fehlender
  Vollmacht (ADR 0027); der Chat nennt den Code.
