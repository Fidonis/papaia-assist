# Images, versions and supply chain

How the images of the add-on are named, built, listed, scanned, signed and
verified (ASS-40, PLT-36, PLT-37). The rules are checked by `make check-images`
(part of `make lint`); the configuration is `docker/images.toml`, the tool
`scripts/release_images.py`.

## What the add-on names

Every `image:` of `deploy/papaia-addon/docker-compose.yml` is

```text
${VARIABLE:-name:version@sha256:digest}
```

- a fixed version tag **and** the digest of the image index (amd64 and arm64);
  `latest`, `dev`, a branch name or a tag without a digest fail the check;
- the same value in `.env.example`, the same version in `papaia-app.yaml`
  (`version` for the image built here, `components[].version` for the others);
- no `build:`: the add-on runs released images only.

The development profile (`docker/assist/compose.yaml`) and the development stack
(`docker/dev/`) build or pull under local tags; they are not a delivery.

| Image | Variable | Source |
| --- | --- | --- |
| `ghcr.io/fidonis/papaia-assist` | `PAPAIA_ASSIST_IMAGE` | built here (`docker/assist/Dockerfile`, stage `service`) |
| `docker.io/library/postgres` | `PAPAIA_ASSIST_POSTGRES_IMAGE` | upstream, pinned |

An operator who mirrors the images sets the variables to the mirror's names
and keeps `:version@sha256:digest`; the digest is the same in every registry.

## How containers run

Every container runs with a read-only file system, `cap_drop: [ALL]`,
`no-new-privileges` and a numeric `user` other than 0, named in the compose
file (the image sets `USER 10001:10001` as well); the writers of the erasure
journal run as the account that owns the core's configuration
(`${UID:-1000}:${GID:-1000}`, rule `config-owner`). Deviations are listed with
their reason in `docker/images.toml`; the check fails on a deviation that is
not listed and on a listed one that no longer exists. A deviation of the rule
`capabilities` lists the capabilities, and `cap_add` must be exactly that list.

| Service | Deviation | Reason |
| --- | --- | --- |
| `assist-db` | starts as root; `CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `SETGID`, `SETUID` | the PostgreSQL entrypoint hands the data directory to the postgres user (999) once and runs the server as that user |
| `assist-key-publish` | runs as root, no capability | one-shot step: writes the public keys of `assist-api` and `assist-gate` into the core's folder `addons/papaia-assist/keys`, which Docker makes for root; without capabilities, without network and with the client volumes read-only it cannot read a private key (mode 0600 of another account) |
| `assist-writer-init` | runs as root; `CHOWN` | one-shot step: hands the volumes of the writers of the erasure journal (local copy `papaia-erasure`, key folder of `assist-api`) to the account that owns the core's configuration before every start (ADR 0048); no network |
| `assist-audit-init` | runs as root; `CHOWN`, `DAC_OVERRIDE` | one-shot step: copies the audit client certificate of `papaia-assist` from the core's folder `infra/audit/clients/papaia-assist`, whose key (mode 0600) belongs to root or to the account that owns the configuration, for the account `assist-api` runs as before every start (ADR 0051); no network, that folder read-only; not `DAC_READ_SEARCH`, which opens `open_by_handle_at` |
| `assist-api`, `assist-migrate`, `assist-api-key-init` | run as `${UID:-1000}:${GID:-1000}` (rule `config-owner`) | the writers of the erasure journal and the key step of `assist-api`: the core binds the module's journal, a file of mode 0600 of the account that owns its configuration (`UID` and `GID` of its `.env`), into the writers alone (ADR 0048) |

No deviation can allow a host namespace or the namespace of another container,
an unconfined seccomp or AppArmor profile, a switched-off label, `privileged`,
devices, `group_add`, `sysctls`, or a mount of the runtime socket, the host root
or a host directory that holds the socket.

## Version

One version `X.Y.Z` per release: `version` in `deploy/papaia-addon/papaia-app.yaml`,
`version` in `pyproject.toml`, `app.__version__`, the image tag, the image label
`org.opencontainers.image.version` and the git tag `vX.Y.Z`
(`uv run --locked python scripts/release_images.py tag vX.Y.Z` checks the tag;
the release job runs it first).

## Build

```bash
make release-builder # builder papaia-assist-release with the BuildKit of the workflow Images
make image-build     # amd64 and arm64 into dist/images/ (OCI archive, one layout per platform)
make image-sbom      # CycloneDX list per platform into dist/images/
make image-scan      # the built image and every pinned image, each for amd64 and arm64; fails on fixable "high" and "critical", reports into dist/images/scan/
make scan-gate-selftest  # the gate fails the seeded fixable findings and passes the seeded ones without a fix
make vulns           # the lock files (osv-scanner and scripts/vuln_gate.py); fails on fixable "high" and "critical"
make image-pin       # write the digest of the last build into the compose file and .env.example
make image-verify-pin  # fail when the last build did not give the pinned digest (stale pin)
```

The build reads the inputs of `docker/images.toml` only
(`docker/assist/requirements.txt` and `src/app`; `.dockerignore` holds the
same list) and refuses to start when one of them has uncommitted changes. It is
meant to be repeatable, so that the pinned digest can be rebuilt from the tagged
tree: base pinned by digest, dependencies installed only with their hashes,
all file times fixed (`SOURCE_DATE_EPOCH=0`, `rewrite-timestamp`), hash-based
byte code, account dates from `SOURCE_DATE_EPOCH`, no attestation inside the
index. The builder is part of the result: CI uses the BuildKit named in
`.github/workflows/images.yml`, and `make release-builder` creates a local
builder with the same one (`BUILDKIT_IMAGE` of the Makefile; a test holds both
equal). A digest to pin is built with it:
`BUILDX_BUILDER=papaia-assist-release make image-build`. Two builds of one
commit without cache, each in a fresh clone, give the same digest. The pin is
not an input, so writing it does not change the image.

Only two steps of the Dockerfile reach the network: the dependency step, and
only the package index (`--index-url https://pypi.org/simple`, no other
source), and at most one apt step for security fixes; every other step runs
with `--network=none` (`make check-images` holds the Dockerfile to that). pip
waits up to 60 s for an answer and asks again ten times. A build that still
fails is run again by `scripts/release_images.py` after a pause, up to three
times (`--attempts`, at most five); finished layers stay in the
builder.

