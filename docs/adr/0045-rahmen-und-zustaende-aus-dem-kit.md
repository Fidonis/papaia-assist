---
adr: 0045
title: Rahmen, Begriffe und Zustände der Seiten aus dem Kit
status: Proposed
date: 2026-11-22
tags:
  - oberflaeche
  - sicherheit
requirements: [AR-18, AR-15, NF-11, SE-56]
supersedes: null
superseded_by: null
---

# 0045. Rahmen, Begriffe und Zustände der Seiten aus dem Kit

## Kontext

Die Seiten des Assistant hatten einen eigenen Rahmen: Seitenleiste, Wortmarke,
Themenumschalter, Tailwind- und DaisyUI-Stylesheet, htmx und Alpine.js. Die
Liste der anderen Module kam aus der Variablen `ASSIST_SUITE`. Fehler im
Gesprächsfenster waren freie Sätze, ein ausbleibendes Modell ließ die
Wartemarke stehen. Die Plattform verlangt (ASS-44, ASS-46, PLT-24, PLT-25,
PLT-76): denselben Rahmen wie Manager und Mein Bereich, die Modulliste aus dem
Katalog der Plattform, die Begriffe des Glossars und die Bedienmuster des Kits
für Lade-, Leer- und Fehlerzustände.

## Entscheidung

1. **Kit zur Laufzeit.** `papaia-kit` (seit ASSIST-052 die erste Veröffentlichung 0.1.0 unter MIT,
   zuvor ab ASSIST-033 der interne Stand 0.2.2) ist eine
   Abhängigkeit des Images (`[project].dependencies`), nicht mehr nur der
   Entwicklung; das ersetzt Entscheidung 1 von ADR 0038. Das Wheel liegt unter
   `vendor/papaia-kit/<Version>/` mit SHA-256 in `kit.lock`, `uv.lock` und
   `docker/assist/requirements.txt`; das Image installiert es mit Hash und
   trägt die Kit-Version im Label `de.fidonis.platform-kit`.
2. **Rahmen.** Jede Seite ist der Inhalt von `main` im Makro `shell` des Kits.
   `app.shell` baut die Eingabe `papaia.shell-input/1` (Person, Sprache,
   Erscheinungsbild, Navigation) und lässt sie von `parse_shell_input()` prüfen.
   Die Modulliste und die Verweise nach Mein Bereich kommen aus
   `platform/services.json` (`ASSIST_PLATFORM_CATALOG`, nur lesend
   eingebunden). Ohne lesbaren Katalog zeigt der Rahmen das Modul allein, nie
   einen halben Katalog. Der Name des Moduls kommt aus dem Glossar. Die
   Navigation ist Anzeige; jede Route prüft die Rollen bei jeder Anfrage.
3. **Wege des Rahmens.** `/_kit/<Version>/…` liefert Stylesheet, Skript,
   Symbole und Schriften aus dem installierten Kit, nur der eigenen Version und
   nur bekannte Dateiarten. `POST /_kit/sidebar`, `/_kit/appearance` und
   `/_kit/language` nehmen genau das Formular-Token und einen bekannten Wert,
   setzen das Cookie des Rahmens, schreiben eine Zeile `papaia.audit/1` ohne
   den Wert und leiten nur auf eigene Seiten zurück. `POST /auth/logout`
   verlangt das Token und führt zur Abmeldung. Alle Wege liegen hinter der
   Anmeldung (SE-56).
4. **Eigener Anteil.** Das Modul liefert nur `static/assist.css` (Anordnung,
   ausschließlich mit den Variablen des Kits, keine eigenen) und
   `static/chat.js` (Neuzeichnen des Gesprächs, Beispielsätze, abgelaufene
   Sitzung). Tailwind, DaisyUI, htmx, Alpine.js, die eigenen Schriften und
   ihr Bauweg entfallen; `ASSIST_SUITE` entfällt.
5. **Zustände im Gespräch.** Erste Nutzung: bis zu fünf Beispielsätze, ein
   Klick setzt den Satz ins Feld (Muster 6). Warten: Muster 7 mit der zweiten
   Stufe nach 10 s; nach 30 s endet das Warten mit einer Meldung. Fehler:
   Muster 8 mit drei Teilen in fester Reihenfolge. Die Texte des Moduls stehen
   in `src/app/messages/codes.<Sprache>.yaml` im Schema des Kits
   (`check_code_text`); Codes des Kits nehmen dessen Texte. Eine Zeile des
   Gesprächs hält nur Code und Korrelationskennung (Migration 0022), der Text
   entsteht beim Anzeigen in der Sprache der Person. Der Kern gibt den Code
   eines Modellfehlers in der Sendeanfrage mit (`data.code`); andere Kanäle
   senden weiter den Text.
6. **Begriffe.** `scripts/export_texts.py` schreibt die Texte nach
   `i18n/export/<Sprache>.json`, `i18n/glossary-map.yaml` ordnet die
   Pflichtstellen zu. `make check-words` lässt die Wortprüfung des Kits laufen;
   bekannte Funde stehen je Gruppe mit Grund und Ticket in
   `i18n/words-known.yaml`. Ein neuer Fund und ein verschwundener gelisteter
   Fund lassen die Prüfung scheitern.

## Folgen

- **Positiv**: Gleicher Rahmen und gleiche Zustände wie in den anderen Modulen;
  keine fremde Oberflächenbibliothek mehr im Image; die Liste der bekannten
  Wortfunde kann nur schrumpfen.
