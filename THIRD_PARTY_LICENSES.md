# Third-party licenses

Every dependency is checked against [`license-allowlist.toml`](license-allowlist.toml)
by `make check-licenses` (OS-06). The license was checked in the package
metadata of the locked version; the reason states why the dependency is needed
instead of own code.

## Runtime (shipped in the image)

| Package | License | Reason |
| --- | --- | --- |
| fastapi | MIT | HTTP services and server-rendered pages, same stack as papaia-manager (AR-18) |
| starlette | BSD-3-Clause | ASGI base of fastapi |
| uvicorn | BSD-3-Clause | ASGI server |
| pydantic, pydantic_core | MIT | Typed schemas of mandate, reader results and contracts (AR-04) |
| jinja2, markupsafe | BSD-3-Clause | Templates of the pages (AR-18) |
| babel | BSD-3-Clause | gettext catalogues de/en (AR-15, NF-11) |
| python-multipart | Apache-2.0 | Form posts of the pages |
| asyncpg | Apache-2.0 | PostgreSQL driver, as in papaia Flow |
| httpx, httpcore, h11, anyio, idna, certifi | BSD-3-Clause, MIT, MPL-2.0 (certifi, unmodified data, Flow ADR 0019 exception) | HTTP client to Keycloak, LiteLLM, MCP servers, Flow and channels |
| pyjwt | MIT | Token verification (SE-02) |
| cryptography, cffi, pycparser | Apache-2.0 OR BSD-3-Clause, MIT-0, BSD-3-Clause | Sealing of the standing-grant store (SE-04), signatures (AR-11) |
| pyyaml | MIT | Mandate files (FA-71) |
| jsonschema, jsonschema-specifications, referencing, rpds-py, attrs | MIT | Mandate and reader schema validation (FA-71, AR-04) |
| typing_extensions, typing-inspection, annotated-types, annotated-doc | PSF-2.0, MIT | Typing helpers of pydantic and fastapi |
| click | BSD-3-Clause | Transitive (uvicorn) |
| opentelemetry-api | Apache-2.0 | Transitive (fastapi); trace context (AR-16) |
| papaia-kit 0.1.0 (MIT, vendored) | MIT | Platform contract: audit writer, frame and macros of the pages, catalog reader, platform halt guard (PLT-61); the kit's release build, unchanged, with its `LICENSE` and `THIRD_PARTY_LICENSES.md` in the dist-info; wheel under `vendor/papaia-kit/`, commit and SHA-256 in `kit.lock`. MIT asks only for the copyright and permission text, which the vendored wheel keeps |

## Development and CI only (never in an artefact)

| Package | License | Note |
| --- | --- | --- |
| pytest, pluggy, iniconfig, pygments, packaging | MIT, BSD-2-Clause, Apache-2.0 OR BSD-2-Clause | Tests |
| ruff | MIT | Lint and format |
| mypy, mypy_extensions, librt, ast_serialize, pathspec | MIT, MPL-2.0 (pathspec, unmodified) | Type checks |
| types-pyyaml, types-jsonschema | Apache-2.0 | Type stubs |
| yamllint | GPL-3.0-or-later | Standalone tool, runs only in development and CI |

## Container images

| Image | Version | License | Reason |
| --- | --- | --- | --- |
| `python` | 3.12.16-slim-trixie, pinned by digest in `docker/assist/Dockerfile` | PSF-2.0 (interpreter); Debian base with GPL system programs (aggregation, not linked by the module) | Runtime of the services; same base as papaia Core and papaia Flow. The CycloneDX list of each release (`make image-sbom`) names every package of the image |
| `postgres` | 18.7, pinned by digest in the add-on | PostgreSQL License (server); Debian base with GPL system programs | assist-db, same version as papaia Flow; 18.3 had critical findings with fixes |

## Release and check tools (containers, never shipped)

| Image | Version | License | Use |
| --- | --- | --- | --- |
| `aquasecurity/trivy` | 0.69.1 | Apache-2.0 | CycloneDX lists and vulnerability scan of the images |
| `sigstore/cosign` | 2.4.1 | Apache-2.0 | Signature, attestations and their verification |
| `moby/buildkit` | 0.27.1 | Apache-2.0 | Builder of the release images in CI |
| `registry` | 2.8.3 | Apache-2.0 | Throwaway registry of `make test-images` |

## Front end assets

The frame of every page, its stylesheet, script, symbols and fonts come from
papaia-kit 0.1.0 (MIT, vendored wheel under `vendor/papaia-kit/`, see
`kit.lock`); the kit lists the licenses of what it ships in its own
`THIRD_PARTY_LICENSES.md`. The module adds only
its own `chat.js` and `assist.css`, no third-party front end code.

The fonts of the frame are IBM Plex Sans and IBM Plex Mono under the SIL Open
Font License 1.1; the kit's wheel ships each font with its license text
(`papaia_kit/_data/dist/fonts/LICENSE-OFL-1.1-*.txt`), which is what the OFL
asks for. Neither the OFL nor the MIT license of the kit asks for a `NOTICE`
file, so the repository and the image carry none; Apache-2.0 packages that ship
a `NOTICE` keep it in their installed metadata in the image.

The design check (`make design`, CI only, not part of the image) uses the
kit's npm package `@papaia/kit` 0.1.0 (MIT, `vendor/papaia-kit/js/` with its `LICENSE`, see
`kit-js.lock`) with `playwright-core` (Apache-2.0) and `axe-core` (MPL-2.0),
locked in `scripts/design/package-lock.json` and installed into `.pk/`.

## Services the module talks to but does not ship

Keycloak (Apache-2.0), PostgreSQL (PostgreSQL), LiteLLM (MIT core), Ollama
(MIT, development only), chat servers run by the customer. They are reached
over their interfaces only.
