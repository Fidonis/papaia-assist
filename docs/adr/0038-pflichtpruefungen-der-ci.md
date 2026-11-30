---
adr: 0038
title: Pflichtprüfungen der CI mit den Prüfungen des Kits
status: Proposed
date: 2026-11-21
tags:
  - betrieb
  - sicherheit
requirements: [OP-10, OS-06]
supersedes: null
superseded_by: null
---

# 0038. Pflichtprüfungen der CI mit den Prüfungen des Kits

## Kontext

Die CI des Repos prüfte Wortwahl, Lizenzen nach der eigenen Erlaubnisliste,
Linter und Tests. Die Plattform verlangt je Modul-Repo zusätzlich die
Lizenzprüfung nach der gemeinsamen Richtlinie des Kits, die Suche nach
Geheimnissen über die ganze Historie, die Prüfung auf bekannte Schwachstellen,
die statische Konformitätssuite des Kits und die Prüfung des PR-Titels. Der
Auftrag `dev-smoke` brauchte einen laufenden Entwicklungsstapel; ohne ihn
scheiterte er an der Umgebung, nicht am Code.

## Entscheidung

1. **Kit als Entwicklungswerkzeug.** `papaia-kit` 0.1.0 liegt als Wheel unter
   `vendor/papaia-kit/0.1.0/`, mit SHA-256 in `kit.lock` und `uv.lock`, in der
   Gruppe `dev`. Das Image enthält es nicht. Die Obergrenze des Kits für
   `cryptography` wird mit der eigenen Untergrenze überschrieben, damit die
   Laufzeit die gesperrte Version behält; das Kit nutzt hier nur Prüfungen,
   die `cryptography` nicht brauchen.
2. **Pflichtaufträge.** `lint`, `test`, `licenses`, `static`, `secrets`,
   `vulnerabilities`, `commits` (mit PR-Titel), `shellcheck`, `hadolint`. Jeder
   Auftrag ruft ein Make-Ziel, das lokal gleich läuft; `make ci` führt alle aus.
3. **Lizenzen.** `make check-license-policy` prüft jede Abhängigkeit aus
   `uv.lock` gegen die Richtlinie des Kits. `certifi` (MPL-2.0, Zertifikatsliste
   als unveränderte Datendatei) läuft als Ausnahme in `license-exceptions.toml`
   mit Ablaufdatum; uneindeutige Metadaten stehen dort als `[[verified]]` mit
   Quelle. Die bisherige Erlaubnisliste bleibt für die Spikes.
4. **Geheimnisse.** `make secrets` durchsucht die ganze Historie von `HEAD` mit
   gitleaks (Image mit Digest, ohne Netz). Der Lauf scheitert, wenn der Klon
   flach ist oder gitleaks weniger Commits gelesen hat als erwartet. Erwartet
   sind die Commits ohne Merge, deren Patch mindestens eine Textzeile hinzufügt
   (so zählt gitleaks; Merge-, leere, reine Umbenennungs- und Binär-Commits
   zählen nicht). Bekannte
   Entwicklungs- und Testwerte stehen einzeln mit Fingerabdruck und Grund in
   `.gitleaksignore`; jeder neue Fund scheitert.
5. **Schwachstellen.** `make vulns` prüft `uv.lock` und die Laufzeitsperre des
   Images `docker/assist/requirements.txt` mit osv-scanner (Image mit Digest).
6. **Statische Suite.** `make check-static` prüft `src/` mit der Suite des Kits;
   Ausnahmen nur je Stelle in `static-exceptions.toml`, mit Eingabequelle,
   Grund, Ablauf und ausstehender Gegenzeichnung.
7. **Wortprüfung.** `make check-words` lässt die Wortprüfung des Kits über die
   Seitentexte laufen; bekannte Funde stehen in `i18n/words-known.yaml`
   (ADR 0045).
8. **Lebendtests.** `dev-smoke` und `test-live` laufen nur im eigenen Workflow
   `live.yml` (manuell) und in den gemeinsamen Tests der Plattform, nicht in der
   Pflicht-CI. Ergänzung 2026-11: Der Job `roundtrip` in `live.yml`
   (`make test-roundtrip`) installiert die Datenbank des Add-ons mit Daten,
   sichert jedes Volume mit `backup: include`, stellt auf einem leeren Host wieder
   her und führt `assist-migrate` (zweimal), `assist-erasure-replay restore` und
   `assist-post-restore` aus. Er läuft bei jedem Push, Pull Request und
   Eintrag der Merge-Queue auf `main` und `releases/**` und kann so als
   Pflichtprüfung gesetzt werden (ASS-41).
9. **Runner (Ergänzung 2026-11).** Jeder Job läuft auf einem von GitHub
   gehosteten Runner (`ubuntu-latest`), auch für Pull Requests aus einem Fork,
   dort ohne Geheimnis. `pull_request_target` und `workflow_run` sind
   ausgeschlossen. `tests/repo/test_ci_runner_guard.py` prüft beides. Die Freigabe von
   Fork-Workflows und die Zweigregeln stellt der Eigentümer des Repositorys ein.

## Folgen

- **Positiv**: Ein grüner Lauf zeigt alle Prüfungen der Plattform; lokal und in
  der CI laufen dieselben Befehle.
- **Negativ**: Ein neues Kit verlangt ein neues Wheel, `kit.lock` und
  `uv lock`. Die Ausnahmen laufen am 2027-05-20 ab und brauchen bis zur
  gemeinsamen Abnahme die Gegenzeichnung.

## Verworfene Alternativen

- **Kit als Laufzeitabhängigkeit und `exchange_scope()`** — ändert das Image
  und das Verhalten der Token-Tausche; gehört in die Modularbeit.
- **Lebendtests in der Pflicht-CI** — scheitern ohne Stapel an der Umgebung.

## Rangfolge (Heft 7)

Nachvollziehbarkeit und Verlässlichkeit: jede Prüfung ist wiederholbar und
gepinnt; Ausnahmen sind einzeln begründet und laufen ab.

## Verweise

- OP-10, OS-06; ADR 0002 (feste Bezeichner).