- **Negativ**: Ein neues Kit verlangt ein neues Wheel, `kit.lock`, `uv lock`
  und die Laufzeitsperre des Images. Die Fälle 3 bis 8 von F-ASS-06 brauchen
  Platzhalter, die das Schema des Kits nicht kennt; das Modul prüft sie selbst
  (Nachtrag unten, Prüfliste `tests/acceptance/messages_checklist.yaml`).

## Verworfene Alternativen

- **Eigenen Rahmen nachbauen** — weicht bei jeder Kit-Version ab und
  verletzt PLT-24-A2.
- **Fehlertext statt Code in der Zeile speichern** — fixiert die Sprache zum
  Zeitpunkt des Fehlers und erlaubt freie Texte am Schema vorbei.
- **Kit-Dateien in `src/app/static` kopieren** — zweite Quelle mit eigener
  Version; der Weg `/_kit/<Version>` liefert genau das installierte Kit.

## Nachtrag: Kit 0.2.2 und Gestaltungsprüfung

Mit Kit 0.2.2 kommen die Gestaltungsschicht (Grundschicht, Karten, Kacheln,
Listen, Zustände, Makros) und der zugängliche Name der Marke, der mit ihrem
sichtbaren Text beginnt (`contract/shell/shell.md` Abschnitt 4). Die
Jinja2-Umgebung ruft `papaia_kit.ui.extend_environment` auf; `/_kit/specimen`
zeigt den Referenzinhalt des Kits im Rahmen. `ui/pages.yaml` führt die Seiten;
`make design` (CI-Job `design`) prüft sie mit `pk-conform --design` aus dem
mitgelieferten npm-Paket des Kits (`vendor/papaia-kit/js/`, `kit-js.lock`),
ohne Geheimnis und ohne Checkout des Kits. Bekannte Gestaltungsfunde stehen bis
zum Neubau der Seiten in `ui/design-known.yaml`.

## Rangfolge (Heft 7)

Sicherheit vor Bedienbarkeit: die Navigation gewährt nichts, die Wege des
Rahmens nehmen nur bekannte Werte mit Token; danach Einheitlichkeit über die
Module.

## Nachtrag: die Fälle 3 bis 8 von F-ASS-06 (ASS-46-A3)

Alle zehn Fälle haben eine eigene Meldung; die Prüfliste
`tests/acceptance/messages_checklist.yaml` kennt nur noch den Status `done`
mit Code, ein offener Fall lässt `tests/api/test_shell_states.py` scheitern.

- **Codes.** `ASSIST-INTEGRATION-STOPPED` (Anbindung angehalten, durch Not-Aus
  gestoppt oder nicht erreichbar), `ASSIST-INTEGRATION-NOT-RELEASED`,
  `ASSIST-DELEGATION-EXPIRED`, `ASSIST-MAIL-NOT-SET-UP`,
  `ASSIST-REMINDER-LIMIT-REACHED`, `ASSIST-MEMORY-TOPIC-BLOCKED`.
- **Werte.** Das Schema des Kits kennt nur `{contact}` und `{role}`. Das Modul
  hat drei eigene Platzhalter (`app.states.VALUES`): `{integration}` (Titel der
  Anbindung aus dem Katalog), `{topic}` (Thema der festen Liste gesperrter
  Themen) und `{n}` (eingestellte Höchstzahl offener Erinnerungen). Der Satzbau
  wird mit Stellvertretern im Schema des Kits geprüft, beide Sprachen müssen
  dieselben Platzhalter nehmen. Die Werte kommen nur vom Server, nie aus dem
  Text des Modells: der Kern gibt sie in der Sendeanfrage mit (`data.params`),
  assist-api prüft Namen und Form gegen den Code und lehnt sonst mit
  `ASSIST-CHANNEL-PARAMS` ab. Die Zeile hält Code, Korrelationskennung und
  Werte; ohne passenden Wert wird nichts angezeigt. Im Fenster werden die Werte
  wie jeder Text maskiert.
- **Nächster Schritt.** Ein Code kann eine Schaltfläche nennen (`actions`):
  Beschriftung und Ziel aus der geschlossenen Liste `grant` (Seite
  `/delegation`), `me:reminders`, `me:notifications` (Ziele von Mein Bereich
  aus dem Katalog). Fehlt das Ziel, bleibt der Satz der einzige nächste
  Schritt.
- **Wo die Fälle entstehen.** Der Zug merkt sich die erste Ablehnung einer
  Anbindung des Katalogs als gestoppt oder nicht freigeschaltet; der Planer
  hört sie weiter als Code (FA-11), die Person bekommt die Meldung danach im
  direkten Raum. Eine fehlende, abgelaufene oder entzogene Vollmacht führt zur
  Karte der Freigabe (ASS-29-A5), die das Fenster als Meldung zeigt. Ein
  gesperrtes Thema beim Merken trägt den Code und das Thema. assist-api zeigt
  die Höchstzahl offener Erinnerungen statt einer Karte und beim Speichern, und
  nach dem Speichern einer Erinnerung den Hinweis, wenn Mail als Kanal gewählt,
  aber kein Mail-Ausgang eingerichtet ist (die Zustellung bleibt im Chat,
  ASS-16-A6).

## Verweise

- AR-18, AR-15, NF-11, SE-56; ADR 0020 (Gesprächsfenster), ADR 0034 (Not-Aus
  über Hinweisen), ADR 0038 (Entscheidung 1 ersetzt).
