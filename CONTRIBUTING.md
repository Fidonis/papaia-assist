# Contributing to papaia Assist

Thanks for considering a contribution. This document describes how to file
issues, propose changes, and what is expected from contributors.

## Before your first contribution

papaia Assist is built under clean-room rules. Read the engineering rules in
[docs/engineering.md](docs/engineering.md); they bind every contribution.

## Where to ask questions

- **General questions, ideas** → GitHub Discussions of the repository
- **Bugs, feature requests, documentation issues** → GitHub Issues
- **Security vulnerabilities** → private vulnerability reporting, never a public
  issue (see [SECURITY.md](SECURITY.md))

## Pull request workflow

1. Open or comment on the issue you intend to work on.
2. Branch from `main`: `feat/`, `fix/`, `docs/`, `refactor/`, `test/`, `ci/`,
   `chore/` followed by a short name.
3. Write the acceptance test of the requirement first and mark it with
   `@pytest.mark.req("<ID>")`; then write the implementation. `make
   traceability` regenerates [`docs/traceability.md`](docs/traceability.md).
4. Commit in small steps with `git commit -s` (see *Developer Certificate of
   Origin*).
5. Open a pull request against `main`; for a new dependency state its license
   and the reason.
6. `make lint test` must be green locally; CI runs the same targets. `make ci`
   runs every required job (also the license policy, the static suite of the
   platform kit, the secret scan over the full history and the vulnerability
   scan; the last two need Docker). The install, backup and restore round
   trip (`make test-roundtrip`, Docker) is the job `roundtrip` of the workflow
   `live.yml`; it runs on every change of `main` and of each `releases/*`
   branch. The live tests that need only PostgreSQL are the job `database` of
   `ci.yml` (`make dev-db test-db`, Docker). A live test that needs more of the
   development stack carries the mark `stack`. `make test-live` runs those too,
   by hand in `live.yml` and in the joint tests of the platform; it is not a
   required job.
7. PRs are squash-merged; the PR title becomes the commit message. `main` and
   the `releases/*` branches merge only with every required check green; the
   rule and its checks are in [`.github/branch-rules.yml`](.github/branch-rules.yml).
8. Every MUSS criterion of the module is cited by a test of `make test`
   ([`docs/must-criteria.md`](docs/must-criteria.md), `make must-criteria`).
   `make lint` fails while one has none; the CI job `Tests` fails unless each
   has a cited test that passed in that run (`make check-must-run`).

Every job runs on a runner hosted by GitHub (`ubuntu-latest`). A job a pull
request can start sees no secret and writes nothing;
`tests/repo/test_ci_runner_guard.py` fails a workflow that breaks this.

## Commit and PR title convention

