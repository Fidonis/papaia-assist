# papaia-assist

Assistant module of the Fidonis AI Plattform. One installation serves every
person of the realm: each person talks to the assistant (default name Fido,
renamable per installation) in the chat window, in her direct conversation and
in group rooms. The assistant remembers what the person asks it to remember,
reminds her at a time or on an occasion, answers from the tool servers of the
platform catalog with her own rights, and starts released workflows of papaia
Flow after her confirmation. It never sees or does more than the person it
works for: rights are checked by the target systems and by pure functions
before any model sees content.

> Status: version 0.2.0, the add-on `papaia-assist` for contract generation 32
> of the core. `docs/spec/STATUS.md` lists the delivered state per requirement
> area and the open SOLL and KANN items.

## Architecture

```
Chat window (direct conversation, group rooms)      mail out (notices only)
        |  page session, signed events                    ^
        v                                                 |
  assist-api  -------------------------------------------+
        |
        v
  assist-core ---------------------------> LiteLLM
        |            (planner, memory; holds no credentials; never sends foreign text)
        |---->  assist-reader  ---->  LiteLLM
        |       (foreign content to typed extracts; no tools, no credentials, no
        |        database; its networks: one with LiteLLM alone, one with assist-core alone)
        |  proposes tool calls
        v
  assist-gate ---->  Keycloak (token exchange per step)
        |      ---->  tool servers of the platform catalog
        |      ---->  papaia Flow, when installed (workflows, approvals)
        v
  assist-db   (PostgreSQL, one role per service)
        ^
  assist-timer  (due reminders: signed events to assist-api; no token, no model)
```

No tool runs before the gate has checked it. Whoever reads foreign content has
no tools; whoever picks tools holds no credentials; whoever holds credentials
runs no model.

## Quick start (Docker)

```bash
make bootstrap        # Python tool chain (uv)
make dev-up           # PostgreSQL, Keycloak, LiteLLM, local model, stand-ins
make dev-smoke        # smoke test of the running stack
make lint test        # every check and the test suite
```

The development stack binds to `127.0.0.1` only and uses synthetic users.

### See it running

```bash
make demo             # assist-api with page sign-in on http://localhost:56500
```

Open http://localhost:56500 and sign in as `anna`, `ben`, `cem`, `dora` or `erik`
(password `ASSIST_DEV_USER_PASSWORD` in `docker/dev/dev-values.conf`). The pages
`/settings` and `/transparency` show the personal settings and what the assistant
did; `/signout` ends the session. In the development checkout the command line
uses the same API:

```bash
export ASSIST_API_URL=http://localhost:56500
export ASSIST_TOKEN=...   # access token of erik (assist-admin), see docs/demo.md
PYTHONPATH=src uv run --locked python -m app.cli assistants list
```

## How it works

Every function below is part of the default installation of the add-on. A
function that needs more names its condition in the same paragraph.

**One installation for every person.** `assist-core` answers every signed-in
person from the first message on; person and roles come from the identity
provider with each signed event. Conversation and memory rows are visible only
to the person a service names for its database transaction. A model call gets
the earlier lines of the person's own direct conversation only, at most
`PAPAIA_ASSIST_HISTORY_MAX_LINES` (default 20), never a group room's lines or a raw
tool result. "Delete conversation" removes every line (ADR 0040, 0060).

**Reader and planner.** Foreign content (documents, tool results) is read by a
model without tools in its own service, `assist-reader`, and handed on only as
schema-checked extracts. The reader asks the model gateway over an isolated
network that it shares with LiteLLM alone; it holds no client secret, no grant
and no database address. An answer outside the schema is dropped and counted
(ADR 0064).

