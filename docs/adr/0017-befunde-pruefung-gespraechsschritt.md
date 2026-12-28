---
adr: 0017
title: Folgerungen aus der Sicherheitsprüfung des Gesprächsschritts
status: Proposed
date: 2026-11-17
tags:
  - sicherheit
  - publikum
  - notstopp
requirements: [SE-10, SE-12, SE-13, FA-03, FA-06, FA-73, NF-06, NF-09, AR-02]
supersedes: null
superseded_by: null
---

# 0017. Folgerungen aus der Sicherheitsprüfung des Gesprächsschritts

## Kontext

Nach ADR 0016 wurde der ganze Weg vom Matrix-Ereignis bis zur Antwort
gegnerisch geprüft. Dabei galten Planer und Leser als vom Angreifer gesteuert.
Die Prüfung lief am 17.11.2026, nur im Repo und gegen Nachbauten. Sie fand
einen kritischen Fehler: Ein Raum galt dauerhaft als Direktraum, auch wenn
später jemand beitrat oder eingeladen wurde. Antworten mit Inhalt der Post
gingen dann an diese weitere Person. Der Befund ist mit einem
Prüfskript nachgewiesen und war von keinem Test abgedeckt. Dazu kamen:

- Not-Stopps für einzelne Aktionen wurden nicht abgefragt, und ein Stopp wurde
  nur einmal je Schritt gelesen.
- Die Ausgabeprüfung übersah internationale Hostnamen, Punycode, IP-Adressen,
  Unterstriche, Punkt-Doppelgänger und Hosts mit Datei-Endungen als TLD.
- Ein Ereignis konnte doppelt verarbeitet werden.
- Eine wiederholte Sendeanfrage wurde als „gesendet“ gemeldet, obwohl der erste
  Versuch scheiterte.
- „Vera, stumm“ wird in der Vorstellung versprochen, wirkte aber nicht.

## Entscheidung

1. **Direktraum nur nach frischer Mitgliederliste.**
   - Die Brücke liest bei jedem Ereignis die Mitglieder des Direktraums neu,
     eingeladene Personen eingeschlossen, und prüft, dass nur mit Einladung
     beigetreten werden kann.
   - Sie schickt diese Liste mit (`dm.members`).
   - Der Kern nimmt den Raum nur an, wenn genau die Person und die Assistenz
     darin sind. Dasselbe gilt für das Merkmal „direkt“ des Ereignisraums.
   - Im Gruppenschritt geht Inhalt nie in den Raum, aus dem die Frage kam.
2. **Stopp bei jeder Entscheidung und vor jedem Senden.**
   - Die Pforte fragt den Stopp mit dem Aktionstyp der Entscheidung ab.
   - Der Worker fragt vor jeder ausgehenden Nachricht erneut.
3. **Ausgabeprüfung normalisiert zuerst.** Sie wendet NFKC an, ersetzt
   Punkt-Doppelgänger und entfernt unsichtbare Zeichen. Danach erkennt sie:
   - Hostnamen in jeder Schrift;
   - Punycode;
   - IPv4-Adressen.

   Eine Datei-Endung schützt nur einen Namen mit genau einem Punkt
   (`bericht.pdf`).
4. **Einmalige Verarbeitung je Prozess.** Der Worker merkt sich verarbeitete
   Ereignisse. Die Brücke merkt sich das Ergebnis je Sendeschlüssel und gibt es
   bei Wiederholung zurück. Unbekannt heißt 409, also „prüfen“.
5. **Stumm wirkt und überdauert einen Neustart.**
   - Jede Person im Raum darf die Assistenz stumm schalten.
   - Aufheben darf nur die Person, für die sie arbeitet („Vera, sprich wieder“);
     überholt durch den Nachtrag 2026-12-28.
   - Solange die Stummschaltung gilt, wird im Raum nichts gelesen.
   - Gespeichert wird sie in `assist.room_mutes` (Migration 0008), nur mit der
     Raumkennung.

## Nicht entschieden (Produktverantwortung)

Nachtrag 18.11.2026: entschieden in [ADR 0018](0018-entwurf-nur-aus-der-beantworteten-mail.md).

**Entwürfe mit Inhalt anderer Mails.** Hat die Person einer Entwurfsstufe
zugestimmt und ist der Kanal vertrauenswürdig, kann ein gesteuerter Planer
einen Antwortentwurf an den Absender einer Mail schreiben. Dieser Entwurf kann
Inhalte anderer Mails enthalten. Was dagegen hält:

- Der Empfänger ist immer der Absender der Mail (SE-24).
- Links und Adressen werden entfernt.
- Der Entwurf wird nie selbst gesendet.
- Ohne Zustimmung bleibt es beim Vorschlag.

Eine strengere Regel würde Entwürfe nach dem Lesen mehrerer Mails praktisch
verhindern, zum Beispiel: nur Inhalt der beantworteten Mail.

## Folgen

- Ein Raum, in den jemand eingeladen wird, verliert sofort den Status als
  Direktraum. Die Assistenz antwortet im Gruppenraum dann nur mit dem neutralen
  Satz, bis wieder ein echter Direktraum besteht.
- Seltene Schreibweisen wie `Hr.Müller` ohne Leerzeichen oder
  `Rechnung.2026.pdf` werden als Hostname entfernt. Lieber zu viel als zu wenig.
- Der Tippanzeiger der Brücke erscheint auch in stummen Räumen; die Brücke kennt
  die Stummschaltung nicht. Nachtrag 18.11.2026: Der Kern beendet die Anzeige
  jetzt über einen signierten Aufruf (`/typing`), wenn ein Ereignis keine
  Antwort im eigenen Raum ergibt.
- Die Merkliste der Brücke gilt je Prozess. Nach einem Neustart wird eine
  Wiederholung als „prüfen“ gemeldet.

## Geprüft

Alle Fälle aus der Prüfung stehen als Tests in:

- `tests/unit/test_core_worker.py`
- `tests/unit/test_matrix_bridge.py`
- `tests/unit/test_content.py`
- `tests/guarantee/test_turn.py`
- `tests/live/test_room_mutes_live.py`

Alle Fälle sind gegen Nachbau geprüft, nicht am lebenden System. Die
Datenbanktabelle ist gegen die Entwicklungsdatenbank geprüft.

## Nachtrag 2026-12-28: Jede Person im Raum darf die Stummschaltung aufheben

Punkt 5 setzt voraus, dass die Assistenz im Raum für eine bestimmte Person
arbeitet. Seit ADR 0060 bedient ein Kern alle Personen und rechnet jede
Nachricht für die Person, die sie geschrieben hat; die Bedingung traf damit auf
jede Person zu, die Antwort nannte aber weiter eine einzelne.

Entschieden: Die Stummschaltung ist ein Schalter des Raums. Jede Person darin
darf sie setzen („Vera, stumm“) und aufheben („Vera, sprich wieder“). Solange
sie gilt, wird im Raum nichts gelesen. Sie hält nicht gegen andere Mitglieder.
Gespeichert wird weiter nur die Raumkennung.

Verworfen:

- Nur die Verwaltung des Raums: Verwaltet nur, wer den Raum angelegt hat, ohne
  Nachfolge; wer stummschaltet, könnte es oft nicht zurücknehmen.
- Nur wer stummgeschaltet hat: Eine Person könnte die Assistenz für den ganzen
  Raum stilllegen, und zur Stummschaltung müsste erstmals eine Person
  gespeichert werden, mit Auskunft und Löschung.

