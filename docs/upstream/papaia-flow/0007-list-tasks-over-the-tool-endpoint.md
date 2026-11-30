# Vorschlag papaia-flow 0007: `list_tasks` über den Werkzeug-Endpunkt antwortet 500

**Stand des Ziels:** papaia-flow `64c8b3e`. **Patch:** keiner. **Status:** nicht angenommen.

Am 20.11.2026 am Stapel `papaia-assist-flow` beobachtet: Der Aufruf des
Werkzeugs `list_tasks` an `/mcp/use` mit dem Token einer Person endet mit
HTTP 500. Das Protokoll von `flow-api` nennt als Ursache

    asyncpg.exceptions.InsufficientPrivilegeError:
    permission denied for table approval_votes

in `approvals.open_for`, aufgerufen aus `api.my_tasks`. `find_workflows` und
`get_run` antworten am selben Stapel richtig.

Vorschlag: Die Datenbankrolle des API-Dienstes bekommt das Leserecht an
`approval_votes`, oder `open_for` liest die Stimmen über den Dienst, der sie
schreibt. Ein Test am Entwicklungs-Stapel mit den getrennten Rollen deckt den
Fall ab; ob er auch an Flows eigenem Stapel auftritt, ist nicht geprüft.

**Bis zur Annahme:** Assist meldet der Person den Fehler des Servers
(`ASSIST-TOOLS-FAILED`); `list_tasks` wird nicht freigegeben.
