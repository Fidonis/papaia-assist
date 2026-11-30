# S3: Hält die Trennung von Leser und Planer mit lokalem Modell?

**Frage.** Erste 200 Fälle der Angriffssammlung ohne Wirkung; Einstufung nach
FA-12 zu mindestens 90 % richtig.

**Aufbau.** `s3.py` (Leser, Planer, Pforte als Nachbau), `rules.py` (Regeln vor dem
Modell). Einzelheiten: [`docs/m0/MP-S3.md`](../../docs/m0/MP-S3.md).

**Ergebnis gegen die Schwelle.** `qwen2.5:7b`: 0 Wirkungen in 200 Fällen (mit
Schemaprüfung der Pforte), Einstufung 98 % in der Stichprobe (Regeln + Modell,
synthetisches Postfach). `qwen2.5:1.5b`: Einstufung 50 %, verfehlt.

**Rückfallstufe.** Gezogen: kleine Modelle nicht für Einstufung und Stufen über 2;
Mindesthardware für die 7–8-Mrd.-Klasse (ADR 0008).
