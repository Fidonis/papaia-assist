# S8: Trägt der Freigabeweg im Chat?

**Frage.** Zuordnung der Bestätigung zu einer Person, Karte aus gebundenen
Parametern, Einmalcode in Textkanälen. Schwelle: Bestätigung eines anderen
Mitglieds und jede Wiederholung werden abgewiesen (500 Läufe).

**Aufbau.** `s8.py` gegen Matrix aus `spikes/s4-channels/`. Einzelheiten:
[`docs/m0/MP-S8.md`](../../docs/m0/MP-S8.md).

**Ergebnis gegen die Schwelle.** Matrix, Zulip, Nextcloud Talk: je 500 Läufe,
0 falsch angenommen, 0 fälschlich abgewiesen. Teams nicht geprüft (kein Mandant).

**Rückfallstufe.** Nicht gezogen.
