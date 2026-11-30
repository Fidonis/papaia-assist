# S5: Ist die Zielgruppenregel am lebenden System dicht?

**Frage.** Hält die Publikumsregel auch bei gleichzeitigen Beitritten?
Schwelle: kein Leck in 500 Läufen.

**Aufbau.** `s5.py` gegen Matrix (Conduit) aus `spikes/s4-channels/`. Einzelheiten
und Messwerte: [`docs/m0/MP-S5.md`](../../docs/m0/MP-S5.md).

**Ergebnis gegen die Schwelle.** Einfache Prüfung: 139 Lecks. Rückfallstufe des
Hefts (frische Abfrage vor dem Senden): 2 Lecks, nicht erfüllt. Eingeschränkte
Inhalte nur per Direktnachricht in einen Einladungsraum: 0 Lecks, erfüllt.

**Rückfallstufe.** Gezogen und verschärft (ADR 0007).