`IMAGE_BUILD_FLAGS="--cache <folder>"` reads and renews a local layer cache (the
dependency cache): with a cache from an earlier build, the layers up to the
dependency step come from the folder and the build does not need the package
index at all. The new cache is written next to the folder and replaces it only
after a successful build. The workflow keeps the folder in the job's temporary
directory and stores it with the key
`assist-image-deps-<hash of docker/assist/requirements.txt and the Dockerfile>`,
so a changed lock file or Dockerfile starts a new cache. A cached layer is not
trusted for a release: the release job builds without a cache, and the digest is
compared with the pin either way, so a layer that differs from the index gives
another digest and fails the comparison.

### Security fixes on top of the base

When a Debian package of the pinned base has a fixed version that the newest
digest of the base tag does not carry yet, the apt step takes exactly that
version: from the Debian security archive (`http://deb.debian.org/debian-security`)
alone, checked with the archive keyring of the base, as an upgrade of an
installed package, each package once with `name=version`. Lists and logs leave
the image, so the build stays repeatable. `make check-images` refuses any other
form, and `make image-scan` first lists the pinned packages per platform from
the package database of the build (`release_images.py packages`) and fails when
one is missing or older; `make test-image-packages` checks the fixed versions
of the current step. The step currently takes `libzstd1` 1.5.7+dfsg-1+deb13u1
(CVE-2026-124851), `zlib1g` 1:1.3.dfsg+really1.3.1-1+deb13u1
(CVE-2026-85091), `libssl3t64`, `openssl` and `openssl-provider-legacy`
3.5.10-1~deb13u1 (CVE-2026-107494, CVE-2026-124709) and `libc6` and `libc-bin`
2.41-12+deb13u6 (CVE-2026-136270). It goes once the digest
of the base tag carries all of them: then the base is re-pinned and the step
removed. The security archive keeps only the
newest version of a package, so a later fix of the same package makes the build
fail until the step names it.

### Pin on release branches

On every push to a `releases/*` branch the job `images` runs
`make image-verify-pin` after the scans: a build that no longer gives the
pinned digest fails the job and names both digests. Pin after every change of
an input that reaches a release branch (`CONTRIBUTING.md`, "Images").

The scanner (Trivy) and the signing tool (cosign) run as containers pinned by
digest, without capabilities and as the calling user, who owns the cache
(`TRIVY_CACHE`, default `~/.cache/papaia-assist-trivy`), `dist/images/` and the
registry sign-in.

## Release

1. Set the version (manifest, `pyproject.toml`, `app.__version__`, then
   `uv lock`).
2. `make image-build image-sbom image-scan`, then `make image-pin`. Commit.
3. Tag that commit `vX.Y.Z` on the default branch. The job `release` of the
   workflow `Images` refuses a tag whose commit is not on the default branch,
   a tag that is not the release version, and any tag while an entry of
   `security/exceptions.yaml` is `pending` or has no countersignature (rule
   R2; `release_images.py tag` names id, package and image of each such entry
   and exits non-zero; locally `make release-check`, which `make image-push`
   runs first). It builds the archive again with
   `--verify-pin`, lists and scans it, and `make image-push` compares the digest
   once more before it issues the build that names `IMAGE_PUSH_PREFIX`
   (repository variable, read by the script from the environment). The digest
   the registry build reports is compared with the pin a second time.
