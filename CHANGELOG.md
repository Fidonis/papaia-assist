# Changelog

All notable changes of papaia-assist are listed here, newest first. Versions
follow [Semantic Versioning](https://semver.org/); the version of an entry is
the version of the add-on manifest (`deploy/papaia-addon/papaia-app.yaml`), of
`pyproject.toml` and of the image tag. An entry reads `Unreleased` until its
tag `vX.Y.Z` exists.

## [0.2.0] - 2026-12-29

Corrections to the export and the erasure of a person, answers that may use what
the company keeps, workflows of Flow in the security profile `standard`, and
reminders by the person's preference without an account made by hand. The add-on
needs core 1.16.0 (contract generation 32); 0.1.0 needed core 1.10.1.

**Before the upgrade**

- Upgrade the core to 1.16.0 first; an older core refuses this version.
- Make a backup. `assist-migrate` applies the migrations 0042 to 0048 before the
  start. They change functions of the database, drop one check, add one
  column, give the gate rights on four tables and the chat the rights to change an
  entry and to forget the sources of a deleted conversation; no row is changed or
  removed.
- If a leaver was erased with 0.1.0, see "Fixed": group rooms that were muted
  then have to be muted again.
- The upgrade asks for two persons, `PAPAIA_ASSIST_NOTIFY_OWNER` and
  `PAPAIA_ASSIST_NOTIFY_DEPUTY` (Keycloak user ids, two different persons): they
  are responsible for the service account `svc-assist-notify`. An account of that
  name made by hand is taken over by the realm sync and signs in with a key from
  then on. Remove `PAPAIA_ASSIST_NOTIFY_CLIENT_SECRET` from the `.env` of the
  add-on; nothing reads it any more.
- With papaia Flow, release its tools once more on the page "Tool servers" after both
  upgrades: Flow 0.3.0 changes their address, and a release holds the address it was
  given for.
- The setting `PAPAIA_ASSIST_COMPANY_MEMORY` is new; without it nothing changes.

### Added

- **What the company keeps, in answers** (#22). With
  `PAPAIA_ASSIST_COMPANY_MEMORY=on` (default `off`; any other value stops the
  start) the model gateway of the core adds the entries of the company from the
  memory of the platform to a request, up to its data class. The assistant never
  receives the entries themselves. It does not ask for them in a room with an
  unknown person or a lower ceiling, so for now they reach answers in the direct
  conversation only. Needs core 1.16.0 with the profile `memory`; without it the
  setting has no effect. Leave it off when people outside the company use the
  assistant: a guest account of the realm counts as a person of the organisation
  (ADR 0072).
- **Database tests in CI** (#30): the live tests of migrations, row rules, export
  and erasure run against PostgreSQL on every pull request (`make test-db`).

### Changed

- **One switch for the second person** (#21). Every approval in the assistant
  follows `approvals.four_eyes` of the platform, without an exception for a data
  class: with `off` the requesting person may approve alone and the record says
  so (`selbstfreigabe`), with `on`, in the profile `kritis` and without a
  readable catalog a second person is needed. Approvals of mandates, company
  profiles, roles and emergency access are lines of the governance chain. The
  running services do not hand the catalog to the approvals yet: every approval
  needs two persons in this version, whatever the setting says (ADR 0071).
- **A muted room** (#29). Anyone in a group room may mute the assistant and
  anyone in it may lift the mute, as the chat window has always allowed; the
  reply to a mute now says so. Before, it named only the person the assistant
  works for (ADR 0017).
- The pages are built from papaia-kit 0.6.0 in place of 0.1.0.

### Fixed

- **A reminder typed into the chat can be saved.** The window redraws its lines when a new
  one comes, and each redraw removed the card "Create a reminder?" a moment after it had
  appeared. A card stays now until the person saves or discards it or writes another
  message; a saved card goes in every open window.
- The sentences the window offers as an example of a reminder open the card in both
  languages: "Erinnern Sie mich …" is a fixed phrase now, and the time reader reads the
  English forms: today, tomorrow, weekdays, "at 9", "at 5:30 pm", "in the evening", "in 2
  hours". An English repetition ("every Monday") is not read; the card asks for the moment.
- **A delegation can be granted in an installation.** The sign-in asked for the scope
  `aud-assist-gate`, which only the development realm had; the core creates none, because
  its realm gives no client that exchanges tokens an audience of its own. Keycloak refused
  the sign-in, the page returned without a word and no delegation existed. The gate asks
  for `openid offline_access` now and checks that a renewed token was issued to itself for
  the person of the grant. When the identity provider refuses the sign-in, the page says
  that nothing was granted. The development realm no longer has the scope (ADR 0039).
- **A delegation survives its first use.** The realm of the core accepts an offline token
  once and answers with the next one; the gate kept the first, so the second use would
  have ended the delegation. Every renewal now stores the next token before the answer is
  used, one at a time per person across all processes. A delegation the identity provider
  refuses, also one from an older backup, counts as lost and has to be granted again. While
  the identity provider does not answer, delegations stay, and reminders on arrival wait
  instead of being held (migration 0045, ADR 0039).
- **Granting again, or withdrawing one of two delegations, no longer ends the other one.**
  Grants given in one browser session share a session at the identity provider, and ending
  one ended all of them; a delegation granted again was lost at once. A withdrawal still
  counts in Assistant at once; the session is now ended with the last grant that uses it.
- **"Someone left" on the page of the tool servers ends all grants of the person** at the
  identity provider now, not only the one for the connection registry. When the erasure
  run reaches a person who left, it ends their sessions first; while the identity provider
  does not answer, it tries again at the next run, for seven days at most, and a person
  whose erasure fails no longer stops the run for the others. No run reaches them by
  itself in this version, see "Known issues".
- **My area no longer names a period for the data of a person who left.** It said 30 days
  after the deactivation of the account, which nothing keeps. It says now that the data is
  kept until the operator deletes it, and that a memory entry past its limit is no longer
  used.
- **Tools and workflows in the chat work with the delegation.** They asked for the grant
  of the connection registry, which nobody can give in an installation without that
  registry, so every tool server answered that the grant is missing. They now take the
  delegation for tools of a person who never gave a registry grant. The grant page says
  so: it names functions and workflows in the chat, used with the person's rights. The
  person ticks this purpose; it is no longer ticked in advance, and the card in the chat
  names the page and the purpose; "Connections" only for a grant that was given there. A
  delegation given under the older text does not cover them; the person grants it again.
  Release per tool, confirmation of writing calls and limits are unchanged (migration
  0046, ADR 0039).
- **Every redemption and every loss of a delegation is in the audit log**, as
  `delegation_redeemed` with its purpose and as `delegation_revoked` with the operation
  `delegation.lost`; before, only grant and revocation by the person were.
- **Audit rows arrive.** Every row outside the memory (a delegation granted, redeemed,
  lost or revoked, a release of a tool, a confirmed call, a stop, an ended session) was
  dropped, because no service had set up the log it went to. Each is one line of JSON in
  the container log now and goes to papaia-audit through the outbox, without making a
  request wait; a service that is stopped writes what waits first. Refused requests are
  in the container log only (migration 0047, ADR 0051).
- **A revoked person is refused before their token ends.** The manifest did not ask the
  core for the signed revocation list, so `assist-api` never had one. It does now, and a
  new key of the list after a restore is taken without a restart. A list that is there but
  has never verified refuses requests with 503.
- **The page "Standing grants" shows the delegations of the person.** It read a list that
  stays empty in an installation and said that nothing was lent. It shows what the gate
  holds, withdraws a delegation per purpose, and says so when it cannot read them.
- **A tool server that cannot be reached is named.** The person reads that it does not
  answer, in place of "I have no such tool", and the log names the server and the kind of
  error. When the delegation for tools is missing, the person gets the card that leads to
  it.
- **A model that takes too long is no longer called unreachable.** The person reads that
  the model did not answer, and the log says `ASSIST-MODEL-TIMEOUT`.
- **The service account of the reminders is declared** (#8). The manifest names
  `svc-assist-notify` with the right to read the notification preference and
  nothing else, an owner and a deputy; the realm sync of the core creates it and
  keeps its key. Before, the next realm sync turned off the account made by hand,
  and every reminder went to the chat window. The account signs in with
  `private_key_jwt` in place of a client secret, and
  `papaia-ctl service-account rotate svc-assist-notify` needs no restart of the
  assistant (ADR 0053).
- **Erasing a leaver keeps what others hold** (#28). In 0.1.0 the erasure of one
  leaver also removed the drafts of workflow starts and the room mutes of every
  other person. Now only the draft and the mute of the leaver's own direct
  conversation go, and the mute of a group room that ends because nobody is left
  in it. An upgrade does not bring back rows an earlier erasure removed: a draft
  has to be made again, and a room that was muted has to be muted again.
- **Export and erasure reach a person named inside a value** (#27). The export of
  a person now holds a halt the administration set for them, the governance lines
  of that halt and of tools granted to or revoked from them, and the workflow
  start and the mute of their direct conversation. The erasure of a leaver
  removes the halt; halts of the organisation stay.
- **Workflows of papaia Flow** (#18). The address of Flow's module relay is taken
  from the catalog entry as it stands. Before, the assistant called it over https
  on every installation with a platform PKI, and the call failed where the relay
  speaks plain http, as in the profile `standard`.
- **Models that reason before they answer.** The capability check allowed 32 and
  64 tokens, the reader 400, the planner 600 and the summary of a room 1200. A
  model that reasons first used them up before its answer: the check took it for
  unfit and locked every conversation. The limits are now 1024 for the check, 2000
  for the reader (4000 for the results of tools and the values of a workflow
  start) and 4000 for the other two, and a check that was cut off counts as open,
  not as unfit. The manifest therefore names a context of 16384 tokens for
  `papaia-structured`, before 8192, as for `papaia-chat`. The core does not compare
  it with the model: check the context of a small model of your own.
- **A mail the reader cannot read in time no longer ends the turn.** When the model
  call for a mail failed or ran into its time limit, the person got no answer at
  all. The mail is now left out and the answer comes, as for the results of tools.

- **"Change: ..." on a saved memory entry works.** `assist-core` had no right to it in
  the database, and the person got no answer. A test compares now what every service does
  in the database with the rights of its role (migration 0048).
- **An entry remembered after a tool was used is no longer locked.** The result of a tool
  whose catalog entry names no resource is known by its call alone; the assistant asked
  the tool server about that call, was told "not allowed" and locked the entry. It asks
  no more. Such an entry is kept but not used, and the card says so, says why and names
  the button "Remember", see "Known issues". An entry locked before stays locked: the
  person can delete it and have it remembered again.
- **A reminder made after a tool was used no longer says that a source is closed.** It took
  the call for a source and delivered "A linked source is no longer accessible to you"
  although nothing had changed. A reminder with a real source is checked as before.
- **"Delete conversation" also forgets the sources of its turns.** An entry remembered
  afterwards carried them on.
- **A locked entry can be deleted in the chat**; before, only "My area" could, and
  papaia Me did not show it.
- **Deleting and undoing on the card of a memory entry survive a restore.** Both write
  the line of the erasure journal first, as every other deletion does. Changing and
  undoing are lines in the person's own log, too (ADR 0048, ADR 0051).
- **A step that fails gets an answer.** The person reads in the direct conversation that
  something went wrong and that part of it may be done already; before, there was silence.
- **The session at the identity provider ends with the last purpose.** `assist-gate` sent
  the end of a session, and the request for an approval on another device, to the address
  of the browser, which a container may not reach. Every call of a service goes to the
  internal address of the core now. If the identity provider does not answer, the purpose
  is withdrawn all the same and the gate tries to end the session again for a day; a
  restart of the gate in that time ends the tries, and the session runs out by itself.

### Security

- The base image `python:3.12.16-slim-trixie` and `postgres:18.7` are re-pinned to
  their rebuilds of 2026-12-19, which carry the Debian fixes of glibc, zstd,
  openssl and shadow; the separate step of the image for these fixes is gone
  (#26).
- The fixable findings left in the database image are those of the Go standard
  library in `gosu`, whose newest release is built with an older Go. Each is listed for
  this digest with its reason in `security/exceptions.yaml` until 2027-01-11,
  countersigned on 2026-12-28.

### Known issues

- The running services do not hand the catalog of the platform to the approvals
  yet. Every approval therefore needs two persons, also with
  `approvals.four_eyes: off`; nobody can approve their own request (#21).
- Of the tool servers in the platform catalog the assistant works with papaia Flow. The
  document search of the core needs a pairing the suite 1.16.0 does not name, and is not
  tested with the assistant. papaia Data, papaia Studio, Paperless, web search and the
  knowledge map share no network with it: their tools can be released, but the person
  reads that the server cannot be reached.
- The check of foreign text for instructions can warn although the text is harmless. With
  Qwen3.8 27B as the model for `papaia-structured` it did so for short results of tools.
  The answer comes all the same; the warning stands beside it.
- An entry remembered in the conversation after a tool was used is saved but not used when
  the source of the tool's result cannot be checked, which is so for the tools of papaia
  Flow. The card says so. An entry made with the button "Remember" is used. My area lists
  both and does not tell them apart. An entry kept for a group room after such a tool is
  locked for every member; a member can delete it.
- A model call ends after 30 s. The add-on has no setting for the limit.
- A guest account of the realm counts as a person of the organisation for the
  memory of the company (#22). Leave `PAPAIA_ASSIST_COMPANY_MEMORY` off while
  guests use the assistant.
- The data of a person who left is not erased by itself. No service marks a deactivated
  account as left, and nothing starts the erasure run between restarts, so
  `PAPAIA_ASSIST_LEAVER_DELETE_DAYS` has no effect by itself. `papaia-ctl person erase`
  does not reach the assistant either. The operator erases the data by hand, see "Erase a
  person who left" in the README of the add-on. Memory entries past their expiry are no
  longer used, but stay in the database.
- What "Not part of this release" and "Known issues" of 0.1.0 say still applies.

## [0.1.0] - 2026-12-05

First release of the assistant module as the add-on `papaia-assist` for
contract generation 20 of the core (core 1.10.1). `docs/spec/STATUS.md` lists the delivered
state per requirement and the condition each function needs beyond the default
installation.

### Added

- One installation serves every person of the realm in the chat window: her
  direct conversation and group rooms, strictly separated per person, with
  person and roles from the identity provider.
- Remembering in the person's own words behind a confirmation card, with
  origin, rights label, purpose and expiry; entries labelled `quelle` are used
  only while the person may still read the source. A fixed phrase and the
  button "Merken" work without the model.
- Memory and reminders in the personal area of the platform through the module
  API of contract version 2 (`/api/v2/me`): view, correct, export and delete
  per data category, with purpose and retention per category.
- Reminders at a time, repeating, or on an occasion (a document arriving in
  the archive), created, listed and moved in the conversation; due reminders
  appear in the open chat window without a reload, by the person's preferred
  channel and quiet hours, with mail as fallback through the platform's mail
  relay.
- A test message for the chat window that My area asks for
  (`POST /api/v1/channels/chat_window/test`): one card with a fixed sentence
  naming the installation in the person's conversation "Zugestellte
  Erinnerungen", at most 3 per person within 10 minutes, counted in assist-db.
- Group rooms with answers limited to what every member present may see, a
  notice of withheld content for the asker only, "What did I miss?" with a link
  per statement, and room memory and room reminders.
- Tools of the platform catalog with the person's own token per server;
  reading tools released per organisation and person, writing tools only
  behind a card the person confirms, each call with one `papaia.audit/1` row.
- Workflows of papaia Flow started from the conversation after the person's
  confirmation, through Flow's module relay, when Flow is installed.
- Usage for the administration only as sums per day or month, never per
  person.
- Pages built from the platform kit 0.1.0 (frame, components, light and dark
  theme, German and English), first-use, empty and error states. The vendored
  kit is the release v0.1.0 of the kit, commit `b0d9d81` (wheel and npm package
  copied unchanged from the release, with the SHA-256 of its `SHA256SUMS` in
  `kit.lock`, `kit-js.lock`, `uv.lock` and the image's requirements): quotes are
  indented, the light/dark switch names the appearance it turns on, also when
  the system setting is followed, and the menu button reads "Menü"/"Menu" with
  the menu symbol.
- Images for amd64 and arm64, pinned by version and digest, signed, with a
  CycloneDX list; install, update, backup and restore through the core. The
  build is reproducible: two builds of one commit without cache, each in a
  fresh clone, give the pinned digest with the BuildKit of the workflow
  Images, which `make release-builder` sets up locally.

### Security

- Internal TLS 1.3 from the platform PKI (`PAPAIA_PKI_DIR`) between the
  services and to the database (#9): `assist-api` speaks TLS on port 8080,
  the way in from the core's reverse proxy and catalog, only under `kritis`,
  as the core does towards modules, and serves the Assistant's own services
  on port 8081 with TLS whenever the PKI is there.
- Foreign content is read by `assist-reader` without tools, credentials or
  database, on an isolated network with the model gateway alone.
- Page sessions keep tokens on the server behind an opaque session id; both
  clients authenticate with `private_key_jwt`.
- Emergency stop of the module (whole installation, channel, action, grant or
  person), the person's own stop, and the platform halt through the kit's halt
  guard; logs carry codes, counts and ids, never message text or memory
  content.
- A ceiling of the data class any model may see
  (`PAPAIA_ASSIST_MODEL_MAX_CLASS`, default `internal`) and a capability check
  of every model alias.
- Every model request names its data class in `x-papaia-data-class`, the
  effective ceiling of its alias; none leaves without it. The model needs
  declare `max_class: confidential`, the top of the setting's range, and no
  ceiling rises above it. assist-reader takes the class with each text from
  assist-core. Refusals of the model gateway are mapped by their code:
  `class_exceeded`, `invalid_data_class` (`invalid_input`) and
  `route_class_unknown` (model not used); a 401, or a 403 without a code,
  stays `unauthenticated`.
- Fully local operation: every network is internal, the only way out is the
  mail relay.
- Every deletion and every delivery of a reminder is first a line in the
  erasure journal `papaia-assist.jsonl` at the backup target, replayed by a
  restore before the assistant starts (ADR 0048). The package follows the
  journal isolation of core 1.10.0: the core creates the file and binds it
  into the writer services `assist-api` and `assist-migrate` alone; the
  package mounts nothing of the backup target, which the core's compatibility
  gate requires. Both writers run as the account that owns the core's
  configuration (`UID`/`GID` of its `.env`), read `security/erasure-hmac`
  directly and do not start without their journal file. `assist-core` asks
  `assist-api` for the line of each of its own deletions
  (`ASSIST_ERASURE_WRITER_URL`, `/channel/erasure`, signed as on the channel)
  and deletes only after it is written. `assist-writer-init` (root, `CHOWN`
  only) hands the writers' volumes to that account, and `assist-api-key-init`
  makes the key of `assist-api` as it; the copy of the installation key, the
  POSIX ACLs at the backup target and `assist-erasure-init` are gone.
- `assist-api` delivers the audit rows of the memory operations to
  `papaia-audit` with the audit client certificate the core issues for the
  source `papaia-assist` and checks the server against the core's ingest CA;
  papaia-audit takes no certificate of the platform PKI. `assist-audit-init`
  (root, `CHOWN` and `DAC_OVERRIDE`, no network) copies the core's folder
  `infra/audit/clients/papaia-assist` for `assist-api` before every start.
  Until the core issues the certificate at install and start, the operator
  runs `papaia-ctl audit cert papaia-assist` and starts the add-on again;
  without it the assistant starts and the rows wait in the outbox (ADR 0051).
- The image takes the fixed `libzstd1` (1.5.7+dfsg-1+deb13u1, CVE-2026-124851),
  `zlib1g` (1:1.3.dfsg+really1.3.1-1+deb13u1, CVE-2026-85091) and `libssl3t64`,
  `openssl` and `openssl-provider-legacy` (3.5.10-1~deb13u1, CVE-2026-107494,
  CVE-2026-124709) from the Debian security archive, on top of the pinned base,
  until the base carries them; `make image-scan` checks the versions on both
  platforms.
- The image scan writes the complete report and `scripts/scan_gate.py`
  decides: a "critical" or "high" finding with a fix fails, one without a fix
  is listed in `no-fix.txt` and the step summary (artifact
  `image-scan-reports`, 90 days) and reviewed monthly (`docs/images.md`). A
  fixable finding of a third-party image is waived only by an entry for its
  digest and package of at most 14 days, countersigned by the security
  officer; the entry for libxml2 (CVE-2026-6653, no fix) is removed, the gosu
  entry of postgres:18.7 (CVE-2025-68121) takes the 14-day form. Every change
  runs seeded reports through the gate first.
- The database image is re-pinned to the rebuild of `postgres:18.7`
  (`sha256:64c8b0d31e4ab6ea665e8426ea406a94bf52de3c05b3a4a8bf713704eefa9328`,
  Debian 13.8: Kerberos and zlib fixed; the tag moved on 2026-11-29 with the
  same linux/amd64 and linux/arm64 images). Its remaining fixable findings,
  zstd (CVE-2026-124851) and the Go standard library of gosu, are listed for
  this digest until 2026-12-13: renewed on 2026-11-29 in place of the
  countersigned entries of 2026-11-25, which end on 2026-12-09; a release
  needs the security officer's countersignature on each entry. The entries on
  the previous digests are removed. CVE-2026-107494 and CVE-2026-124709 in
  its OpenSSL packages (DSA-6682-1, QUIC only) are listed for this digest
  until 2026-12-18, countersigned on 2026-12-04.
- No release while an exception entry is pending: the tag check of the release
  job and `make release-check` (run by `make image-push`) name each unsigned
  entry and stop. A weekly run (`make upstream-digests`) fails when the tag of
  a pinned image with an entry points to a new digest; the image is re-pinned
  within 3 working days. The scan gate reads a fix named for several release
  lines (`1.24.13, 1.25.7`), as the scanner reports Go findings.

### Not part of this release

- The page "Linked accounts" and mail and calendar need the connection
  registry papaia-connect of the core profile `connect` (`ASSIST_CONNECT_URL`),
  which the add-on package does not attach; without it the page, its
  navigation row and mail and calendar on the overview and the page
  "Abilities" are not shown. The client of the registry follows the names of
  core 1.10.0 and papaia-connect 0.1.0: audience and client `papaia-connect`,
  scope `aud-papaia-connect`, role `connect-admin`, the settings
  `ASSIST_CONNECT_*` (before `ASSIST_CONNECTIONS_*`), the registry's codes
  `CONNECT-*` and the sealing context `papaia-connect/hand-over/v3`.
- The end of a Flow run as a reminder occasion: the add-on package does not
  pass `ASSIST_FLOW_NOTICE_SECRET` on.
- Notices of papaia Studio in the chat window are built in `assist-api` but not
  wired in the add-on package.
- The Matrix channel is built but switched off; named team and function
  assistants, incoming mail, calendar rules, further messengers and acting on
  third parties without confirmation are not part of the delivery.

### Known issues

- Approval by a tap (CIBA) reaches the identity provider at its public address
  `OIDC_ISSUER`. With the bundled identity provider, `assist-api` and
  `assist-gate` accept only certificates of the core's local CA there
  (`SSL_CERT_FILE`), so the tap fails when that address carries a certificate
  of another CA. The tap is asked only for grants of the connection registry,
  which this package does not attach (see "Not part of this release"). #11
  follows up.
