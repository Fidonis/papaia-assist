# papaia Assist add-on

The assistant as an add-on of the papaia platform (contract generation 32).
One installation serves every person of the realm; no setting names a person.

## Contents

| File | Content |
| --- | --- |
| `papaia-app.yaml` | manifest: catalog entries (`exposes:`), roles, delegation held by `assist-gate`, model aliases, volumes, personal settings, PKI request, ingress |
| `docker-compose.yml` | `assist-api`, `assist-core`, `assist-gate`, `assist-reader`, `assist-timer`, `assist-db` and the one-shot steps `assist-migrate`, `assist-key-init`, `assist-api-key-init`, `assist-key-publish`, `assist-writer-init` and `assist-audit-init` |
| `.env.example` | settings and placeholders, seeded into `$PAPAIA_CONFIG_DIR/addons/papaia-assist/.env` |
| `integration/assist-db/` | start of the database with TLS under the platform PKI |
| `integration/assist-audit/` | the step `assist-audit-init`: copies the core's audit client certificate of `papaia-assist` for `assist-api` |

## Images

`PAPAIA_ASSIST_IMAGE` and `PAPAIA_ASSIST_POSTGRES_IMAGE` name each image by
version and digest (amd64 and arm64); a mirror keeps both. Every container runs
read-only, without capabilities and as a numeric user other than 0, except the
documented start of `assist-db`, the step `assist-key-publish` (root without
any capability, see "Client keys"), the step `assist-writer-init` (root with
`CHOWN`, see "Erasure journal") and the step `assist-audit-init` (root with
`CHOWN` and `DAC_OVERRIDE`, see "Audit rows"). Signature and lists of an image are checked with
`make image-verify` (see `docs/images.md` of the repository).

## Install

```bash
papaia-ctl addon install papaia-assist --path=<checkout>/deploy/papaia-addon
papaia-ctl addon start papaia-assist
```

`install` seeds the `.env`, generates the database passwords and the signing
secrets, and asks for `ASSISTANT_HOST` and for the two persons responsible for
the service account `svc-assist-notify` (`PAPAIA_ASSIST_NOTIFY_OWNER`,
`PAPAIA_ASSIST_NOTIFY_DEPUTY`: Keycloak user ids, two different persons). `start`
stops while one of them is missing. The realm sync of the core creates the
clients `assist-api` (sign-in of the pages, audience of the module API) and
`assist-gate` (the only holder of grants and exchanged tokens), the roles
`assist-member` and `assist-admin`, the optional scope `aud-assist-api` at
`assist-api` for the sign-in of the pages, and the scope `offline_access` at
`assist-gate` for the delegation purposes `assist.event`, `assist.tools` and
`assist.room-check`. `start` makes the model key for the aliases `papaia-chat`
and `papaia-structured`, and the client keys (see "Client keys"). Neither
client has a secret; nothing is copied from the identity provider.

### Client keys

`assist-api` and `assist-gate` authenticate at the token endpoint with
`private_key_jwt`: every request carries a fresh assertion (valid 60 s, its
own `jti`) signed with the client's EC P-256 key. The assertion names the
issuer (`OIDC_ISSUER`) as its audience, also when the request goes to
`OIDC_TOKEN_URL` on the internal network: Keycloak checks the audience against
its own public addresses.

- `assist-key-init` (uid 10001, no network) makes the key pair of
  `assist-gate`, and `assist-api-key-init` (the account `assist-api` runs as,
  see "Erasure journal" below, no network) the one of `assist-api`, each once
  in a volume of the client's own: `assist-api-client-key` and
  `assist-gate-client-key`, each `client.pem` (mode 0600) and the public set
  `client.jwks.json`. An existing key is kept, so the registered key stays
  valid across restarts and upgrades.
- Each client mounts only its own volume, read-only, at `/client-key`
  (`ASSIST_WEB_CLIENT_KEY_FILE`, `ASSIST_GATE_CLIENT_KEY_FILE`). A client
  secret of an earlier release left in the environment stops the start.
- `assist-key-publish` checks that each public set holds public signing keys
  only and writes it to `$PAPAIA_CONFIG_DIR/addons/papaia-assist/keys/`
  (`assist-api.jwks.json`, `assist-gate.jwks.json`, mode 0644, through a
  temporary file and a rename, never through a link). It runs as root only to
  write into that folder, which Docker makes for root; without any capability
  it cannot read a key of another account with mode 0600.
- The manifest declares both files under `client_keys`; the core's realm sync
  registers them at the clients (`client-jwt`). It runs with every
  `papaia-ctl start`; right after the first `addon start`, or after a new key,
  `papaia-ctl realm keys apply papaia-assist` registers them at once. Until
  then the sign-in of the pages and the gate's requests are refused.
- A new key: remove the client's volume while the add-on is stopped
  (`docker volume rm <project>_assist-gate-client-key`), `addon start`, then
  `papaia-ctl realm keys apply papaia-assist`; the old key is refused from then on.

Without the add-on there is no service, client, role or catalog entry of the
assistant.

`assist-core` answers every signed-in person from the first message on. The
person and her roles come from each signed event of `assist-api`; the core sends
its answers to the chat window's channel at `assist-api` (ADR 0060).
Released tools and workflows of a turn come through `assist-gate` for the
event's person: the core gets the gate's address and its own caller secret
(`PAPAIA_ASSIST_GATE_CORE_SECRET`), and the gate checks the person on every
call. No setting names a person.

Operator note: a new person needs no setup and no restart. `assist-core`
drops an event without a valid person and writes one line to the audit log
(`ASSIST-CORE-EVENT-PERSON`, `-FOREIGN`, `-SOURCE`).

Flow is an optional neighbour (`requires.addons` with `optional: true`): when it
is installed, the core starts and upgrades the assistant after it; without it,
the assistant runs without starting workflows. Me is a profile of the core and
comes before every add-on.