**Model ceiling.** The highest data class a model may see comes per alias from
the platform catalog (`models[].max_class` in `platform/services.json`), read
anew on every turn. `PAPAIA_ASSIST_MODEL_MAX_CLASS` (default `internal`) can only
lower it, never raise it. Without a valid class for an alias, assist-core calls
no model for it and the person gets a fixed notice. For operators (German):
„Die Klasse im Plattformkatalog ist die Obergrenze je Modell; die Einstellung
`PAPAIA_ASSIST_MODEL_MAX_CLASS` kann sie nur senken. Fehlt die Klasse oder ist
sie ungültig, ruft Assistant kein Modell auf.“ Details in `docs/operations.md`,
section „Modellklassen-Obergrenze“. Every model request names the effective
class of its alias in `x-papaia-data-class`, so the model gateway checks it a
second time against the class of the route; the manifest declares
`max_class: confidential`, the top of the setting's range. A refusal of the
gateway is told apart by its code (`class_exceeded`, `invalid_data_class`,
`route_class_unknown`).

**Remembering.** In the direct conversation the person says what to remember,
in any wording; the card "Merken?" shows the text, and only "Speichern" stores
it, with origin, a rights label set by the code (`quelle`, `raum` or
`persoenlich`), a purpose and an expiry (`PAPAIA_ASSIST_MEMORY_MAX_DAYS`, default
1095). A message that opens with a fixed phrase ("Merk dir: …") and the button
"Merken" at the field of the chat window work without the model. An entry
labelled `quelle` goes into a model request only while the person may still
read the source; the source's tool server is asked with `check_access`, and a
"not allowed" blocks the entry for good (ADR 0046, 0049, 0052). Suggestions to
remember (`PAPAIA_ASSIST_MEMORY_SUGGESTIONS=on`, default off) are a card for persons
in learning mode `ask`.

**What the company keeps.** With `PAPAIA_ASSIST_COMPANY_MEMORY=on` (default off)
the answers may use the company's entries in the memory of the platform; for now
in the direct room only, and never in a room with somebody from outside (ADR 0072).

**Memory in My area.** The person views, corrects, exports and deletes her
entries in the personal area of the platform ("Gedächtnis"); `assist-api`
serves the module API of contract version 2 under `/api/v2/me`: the settings
groups, the collection `memory_entries`, the data summary, the export and the
deletion per category. Every write needs an `Idempotency-Key` and `If-Match`;
deleting everything, the export and every write of a sensitive group need a
sign-in of at most five minutes (ADR 0043). Every memory operation writes one
line into the person's own log and one `papaia.audit/1` row without content.
No route gives the administration an entry; a request for one is refused and
recorded in the person's log (ADR 0051). The operator erases the data of a person
who left by hand, with a proof of counts per table and no content; no service does it
by itself in this version ("Erase a person who left" in
`deploy/papaia-addon/README.md`, ADR 0042).

**Reminders.** In her own conversation a person asks in her own words to be
reminded, to see her reminders or to move one; the code's time reader, never
the model, resolves the moment, and only her button on the card saves or moves
(ADR 0062). A message that opens with "Erinnere mich …" and the button
"Erinnerung" work without the model. Reminders repeat when asked
(`PAPAIA_ASSIST_REMINDERS_RECURRING`, default on). `assist-timer` signals due
reminders; a due reminder appears in the open chat window without a reload
(`GET /chat/events`, ADR 0067), and deliveries that arrived while the person
was away stand on top as unread, with their number in the navigation
(ADR 0066). The fallback by mail needs the platform's mail relay
(`PAPAIA_ASSIST_SMTP_HOST`, `PAPAIA_ASSIST_MAIL_FROM`); quiet hours and the
preferred channel come from the person's settings.

**Reminders on an occasion.** "Remind me when a document from correspondent Y
arrives in the archive" needs an archive tool server in the platform catalog
named by `PAPAIA_ASSIST_OCCASION_ARCHIVE`; `assist-gate` asks it every
`PAPAIA_ASSIST_OCCASION_CHECK_S` seconds (default 300) with the person's own
delegation, and a document she cannot read gives no line (ADR 0047). "Tell me
when run X is finished" needs papaia Flow and Flow's notices at `/hooks/flow`,
which assist-api accepts only with the shared secret `ASSIST_FLOW_NOTICE_SECRET`
(ADR 0034, 0066); the add-on package of 0.2.0 does not pass that secret on, so
this occasion is not available in the default installation.