4. `make image-sign` signs the index and every platform image and attaches the
   CycloneDX lists as attestations. The key and its passphrase come from the
   secrets `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` of the environment
   `release`; they are passed by name and never written anywhere.
5. `make image-verify` checks the signature and the attestations with the
   public key of the release (repository variable `COSIGN_PUBLIC_KEY`).

A digest that differs in the archive build fails the job before anything is
pushed: pin the new digest (step 2) and tag again. If only the second
comparison fails, the image is in the registry under the version tag but not
signed; the job fails and names the tag to remove.

`make image-sign` and `make image-verify` use the reference
`uv run --locked python scripts/release_images.py sign-ref` prints:
`IMAGE_PUSH_PREFIX` must be `host[:port][/path]` in lowercase and is joined
with the image name and the pinned digest. A prefix of another shape stops the
target before the signing tool starts.

### Before the first release: settings of the repository

The tag check is part of the workflow file of the tagged commit, so it is no
lock on its own. The repository owner sets, before the first release:

1. a tag rule for `v*`: only the release role creates, moves or deletes them;
2. the environment `release` with required reviewers, deployment limited to the
   protected `v*` tags, and `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` as its
   secrets only (not repository secrets);
3. the repository variables `IMAGE_PUSH_PREFIX` and `COSIGN_PUBLIC_KEY`.

### Signature and the public transparency log

`make image-sign` passes `--tlog-upload=false` (`COSIGN_FLAGS`): nothing is
written to the public transparency log, because an entry there would publish
the digest and the registry path of a private repository. Verification then
names the key and skips the log lookup (`--insecure-ignore-tlog=true`,
`COSIGN_VERIFY_FLAGS`; the signature itself is checked in full against the
public key).

**Open decision (repository owner, before the first release).** Keep the
default (nothing published, verification depends on the key alone) or write
the public log (`COSIGN_FLAGS=` and `COSIGN_VERIFY_FLAGS=` empty; publishes
digest and registry path of each signed image). Record the choice and its date
here; a change of the default is a change of the two variables in the
`Makefile` and of the test that fixes them.

Verifying a pulled image:

```bash
COSIGN_PUBLIC_KEY=<public key file> IMAGE_PUSH_PREFIX=<registry>/<path> make image-verify
```

or directly with cosign:

```bash
cosign verify --insecure-ignore-tlog=true --key <public key> <registry>/papaia-assist@sha256:<digest>
cosign verify-attestation --insecure-ignore-tlog=true --type cyclonedx --key <public key> <registry>/papaia-assist@sha256:<digest>
```

`make test-images` runs the whole round trip on a throwaway registry on
127.0.0.1 with a throwaway key: build, list, push, sign, verify, and a refused
verification with another key.

## Findings

### Gate rule

The scanner writes its complete JSON report per image and platform: every
severity, fixed and not fixed, nothing dropped before the decision.
`scripts/scan_gate.py` decides from the reports (`make image-scan`):

- a finding of severity "critical" or "high" with a fixed version fails the
  run, unless an entry of `security/exceptions.yaml` allowed below covers it;
- a finding of severity "critical" or "high" without a fixed version never
  fails the run; it is listed in `no-fix.txt`, in the output and in the step
  summary, and the monthly review reads it;
- "medium", "low" and "unknown" findings are counted, not gated.

The rule holds for the built image and for every image the delivery pins, on
both platforms. The scan runs on every change and every night against the
default branch, so a finding published later fails the nightly run. Before the
scan, `make scan-gate-selftest` runs the seeded reports of `tests/data/scan/`
through the gate: the job fails when the seeded fixable findings pass, or when
the seeded findings without a fix fail. Titles and descriptions of the report
are never printed; the gate shows ids, packages and versions only. A fixed
version may name the first fix of several release lines, comma separated (Go
findings, for example `1.24.13, 1.25.7`); any other shape stops the gate.

The lock files follow the same rule (`make vulns`, `scripts/vuln_gate.py`); a
finding without a score counts as high there.

### Report

Every run of the workflow `Images` keeps the artifact `image-scan-reports` for
90 days, also when the scan fails:

- `dist/images/scan/<image>.linux-<arch>.json`: the complete reports;
- `dist/images/scan/no-fix.txt`: one line per critical or high finding without
  a fix (image with digest, platform, id, package, installed version,
  severity);
- `dist/images/scan/summary.md`: the counts per image and platform (failing,
  excepted, without fix, medium, low, unknown), also written to the step
  summary of the job;
- `dist/vulns/vuln-gate.txt`: the listed and the failing lines of the
  dependency gate of the lock files.

### Accepted findings

