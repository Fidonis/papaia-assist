---
adr: 0050
title: Schemaschritt in einer Transaktion unter Sperre, Sicherung nach Vertrag 13
status: Proposed
date: 2026-11-23
tags:
  - betrieb
requirements: [OP-05, OP-06]
supersedes: null
superseded_by: null
---

# 0050. Schemaschritt in einer Transaktion unter Sperre, Sicherung nach Vertrag 13

## Kontext

Assistant muss ohne Handarbeit installiert, aktualisiert, gesichert und
wiederhergestellt werden (ASS-41, F-ASS-37). Die Festlegung für Moduldatenbanken
(BE-12) verlangt: Migration beim Start, in **einer** Transaktion, Sperre gegen
Doppelstart, zweiter Start ändert nichts; scheitert sie, startet der Dienst
nicht, nennt den Grund, und die Datenbank bleibt im Zustand vor der Migration.

Bisher lief jede Migration in einer eigenen Transaktion und ohne Sperre. Ein
Fehler in der zweiten von drei neuen Migrationen ließ die Datenbank zwischen
zwei Ständen stehen; zwei gleichzeitige Läufe konnten dieselbe Migration
zweimal beginnen. Eine Datenbank einer neueren Version lief stillschweigend
weiter.

Die Sicherung des Kerns (`papaia-ctl backup`) liest seit Vertragsgeneration 13
die Liste `volumes[]` auf oberster Ebene des Manifests. Assistant hatte die
Liste nur am Eintrag `assist.me`, wo das Prüfwerkzeug des Kits sie erwartet,
der Kern sie aber nicht liest.

## Entscheidung

1. **Eine Transaktion.** `assist-migrate` nimmt die Sperre
   `pg_advisory_xact_lock` (fester Schlüssel des Moduls), liest den Stand aus
   `public.assist_migrations` und spielt alle fehlenden Migrationen in derselben
   Transaktion ein. Ein zweiter gleichzeitiger Lauf wartet auf die Sperre und
   findet danach nichts zu tun. Der Schritt zurück (`downgrade`) nimmt dieselbe
   Sperre und läuft ebenfalls in einer Transaktion.
2. **Ablehnung vor jeder Änderung.** Kennt die Datenbank Migrationen, die diese
   Version nicht kennt, endet der Schritt vor jeder Änderung mit dem Grund. Eine
   fehlschlagende Migration rollt den ganzen Lauf zurück. In beiden Fällen endet
   `assist-migrate` mit Status ungleich 0 und einer Zeile `assist-migrate: …`;
   die Dienste warten auf den erfolgreichen Abschluss und starten nicht.
3. **Migrationen ohne eigene Transaktionssteuerung.** Kein `BEGIN`/`COMMIT` auf
   oberster Ebene, kein `CONCURRENTLY`, kein `VACUUM`, kein `ADD VALUE` an
   Aufzählungstypen; ein Repo-Test prüft das für jede Migration.
4. **Passwörter der Dienstrollen bei jedem Lauf.** Der Schritt setzt die
   Passwörter der Dienstrollen aus der Umgebung bei jedem Lauf. Damit ist der
   Tausch dieser Passwörter ein Eintrag in der `.env` und ein `addon start`.
5. **Sicherung nach Vertrag 13.** Das Manifest erklärt `volumes[]` auf oberster
   Ebene mit Grund: `assist-db-data` wird gesichert, `assist-delegation-key`
   nie. Dieselbe Wahl steht weiter am Eintrag `assist.me` für das Kit. Das
   Manifest verlangt `addon_api: [13]`.
6. **Reihenfolge nach Flow.** `requires.addons` nennt `papaia-flow` als
   optional. Der Kern startet und aktualisiert Assistant damit nach Flow, ohne
   Flow vorauszusetzen. Me ist ein Profil des Kerns und kommt immer vor den
   Add-ons.
7. **Betriebshandbuch.** `docs/operations.md` beschreibt Installation, Update,
   Sicherung, Wiederherstellung, Not-Aus und Schlüsseltausch auf Deutsch.

## Folgen

- **Positiv**: Ein Update hinterlässt nie einen Zwischenstand; ein Doppelstart
  ist harmlos; ein Rückweg auf eine ältere Version stoppt sichtbar, statt mit
  einem neueren Schema weiterzulaufen. Die Sicherung des Kerns kennt die Volumes
  des Moduls.
- **Negativ**: Eine sehr lange Migration hält die Sperre für ihre ganze Dauer;
  bei den heutigen Tabellengrößen unkritisch. Ein Kern unter Generation 13 lehnt
  das Add-on ab (Mindestkern 1.10.0, der 13 bedient).

## Verworfene Alternativen

- **Eine Transaktion je Migration (bisher)** — lässt bei einem Fehler einen
  Zwischenstand zurück, widerspricht BE-12.
- **Sperrtabelle statt Advisory Lock** — braucht eine Aufräumregel nach einem
  Absturz; die Transaktionssperre endet mit der Verbindung.
- **`requires.addons` mit Flow als Pflicht** — Assistant soll ohne Flow laufen
  (ASS-41-A1, Erinnerungen ohne Flow).

## Rangfolge (Heft 7)

Verlässlichkeit, dann Nachvollziehbarkeit (Grund in einer Zeile).

## Verweise

- ASS-41, F-ASS-37, BE-11, BE-12, BE-14
- ADR 0015 (Betrieb und Härtung), ADR 0041 (Fälligkeitsdienst)
- `tests/unit/test_migrate_step.py`, `tests/guarantee/test_upgrade_canaries_live.py`