**Group rooms.** On the page "Rooms" a person creates a room, adds members
through the people lookup of the core (whole name or mail address only) and
asks the assistant with "Ask Assistant". Only members see a room; anyone else
gets 404. An answer is computed for the members present when it is kept; a
change of members means it is computed again. For a source that declares
`server_and_check_access`, the gate keeps only the hits every member may see,
checked per member with that member's own delegation `assist.room-check`, at
most `PAPAIA_ASSIST_ROOM_CHECKS_PER_MINUTE` checks per room and minute (default 240); without it,
the source adds public content only (ADR 0054). Only the asker sees "Only
visible to you" when hits were withheld; "What did I miss?" summarises the
lines after her read mark with a link to the message behind every statement
(ADR 0057). Members keep entries and reminders "for the room" (ADR 0058).
Room lines are kept `PAPAIA_ASSIST_ROOM_LINES_DAYS` days (default 90).

**Tool servers of the platform catalog.** In this version the assistant works
with those of papaia Flow; the others of the catalog are out of its reach or, like
the document search of the core, not tested with it. The administration releases each
tool of a catalog server for everyone or on request; the person turns it on
for herself. Every call carries the person's own token for that server alone
(ADR 0032). A tool that writes, sends or deletes is never called from the
conversation: the person gets a card in her direct conversation, and only her
answer "Ausführen" calls it, once per card, with a correlation id and one
audit row (ADR 0055). Which servers there are depends on the catalog of the
installation (for example Paperless and Qdrant with their access-checking MCP
servers).

**Workflows of papaia Flow.** Needs papaia Flow installed and active; the core
then joins `assist-gate` alone to the network Flow offers for modules. A
workflow is offered only when Flow released it for the conversation and the
organisation released it on the page "Abläufe". It starts only after the
person confirmed the card, with her own token and an idempotency key;
approvals stay in Flow (ADR 0029, 0059, 0065).

**Usage only as sums.** The administration reads counts per day or month
(`GET /api/v1/usage`): answered steps, tool calls per catalog entry and saved
reminders, never who. A period of fewer than five different persons reads
`"< 5"`; only closed periods are read (ADR 0056).

**Emergency stop and local operation.** `papaia-ctl addon stop papaia-assist`
stops every service of the add-on: no answer, no reminder, no action; data
stays, and reminders due in between are delivered once after the start. No
service needs anything outside the installation; every network is internal,
and the only way out is the mail relay. Logs carry codes, counts and ids,
never message text or memory content (`docs/operations.md`).

**Linked accounts.** The page "Meine Zugangskonten" ("Linked accounts") for a
person's own mailbox and calendar accounts needs the connection registry
papaia-connect of the core profile `connect` (`ASSIST_CONNECT_URL`); the add-on
package does not attach it in this release. Without it
the page is not there (404), the navigation has no row for it, and neither the
overview nor the page "Abilities" offers mail and calendar.

## REST API

Served by `assist-api` under `/api/v1` (and the personal-area module API under
`/api/v2/me`), OpenAPI at `/api/v1/openapi.json`. Every write takes an
`Idempotency-Key`. Errors are problem details in German or English.

My area's test message for the chat window is
`POST /api/v1/channels/chat_window/test` with the person's token: no body, at
most 3 per person within 10 minutes (429 `ASSIST-TEST-RATE-LIMITED` with
`Retry-After`), `202` when the card is in her conversation. It takes no
`Idempotency-Key`: the limit is the guard against repeats. See
`deploy/papaia-addon/README.md`, "Test message for the chat window".

## Layout

```
src/app/          services, pages, decisions (see docs/engineering.md)
tests/            unit, contract, collection and live tests
docker/           image build and development stack
deploy/           add-on package for the platform
spikes/           early experiments (not shipped)
docs/             decisions, proposals, technical file, requirement list,
                  operations handbook (docs/operations.md, German)
scripts/          repository checks
vendor/           platform kit wheel for the CI checks (SHA-256 in kit.lock)
```

