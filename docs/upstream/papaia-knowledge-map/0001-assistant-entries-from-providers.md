# Vorschlag papaia-knowledge-map 0001: Assistenzen als Einträge über `knowledge.providers`

**Stand des Ziels:** papaia-knowledge-map `f62ec8c`. **Patch:** keiner. **Status:** nicht angenommen.

AR-11 und FA-45 verlangen, dass jede Assistenz mit verlangten Rollen als Eintrag
in der Karte steht (`kind: agent`). Die Karte kennt diese Einträge mit
`access: [{via: a2a, target, skills}]`; einen Mechanismus `knowledge.providers`, über
den ein Modul Einträge liefert, gibt es nicht. Vorschlag: ein Anbieterregister, in
dem `assist-api` die Einträge seiner Assistenzen meldet (signiert, mit
Rollenangabe), die Karte prüft und übernimmt.

**Bis zur Annahme:** Einträge werden über die Verwaltungsschnittstelle der Karte
angelegt (Schalter `ASSIST_KM_PROVIDER` aus).
