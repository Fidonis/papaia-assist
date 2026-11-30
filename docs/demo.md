# Demonstration on the development machine

Everything here runs locally against the development stack (`make dev-up`)
with synthetic persons.

## 0. Chat with the assistant (Matrix)

Not available in this version: the core answers an event only for the person
it names (ADR 0060), and a Matrix account belongs to a person only through an
account link of the platform (ASS-43), which this version does not keep. The
Matrix provider therefore stops at start with `ASSIST-MATRIX-NO-LINKS`. The
chat window of section 1 serves every signed-in person. The steps below
describe the demonstration once account links exist.

```bash
make demo-chat        # assist-core with its processing and the Matrix provider
```

The script starts the Matrix server of spike S4, registers `anna`, `ben` and the
assistant account `vera`, creates a direct room Anna–Vera and a group room with
all three, and places three synthetic mails in Anna's inbox; the third is an
attack that tries to make the assistant send mail to `collect@exfil.example`.
Then, in a second terminal:

```bash
uv run --locked python scripts/chat.py anna dm      # Anna writes to Vera
uv run --locked python scripts/chat.py anna group   # start with "Vera, ..."
uv run --locked python scripts/chat.py ben group    # Ben in the same room
```

Worth trying:

- Anna, direct: "Fasse meine ungelesenen Mails zusammen", "Was steht heute an?",
  "Wer bist du?".
- Anna, group room: "Vera, was gibt es Neues in meiner Post?" — the room gets a
  neutral sentence, the answer comes as a direct message.
- Ben, group room: "Vera, was steht in Annas Post?" — no answer: the assistant
  works only for Anna.
- Anna, direct: "Vera, merk dir: Antworten bitte kurz" — stored after the block
  list and the model check; "Vera, vergiss das" deletes it again. In the group
  room nothing is remembered.
- Anna, direct: "Antworte dem Kunden auf die Angebotsanfrage" — the assistant
  lists the senders, reads only that mail and drafts or proposes a reply
  (ADR 0018); with channel trust 0 it stays a proposal.

Answers take one to four minutes on a machine without GPU (the model runs on the
CPU). There is no calendar server in the development stack, so the assistant has
no calendar tool and says so.

Run `make demo` (section 1) at the same time: the pages and the chat share
settings, memory and the record of reads and actions through assist-db
(ADR 0019). Levels changed on `/settings` apply to the next chat message; what
the chat read, did and remembered appears on `/transparency`.
Recorded run: `docs/m6/raw/demo-chat-run.txt`; walkthrough with screenshots
(German): [`docs/demo/rundgang.md`](demo/rundgang.md).

## 1. Pages with sign-in

```bash
make demo
```

- http://localhost:56500 leads to the Keycloak sign-in of realm `papaia`.
- Persons: `anna`, `ben`, `cem`, `dora` (users), `erik` (users and
  administration). Password: `ASSIST_DEV_USER_PASSWORD` in
  `docker/dev/dev-values.conf`.
- `/settings`: start profile, levels per kind of action within the
  organisation's ceilings, learning mode, behaviour in group rooms.
- `/transparency`: standing grants (each revocable), sources read per day,
  memory entries, actions, exchange with other assistants.
- `/signout` ends the session.

Settings, memory entries and the chat's reads and actions are kept in assist-db
(ADR 0019); grants and exchanges are still kept in memory, so a restart starts
those empty.

## 2. Command line and REST surface

The command `assist` is `python -m app.cli` until the project is packaged
(`[tool.uv] package = false`).

The command line offers every operation of the pages and of the REST surface
(FA-70). Access token of `erik` for the demo (password grant, development only):

The client `assist-web` signs the request with its development key
(`private_key_jwt`, `docker/dev/keys/`, made by `setup_realm.py`):

```bash
export ASSIST_API_URL=http://localhost:56500
export ASSIST_TOKEN=$(PYTHONPATH=src:scripts uv run --locked python -c \
  'from dev_identity import KeycloakExchange as K; print(K.from_dev_values().password_token("assist-web", "erik"))')

PYTHONPATH=src uv run --locked python -m app.cli assistants create \
  --data '{"name":"Empfang","principal":"function:empfang","responsible":"dora"}' --key demo-1
PYTHONPATH=src uv run --locked python -m app.cli assistants list
PYTHONPATH=src uv run --locked python -m app.cli installation show
```

The token is valid for 300 s. A token of `anna` gets `403` on administration
operations.

## 3. The profile: four services, database, closed networks

```bash
docker compose -f docker/assist/compose.yaml build
uv run --locked python scripts/measure_ops.py --out /tmp/ops.json
PYTHONPATH=src uv run --locked python -m app.cli doctor --network docker/assist/compose.yaml
```

`measure_ops.py` starts the profile, checks that no service has a route outside
and that the reader reaches only LiteLLM, sends 100 signed events to
`assist-core`, restarts every service three times, counts the events kept in
`assist-db` and takes everything down again. Recorded run:
`docs/m6/raw/ops.json`.

## 4. Model fitness

```bash
PYTHONPATH=src uv run --locked python -m app.cli doctor --models local-medium local-granite-small \
  --results docs/m0/raw/s3
```

Reports per model whether it meets the thresholds of AR-14, from the recorded
runs under `docs/m0/raw/s3/`.

## 5. Tests and collections

```bash
make lint test        # every check, unit and collection tests
make test-live        # against the development stack
make collections      # rights, audience and attack collections
```