[Conventional Commits](https://www.conventionalcommits.org/):
`<type>[(<scope>)][!]: <subject>` with the types `feat`, `fix`, `docs`,
`refactor`, `perf`, `style`, `test`, `ci`, `build`, `chore`, `revert`. The
subject is lowercase, imperative, without a trailing period. `!` marks a
breaking change.

## Developer Certificate of Origin

Every commit carries a `Signed-off-by: Name <email>` trailer matching its author
([DCO 1.1](https://developercertificate.org/)). The DCO certifies origin; it is
not a grant of rights. `make check-commits RANGE=<base>..HEAD` rejects commits
without the trailer.

## Dependencies

New dependencies follow the dependency policy of papaia Flow. The allowed
licenses are listed in [`license-allowlist.toml`](license-allowlist.toml);
`make lint` fails for any dependency (including transitive ones) whose license
is missing or not on the list. Check the license at the source, add the
dependency with license and reason to
[`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md).

`make check-license-policy` checks every locked dependency against the license
policy of the platform kit; exceptions and verified licenses are listed with
reason and source in [`license-exceptions.toml`](license-exceptions.toml).

Weak-copyleft libraries (MPL-2.0, EPL-2.0, LGPL) are only allowed unmodified,
dynamically linked and with an ADR. GPL, AGPL, SSPL, BUSL and similar licenses
are not accepted.

## Images

The add-on pins its images by version and digest (`make check-images`, part of
`make lint`; [docs/images.md](docs/images.md)). A change to an input of the
image (`src/app`, `docker/assist/requirements.txt`, `docker/assist/Dockerfile`,
`.dockerignore`) or to the version gives another digest. The build refuses
inputs with uncommitted changes.

On a push to a `releases/*` branch the workflow `Images` builds the image and
runs `make image-verify-pin`: a stale pin fails the job. To pin:

1. Merge the change into the release branch.
2. On a clean checkout of that branch, create the builder with the BuildKit
   of `.github/workflows/images.yml` (`make release-builder`) and run
   `BUILDX_BUILDER=papaia-assist-release make image-build image-pin`, then
   `make image-verify-pin`.
3. Commit the changed compose file and `.env.example` alone
   (`chore(images): pin the image of <commit>`) and open a pull request into
   the release branch. The pin is not an input, so the pinned commit gives the
   same digest.

The failed job prints the digest its build gave;
`uv run --locked python scripts/release_images.py pin --digest <digest>` writes
that digest instead of a local build. The next push run checks it either way.

## Static checks and secrets

`make conformance-me` runs the kit's conformance programme `me-v2` against a
test instance of assist-api on the loopback, with the kit's test issuer
(`vendor/papaia-kit/testing`, pinned to the kit's commit, never in an image)
and the add-on's declaration; CI runs it as the job `me-conformance`.

`make check-static` runs the static conformance suite of the platform kit over
`src/`: no execution of generated code, no query text or exchange scope built
from strings, no model names. A finding passes only through an entry in
[`static-exceptions.toml`](static-exceptions.toml) for that one place, with its
input source, reason, expiry and approval. `make secrets` scans the full
history; known development and test values are listed one by one in
`.gitleaksignore`.

The kit is a run-time dependency, vendored under `vendor/papaia-kit/<version>/`
with its SHA-256 in [`kit.lock`](kit.lock), `uv.lock` and
`docker/assist/requirements.txt`. Its npm package with the browser tools
(`pk-conform`) lies in `vendor/papaia-kit/js/` with its own lock `kit-js.lock`;
it never enters the image.

`make design` runs the kit's design check over every page of
[`ui/pages.yaml`](ui/pages.yaml) in both themes (CI job `design`, no repository
secret). A design finding that only the page rebuild removes is listed in
[`ui/design-known.yaml`](ui/design-known.yaml) with its ticket; accessibility
findings of the levels "critical" and "serious" are never listed. A changed
page needs screenshots at 1440 and 390 px in both themes in its pull request.

To update the kit: put the wheel and the npm package of the kit's release build
(`make release TAG=v<version>` in the kit, copied unchanged) into
`vendor/papaia-kit/<version>/` and `vendor/papaia-kit/js/`, remove the old files, update `kit.lock`,
`kit-js.lock`, the version and path source in `pyproject.toml`, the image pins
(`docker/assist/Dockerfile`, `docker/images.toml`, `.dockerignore`), then run
`uv lock` and `uv export --frozen --no-dev --no-emit-project --format
requirements-txt -o docker/assist/requirements.txt`. `tests/repo/test_kit_lock.py`
checks that everything agrees, `make check-halt` that the module's halt check
still passes the kit's halt vectors.

## Code style

| Language | Tool |
|---|---|
| Python | `ruff check`, `ruff format`, `mypy --strict` |
| YAML | `yamllint --strict` |
| Shell | `shellcheck` |
| Dockerfile | `hadolint` |

## License of your contributions (Inbound = Outbound)

This project is published under the [MIT license](LICENSE). By submitting a
contribution you agree that it is licensed under the same license. No separate
CLA is required.
