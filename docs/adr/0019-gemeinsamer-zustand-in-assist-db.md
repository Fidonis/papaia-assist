---
adr: 0019
title: Gemeinsamer Zustand von assist-api und assist-core in assist-db
status: Proposed
date: 2026-11-18
tags:
  - betrieb
  - gedaechtnis
  - transparenz
requirements: [FA-50, FA-51, FA-52, FA-53, FA-54, FA-76, FA-77, AR-10, SE-52, DS-08]
supersedes: null
superseded_by: null
---

# 0019. Gemeinsamer Zustand von assist-api und assist-core in assist-db

## Kontext

Der Rundgang vom 17.11.2026 zeigte, dass Einstellungs- und Transparenzseite
nicht mit dem Chat verbunden waren:

- `assist-api` hielt Einstellungen, Gedächtnis und Transparenzdaten nur im
  Speicher seines Prozesses.
- `assist-core` las die Stufen aus seiner Startkonfiguration und schrieb, was
  es las und tat, nur in sein Protokoll.
- Das Gedächtnis war als Baustein gebaut. Kein Weg im Produkt schrieb oder las
  es.

## Entscheidung

1. **Gemeinsamer Zustand liegt in `assist-db`.** Beide Dienste nutzen denselben
   Port (`app.core.shared.Shared`), jeder mit seiner eigenen Rolle. Die Fassung
   `MemoryShared` hält alles im Prozess und dient Tests und dem Nachbau.
2. **Schlüssel ist die Anmeldeidentität der Person** (Subjekt in Keycloak).
   `assist-core` kennt sie über `ASSIST_PERSON`. Ohne diese Angabe arbeitet der
   Chat wie vorher, nur mit den Startstufen, und teilt nichts. (Seit ADR 0060
   nennt das signierte Ereignis die Person; `ASSIST_PERSON` liest der Kern nicht mehr.)
3. **Einstellungen:** neue Tabelle `assist.person_settings`.
   - Die Seite und die REST-Schnittstelle schreiben sie.
   - Jeder Gesprächsschritt liest sie.
   - Gespeicherte Werte gehen den Werten im Prozess vor.
   - Hat die Person noch nichts gespeichert, gelten die Startstufen des Kerns.
4. **Gelesene Quellen und Aktionen** gehen als Einträge in die Governance-Kette
   (`source.read`, `action.done`). Sie enthalten die Art der Quelle oder Aktion,
   den Tag und den Weg zum Rückgängigmachen, aber keinen Inhalt (SE-52). Die
   Transparenzseite liest sie von dort.
5. **Gedächtnis:**
   - Auf „Vera, merk dir: …“ speichert der Kern im Direktraum einen bestätigten
     Eintrag. Zuvor prüfen ihn die Wortliste und die Modellprüfung (ADR 0010).
     Kann die Modellprüfung nicht laufen, wird nichts gespeichert.
   - Ist der Lernmodus aus oder geht es um eine andere Person, wird nichts
     gespeichert.
   - Im Gruppenraum wird nichts gespeichert. Persönliche Einträge sieht der
     Planer nur im Direktraum (FA-54).
   - „Vergiss das“ löscht den letzten Eintrag aus diesem Gespräch.
   - Auf der Transparenzseite sieht die Person ihre Einträge und kann sie
     löschen.
6. **Löschen über eine Datenbankfunktion** (`assist.memory_forget`). Sie
   arbeitet nur auf Zeilen der Person, die in `assist.principal` gesetzt ist,
   und schreibt das Löschprotokoll. Ein direktes `UPDATE` scheitert an der
   Zeilenregel, weil der gelöschte Eintrag die Regel danach nicht mehr erfüllt.
7. Auskunft und Export (DS-08) erfassen `person_settings` von selbst über die
   Spalte `person`.

## Verworfene Alternativen

- **REST-Aufrufe von `assist-core` an `assist-api`:** Das ergäbe eine zweite
  Vertrauensstrecke zwischen den Diensten. Die Rollen der Datenbank trennen die
  Rechte schon.
- **Einstellungen in die Startkonfiguration des Kerns schreiben:** Dann gäbe es
  eine zweite Quelle der Wahrheit, und Änderungen auf der Seite wirkten erst
  nach einem Neustart.
- **Lernen ohne ausdrückliche Bitte (Modus „still“):** Für FA-51 reicht der
  ausdrückliche Weg. Abgeleitete Einträge brauchen eine eigene Prüfung auf
  Fremdinhalt im Verlauf; sie bleiben offen.

## Folgen

- Der Vorschlag `papaia` 0001 braucht für `assist-api` die Verbindung zur
  Datenbank und die Abhängigkeit von `assist-migrate` (Nachtrag dort).
- Fällt die Datenbank aus, scheitert ein Gesprächsschritt, statt ohne Journal
  weiterzuarbeiten.
- Unternehmensprofil und Auftrag sind weiterhin nicht im Gesprächsschritt. Dafür
  müssen ihre Freigaben in `assist-db` liegen; das bleibt offen.

## Geprüft

- `tests/live/test_shared_state_live.py`: beide Rollen gegen die
  Entwicklungsdatenbank, Zeilensichtbarkeit beim Lesen und Löschen.
- `tests/unit/test_core_worker.py`: Stufen von der Seite, gelesene Quellen,
  Merken, Sperren, Gruppenraum und „vergiss das“.
- `tests/api/test_shared_pages.py`: Einstellungen, Transparenzseite und Löschen
  auf der Seite.
- Migration 0009 mit Schritt zurück: hin, zurück und wieder hin gegen die
  Entwicklungsdatenbank.