`assist-gate` reaches Flow only through Flow's module relay (ADR 0065). The core
of contract generation 17 joins `assist-gate`, and no other service, to Flow's
internal network `${PAPAIA_PROJECT}-papaia-flow-modules`; Flow's app network is
never joined. The address is the one of Flow's catalog entry `flow.runs` in
`platform/services.json`; the package names no host of Flow. With the platform
PKI the relay serves TLS and the gate checks it with the platform CA
(`ASSIST_FLOW_CA_FILE`); under `kritis` a plain address stops the start. Every
call carries the person's token exchanged for the audience `flow`. `assist-api`
and `assist-core` read the same catalog only to learn whether Flow is installed.

Operator note: when Flow is installed after the assistant, run
`papaia-ctl addon start papaia-assist` afterwards. Only then does `assist-gate`
join Flow's network and the assistant offers workflows. Without Flow the
assistant starts as usual; no workflow is offered, and a request to start one
is declined without detail.

Workflows are started on Flow's conversation channel: a workflow needs
`spec.conversation.startable: true` in its release in Flow and a release on the
page "Abläufe" of the assistant. Without Flow there is no page "Abläufe" and no
workflow is offered; everything else works.

Operator note: after the update to this version the earlier releases on the
page "Abläufe" count as changed. The administration releases each workflow
there once more. Only workflows that Flow released for the conversation are
offered.

## Upgrade, backup and restore

`assist-migrate` runs before every start. It takes a lock in the database and
applies every missing migration in one transaction; a second run applies nothing
(`applied: []`). A failing migration or a database that holds migrations of a
newer release stops the step with a line `assist-migrate: <reason>` and the
database as it was; the services wait for the step and do not start (ADR 0050).
The step also sets the passwords of the service roles from the `.env`, so a
changed password takes effect at the next `addon start`.

`papaia-ctl backup` reads the top-level `volumes:` of the manifest (contract
generation 13): `assist-db-data` is backed up, `assist-delegation-key`,
`assist-api-client-key`, `assist-gate-client-key`, `assist-api-audit-client`
and `papaia-erasure` never.

**From 0.1.0: the account `svc-assist-notify`.** Upgrade the core to 1.16.0
first. The upgrade asks for `PAPAIA_ASSIST_NOTIFY_OWNER` and
`PAPAIA_ASSIST_NOTIFY_DEPUTY`; the realm sync of the next `papaia-ctl start` (or
`papaia-ctl realm sync`) then creates the account. An account of that name made
by hand is taken over under its name: it gets the settings, the one role and the
one audience of the declaration, an audience mapper made by hand goes, and the
sign-in with a client secret ends. Remove `PAPAIA_ASSIST_NOTIFY_CLIENT_SECRET`
from the `.env` of the add-on; nothing reads it any more.

**Erasure journal.** Every deletion a person makes and every delivery of a
reminder is first a line in the erasure journal
`$PAPAIA_BACKUP_DIR/erasure-journal/papaia-assist.jsonl` (ADR 0048), which lies
at the backup target, outside every restore point. A restore runs the manifest's
reserved actions (contract generation 14) on `assist-migrate`, with the database
up and before any other service starts: `erasure-replay`
(`assist-erasure-replay`, trigger from `PAPAIA_ERASURE_TRIGGER`) and then
`post-restore` (`assist-post-restore`). An erased entry therefore never comes
back with a restore point. The package needs the core's `lifecycle` profile,
which makes the installation key `security/erasure-hmac` and the journal;
without them the assistant does not start.

- The core creates `papaia-assist.jsonl` (mode 0600, owned by the account that
  owns `$PAPAIA_CONFIG_DIR`) and binds that one file read-write into the writer
  services only, `assist-api` (behind the personal-area entry) and
  `assist-migrate` (action `erasure-replay`), inside an empty folder
  `/var/lib/papaia-backup/erasure-journal` of their own. This package mounts
  nothing of the backup target: no service sees the folder, `epoch` or the
  journal of another module.
