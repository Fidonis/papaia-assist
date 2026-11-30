# Engineering rules — papaia Assist

These rules apply to every change to this repository. A change that violates
one of them is rejected and undone. [CONTRIBUTING.md](../CONTRIBUTING.md)
describes the pull request workflow.

Requirements are referenced by their IDs only (SE, FA, AR, DS, OP, OS, NF).
[`spec/anforderungen.md`](spec/anforderungen.md) lists every ID with
milestone, status and test; [`traceability.md`](traceability.md) maps
requirements to tests and is generated from the test markers.

## Changes to other repositories

1. A change needed in another repository of the platform is written up as a
   proposal with a patch under `docs/upstream/<repo>/`. Where this module needs
   such a change to run, it works against a local copy or overlay under
   `spikes/` or `tests/`, never against the original. Proposals count as not
   accepted: code that needs one sits behind a switch that names the proposal.

## Secrets

2. **Never commit `.env` files or key files.** Only
   [`.env.example`](../.env.example) with `CHANGE_ME` placeholders is tracked.

## Clean room

3. **No access to the source material of other assistant products** — source
   code, packages, documentation sources, prompt texts, templates or images,
   neither over the network nor locally.
4. **Nothing is copied or reproduced** from such material: no code, no
   instruction text, no identifier, no icon, no user interface text, no
   example.
5. **Own terminology only** (see the glossary in the README). Other assistant
   products are not named in this repository, and no claim of compatibility
   with, or replacement of, another product is made. `make lint` runs
   `scripts/check_foreign_marks.py`.
6. **Dependencies only per the dependency policy** of papaia Flow
   ([`license-allowlist.toml`](../license-allowlist.toml)): check the license
   at the source and list the dependency with license and reason in
   [THIRD_PARTY_LICENSES.md](../THIRD_PARTY_LICENSES.md). GPL and AGPL
   libraries are excluded.

## Commits and language

7. **Conventional Commits**, English, small, every commit signed off
   (`git commit -s`, DCO 1.1); no co-author trailers.
8. Source code, identifiers, commits and README in English. User interface
   and error texts in German and English through the gettext catalogues
   (`src/app/locale/`). Specification, ADRs and reports in German.
9. In prose the platform is called "Fidonis AI Plattform"; `papaia` appears
   only in technical identifiers.
10. Markdown files in the repository root are limited to `CHANGELOG.md`,
    `CONTRIBUTING.md`, `README.md`, `SECURITY.md` and
    `THIRD_PARTY_LICENSES.md`, plus `AGENTS.md` as a short neutral pointer to
    `CONTRIBUTING.md`; every other document lives under `docs/`
    (`make check-root-markdown`).

## Evidence

11. **No invented measurements.** A value comes only from a run that took
    place, with the command and the location of its output. A test that did
    not run has not passed. What was checked only against a stand-in of an
    interface is reported as "checked against a stand-in, not on a live
    system".
12. **Tests first.** The acceptance test of a requirement is written before its
    implementation.
13. The guarantee set (rights, audience rule, approval levels, separation of
    foreign content and instruction, memory with insight, AI disclosure,
    governance log, emergency stop, backup, offline operation) is complete in
    every milestone. The rights, audience and attack collections run in full on
    every milestone; a failure there is fixed before anything else.

## Layout

```
src/app/auth/        sign-in, identities, standing grants, token custody
src/app/core/        pure decisions (gate, audience, levels), domain model
src/app/routers/     api_* (REST) and ui_* (server-rendered pages)
src/app/services/    entry points of assist-api, -reader, -core, -gate
src/app/templates/   Jinja2 templates (manager layout and action contract)
src/app/static/      the module's chat.js and assist.css (frame and fonts: papaia-kit)
src/app/i18n/        translation helpers
src/app/locale/      gettext catalogues (de, en)
tests/               unit, contract and collection tests; stand-ins
docker/              image build, Tailwind build, compose for development
spikes/sN-<name>/    M0 experiments, one directory per spike
docs/adr/            decision records (template: 0000)
docs/upstream/       change proposals for other repositories
docs/cra/            technical file (Cyber Resilience Act)
docs/spec/           requirement list, status, decisions, reports
scripts/             repository checks (make lint)
```

## Tool chain

| Language | Tool | Requirement |
|---|---|---|
| Python | ruff, mypy (strict), pytest | `make lint test` green |
| Shell | shellcheck | `--severity=style` |
| YAML | yamllint | `--strict` with `.yamllint` |
| Dockerfiles | hadolint | CI |

Shell scripts start with `set -euo pipefail`, prefer `[[`, quote variables.
Comments explain *why*, not *what*. LF line endings, no trailing whitespace.

## Branches and commits

`feat/`, `fix/`, `docs/`, `chore/`, `ci/`, `refactor/`, `test/` prefixes;
squash-merge; subject lowercase, imperative, no trailing period.