## Setup

The module ships as the add-on `papaia-assist` of the platform, in
`deploy/papaia-addon/`; its manifest requires contract generation 32 of the
core. papaia Flow is an optional neighbour. One installation serves every
person; no setting names a person. On a core of the platform:

```bash
papaia-ctl addon install papaia-assist --path=<checkout>/deploy/papaia-addon
papaia-ctl addon start papaia-assist
```

The core creates the clients `assist-api` and `assist-gate` and the roles
`assist-member` and `assist-admin` from the manifest, lists the assistant in the
catalog and the manager, and serves its pages behind its proxy under
`ASSISTANT_HOST`. No service publishes a port and every network is internal.
Every page wears the frame of the platform kit (switcher, navigation, account
menu, appearance) and its patterns for loading, empty and error states; every
shown text and message exists in German and English. A person who is signed
in but holds no role of the assistant gets the kit's state page "Kein Zugang".
`deploy/papaia-addon/README.md` describes the package and
`docs/operations.md` (German) install, upgrade, backup, restore and the
emergency stop. The image `ghcr.io/fidonis/papaia-assist` is built for amd64
and arm64, pinned by version and digest, scanned, signed and listed
(CycloneDX); `docs/images.md` describes the release and how to verify a pulled
image.

| Target | Effect |
| --- | --- |
| `make lint` | wording, clean room, delivered state of README and status, licenses, traceability, ruff, mypy, yamllint, shellcheck, hadolint |
| `make test` | tests without a running stack |
| `make check-license-policy` | every locked dependency against the license policy of the platform kit |
| `make check-static` | static conformance suite of the platform kit over `src/` |
| `make check-words` | glossary word check of the platform over the page texts; known findings in `i18n/words-known.yaml` (part of `make lint`) |
| `make texts` | write the export of the page texts `i18n/export/` after a change of the catalogue |
| `make secrets` | secret scan over the full history (Docker) |
| `make vulns` | known vulnerabilities of `uv.lock` and the image's runtime lock; fails on fixable high and critical findings, exceptions in `security/exceptions.yaml` (Docker) |
| `make conformance-me` | conformance programme `me-v2` of the platform kit against a loopback test instance of assist-api (no Docker) |
| `make design` | design check of the kit over every page of `ui/pages.yaml`, both themes; known findings in `ui/design-known.yaml` (Node 22, no Docker) |
| `make browser` | browser journeys of the chat window: phone width, keyboard only, first use, live delivery |
| `make check-images` | the add-on pins every image by version and digest, hardened, not root (part of `make lint`) |
| `make image-build` | the image for amd64 and arm64 as an OCI archive; `image-sbom`, `image-scan`, `image-pin` (Docker, buildx) |
| `make image-push`, `image-sign`, `image-verify` | push only the pinned digest, sign it and attach its lists, verify both ([docs/images.md](docs/images.md)) |
| `make test-images` | release round trip on a throwaway registry (Docker, buildx) |
| `make ci` | every required CI job |
| `make test-roundtrip` | install, backup and restore round trip of the add-on's database on an empty host (Docker; job `roundtrip` of `live.yml`) |
| `make dev-db`, `make test-db` | the live tests that need only PostgreSQL: migrations, row rules, export and erasure (Docker; job `database` of `ci.yml`) |
| `make test-live` | every live test against `make dev-up` (workflow `live.yml`, started by hand) |
| `make collections` | rights, audience and attack collections |
| `make demo` | assist-api with page sign-in on http://localhost:56500 |
| `make traceability` | regenerate requirement list and traceability matrix |
| `make sectors` | regenerate the overview of sector scenarios |

## About Fidonis

Fidonis GmbH builds and operates the Fidonis AI Plattform: open source,
self-hosted, without vendor lock-in.

## License

MIT, see [LICENSE](LICENSE). Contributions under the DCO, see
[CONTRIBUTING.md](CONTRIBUTING.md).
