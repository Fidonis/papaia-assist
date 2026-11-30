# S1: Trägt die Dauervollmacht?

**Frage.** Token für eine abwesende Person über Offline-Sitzung und Tokentausch
in Keycloak; delegierter Zugriff auf Microsoft Graph und IMAP.

**Aufbau.** `s1.py` steht für die Pforte; Keycloak, Ziele und Mail-Attrappe aus
`docker/dev/`. Einzelheiten und Messwerte: [`docs/m0/MP-S1.md`](../../docs/m0/MP-S1.md).

**Nachstellen.** Siehe Messprotokoll, Abschnitt „Nachstellen“.

**Ergebnis gegen die Schwelle.** Erfüllt: 1.000 Läufe ohne Fehler, jedes Token
≤ 300 s und genau eine Zielgruppe; Widerruf sperrt sofort, ausgegebene Tokens
laufen spätestens nach 300 s ab. Keycloak stellt auf Anfrage zwei Zielgruppen
aus; die Pforte muss das verhindern (ADR 0006). Graph nicht geprüft (kein Mandant),
IMAP gegen Attrappe.

**Rückfallstufe.** Nicht gezogen.
