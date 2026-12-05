# Changelog

All notable changes of papaia-assist are listed here, newest first. Versions
follow [Semantic Versioning](https://semver.org/); the version of an entry is
the version of the add-on manifest (`deploy/papaia-addon/papaia-app.yaml`), of
`pyproject.toml` and of the image tag. An entry reads `Unreleased` until its
tag `vX.Y.Z` exists.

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
