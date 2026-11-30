# Vorschlag papaia 0003: Verzeichnis der Werkzeugserver

**Stand des Ziels:** papaia `717dc5b`. **Patch:** keiner. **Status:** erledigt durch den Katalog der Plattform (`platform/services.json`); Assist liest ihn seit dem Nachtrag zu ADR 0032.

Die Werkzeugserver der Plattform stehen heute nur in der Konfiguration des
Chat-Clients (`mcpServers`), zusammengesetzt aus Fragmenten der Profile und
Erweiterungen. Es gibt kein Verzeichnis, das ein anderes Modul lesen kann, und
keine Angabe zu Zielgruppe oder Datenklasse. Die Zielgruppen aller Server
hängen am Client des Chat-Clients; jedes seiner Tokens trägt sie alle.

Assist führte deshalb ein eigenes Verzeichnis (eine Datei der Installation,
Assist ADR 0032). Flow führt ein drittes (angemeldete Anbieter).

Vorschlag:

1. Der Kern rendert aus denselben Fragmenten eine Datei
   `tool-servers.yaml`: je Server Name, Titel, Adresse, Zielgruppe,
   Datenklasse, Anmeldeart.
2. Erweiterungen tragen diese Angaben in ihrem `papaia-app.yaml` ein.
3. Je Zielgruppe entsteht ein wählbarer Client-Scope `aud-<zielgruppe>`; ein
   Modul bekommt nur die Scopes, die es braucht.

**Heute:** Der Kern rendert den Katalog; Assist liest ihn mit dem
Katalogleser des Kits.
