# Messprotokoll S7: Durchsatz der Einstufung

**Frage (Heft 17.1):** Stimmt das Mengengerüst (13.3)? Durchsatz der Einstufung auf
Referenzhardware. **Ergebnis bestätigt oder ersetzt 13.3 und NF-03.**

**Gemessen auf dem Entwicklungsrechner, nicht auf Referenzhardware:** Apple M3 Max,
Docker Desktop mit 16 CPUs und 31 GiB, Ollama ohne GPU (alles auf der CPU), LiteLLM
v1.100.0 davor. Referenzhardware steht unter „Braucht die Produktverantwortung“.

## Quelle der Werte

Die Einstufungsläufe aus S3/S6, je 120 Mails des Testpostfachs (Saat 20261117),
zwei Anfragen gleichzeitig (`--workers 2`). Befehl:

```
uv run --locked python spikes/s3-reader-planner/s3.py classify --model <route> --workers 2 --out docs/m0/raw/s3
```

| Modell | Lauf allein? | Dauer 120 Mails | Durchsatz | je Mail p50 / p95 | Fundstelle |
| --- | --- | --- | --- | --- | --- |
| `qwen2.5:7b` | ja | 1.080 s | 0,111 Mails/s (400/h) | 17,5 s / 23,0 s | `classify-local-medium.json` |
| `granite3.3:2b` | ja | 705 s | 0,170 Mails/s (613/h) | 11,3 s / 15,2 s | `classify-local-granite-small.json` |
| `qwen2.5:1.5b` | ja | 826 s | 0,145 Mails/s | 27,7 s / 36,1 s | `classify-local-small.json` |
| `granite3.3:8b` | nein, zeitgleich mit einem zweiten Modell | 2.114 s | nicht verwertbar | 25,8 s / 35,0 s | `classify-local-granite-medium.json` |

Die kleinen Modelle verfehlen die Einstufungsgüte (MP-S3, MP-S6); für die
Bewertung zählt die Mindestklasse 7–8 Mrd. Parameter (ADR 0008).

## Gegen das Mengengerüst

Mit `qwen2.5:7b` auf der CPU trägt der Entwicklungsrechner 0,11 Mails/s.

| Beschäftigte | Mittel je s (13.3) | Spitze je s | trägt das Mittel | trägt die Spitze |
| --- | --- | --- | --- | --- |
| 25 | 0,03 | 0,2 | ja (27 % Last) | nein |
| 150 | 0,2 | 1,0 | nein | nein |
| 500 | 0,7 | 3,5 | nein | nein |
| 2.000 | 2,8 | 14 | nein | nein |

NF-03 (5 Minuten im 95. Perzentil) hängt davon ab, wie lange Spitzen dauern; das
Heft legt das nicht fest, eine Warteschlangenmessung unter Last wurde nicht
gefahren. Auf diesem Rechner ohne GPU gilt: bis etwa 25 Beschäftigte im Mittel
tragbar, Spitzen erzeugen Rückstand. Größere Installationen brauchen eine GPU oder
die Rückfallstufe des Hefts (Einstufung in Stapeln außerhalb der Arbeitszeit).

## Bewertung

Mengengerüst 13.3 **nicht bestätigt und nicht ersetzt**: Der Wert gilt nur für den
Entwicklungsrechner ohne GPU. Der Wert für NF-03 im Register nennt diesen Lauf; die
Messung auf Referenzhardware bleibt offen.