- `assist-api` and `assist-migrate` run as that account (`UID` and `GID` of the
  core's `.env`) and read the installation key directly, read-only. At their
  start they check that the journal is there and writable; otherwise they do
  not start.
- `assist-core` writes no line itself. For "forget that" in the conversation
  and the erasure of a leaver it asks `assist-api` for the line
  (`ASSIST_ERASURE_WRITER_URL`, signed like its answers on the channel) and
  deletes only after the line is written.
- `assist-writer-init` hands the local copy `papaia-erasure` (mode 0700) and
  the key folder of `assist-api` to that account before every start. It runs
  as root with `CHOWN` only and without network.

After a restore the
gate makes a new sealing key and persons grant their delegations again; the
clients get new keys, which `papaia-ctl realm keys apply papaia-assist` (or the
next `papaia-ctl start`) registers. The operations handbook `docs/operations.md` (German)
describes install, upgrade, backup, restore, emergency stop and key change step
by step.

## Audit rows

Every operation on a memory entry writes one `papaia.audit/1` row into the
module's audit outbox in assist-db, in the transaction of the operation
(ADR 0051). The writer is `papaia-assist/<service>`: papaia-audit takes the
source from the client certificate and stores a row only when its writer names
the same source.

The other rows belong to no such transaction: a delegation granted, redeemed,
lost or revoked, a release of a tool and a decision about a person, a confirmed
call of a tool, a stop, the end of a session. Each is one line of JSON in the
container log of the service that writes it (logger `papaia.audit`, standard
output) and goes to papaia-audit through the same outbox. A request does not
wait for the outbox and does not fail with it: while assist-db does not answer,
up to 1000 rows per service wait in memory; a row beyond that, or one that waits
when the service ends, is in the container log only, and the log says so.

Rows that are not in papaia-audit: a refused request, which anybody can cause
without a sign-in, is in the container log only, and so are the rows of the two
steps after a restore (`papaia-assist/assist-migrate`). A tool that only reads is
called without a row of the assistant; the server that answers writes its own.

- `assist-api` alone delivers the rows, in order, to
  `https://papaia-audit:8443/v1/ingest` (`PAPAIA_AUDIT_INGEST_URL`, https only)
  on the add-on network, which the core attaches `papaia-audit` to, and deletes
  a row only after it was acknowledged. It presents the audit client
  certificate of the source `papaia-assist` and checks papaia-audit's
  certificate against `ca.crt` of the same folder, the core's ingest CA.
  papaia-audit takes no certificate of the platform PKI, so the delivery does
  not depend on `PAPAIA_PKI_DIR`.
- The certificate comes from the core: `papaia-ctl audit cert papaia-assist`
  writes `client.crt`, `client.key` (mode 0600) and `ca.crt` into
  `$PAPAIA_CONFIG_DIR/infra/audit/clients/papaia-assist/`, owned by root or by
  the account that owns the configuration, whichever ran `papaia-ctl`.
- `assist-audit-init` mounts that folder read-only (that folder only, never the
  folder of every source) and copies the three files to the volume
  `assist-api-audit-client` for the account `assist-api` runs as
  (`ASSIST_AUDIT_CLIENT_DIR`, `/run/papaia-assist/audit/client`, folder mode
  0700, key 0600), on every start: all three or none, never through a link,
  staged and renamed into place. It runs as root with `CHOWN` and
  `DAC_OVERRIDE` only, to read the key whichever account owns it and to hand
  the copy over, and without network. A step of its own, so no other step
  gets either capability or sees the key. `DAC_READ_SEARCH`, which would only
  read, is not used: it opens `open_by_handle_at`, a known way past the mount
  namespace, and Docker grants it to no container by default.

Until the core issues the certificate at install and start:

1. Run `papaia-ctl audit cert papaia-assist` once.
2. Run `papaia-ctl addon start papaia-assist`. `assist-audit-init` copies the
   files; `assist-api` takes them at its next delivery, also while it keeps
   running. A replaced certificate (`audit cert` again) takes effect the same
   way; the old one stops working at papaia-audit at once.

When a start of the add-on found no folder, Docker created it empty for root:
run `audit cert` as root then, or remove the empty folder first. Without the
certificate the assistant starts and works all the same; the rows wait in the
outbox. `assist-api` logs the missing files at its start, and every failed
delivery logs `audit delivery failed: tls (... audit_client_missing)` or
`audit_client_unusable`, never a row or the content of a file.

## Catalog, manager and personal area

- `assist.workspace` (kind `ui`): the pages under the host key `assistant`, for
  the roles `assist-member` and `assist-admin`. The manager lists the assistant
  with its state and link; the module switcher shows it to these roles.
- `assist.me` (kind `me`, audience `assist-api`): the module API of the
  personal area, contract version 2, at `/api/v2/me`, with the data summary
  (count, purpose and retention per category; the retention follows
  `PAPAIA_ASSIST_MEMORY_MAX_DAYS` and `PAPAIA_ASSIST_REMINDERS_KEEP_DAYS`, and
  for the time after the account it names the operator),
  the export and the deletion of the categories `memory`, `reminders` and
  `conversations`. `personal_settings:` (`api: 2`) declares the settings groups
  `assistant`, `channels`, `approvals`, `memory` and `sharing` and the
  collection `memory_entries` (role `memory`) that `assist-api` serves. The
  routes of version 1 under `/api/v1/me/` stay for the settings page of the
  assistant and the command line.

## Delegations

A person grants Assistant a delegation only on the grant page of the holder
`assist-gate`, target `assistant:delegation`
(`<ASSISTANT_HOST>/delegation?return_to=<from>`). The page asks for a fresh
sign-in at the client `assist-gate` (`prompt=login`, `max_age=300`); the gate
redeems the code and keeps the token sealed with its purposes. Afterwards the
person returns with `303` to the page they came from, only to an own path of
the platform hosts in the catalog, with the receipt "Vollmacht erteilt bis
<Datum>.". The date is today plus `delegations.max_days` of the catalog
(default 180 days, `kritis` 30); a changed setting changes the receipt without
a new release.

- `assist-api` reads the catalog the core renders
  (`$PAPAIA_CONFIG_DIR/platform/services.json`, mounted read-only as
  `/etc/papaia-assist/platform`). Without it no grant starts.
- Mein Bereich lists the delegations with `GET /api/v1/me/delegations` and
  revokes one purpose with `DELETE /api/v1/me/delegations/{id}/{purpose}`; no
  fresh sign-in is needed. The last purpose revokes the token at the identity
  provider (RFC 7009); the consent of the client is never removed for this.
- A revocation counts in Assistant at once; the session at the identity provider ends
  with the last grant given in the same browser session. When the identity provider ends
  that session, all grants from it have to be given again. A token a tool server has
  already received is accepted there until it runs out, at most 240 s in the realm of
  the core.
- The purpose `assist.tools` lets the assistant use tools and workflows in the chat
  with the person's own rights and check references in reminders; every call still
  needs the release of the tool, and one that writes the person's confirmation. A
  grant for the connection registry, where a person ever gave one, counts instead. A
  delegation given with 0.1.0 does not cover tools: the person grants it again. With
  `kritis` it covers them for the approval window only, 8 hours from the grant.
- Grant and revocation each write one `papaia.audit/1` row
  (`delegation_granted`, `delegation_revoked`), and so do every redemption
  (`delegation_redeemed`, the purpose as `catalog_id`) and a loss (`delegation_revoked`,
  operation `delegation.lost`).
- The identity provider accepts the token of a delegation once and answers with the
  next. A delegation from a backup made before its last use is therefore lost, and the
  person grants it again.

## Erase a person who left

No service erases the data of a person who left by itself in this version, and
`papaia-ctl person erase` does not reach the assistant. The operator erases it by
hand. **This cannot be undone**, and the wrong id erases another person. It needs
access to the host of the containers.

1. Find the id of the person (`sub`, the Keycloak user id):
   `papaia-ctl person find` ([person requests](https://github.com/Fidonis/papaia/blob/main/docs/person-requests.md) of the core).
2. Disable the account in Keycloak, sign out its sessions and revoke its consent for
   `assist-gate`. With the core profile `lifecycle` the last two happen by themselves.
   Then wait five minutes, until the last token has run out.
3. As `assist-admin`, open the page of the tool servers in the assistant, section
   "Someone left" ("Ausgeschieden"), and remove the person. This ends their grants at
   the identity provider. On an error, repeat it. The page lists only persons who
   asked for a tool or were given one; for anybody else step 2 has ended the grants.
4. Open the database. Its container is `papaia-assist-assist-db-1`, or
   `papaia-addon-assist-db-1` where an older core installed the add-on:

   ```bash
   db=$(docker ps -q --filter label=com.docker.compose.service=assist-db)
   docker exec -it "$db" psql -v ON_ERROR_STOP=1 -U assist_owner -d assist
   ```

   Set the id, and check that exactly one row answers:

   ```sql
   \set person '<id of the person>'
   SELECT person, first_seen FROM assist.persons WHERE person = :'person';
   ```

   Erase in one transaction:

   ```sql
   BEGIN;
   SELECT assist.person_deactivate(:'person', now(), :'person', 'fido');
   SELECT set_config('assist.principal', :'person', true);
   SELECT jsonb_pretty(assist.person_erase(now(), 0));
   ```

   The last statement prints the number of erased rows per table; an empty answer
   means that the person was erased before. If anything looks wrong, `ROLLBACK;` keeps
   everything as it was. Otherwise:

   ```sql
   COMMIT;
   ```

5. Check. The proof holds the time and the counts, no content:

   ```sql
   SELECT at, counts FROM assist.erasure_proofs
    WHERE subject_ref = encode(sha256(convert_to(:'person', 'UTF8')), 'hex');
   ```

   Then leave `psql` with `\q` and search all tables for the id:

   ```bash
   docker exec "$db" pg_dump -U assist_owner -d assist --data-only --inserts \
     | grep -F '<id of the person>' | cut -d ' ' -f 3 | sort | uniq -c
   ```

   Only these tables may answer, and none of them holds content:
   `assist.person_leavers` (the mark), `assist.memory_deletions` (numbers of the
   erased entries), `assist.governance` (the append-only chain) and, for some seconds,
   `assist.audit_outbox`. If the person administered the assistant, the tables of
   releases and halts also keep who set them.

From the mark on, the assistant answers the person nothing. If somebody comes back, the
owner role removes the mark (`DELETE FROM assist.person_leavers WHERE person = …`); the
erased data stays gone.

This way writes no line into the erasure journal. After a restore of a backup made before
the erasure the data is back: do steps 2 to 5 again. Audit rows at `papaia-audit`, the
logs of the containers and existing backups keep their own periods.

## Tool servers from the platform catalog

`assist-gate` reads the platform catalog `$PAPAIA_CONFIG_DIR/platform/services.json`
(mounted read-only at `/etc/papaia-assist/platform`, `ASSIST_PLATFORM_CATALOG`)
with the kit's catalog reader. Every entry of kind `mcp` whose `identity`
contains `person` is a tool server of the assistant, named after its entry id
(`paperless.documents` becomes `paperless-documents`). Entries are left out when
their `azp` list does not name `assist-gate`, when their name starts like one of
the assistant's own tools, or when two entries share a name. Installing or
removing an add-on changes the list within 60 s; no file of the assistant is
edited and nothing is restarted. An invalid catalog keeps the last valid one.

**Which servers the assistant reaches in this version.** `assist-gate` is on the
network of papaia Flow (`flow.use`). The document search of the core needs a
pairing with `assist-gate` that the suite 1.16.0 does not name, and is not tested
with the assistant. `assist-gate` shares no network with the other tool servers of
the catalog (papaia Data, papaia Studio, Paperless, web search, knowledge map). They appear on the page
and can be released, but no call arrives: the person reads that the server
cannot be reached, and `assist-gate` logs the name of the server and the kind of
error (`assist.tools`), never content.

- The page "Tool servers" (`assist-admin`) shows each server with the title,
  data class and effect of each tool from the catalog entry. The server itself
  is not asked for this list.
- A reading tool is released when the catalog names it as reading and the
  administration confirms it: for everyone, or for named persons. Persons can
  ask, and the administration can also name a person by id. Each person can
  switch a server off for their own assistant on the page "Abilities".
- A tool the catalog declares as `write`, `send` or `delete`, or with no known
  effect, is released one by one as a writing tool (ADR 0055). Assistant never
  calls it from the conversation: `assist-gate` prepares a card with the
  action, the server, the target's current title (read with the person's own
  token) and the values, and calls the tool only when the same person answers
  "Ausführen" in her direct conversation, once per card, within 10 minutes.
  The call carries the correlation id (header `X-Papaia-Correlation-Id` and
  `_meta.correlation_id`) and the card id as `Idempotency-Key`; `assist-gate`
  writes one `papaia.audit/1` row as caller with the target's id and the
  result, never a value or a title. A stop of `tool.read` or `tool.write`
  (also per server, `tool.write:<server>`) ends waiting cards.
- A release holds the pin of the catalog operation with the server's address
  and audience. When the operation changes, the tool rests until it is released
  again. papaia Flow 0.3.0 changes the address of its tools, so they have to be
  released once more after its upgrade. When the server offers other inputs than its entry names, it is not
  called.
- For a server over https `assist-gate` trusts the CA its catalog entry names, which
  the core sets under `kritis` only; for every other server the default trust store
  and the CA of the platform PKI.
- Every call uses the person's own token for exactly the server's audience,
  exchanged by `assist-gate`; there is no service account. A refusal of the
  target system (error class of the kit) is shown as a message, never as the
  server's own text.
- Every change of a release, a decision about a person, a request and a switch
  writes one `papaia.audit/1` row (writer `papaia-assist/assist-gate`), besides
  the governance chain; see "Audit rows".

Operator note: the administration releases writing tools one by one on the
page "Werkzeugserver" with "Mit Bestätigung freigeben". Every call then needs
the person's confirmation on a card in her direct conversation; open cards are
held only in the memory of `assist-gate` and `assist-core` and expire after
10 minutes, on an emergency stop and on a restart. Withdrawing a release also
ends waiting cards.

## Frame of the pages

`assist-api` builds the frame of every page (module switcher, rows into the
personal area, brand) from the same catalog with the kit's reader (ADR 0045).
Without a readable catalog the frame shows the assistant alone; nothing is
granted or withheld by the frame, every route checks the roles itself.

## Sign-in, roles and revocation

`assist-api` checks every request with the kit's check chain
(`papaia_kit.authz`) against the keys of the realm. `assist-api` and
`assist-gate` fetch the keys from `OIDC_JWKS_URL` and send token requests to
`OIDC_TOKEN_URL`, the endpoints on the internal network (both taken from the
core's `.env` at install), and every other request (end of a session, approval on
another device) to the endpoints beside it; the issuer stays `OIDC_ISSUER`.

The bundled identity provider serves these endpoints with a certificate of the
core's local CA, `<PAPAIA_CONFIG_DIR>/certs/local-ca.crt`. `assist-api` and
`assist-gate` mount `<PAPAIA_CONFIG_DIR>/certs` read-only at `/certs` and set
`SSL_CERT_FILE=/certs/local-ca.crt`; the manifest lists the variable under
`local_ca_env`, so with an external identity provider the core clears it and
the default trust store applies. While it is set, connections of these two
services that rely on the default trust store accept certificates of that CA
only.

- The sign-in of the pages asks for the scopes `openid aud-assist-api`. The
  realm sync gives the sign-in client `assist-api` no audience of its own and
  offers it the scope `aud-assist-api` as an optional scope, so the token of
  the pages carries the audience `assist-api`. A realm that does not offer the
  scope to the client refuses the sign-in (`invalid_scope`), and the page
  answers `ASSIST-SIGNIN-FAILED`.
- The token carries exactly the audience `assist-api`; its `azp` is the
  sign-in client `assist-api` or a client the allow list of the realm sync
  releases for the effect of the request (`read` for GET, `delete` for
  DELETE, `write` otherwise). The core writes that list for the audience
  `assist-api` to `<PAPAIA_CONFIG_DIR>/security/addon-azp/assist-api/`;
  `assist-api` mounts the folder read-only at `/run/papaia/security/azp` and
  reads `ASSIST_AZP_ALLOWLIST=/run/papaia/security/azp/azp-allowlist.json`.
  The core replaces the list when a pairing changes; `assist-api` looks at it
  again at most every 15 s and takes a changed list while it runs. A
  missing or invalid list releases the sign-in client `assist-api` alone, and
  `assist-api` logs that, never the list's content.
- The person is the token's `sub`. Roles are the realm roles `assist-member`
  (use) and `assist-admin` (manage) in the flat `roles` claim; client roles
  are not read.
- The manifest names `assist-api` under `revocations:`. While the core runs the
  profile `lifecycle`, it mounts the signed revocation list of
  `papaia-lifecycle` with its public key read-only into `assist-api` and names
  the folder in `PAPAIA_REVOCATIONS_DIR`. `assist-api` reads the list at least
  every 15 s; a token of a revoked person issued before the revocation is
  refused on the next request after that. Without the profile, or before the
  first list, there is none and the check is skipped. A list that is there but
  has never verified refuses every request with 503. When a later list is
  missing, damaged or old, the last good one stays in force. A new key after a
  restore is taken without a restart. `assist-api` checks every token of a
  person; no other service of the add-on takes one.
- Back-channel logout: the core's realm sync sets the client's back-channel
  logout URL `<ASSISTANT_HOST>/signin/backchannel-logout`, with the session
  required, from `client_addresses` of the manifest, together with the redirect
  `<ASSISTANT_HOST>/signin/callback` and the post-logout address
  `<ASSISTANT_HOST>/`; nobody enters an address in the realm. A logout ends the named session (or, without `sid`, every
  earlier session of the person) in `assist-api`; each end writes one
  `papaia.audit/1` row (`operation: session_end`).

Refused requests and ended sessions are written as `papaia.audit/1` rows, see
"Audit rows"; they never contain a token.

## Models

`assist-core` and `assist-reader` reach models only through the model gateway
(`http://litellm:4000`, `POST /v1/chat/completions`), by the aliases the
manifest declares: `papaia-chat` (planner and functions, needs `tools`) and
`papaia-structured` (reader, intent and block list, needs `json_schema`). The
module key `PAPAIA_MODEL_KEY` reaches exactly these two aliases. Assist names
no model; to use another model, point the alias at it in the core's LiteLLM
overlay and run `papaia-ctl start` again. Every request is checked against the
declared needs before it is sent (no `user`, no metadata, no provider-specific
parameter), and errors are told apart by status and `error.type` only. Every
request names its data class in `x-papaia-data-class`; the gateway's refusals
are told apart by their code: `class_exceeded` (the request's class is above
the route), `invalid_data_class` (the header is invalid) and
`route_class_unknown` (the gateway knows no class for the route; no model is
used). Both needs declare `max_class: confidential`, the highest value
`PAPAIA_ASSIST_MODEL_MAX_CLASS` can take.

- **Class ceiling.** The platform catalog names the highest data class of each
  alias (`models[].max_class` in `platform/services.json`); that class is the
  upper bound. `PAPAIA_ASSIST_MODEL_MAX_CLASS` (default `internal`) can only
  lower it, never raise it: per alias the lower of the two applies, read anew
  on every turn, so a class lowered in the catalog holds from the next turn.
  Without a valid class for an alias (catalog missing or invalid, `models`
  empty, alias missing, class not exactly a value of the scale) `assist-core`
  calls no model for it; the person gets "Für das eingesetzte Modell nennt die
  Plattform keine gültige Datenklasse, deshalb verwendet Assistant es nicht.
  Bitte wenden Sie sich an die Verwaltung." (`ASSIST-MODEL-ROUTE-CLASS`) and
  one audit row per alias names alias, catalog, operator and room class, never
  content. Details in `docs/operations.md`, "Modellklassen-Obergrenze". A service
  started without a valid `PAPAIA_ASSIST_MODEL_MAX_CLASS` stops with "Modellklassen-Obergrenze fehlt oder
  ist ungültig. Assistant startet nicht. Setzen Sie `ASSIST_MODEL_MAX_CLASS`
  nach Betriebshandbuch und starten Sie neu." Content above the ceiling is
  neither fetched from a tool server that declares a higher class nor passed
  to a model when an answer carries one; the person gets "Ein Teil der Inhalte
  ist für das eingesetzte Modell zu vertraulich und wurde nicht verwendet. …"
  with the source. Choose `confidential` only for a model you run yourself.
- **Capability check.** At start and every ten minutes `assist-core` sends one
  probe per alias and feature. If a feature is missing, conversations with
  functions are locked and persons get a fixed notice; remembering and
  reminders by buttons go on. The state is in the log of `assist-core`
  (`Modell ungeeignet: <Merkmal>` with the operator text) and at
  `GET /status/model` of `assist-core` with the metrics token
  (`ASSIST_METRICS_TOKEN`). While the gateway does not answer, or when the token
  limit cut the answer to a probe off, the state stays open and the probe is
  repeated after a minute; the log names a cut-off probe.
- **Time limit.** A model call that takes longer than 30 s is ended. The person
  reads that the model did not answer, the log says `ASSIST-MODEL-TIMEOUT`, and
  functions without a model keep working. The add-on has no setting for the limit
  in this version (`ASSIST_MODEL_TIMEOUT_S` of the image is not passed on).

## Networks and ports

No service publishes a port; the core's proxy reaches `assist-api` on the
add-on network. Every network is internal:

| Network | Members |
| --- | --- |
| `${PAPAIA_PROJECT}-papaia-assist-net` | `assist-api`, `assist-core`, `assist-gate`; attached by the core: `nginx-proxy-manager`, `keycloak`, `litellm`, `papaia-audit`, `smtp-relay`, `prefs`, `me-web` (My area calls the module API of the personal area at `assist-api`) |
| `${PAPAIA_PROJECT}-papaia-assist-reader-net` | `assist-reader`; attached by the core: `litellm`, nothing else (`networks.isolated`, contract generation 16) |
| `assist-reader-call` | `assist-reader`, `assist-core` |
| `assist-int` | `assist-api`, `assist-core`, `assist-gate` |
| `assist-db` | `assist-db`, `assist-migrate`, `assist-api`, `assist-core`, `assist-gate`, `assist-timer` |
| `assist-timer-net` | `assist-timer`, `assist-api` |
| `${PAPAIA_PROJECT}-papaia-flow-modules` | Flow's network for modules, created by Flow: `flow-module-relay`; joined by the core: `assist-gate`, while Flow is installed and active (`networks.join_addons`, contract generation 17) |

`assist-key-init`, `assist-api-key-init`, `assist-key-publish`,
`assist-writer-init` and `assist-audit-init` run without a network. `assist doctor --network
deploy/papaia-addon/docker-compose.yml` checks these rules.

`assist-reader` handles foreign content and shares a network with nothing but the
model gateway (OP-02, ADR 0064); `assist-core` calls it over a network of these
two alone. Neither network reaches the database, the core's proxy or the identity
provider.

## Remembering in the conversation

Persons ask Assistant to remember something in their own words; Assistant
shows a card and stores nothing until the person confirms it (ADR 0049).
Suggestions to remember are off by default.

Operator note: `PAPAIA_ASSIST_MEMORY_SUGGESTIONS=on` turns on suggestions to
remember. Assistant then suggests remembering something in the direct
conversation, always as the card "Soll ich mir das merken?" and only for
persons in the learning mode "Mit Rückfrage". Without the person's "Ja"
nothing is stored. Values: `on` or `off` (default); any other value stops
`assist-core` from starting. After a change run
`papaia-ctl addon start papaia-assist`.

## What the company keeps

`PAPAIA_ASSIST_COMPANY_MEMORY=on` (default `off`) lets the answers use what the
company keeps in the memory of the platform (ADR 0072). It needs a core with the
memory; any other core ignores it. The model gateway adds the entries, up to the
class of the model route; Assistant does not receive them. What an answer quotes
from them stays in the conversation history like any answer.

Leave it off when people outside the company use this assistant. In a room with
somebody who is no known person of the organisation, or whose highest class is
below the class of the model, Assistant asks for no entries whatever is set. A
guest account of the realm counts as a person of the organisation.

Today Assistant knows only the person who asks, so a room with further members
counts as a room with strangers: the entries reach answers in the direct room
only. After a change run `papaia-ctl addon start papaia-assist`.

## Reminders and the due service

`assist-timer` makes reminders due (ADR 0041). Every 15 s it takes the jobs whose
time has come and sends one signed event per job to `POST /internal/due` of
`assist-api`. The event holds the job id, its kind and the due time, nothing
else. `assist-api` loads the reminder and its owner from `assist-db` and shows
the reminder in the owner's chat window, once. A reminder that comes more than
two minutes late, for example after a restart, says so with its original due
time.

- No token, no client secret, no model key; the service does not start with one
  in its environment. Its database role `assist_timer` reads only id, kind and
  due time of the jobs.
- `PAPAIA_ASSIST_DUE_SECRET` is shared by `assist-timer` and `assist-api` only.
- `/internal/due` answers only on the timer's network. A call that came through
  the proxy of the public host (it carries `X-Forwarded-For`, `X-Real-IP`,
  `X-Forwarded-Host` or `Forwarded`) gets 404, whatever its signature.
  `PAPAIA_ASSIST_DUE_SOURCES` (networks, comma separated) narrows it further to
  the subnet of `assist-timer-net`; empty, the header rule alone applies.
- `PAPAIA_ASSIST_TIMEZONE` is the zone of expressions such as "morgen um neun";
  `PAPAIA_ASSIST_REMINDERS_MAX_ACTIVE` limits the open reminders per person
  (default 200).
- `PAPAIA_ASSIST_REMINDERS_RECURRING` (`on` or `off`, default `on`) allows
  repeating reminders such as "jeden Montag um 8"; `off` refuses them in the
  conversation and in the personal area.
- `PAPAIA_ASSIST_REMINDERS_KEEP_DAYS` (1 to 365, default 30): done and cancelled
  reminders stay listed this many days, then a retention job of `assist-timer`
  deletes them.
- The container listens on no port. Its health check reads the age of a file it
  touches after every round.

Reminders on an occasion in the archive (ASS-15, ADR 0047): with
`PAPAIA_ASSIST_OCCASION_ARCHIVE` set to the catalog id of the archive's tool
server, a person saves "remind me when a document from correspondent Y comes
in". `assist-timer` plans a check job per rule, every
`PAPAIA_ASSIST_OCCASION_CHECK_S` seconds (60 to 3600, default 300). Each check
asks the archive through `assist-gate` with the person's delegation
`assist.event` only: a token with her own `sub` and exactly the archive's
audience, never a service account. Without that delegation the rule is held
and she gets one notice. The line names the document by its id, never by its
content.

Managing reminders (ASS-18): the person lists, changes, postpones, cancels and
restores her reminders in the conversation's cards (`/api/v1/me/reminders`) and
in the personal area (collection `reminders` of the module API, operations
`create`, `update`, `delete`, `end`, `renew`). A change removes the open job and
plans a new one, so nothing comes at the old time.

Operator note: reminders are delivered also when Flow is not running.
Cancelled and completed reminders stay visible for 30 days
(`PAPAIA_ASSIST_REMINDERS_KEEP_DAYS`) and are deleted afterwards. When
`assist-timer` was down, it delivers the reminders that fell due exactly once
after its start; they then carry the sentence "Verspätet zugestellt; fällig
war <date, time>."

## Emergency stop and platform halt

Two switches stop the assistant (F-ASS-29, PLT-61). Both hold within 10 s and
survive a restart of every container.

- **Emergency stop of the module** (`/api/v1/stops`, role `assist-admin`):
  `assist-api` writes the stop into `assist-db` together with an entry of the
  governance chain, so `assist-core` (before every model call, delivery and
  card) and `assist-gate` (before every exchange, tool and workflow call) see
  it within 2 s. Scope `installation` with value `*` stops the whole
  organisation. Every set, lift and refused attempt writes one
  `papaia.audit/1` row with person and time (`stop_set`, `stop_lift`).
  Lifting needs a sign-in of at most five minutes ago.
- **Own stop of a person** (`/api/v1/me/stop`, role `assist-member`): stops only
  the caller's own assistant; others are served.
- **Platform halt of the core** (`papaia-ctl halt set`): `assist-api`,
  `assist-core` and `assist-gate` mount `${PAPAIA_CONFIG_DIR}/state` read-only
  at `/run/papaia-halt` (`PAPAIA_HALT_DIR`) and read `halt.json` through the
  kit's halt guard (`papaia_kit.halt.HaltGuard`) before every step. An
  unreadable file, a file removed after it was seen or a missing folder counts
  as a halt. No database and no identity provider is needed for it.

Under either switch the chat window shows the fixed notice and passes nothing
to the core. Due reminders stay; after lifting they are delivered once, marked
as late. Open cards are asked again at the yes, so nothing runs without a new
confirmation.

Operator note: the administration sets the emergency stop for the whole
organisation with `POST /api/v1/stops` and
`{"scope": "installation", "value": "*"}`, and lifts it with
`DELETE /api/v1/stops/installation/*` after a fresh sign-in. While the
platform halt holds, only `papaia-ctl halt clear --reason <reason>` on the host
lifts it.

## Delivery by the person's preference

A due reminder follows the preference the person sets in My area under
"Notifications" (ADR 0053); the assistant has no channel setting of its own.

- `PAPAIA_ASSIST_PREFS_URL`: `assist-api` reads the five notification fields
  as `svc-assist-notify` (role `prefs-read`, audience `papaia-prefs`) and
  keeps each answer at most 300 s. While the address is empty, the account has
  no key or the store does not answer, every reminder goes to the chat window.
  On the platform the address is `http://prefs:8080`: the core attaches its
  preference store `prefs` to the add-on network. Plain http is taken only for
  such a service name without a dot, and not under the security profile
  `kritis`; any other address must be https.
- The account needs no step at the identity provider: the manifest declares it
  in `service_accounts`, and the realm sync of the core creates it and puts it on
  the allow list of the store with the effect read. It signs in with
  `private_key_jwt`. The core keeps its key in
  `$PAPAIA_CONFIG_DIR/security/service-accounts/svc-assist-notify/`;
  `assist-api`, which runs as the account that owns the configuration, mounts
  that folder read-only and reads the key for each token request. The first realm
  sync runs after the first start, so the key arrives then, and
  `papaia-ctl service-account rotate svc-assist-notify` needs no restart.
- Quiet hours hold every channel: a reminder due in them is delivered once at
  their end, with its original due time.
- Not opened in the preferred channel within the waiting time (2 to 60 minutes),
  it is delivered once in the fallback channel. A preferred channel that cannot
  take it, such as a stopped relay, passes it to the fallback channel at once.
- `PAPAIA_ASSIST_SMTP_HOST` (`smtp-relay`), `PAPAIA_ASSIST_SMTP_PORT` (587) and
  `PAPAIA_ASSIST_MAIL_FROM` make mail a channel, together with
  `PAPAIA_ASSIST_ME_URL`: the mail links to the notifications in My area, and
  without My area there is no preference to choose mail. The mail goes only to
  the address the identity provider verified for the person, under the name of
  the installation (`PAPAIA_ASSIST_INSTALLATION_NAME`). It is the platform kit's
  notification mail, the same template Flow uses: subject "Erinnerung: <text>",
  first line "Aus Assistant", her text, the due time, a link into the
  conversation and the footer with the reason; never a linked source.
- A linked source is kept as a reference and checked with the person's rights at
  delivery; one she can no longer open is replaced by a fixed notice.

Operator note: without the mail relay every reminder arrives in the
conversation. A mail goes only to the address the identity provider confirmed
for the person and that `assist-api` saw at a sign-in since its last start;
when it is not known, the conversation takes over.

### Test message for the chat window

My area offers "Testnachricht senden" for the chat window on its page
"Benachrichtigungen" and calls `POST /api/v1/channels/chat_window/test` at
`assist-api` with the person's token of the audience `assist-api` (the entry
`assist.me`); My area itself sends nothing.

- No body; any field is refused with 422 `ASSIST-API-INVALID`. Only a person
  with the role `assist-member` gets a test message, and only in her own
  conversation.
- The assistant puts one card with the fixed sentence "Dies ist eine
  Testnachricht von <name of the installation>." ("This is a test message from
  <name>." for `Accept-Language: en`) into the conversation "Zugestellte
  Erinnerungen", where it stands unread like a delivered reminder, and answers
  `202` with `{"code": "ASSIST-TEST-SENT"}`. The name is
  `PAPAIA_ASSIST_INSTALLATION_NAME` (empty: papAIa). Quiet hours and the
  preferred channel do not apply; no mail goes out.
- At most 3 per person within 10 minutes, counted in assist-db (table
  `assist.channel_tests`: a digest of the person and the time, deleted after
  the 10 minutes), so a restart does not reset it. The fourth answers 429
  `ASSIST-TEST-RATE-LIMITED` with `Retry-After` and the text "Sie haben gerade
  mehrere Testnachrichten angefordert. Es wurde keine weitere gesendet.
  Versuchen Sie es in 10 Minuten erneut."; nothing is posted.
- The platform halt or an emergency stop answers 503 `ASSIST-TEST-STOPPED`.
- Each call writes one `papaia.audit/1` row (operation `channel.test`, effect
  `send`, result and error code) with the correlation id, never the text.

## Group rooms

Persons create rooms on the page "Rooms" and add members through the core's
people lookup: the whole name or the whole e-mail address, nobody by a part
of it (ADR 0054). assist-gate asks the lookup with the person's own token for
the audience `papaia-people`; set `PAPAIA_ASSIST_PEOPLE_URL` to the address
of the core's people service (profile `people`) as assist-gate reaches it.
Empty: rooms work, but no member can be added.

- `PAPAIA_ASSIST_ROOM_LINES_DAYS` (1 to 365, default 90): lines of rooms are
  deleted after this many days.
- An answer in a room uses only what every member may see. For a source with
  `rights_check: server_and_check_access` the gate checks each further member
  with that member's own delegation `assist.room-check`; without it the source
  contributes public content only.
- `PAPAIA_ASSIST_ROOM_CHECKS_PER_MINUTE` (1 to 10000, default 240): rights
  checks per room and minute, counted in assist-db for every worker of the
  gate. A question that would go over it checks nobody: the room's answer uses
  public content only and the room gets a fixed notice. Missing or out of
  range, assist-gate does not start. See `docs/operations.md`.

Room memory and room reminders (ADR 0058) need no setting of their own: they
use the rooms, the due service `assist-timer` and the notification preference
of each member. Migration 0034 adds the tables `room_memory`, `room_reminders`
and `room_mail_claims` and the job kinds `room_due` and `room_notice`.

Operator note (ISB-B21): what members write in a room themselves is not
filtered; every member sees it, also one who joins later. Only answers of
Assistant are filtered: whoever was not a member at the time of an answer sees
a fixed stand-in text in its place. Room lines are deleted after
`PAPAIA_ASSIST_ROOM_LINES_DAYS` days; memberships and own lines of a departed
account go with the erasure of that account.

Withheld content and catching up (ADR 0057): when Assistant leaves out
content in a room that not every member may see, only the asking person sees
"Nur für Sie sichtbar" below the answer, with a fixed sentence and no title,
count or name. "Was habe ich verpasst?" summarises the messages since the last
read mark; every statement links to a message of the room. `assist-core`
computes the summary with the model alias of `ASSIST_READER_MODEL`; it is not
stored. Without a model a fixed notice appears and the read mark stays.

Operator note on room memory and room reminders: entries and reminders
belong to the room. Every member sees, changes and deletes them; a member who
leaves loses access at once, and the entry stays for the others. When a
reminder falls due the room gets exactly one message and every member a notice
by her own preference and quiet hours; members who left get nothing. When no
channel can deliver a notice, the log says so (`room_reminder_undelivered`).
The erasure of a departed account deletes its entries and reminders and
removes its name from change notes; the access report names the entries and
reminders a person created or changed.

## Internal TLS (security profile `kritis`)

With `PAPAIA_PKI_DIR` set, each service mounts
`<PAPAIA_PKI_DIR>/papaia-assist/<service>/` read-only, the services listen with
TLS, call each other over https and verify the database (`verify-full`); the
database accepts network connections over TLS 1.3 only. The core sets
`PAPAIA_PKI_DIR` in every security profile. `assist-api` listens on two ports:
8080 is the way in from the core's reverse proxy and catalog, which speak TLS
to a module only under `kritis`, so 8080 speaks TLS under `kritis` and plain
HTTP under `standard`; 8081 serves the Assistant's own services (`assist-core`
and the due service `assist-timer`), with TLS whenever `PAPAIA_PKI_DIR` is
set. Under `kritis` the
gate refuses a sealing key from a file and needs OpenBao
(`ASSIST_GRANT_KEY_PROVIDER=openbao`); this package does not wire OpenBao yet,
so under `kritis` the gate does not start. The key step `assist-key-init`
writes no key file under `kritis`.

