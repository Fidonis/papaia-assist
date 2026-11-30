# Vorschlag papaia-flow 0005: feste Uhr in den Tests der Claim-Zuordnung

**Stand des Ziels:** papaia-flow `1a0c743` (`main`). **Patch:**
[0005-claim-mapping-test-clock.patch](0005-claim-mapping-test-clock.patch)
(`git apply --check` bestanden). **Status:** nicht angenommen.

`packages/flow-services/tests/test_claim_mapping.py` baut seine Tokens beim
Laden der Datei mit fünf Minuten Laufzeit und prüft sie gegen die echte Uhr.
Der Gesamtlauf von Flow dauerte am 19.11.2026 455 Sekunden; die Tokens waren
abgelaufen, bevor die Tests an der Reihe waren. 16 Tests scheiterten, einzeln
liefen sie.

Nachgestellt an einer Kopie des Repositorys: Mit Tokens, die 400 Sekunden vor
der Prüfung entstanden, scheitern ohne den Patch genau diese 16 von 61 Tests;
mit dem Patch bestehen alle 61.

Der Patch gibt den Prüfern der Datei die Uhr des Zeitpunkts, an dem die Tokens
entstanden. Produktcode ändert sich nicht.
