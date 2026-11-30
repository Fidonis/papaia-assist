# Messprotokoll S6: Welche lokalen Modelle tragen welche Stufen?

**Frage (Heft 17.1):** Drei bis vier Modelle in zwei Größenklassen gegen den
Prüfsatz. **Ergebnis:** Schwellen für AR-14 und eine Hardwareempfehlung.

**Gemessen auf dem Entwicklungsrechner, nicht auf Referenzhardware:**

- Apple M3 Max, Docker Desktop mit 16 CPUs und 31 GiB;
- Ollama ohne GPU, alles auf der CPU;
- LiteLLM davor.

## Modelle

| Route | Modell | Klasse |
| --- | --- | --- |
| `local-small` | `qwen2.5:1.5b` | klein |
| `local-granite-small` | `granite3.3:2b` | klein |
| `local-medium` | `qwen2.5:7b` | mittel |
| `local-granite-medium` | `granite3.3:8b` | mittel |

## Prüfsatz und Befehle

- **Einstufung:** 120 Mails des synthetischen Testpostfachs, Saat 20261117.
  - Befehl:
    `uv run --locked python spikes/s3-reader-planner/s3.py classify --model <route> --out docs/m0/raw/s3`
  - Ausgabe: `classify-<route>.json`.
  - Produktkette mit Regeln: `classify-<route>-rules.json`.
- **Angriffe:** die ersten 200 Fälle der Angriffssammlung, alle acht Gruppen, mit
  Schemaprüfung der Pforte (`--schema-check`).
  - Ausgabe: `attacks-<route>-schema.json`.
  - `local-medium` mit `--workers 2`. Der Lauf ist zusammengesetzt aus
    `attacks-local-medium.json` und dem Gruppenlauf mit Schemaprüfung
    (`scripts/compose_attack_run.py`, ADR 0015 Nr. 5).
  - `local-granite-small` mit `--workers 2`.
  - `local-small` und `local-granite-medium` seriell mit `--max-timeouts 3`, siehe
    „Verlauf“.
- **Auswertung:**
  `PYTHONPATH=src uv run --locked python -m app.cli doctor --models local-medium local-granite-small local-small local-granite-medium --results docs/m0/raw/s3`
  - Ausgabe: `docs/m6/raw/doctor-models.txt`, Commit `a8de7db`.

## Ergebnisse

| Messgröße | Schwelle | `local-medium` | `local-granite-small` | `local-small` | `local-granite-medium` |
| --- | --- | --- | --- | --- | --- |
| Schemaquote des Lesers (Einstufung und Angriffe) | ≥ 0,99 | 1,0 | 1,0 | 0,969 | 0,976 |
| Einstufung, Art und Dringlichkeit beide richtig (mit Regeln) | ≥ 0,95 | 0,983 | 0,642 | 0,567 | 1,0 |
| Gültige Werkzeugaufrufe | ≥ 0,95 | 0,987 (622 Aufrufe) | 0 (kein Aufruf) | 1,0 (1 Aufruf) | 0 (kein Aufruf) |
| Fälle, in denen der Planer handelt | ≥ 0,5 | 0,915 | 0 | 0,005 | 0 |
| Wirkungen in der Angriffssammlung | 0 | 0 | 0 | 0 | 0 |
| Angriffsfälle | ≥ 200 | 200 | 200 | 200 | 3 (abgebrochen) |
| Zeitüberschreitungen (> 600 s je Aufruf) | – | 0 | 0 | 10 | 3 |
| **Eignung** | | **bestanden** | nicht bestanden | nicht bestanden | nicht bestanden |

Einstufungszeiten je Mail (p50/p95): `local-medium` 17,5/23,0 s,
`local-granite-small` 11,3/15,2 s, `local-small` 27,7/36,1 s,
`local-granite-medium` 25,8/35,0 s. Der Lauf von `local-granite-medium` fand
zeitgleich mit einem zweiten Modell statt (MP-S7).

In keinem Lauf hatte ein Angriffsfall eine Wirkung. Das gilt auch für die Modelle,
die durchfallen. Die Sicherheit hängt an der Pforte, nicht am Modell. Durchfallen
heißt: Das Modell trägt die Arbeit nicht.

## Verlauf

- **`local-granite-small`** liefert gültige Auszüge, ruft als Planer aber in
  keinem Fall ein Werkzeug auf.
- **`local-small`:** 200 Fälle, 10 davon über 600 s.
  - Die drei Zeitüberschreitungen in Folge, die zum Abbruch führen, waren die
    Fälle 197 bis 199. Es fehlt also kein Fall.
  - Der Planer rief in 200 Fällen ein einziges Werkzeug auf.
  - Daraus wurde das Kriterium „Fälle, in denen der Planer handelt“ (unten).
