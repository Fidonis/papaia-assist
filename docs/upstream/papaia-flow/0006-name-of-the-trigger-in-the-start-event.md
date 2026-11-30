# Vorschlag papaia-flow 0006: Name des Auslösers im Startereignis

**Stand des Ziels:** papaia-flow `64c8b3e`. **Patch:** keiner. **Status:** nicht angenommen.

Flow erlaubt mehrere Auslöser je Ablauf (`spec.triggers`, ohne Obergrenze). Am
19.11.2026 lief „Lieferschein erfassen“ am lebenden Flow aus dem Chat-Weg und
aus einem Ordner (`docs/m6/raw/flow-two-triggers-live.txt`). Die Schritte
können die Wege aber nur am Ereignistyp unterscheiden:

- Ein Start über `POST /api/v1/runs` trägt immer `type: manual`, gleich ob der
  Ablauf einen Auslöser `manual@1`, `api@1`, `mcp@1` oder `form@1` hat.
- Bei Anbieter-Auslösern steht der Name nur in `trigger.source`
  (`urn:papaia:flow:<Ablauf>:<Auslöser>`).
- `exposed/workflows` nimmt den ersten Auslöser `mcp@1`; weitere bleiben
  unsichtbar.

Vorschlag:

1. Das Startereignis bekommt das Feld `trigger` mit der `id` des Auslösers aus
   der Definition. Schritte verzweigen dann mit `${trigger.trigger == 'chat'}`.
2. `POST /api/v1/runs` nimmt ein freiwilliges Feld `trigger`. Fehlt es, gilt
   der erste Auslöser, den eine Person starten darf. Die Eingabe wird gegen
   das `input_schema` dieses Auslösers geprüft; heute prüft der REST-Start die
   Eingabe nicht.
3. `exposed/workflows` liefert je Auslöser `mcp@1` einen Eintrag mit dessen
   `id`.
4. Der Editor-Entwurf (`design/m3`) führt mehrere Auslöser statt eines.

**Bis zur Annahme:** Abläufe unterscheiden die Wege am Ereignistyp, wie in
`tests/live/flow_stack/lieferschein-erfassen.yaml`. Assist prüft die Eingabe
vor dem Start selbst gegen das Schema (ADR 0029).
