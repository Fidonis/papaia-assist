# papaia Assist

papaia Assist is the team assistant of the Fidonis AI Plattform, delivered as
the add-on `papaia-assist` of the core.

Start with [CONTRIBUTING.md](CONTRIBUTING.md) for the workflow and
[docs/engineering.md](docs/engineering.md) for the rules and the layout.

## Commands

- `make bootstrap` installs the Python tool chain (`uv sync --locked`).
- `make lint` runs every check, linter and type checker.
- `make test` runs the tests that need no running stack.
- `make ci` runs every required CI job locally (secrets and vulns need Docker).

## Layout

`src/app/` the services, `tests/` the tests, `deploy/papaia-addon/` the add-on
bundle, `docker/` the image and the development stack, `scripts/` the
repository checks, `docs/` decisions, specification and reports.

## Conventions

Conventional Commits in English with a DCO sign-off (`git commit -s`), licenses
from `license-allowlist.toml` only, the glossary word check (`make check-words`).