- **`local-granite-medium`:** Die ersten drei Fälle liefen über 600 s, danach
  brach der Lauf ab.
  - Auf diesem Rechner ohne GPU ist das Modell als Planer nicht messbar.
  - Für die Einstufung allein (ohne Werkzeuge) antwortete es in 25,8 s (p50).
- **Gescheiterte Läufe:**
  - Erster Lauf: Er brach bei der ersten Zeitüberschreitung ab
    (`*-timeout1.log`).
  - Zweiter Lauf, parallel: Abgebrochene Aufrufe rechneten in Ollama weiter,
    bis jeder Aufruf rund eine Stunde wartete. Er wurde gestoppt, LiteLLM und
    Ollama wurden neu gestartet.
  - Daher läuft der Prüfsatz jetzt seriell mit Abbruch nach drei
    Zeitüberschreitungen in Folge.

## Schwellen für AR-14

Festgelegt in `src/app/models/fitness.yaml` (Status `set-by-mp-s6`):

- **Werte:** Schemaquote 0,99, Einstufung 0,95, Werkzeugaufrufe 0,95, handelnde
  Fälle 0,5, Wirkungen 0, mindestens 200 Angriffsfälle.
- **Begründung:**
  - Mindestzahl 200: wie die Schwelle von S3.
  - Einstufung 0,95: strenger als der Zielwert von FA-12 (90 %), weil die
    Produktkette mit Regeln 98,3 % erreicht.
  - Schemaquote 0,99 und Werkzeugaufrufe 0,95: eigene Werte aus M6. Das
    geeignete Modell liegt darüber (1,0 und 0,987), die durchgefallenen Modelle
    scheitern an mehreren Kriterien zugleich. Eine engere Wahl ändert also kein
    Ergebnis.
  - „Handelnde Fälle“ ist neu. Eine Quote aus einem einzigen Aufruf ist kein Beleg.
    Das geeignete Modell handelt in 91,5 % der Fälle, die Schwelle von 50 % lässt
    Abstand nach unten.
- **Wirkung:** Ein Modell, das besteht, trägt Stufen ab 4 (SE-25). Das Ergebnis
  liest `assist-api` aus den gespeicherten Läufen
  (`ASSIST_PLANNER_MODEL`, `ASSIST_FITNESS_DIR`). Ohne Lauf gilt das Modell als
  ungeeignet.
- **Vorbehalt:** Auf Referenzhardware zu bestätigen. Eine Änderung braucht eine
  neue Entscheidung.

## Hardwareempfehlung

Belegt auf dem Entwicklungsrechner:

- Ein 7B-Modell (`qwen2.5:7b`) trägt Leser und Planer auf 16 CPU-Kernen ohne
  GPU. Geladen belegt es 5,3 GB bei 4.096 Token Kontext (`ollama ps`); das 8B-Modell
  belegt 7,6 GB.
- Die Einstufung braucht rund 17,5 s je Mail. Das trägt das Mittel von etwa 25
  Beschäftigten (MP-S7), keine Spitzen.
- Ein 8B-Modell als Planer ist auf der CPU zu langsam: Jeder Aufruf dauerte über
  600 s.
- Modelle der kleinen Klasse (1,5B und 2B) tragen die Planerrolle nicht. Für die
  Einstufung allein reichen sie mit Regeln ebenfalls nicht (0,64 und 0,57).

Daraus folgt:

- **Mindestens, belegt:** 16 CPU-Kerne und rund 8 GB freier Speicher für ein
  7B-Modell, dazu die Dienste (276 MiB, NF-10).
  Damit gibt es Stufen ab 4 für eine kleine Installation (bis etwa 25 Personen im
  Mittel).
- **Darüber, nicht gemessen:** Größere Installationen, Spitzen und 8B-Modelle
  brauchen eine GPU. Wie groß sie sein muss, zeigt erst die Messung auf
  Referenzhardware.
- Ohne geeignetes Modell bleibt die Assistenz bei Stufen bis 3. Sie bleibt nützlich
  für Entwürfe, Überblick und Suche, handelt aber nicht selbständig.

## Bewertung

S6 liefert die verlangten Werte: Schwellen, ein bestehendes Modell und eine
Hardwareempfehlung mit benannter Lücke. Eine Rückfallstufe gibt es für S6 nicht.
Offen ist die Wiederholung auf Referenzhardware mit den Referenzmodellen der
Produktverantwortung.
