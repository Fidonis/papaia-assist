# Rechercheprotokoll Name und Marken (OS-07)

Stand 17.11.2026. Teil 1 ist im Repository geprüft. Teil 2 ist vorbereitet, aber
nicht durchgeführt: Er braucht die Produktverantwortung.

## Teil 1: Marken Dritter im Repository

| Prüfung | Befehl / Fundstelle | Ergebnis |
| --- | --- | --- |
| Keine fremden Hinweise, gesperrten Namen oder Ansprüche | `uv run --locked python scripts/check_foreign_marks.py` (läuft in `make lint`) | ohne Befund |
| Keine Bildzeichen | `find src docs -name '*.svg' -o -name '*.png' -o -name '*.ico' -o -name '*.jpg'` | keine Bilddatei im Repository |
| Kanalnamen nur beschreibend | `docs/kanaele/README.md`; Oberflächentexte im Katalog | Namen nennen nur, welcher Kanal angebunden ist (Matrix, Zulip, Nextcloud Talk, Rocket.Chat, Teams); kein Bildzeichen, keine Aussage über Partnerschaft oder Zertifizierung |
| Keine Aussage über Vereinbarkeit mit oder Ersatz für andere Assistenzprodukte | `scripts/check_foreign_marks.py`; Durchsicht README | ohne Befund |

## Teil 2: Name und Marke des Moduls (vor Veröffentlichung)

Der Arbeitstitel ist „papaia Assist“ (AN6). Nach außen heißt das Modul
„Teamassistent der Fidonis AI Plattform“. Die folgende Recherche wurde **nicht
durchgeführt**: Sie ist eine rechtliche Prüfung. Außerdem könnte eine
Registerabfrage fremde Assistenzprodukte zeigen, und die Clean-Room-Regeln
schließen jeden Blick darauf aus.

| Schritt | Quelle | Klassen (Nizza) | Durchgeführt |
| --- | --- | --- | --- |
| Identität und Ähnlichkeit „papaia“, „papaia Assist“ | DPMAregister, EUIPO eSearch, WIPO Global Brand Database | 9, 42 | nein |
| Firmennamen und Domains | Handelsregister, DENIC | – | nein |
| Bewertung der Kollisionsgefahr und Anmeldung | Anwältin oder Anwalt für Markenrecht | – | nein |

Ergebnisse werden hier mit Datum, Abfrage und Fundstelle nachgetragen.