`security/exceptions.yaml` holds two forms; `make check-images` and the gate
refuse an entry that breaks its form, and such an entry waives nothing.

- **Own image and lock files** (unchanged): `id`, where it applies (`paths` or
  `purls`; a package of a lock file by its purl without version, for example
  `pkg:pypi/urllib3`), `statement` with the reason, and `expired_at` at most 90
  days ahead. It never covers a finding of a third-party image.
- **Third-party image, 14 days at most**: for a fixable finding of a pinned
  upstream image whose distribution already ships the fixed package but whose
  upstream image is not rebuilt yet. The entry waives exactly that finding of
  that digest:

  ```yaml
  - id: CVE-2026-00000
    image: "docker.io/library/postgres:18.7@sha256:<digest the delivery pins>"
    package: libexample1
    statement: >-
      Distribution fix available (version), upstream image not rebuilt yet;
      why the finding is not reachable meanwhile.
    added: 2026-11-25
    expires: 2026-12-09   # at most 14 days after added
    countersignature: pending   # "signed YYYY-MM-DD" once the security officer signed
  ```

  An entry without a digest, with a longer term, or for a digest the delivery
  no longer pins is refused; an expired entry fails the run.

Every entry is listed for the security officer's countersignature; until then
the approval is pending. A `pending` entry waives its finding in the scan of
milestone branches; it never reaches a release (rule R2, `make release-check`).
An entry that covers only findings without a fix
fails the run: remove it, the report lists those findings. A finding in an
upstream image is answered by moving to the upstream release that fixes it
(version and digest in the compose file, `.env.example` and the manifest); an
entry is for the days until that release exists.

### Upstream state of third-party entries

Rule R1: the `statement` of each third-party entry names the checked tag, the
digest that tag pointed to and the day of the check, and the platforms
scanned. `make upstream-digests` resolves the tag of every pinned image that
has an entry in its registry, reading the index only with an anonymous pull
token, and fails when the tag points to another digest than the pin, naming
the tag, the pinned and the current digest. The job `upstream` of the workflow
`Images` runs it every Monday. When it fails, the image is re-pinned within 3
working days (compose file, `.env.example`), both platforms are scanned again,
and every entry the rebuild no longer needs is removed. A re-pin never extends
a term: an entry carried over to the new digest keeps its `added` and
`expires`.

Current entries: `postgres:18.7` is pinned at
`sha256:64c8b0d31e4ab6ea665e8426ea406a94bf52de3c05b3a4a8bf713704eefa9328`
(Debian 13.8, checked 2026-11-29, scanned on linux/amd64 and linux/arm64).
The tag moved on 2026-11-29 with the same linux/amd64 and linux/arm64 images
(only linux/riscv64 was rebuilt), so the entries were carried over with their
term. Its fixable findings are CVE-2026-124851 in `libzstd1` and `zstd`
(1.5.7+dfsg-1; the fix is only in trixie-security) and 26 findings of the Go
standard library in gosu (go1.24.6). The entries of 2026-11-25 (signed under
the pre-approval of the security officer, ending 2026-12-09) are renewed on
2026-11-29 until 2026-12-13, since no upstream digest carries the fixes yet;
the renewal is `pending` until the security officer signs it, and
`make release-check` refuses a release until then. Any other fixable finding
fails the gate and needs a new submission. Since 2026-12-04 the scan also
reports CVE-2026-107494 and CVE-2026-124709 (DSA-6682-1) in `libssl3t64`,
`openssl` and `openssl-provider-legacy` (3.5.9-1~deb13u1; the fix
3.5.10-1~deb13u1 is only in trixie-security): six entries of a new
submission, added 2026-12-04, ending 2026-12-18, countersigned on 2026-12-04.
On 2026-12-07 the tag still points to the pinned digest (local run of make
upstream-digests on main d61accfa8014) and the scan of both platforms gives the
same findings (run 47810527008): all 34 entries are renewed as one new
submission, added 2026-12-07, ending 2026-12-21, countersigned by the security
officer on 2026-12-07. On 2026-12-15 the tag still points to the pinned digest
and the scan also reports CVE-2026-136270 in `libc-bin`, `libc-l10n`, `libc6`
and `locales` (2.41-12+deb13u5; the fix 2.41-12+deb13u6 is only in
trixie-security): four entries of a new submission, added 2026-12-15, ending
2026-12-29, `pending`.

### Monthly review

On the first working day of each month a maintainer opens the latest run of
`Images` on the milestone branch (or, without one, the default branch),
downloads `image-scan-reports` and reads `no-fix.txt`. Where a fix has
appeared, the image is rebuilt (own image) or re-pinned (upstream image) in a
change of its own. Then the maintainer adds a row to the table below: date,
run, the counts per image from the step summary, and the actions taken.

| Date | Run | Counts per image | Actions |
| --- | --- | --- | --- |