Without `PAPAIA_PKI_DIR`, the PKI mounts point at
`./pki/papaia-assist/<service>/` next to the installed compose file. Docker
creates these directories empty (owned by root) on the first start; nothing
reads them, and they may be left in place or removed after `addon uninstall`.

## Volumes

| Volume | Backup | Note |
| --- | --- | --- |
| `assist-db-data` | include | database |
| `assist-delegation-key` | exclude | sealing key of the grants; made anew after a restore, the grants are given again. Mounted at `/keys`, which the image makes for uid 10001 with mode 0700; a fresh volume takes that owner and mode |
| `assist-api-client-key` | exclude | key pair of the client `assist-api`; made anew after a restore and registered again by the core. Mounted at `/client-keys/api` (`assist-api-key-init`, write) and `/client-key` (`assist-api`, read-only); `assist-writer-init` hands the folder to the account `assist-api` runs as (mode 0755), the key itself is 0600 |
| `assist-gate-client-key` | exclude | key pair of the client `assist-gate`, as above, at `/client-keys/gate` and `/client-key` of `assist-gate` |
| `assist-api-audit-client` | exclude | copy of the core's audit client certificate of `papaia-assist` (see "Audit rows"), copied anew at every start: `/audit-copy` of `assist-audit-init` (write) and `/run/papaia-assist/audit` of `assist-api` (read-only) |
| `papaia-erasure` | exclude | local copy of the erasure journal (the account that owns the configuration, mode 0700) at `/var/lib/papaia-assist/erasure` of `assist-api` and `assist-migrate`; the journal itself lies at the backup target |
