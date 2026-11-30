# S2: Reicht der Eingang von Flow für Gespräche?

## Frage

Können Gesprächsereignisse der Kanäle über den Eingang von papaia Flow laufen,
ohne mehr als 300 ms zusätzliche Latenz im 95. Perzentil (AR-02)?

## Aufbau

Ein Durchstich verlangt einen laufenden Flow-Eingang (`flow-ingress`), eine
Subskription, die je Nachricht einen Lauf startet, und einen Aktions-Aufruf
an `assist-api`. Dafür gibt es heute keine lauffähige Umgebung, die sich ohne
Schreiben in ein anderes Repo starten lässt:

- Im Kern (`papaia`) gibt es auf keinem Branch ein Profil `flow`.
- Die Entwicklungsumgebung von Flow schreibt ihre Werte und Zertifikate in das
  Flow-Repo (`deploy/compose/dev/`); das verbietet die Schreibgrenze.
- Eine lokale Kopie des gesamten Flow-Codes unter `spikes/` wäre möglich, misst
  aber eine Momentaufnahme eines Moduls in Entwicklung, nicht den Eingang, den
  der Assistent bekäme.

## Vorhandene Messwerte (aus Flow, nicht von uns gemessen)

| Teilstrecke | p95 | Fundstelle |
| --- | --- | --- |
| Bestätigung einer Zustellung am Eingang (1.000 nacheinander) | 0,018–0,024 s | papaia-flow `docs/m0/MP-f.md`, Zeile 80 |
| Auslöser bis Laufstart mit `LISTEN` | 0,005 s | papaia-flow `docs/m0/MP-a.md`, Zeile 70 |
| Auslöser bis Laufstart ohne `LISTEN` | 0,97 s | ebenda |

Nicht gemessen ist die Strecke Laufstart → Worker → Aktions-Aufruf an
`assist-api` und zurück. Die Summe der gemessenen Teile liegt unter der Schwelle;
die Schwelle ist damit **nicht nachgewiesen**, nur nicht widerlegt.

## Ergebnis gegen die Schwelle

Nicht messbar mit dem heutigen Stand der anderen Repos. Die Schwelle gilt als
nicht nachgewiesen.

## Rückfallstufe

**Gezogen:** eigener Eingang mit denselben Prüfungen wie der Flow-Eingang
(Umschlag nach CloudEvents 1.0 wie im Anbieter-Vertrag v1alpha, Signatur nach
Standard Webhooks, Entdoppelung über Quelle und Kennung, 300-s-Fenster). Damit
bleibt ein späterer Wechsel auf den Flow-Eingang ein Austausch des Transports.
Festgehalten in ADR 0005. Die Messung wird nachgeholt, sobald ein Profil `flow`
im Kern existiert (Punkt in `STATUS.md`).

## Nachstellen

Keine Messung gelaufen. Die Werte oben stammen aus dem Flow-Repo:

```bash
grep -n "p95" ../papaia-flow/docs/m0/MP-a.md ../papaia-flow/docs/m0/MP-f.md
```
