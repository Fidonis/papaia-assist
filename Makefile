# papaia Assist developer entry points. CI calls the same targets, so a green
# `make lint test` locally means a green pipeline.

SHELL := bash
.SHELLFLAGS := -euo pipefail -c
.DEFAULT_GOAL := help
MAKEFLAGS += --no-builtin-rules

# `--locked` fails when uv.lock is out of date instead of silently rewriting it.
UV_RUN ?= uv run --locked

DEV_DIR := docker/dev
DEV_COMPOSE := docker compose -f $(DEV_DIR)/docker-compose.yml --env-file $(DEV_DIR)/dev-values.conf
# Owner login and role passwords of the development database (dev-values.conf, ADR 0004).
DEV_DB_ENV = PYTHONPATH=src \
	ASSIST_DB_OWNER_DSN=postgresql://assist_owner:dev-only-db@127.0.0.1:$${ASSIST_DEV_DB_PORT:-56432}/assist \
	ASSIST_DB_PASSWORD_ASSIST_API=dev-only-db ASSIST_DB_PASSWORD_ASSIST_CORE=dev-only-db \
	ASSIST_DB_PASSWORD_ASSIST_READER=dev-only-db ASSIST_DB_PASSWORD_ASSIST_GATE=dev-only-db \
	ASSIST_DB_PASSWORD_ASSIST_TIMER=dev-only-db

SHELLCHECK_IMAGE ?= docker.io/koalaman/shellcheck:v0.11.0@sha256:61862eba1fcf09a484ebcc6feea46f1782532571a34ed51fedf90dd25f925a8d
# A local shellcheck is used when installed; otherwise the pinned container.
SHELLCHECK ?= $(shell command -v shellcheck 2>/dev/null || echo 'docker run --rm -v "$(CURDIR):/mnt" -w /mnt $(SHELLCHECK_IMAGE)')
HADOLINT_IMAGE ?= docker.io/hadolint/hadolint:v2.15.1@sha256:32dac94127fd60b7b7e3fbfc65e1383b9b5e25c9bfd7b8536de7a539fe68a12d
OSV_SCANNER_IMAGE ?= ghcr.io/google/osv-scanner:v2.7.0@sha256:4f3b7e2c64b9d38a5febc5a7e4a3dfef1d1362f726dea7a2ef4762b46469fcd0
TRIVY_IMAGE ?= ghcr.io/aquasecurity/trivy:0.69.1@sha256:1c78ed1ef824ab8bb05b04359d186e4c1229d0b3e67005faacb54a7d71974f73
COSIGN_IMAGE ?= ghcr.io/sigstore/cosign/cosign:v2.4.1@sha256:b03690aa52bfe94054187142fba24dc54137650682810633901767d8a3e15b31
# Throwaway registry of the release round trip (make test-images).
REGISTRY_IMAGE ?= docker.io/library/registry:2.8.3@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373

.PHONY: help
help: ## List available targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z0-9_-]+:.*## / {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

.PHONY: bootstrap
bootstrap: ## Install the Python tool chain
	uv sync --locked

# ---------------------------------------------------------------------------
# Lint
# ---------------------------------------------------------------------------
.PHONY: lint
lint: check-root-markdown check-changelog check-delivered-state check-foreign-marks check-examples check-licenses check-traceability check-must check-sectors check-images check-words check-catalog check-halt lint-py lint-yaml lint-shell lint-docker ## Run every check, linter and type checker

.PHONY: check-root-markdown
check-root-markdown: ## Only AGENTS, CHANGELOG, CONTRIBUTING, README, SECURITY, THIRD_PARTY_LICENSES as Markdown in the root
	$(UV_RUN) python scripts/check_root_markdown.py

.PHONY: check-changelog
check-changelog: ## The newest entry of CHANGELOG.md is the version of the manifest and pyproject.toml (PLT-37-A1)
	$(UV_RUN) python scripts/check_changelog.py

.PHONY: check-delivered-state
check-delivered-state: ## README and status document describe the delivered state: no milestone labels, no stale phrases, the manifest's contract generation (ASS-40-A6)
	$(UV_RUN) python scripts/check_delivered_state.py

.PHONY: check-foreign-marks
check-foreign-marks: ## Clean room: no foreign names, notices or claims (OS-02, OS-03)
	$(UV_RUN) python scripts/check_foreign_marks.py

.PHONY: check-examples
check-examples: ## Example data is synthetic (OS-04)
	$(UV_RUN) python scripts/check_examples.py

.PHONY: check-licenses
check-licenses: ## License allowlist for every locked Python environment (OS-06)
	$(UV_RUN) python scripts/check_licenses.py --project . --ignore papaia-assist
	@for lock in $$(git ls-files -co --exclude-standard -- 'spikes/*/uv.lock'); do \
		dir="$$(dirname "$$lock")"; name="$$(basename "$$dir")"; echo "check-licenses $$dir"; \
		(cd "$$dir" && uv sync --locked --quiet && uv run --locked python "$(CURDIR)/scripts/check_licenses.py" \
			--project . --allowlist "$(CURDIR)/license-allowlist.toml" --ignore "spike-$$name") || exit 1; \
	done

.PHONY: check-words
check-words: ## Platform word check over the page texts; known findings in i18n/words-known.yaml (ADR 0045)
	$(UV_RUN) python scripts/export_texts.py --check
	$(UV_RUN) python scripts/check_words.py

.PHONY: texts
texts: ## Write the export of the page texts for the word check (i18n/export)
	$(UV_RUN) python scripts/export_texts.py

.PHONY: check-catalog
check-catalog: ## German and English catalogues complete: every shown text and message in both (ASS-44-A4)
	$(UV_RUN) python scripts/check_catalog.py

.PHONY: check-traceability
check-traceability: ## Requirement list and traceability matrix up to date (NF-12)
	$(UV_RUN) python scripts/traceability.py --check $(if $(MILESTONE),--milestone $(MILESTONE),)

.PHONY: traceability
traceability: ## Regenerate docs/spec/anforderungen.md and docs/traceability.md
	$(UV_RUN) python scripts/traceability.py

.PHONY: check-must
check-must: ## Every MUSS criterion cited by a test of `make test`, table up to date (ASS-40)
	$(UV_RUN) python scripts/must_criteria.py --check

.PHONY: check-must-run
check-must-run: ## Every MUSS criterion has a cited test that passed in the run of JUNIT= (report of make test)
	@test -n "$(JUNIT)" || { echo "usage: make check-must-run JUNIT=<report of make test>"; exit 2; }
	$(UV_RUN) python scripts/must_criteria.py --junit "$(JUNIT)"

.PHONY: must-criteria
must-criteria: ## Regenerate docs/must-criteria.md
	$(UV_RUN) python scripts/must_criteria.py

.PHONY: check-sectors
check-sectors: ## Sector scenarios: every marker known, overview up to date
	$(UV_RUN) python scripts/sectors.py --check

.PHONY: sectors
sectors: ## Regenerate docs/spec/branchenszenarien.md
	$(UV_RUN) python scripts/sectors.py

.PHONY: check-images
check-images: ## The add-on pins every image by version and digest, hardened, not root (ASS-40, PLT-36)
	$(UV_RUN) python scripts/release_images.py check

.PHONY: check-license-policy
check-license-policy: ## Every locked dependency against the license policy of the platform kit (ADR 0038)
	$(UV_RUN) papaia-kit licenses check --python-project . --exceptions license-exceptions.toml

.PHONY: check-static
check-static: ## Static conformance suite of the kit over the server code (exceptions in static-exceptions.toml)
	$(UV_RUN) papaia-kit conformance static src --exceptions static-exceptions.toml

.PHONY: check-halt
check-halt: ## Halt conformance suite of the kit against the module's halt check (ADR 0068, PLT-61)
	$(UV_RUN) papaia-kit conformance halt --driver "python scripts/halt_driver.py"

.PHONY: conformance-me
conformance-me: ## Conformance programme me-v2 of the kit against a loopback test instance of assist-api (ME-19; optional REPORT= JUnit file)
	$(UV_RUN) python scripts/me_conformance.py $(if $(REPORT),--junit "$(REPORT)",)

.PHONY: secrets
secrets: ## Secret scan over the full history of HEAD (gitleaks container, exceptions in .gitleaksignore)
	scripts/check-secrets.sh

VULN_OUT ?= dist/vulns

.PHONY: vulns
# The scanner exits 1 when it finds anything; the gate decides: fixable high and
# critical findings fail unless security/exceptions.yaml accepts them with a
# reason and an end (ASS-40-A5). Any other exit of the scanner stops the target.
vulns: ## Known vulnerabilities of uv.lock and the image's runtime lock; fails on fixable high and critical (osv-scanner container)
	@mkdir -p $(VULN_OUT)
	@status=0; docker run --rm --user "$$(id -u):$$(id -g)" --cap-drop ALL \
		--security-opt no-new-privileges:true -v "$(CURDIR)/uv.lock:/src/uv.lock:ro" \
		-v "$(CURDIR)/docker/assist/requirements.txt:/src/docker/assist/requirements.txt:ro" -w /src \
		$(OSV_SCANNER_IMAGE) scan source --format json \
		--lockfile uv.lock --lockfile docker/assist/requirements.txt > $(VULN_OUT)/osv.json || status=$$?; \
	if [[ $$status -ne 0 && $$status -ne 1 ]]; then echo "vulns: the scanner failed (exit $$status)" >&2; exit 2; fi
	$(UV_RUN) python scripts/vuln_gate.py $(VULN_OUT)/osv.json --listed $(VULN_OUT)/vuln-gate.txt

.PHONY: ci
ci: lint test check-license-policy check-static secrets vulns ## Every required CI job, locally (CI-L)

# The design check of the kit (PLT-83, oberfl 3.8): pk-conform comes from the
# kit's npm package vendored under vendor/papaia-kit/js (digest in kit-js.lock);
# scripts/design-tools.sh installs it with its locked peers and Chromium into .pk/.
.PHONY: design-tools
design-tools: ## Install pk-conform of the vendored kit, its locked peers and Chromium into .pk/
	scripts/design-tools.sh

.PHONY: design
design: design-tools ## Design check of every page of ui/pages.yaml, both themes (optional PORT=, REPORT=)
	scripts/design-check.sh "$(or $(PORT),57840)" "$(or $(REPORT),design-report.json)"

.PHONY: browser
browser: design-tools ## Browser journeys of the chat window: phone width, keyboard, first use, live delivery (optional PORT=, REPORT=)
	scripts/browser-check.sh "$(or $(PORT),57841)" "$(or $(REPORT),journeys-report.json)"

.PHONY: check-commits
check-commits: ## DCO and Conventional Commits for RANGE=base..head
	@test -n "$(RANGE)" || { echo "usage: make check-commits RANGE=<base>..HEAD"; exit 2; }
	$(UV_RUN) python scripts/check_commits.py "$(RANGE)"

.PHONY: lint-py
lint-py: ## ruff (lint + format check) and mypy --strict
	$(UV_RUN) ruff check .
	$(UV_RUN) ruff format --check .
	$(UV_RUN) mypy

.PHONY: lint-yaml
lint-yaml: ## yamllint --strict
	$(UV_RUN) yamllint --strict .

.PHONY: lint-shell
lint-shell: ## shellcheck for every tracked shell script (container when not installed)
	@files="$$(git ls-files -co --exclude-standard -- '*.sh')"; \
	if [[ -n "$$files" ]]; then $(SHELLCHECK) --severity=style $$files; else echo "lint-shell: no scripts"; fi

.PHONY: lint-docker
lint-docker: ## hadolint for every Dockerfile (container, no local install needed)
	@for f in $$(git ls-files -co --exclude-standard -- '*Dockerfile*'); do \
		echo "hadolint $$f"; docker run --rm -i $(HADOLINT_IMAGE) < "$$f"; \
	done

# ---------------------------------------------------------------------------
# Test
# ---------------------------------------------------------------------------
.PHONY: test
test: ## Unit, contract and collection tests (no running stack needed; optional JUNIT= report)
	$(UV_RUN) pytest -m "not live and not model and not registry and not roundtrip and not core and not image" \
		$(if $(JUNIT),--junitxml "$(JUNIT)",)

.PHONY: test-core-render
test-core-render: ## Join overrides rendered by a core checkout with Flow's bundle (PAPAIA_CORE_ROOT, PAPAIA_FLOW_ROOT)
	$(UV_RUN) pytest -m core tests/repo/test_flow_relay_render.py tests/repo/test_tool_server_reach.py tests/repo/test_install_without_assistant.py

.PHONY: test-live
test-live: ## Tests against the local development stack (make dev-up first)
	$(UV_RUN) pytest -m "live and not model"

.PHONY: test-db
test-db: ## Live tests that need only the database (make dev-db first; job of ci.yml)
	$(UV_RUN) pytest -m "live and not stack and not model"

.PHONY: test-roundtrip
test-roundtrip: ## Install, backup and restore round trip of the add-on's database (Docker; ASS-41)
	$(UV_RUN) pytest -m roundtrip tests/live/test_install_roundtrip_live.py

.PHONY: test-model
test-model: ## Tests that need a local model behind LiteLLM
	$(UV_RUN) pytest -m "model"

.PHONY: test-image-packages
test-image-packages: ## Debian packages of the last image-build on both platforms (security fixes; no container)
	$(UV_RUN) pytest -m image tests/live/test_image_packages_live.py

.PHONY: test-images
test-images: ## Release round trip on a throwaway registry: build, list, push, sign, verify (Docker, buildx)
	$(UV_RUN) pytest -m registry tests/live/test_image_release_live.py

.PHONY: collections
collections: ## Rights, audience and attack collections (run on every milestone)
	$(UV_RUN) pytest tests/guarantee -m "not model"

# ---------------------------------------------------------------------------
# Release images (ASS-40, PLT-36, PLT-37; docs/images.md)
# ---------------------------------------------------------------------------
IMAGE_OUT ?= dist/images
IMAGES := $(UV_RUN) python scripts/release_images.py
# The BuildKit of the image builds: the one of BUILDKIT_IMAGE in
# .github/workflows/images.yml. Another BuildKit writes another image history, so
# the pinned digest is built with this one: `make release-builder`, then
# `BUILDX_BUILDER=$(RELEASE_BUILDER) make image-build` (docs/images.md).
BUILDKIT_IMAGE := docker.io/moby/buildkit:v0.27.1@sha256:1e110c71d389d6d24f67b9438e2f7b8da749a6ff407b22a1631e025c95599368
RELEASE_BUILDER ?= papaia-assist-release
DOCKER_RUN_OPTS ?=
# The scanner and the signing tool run as containers pinned by digest, without
# capabilities and as the calling user, who owns the cache, the output and the
# registry sign-in. The scanner reads the archive and the checkout read-only.
TRIVY_CACHE ?= $(HOME)/.cache/papaia-assist-trivy
TRIVY := docker run --rm $(DOCKER_RUN_OPTS) --user "$$(id -u):$$(id -g)" --cap-drop ALL \
	--security-opt no-new-privileges:true -v "$(TRIVY_CACHE):/cache" -v "$(CURDIR):/work:ro" -w /work \
	-v "$(abspath $(IMAGE_OUT)):/out" $(TRIVY_IMAGE) --cache-dir /cache
# The scanner writes its complete report (every severity, fixed and not fixed);
# scripts/scan_gate.py decides with security/exceptions.yaml (docs/images.md).
TRIVY_REPORT := --format json --scanners vuln --no-progress --timeout 20m
SCAN_OUT := $(IMAGE_OUT)/scan
GATE := $(UV_RUN) python scripts/scan_gate.py
COSIGN_RUN := docker run --rm $(DOCKER_RUN_OPTS) --user "$$(id -u):$$(id -g)" --cap-drop ALL \
	--security-opt no-new-privileges:true -e HOME=/tmp
# The key and its passphrase are read from the environment (COSIGN_PRIVATE_KEY,
# COSIGN_PASSWORD) and passed on by name only, to the signing calls only; they
# never appear in a command.
COSIGN_KEY := -e COSIGN_PRIVATE_KEY -e COSIGN_PASSWORD
# The registry sign-in of the calling user, read-only, when there is one.
COSIGN_AUTH := cfg="$${DOCKER_CONFIG:-$$HOME/.docker}/config.json"; auth=(); \
	if [[ -f "$$cfg" ]]; then auth=(-v "$$cfg:/tmp/docker/config.json:ro" -e DOCKER_CONFIG=/tmp/docker); fi
# Signatures and attestations are stored in the registry next to the image, not
# in the public transparency log: an entry there would publish the digest and the
# path of a private registry. `COSIGN_FLAGS=` (empty) writes the log entries, for
# a public release; verification then runs with `COSIGN_VERIFY_FLAGS=`.
COSIGN_FLAGS ?= --tlog-upload=false
COSIGN_VERIFY_FLAGS ?= --insecure-ignore-tlog=true

.PHONY: release-builder
release-builder: ## Builder with the BuildKit of the workflow Images for both platforms (BUILDX_BUILDER=$(RELEASE_BUILDER) for image-build)
	@docker buildx inspect $(RELEASE_BUILDER) >/dev/null 2>&1 \
		|| docker buildx create --name $(RELEASE_BUILDER) --driver docker-container \
			--driver-opt "image=$(BUILDKIT_IMAGE)" --platform linux/amd64,linux/arm64 >/dev/null
	docker buildx inspect --bootstrap $(RELEASE_BUILDER) | grep -E '^(Name|Driver|BuildKit version):'

.PHONY: image-build
image-build: ## Build the image for amd64 and arm64 into $(IMAGE_OUT) (OCI archive and one layout per platform, no push; IMAGE_BUILD_FLAGS=--cache DIR)
	$(IMAGES) build --out $(IMAGE_OUT) $(IMAGE_BUILD_FLAGS)

.PHONY: image-verify-pin
image-verify-pin: ## Fail when the last image-build did not give the pinned digest (stale pin)
	$(IMAGES) verify-pin --out $(IMAGE_OUT)

.PHONY: image-pin
image-pin: ## Write the digest of the last image-build into the add-on (compose file and .env.example)
	$(IMAGES) pin --digest "$$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["containerimage.digest"])' $(IMAGE_OUT)/papaia-assist.build.json)"
	$(IMAGES) check

.PHONY: image-sbom
image-sbom: ## CycloneDX list of the built image per platform into $(IMAGE_OUT)
	@mkdir -p "$(TRIVY_CACHE)" $(IMAGE_OUT)
	@for arch in amd64 arm64; do \
		$(TRIVY) image --input "/out/papaia-assist.$$arch" --format cyclonedx \
			--no-progress --output "/out/papaia-assist.$$arch.cdx.json" || exit 1; \
		echo "image-sbom: $(IMAGE_OUT)/papaia-assist.$$arch.cdx.json"; \
	done

.PHONY: image-scan
# The list of pinned images comes from the add-on (release_images.py refs
# --foreign); a failing or an empty list fails the target instead of scanning nothing.
# First the Debian packages the apt step pins must be in both platforms of the
# build, at least in the pinned versions (release_images.py packages).
# Reports, no-fix.txt and summary.md land in $(SCAN_OUT) (CI artifact image-scan-reports).
image-scan: ## Scan the built image and every pinned image (amd64, arm64); fixable "high" and "critical" fail
	@mkdir -p "$(TRIVY_CACHE)" "$(SCAN_OUT)"
	$(IMAGES) packages --out $(IMAGE_OUT)
	@own="$$($(IMAGES) built --out $(IMAGE_OUT))" || exit 1; \
	refs="$$($(IMAGES) refs --foreign)" || exit 1; \
	test -n "$$refs" || { echo "image-scan: no pinned image to scan" >&2; exit 1; }; \
	scans=(); \
	for arch in amd64 arm64; do \
		echo "image-scan: $$own linux/$$arch"; \
		report="papaia-assist.linux-$$arch.json"; \
		$(TRIVY) image --input "/out/papaia-assist.$$arch" $(TRIVY_REPORT) --output "/out/scan/$$report" || exit 1; \
		scans+=(--scan own "$$own" "linux/$$arch" "$(SCAN_OUT)/$$report"); \
	done; \
	for ref in $$refs; do \
		name="$${ref%%@*}"; name="$${name##*/}"; name="$${name//:/-}"; \
		for arch in amd64 arm64; do \
			echo "image-scan: $$ref linux/$$arch"; \
			report="$$name.linux-$$arch.json"; \
			$(TRIVY) image --platform "linux/$$arch" "$$ref" $(TRIVY_REPORT) --output "/out/scan/$$report" || exit 1; \
			scans+=(--scan foreign "$$ref" "linux/$$arch" "$(SCAN_OUT)/$$report"); \
		done; \
	done; \
	$(GATE) --out "$(SCAN_OUT)" "$${scans[@]}"

# Seeded reports (tests/data/scan): a gate that stops gating is noticed.
GATE_FIXTURES := tests/data/scan
GATE_SEED := ghcr.io/fidonis/papaia-assist:0.0.0@sha256:0000000000000000000000000000000000000000000000000000000000000000
GATE_SELFTEST_OUT := $(IMAGE_OUT)/gate-selftest

.PHONY: scan-gate-selftest
scan-gate-selftest: ## The gate fails seeded fixable findings and passes seeded ones without a fix
	@mkdir -p "$(GATE_SELFTEST_OUT)"
	@log="$(GATE_SELFTEST_OUT)/fixable.log"; status=0; \
	GITHUB_STEP_SUMMARY= $(GATE) --out "$(GATE_SELFTEST_OUT)/fixable" --scan own $(GATE_SEED) linux/amd64 \
		$(GATE_FIXTURES)/fixable.json > "$$log" 2>&1 || status=$$?; \
	cat "$$log"; \
	if [[ $$status -ne 1 ]]; then \
		echo "scan-gate-selftest: the gate did not fail the seeded fixable findings (exit $$status)" >&2; exit 1; \
	fi; \
	for vid in CVE-2026-990001 CVE-2026-990002; do \
		grep -q "FAIL .* $$vid " "$$log" \
			|| { echo "scan-gate-selftest: $$vid is not named as failing" >&2; exit 1; }; \
	done; \
	GITHUB_STEP_SUMMARY= $(GATE) --out "$(GATE_SELFTEST_OUT)/no-fix" --scan own $(GATE_SEED) linux/amd64 \
		$(GATE_FIXTURES)/no-fix.json \
		|| { echo "scan-gate-selftest: the gate failed the seeded findings without a fix" >&2; exit 1; }; \
	test "$$(wc -l < "$(GATE_SELFTEST_OUT)/no-fix/no-fix.txt")" -eq 2 \
		|| { echo "scan-gate-selftest: the seeded findings without a fix are not listed" >&2; exit 1; }; \
	echo "scan-gate-selftest: seeded fixable findings fail, seeded findings without a fix pass"

.PHONY: release-check
# Rule R2 (docs/images.md): a pending entry waives its finding on milestone
# branches, never in a release. The release job runs the same check through
# `release_images.py tag`.
release-check: ## Refuse a release while an entry of security/exceptions.yaml is not countersigned
	$(IMAGES) release-check

.PHONY: upstream-digests
# Rule R1 (docs/images.md): reads the registry index of each tag only, with an
# anonymous pull token; runs weekly in the workflow Images.
upstream-digests: ## Fail when the tag of a pinned image with an exception entry points to another digest
	$(IMAGES) upstream

.PHONY: image-push
# The archive build runs first and must give the pinned digest; only then a
# command names the registry (IMAGE_PUSH_PREFIX, read by the script from the
# environment). The registry build is compared with the pin once more. Nothing
# is pushed while an exception entry is pending (release-check).
image-push: release-check ## Push the pinned image to IMAGE_PUSH_PREFIX, only after the build gave the pinned digest
	$(IMAGES) push --out $(IMAGE_OUT)

.PHONY: image-sign
image-sign: ## Sign the pushed image and attach its CycloneDX lists (cosign, key from the environment)
	@test -n "$${COSIGN_PRIVATE_KEY:-}" || { echo "COSIGN_PRIVATE_KEY is not set" >&2; exit 2; }
	@ref="$$($(IMAGES) sign-ref)" || exit 1; \
	$(COSIGN_AUTH); \
	$(COSIGN_RUN) $(COSIGN_KEY) "$${auth[@]}" $(COSIGN_IMAGE) sign --yes --recursive \
		--key env://COSIGN_PRIVATE_KEY $(COSIGN_FLAGS) "$$ref" || exit 1; \
	for arch in amd64 arm64; do \
		$(COSIGN_RUN) $(COSIGN_KEY) "$${auth[@]}" -v "$(abspath $(IMAGE_OUT)):/out:ro" $(COSIGN_IMAGE) attest --yes \
			--type cyclonedx --predicate "/out/papaia-assist.$$arch.cdx.json" \
			--key env://COSIGN_PRIVATE_KEY $(COSIGN_FLAGS) "$$ref" || exit 1; \
	done; \
	echo "image-sign: signed $$ref"

.PHONY: image-verify
image-verify: ## Verify signature and CycloneDX lists of the pinned image with COSIGN_PUBLIC_KEY (path)
	@test -f "$${COSIGN_PUBLIC_KEY:-}" || { echo "COSIGN_PUBLIC_KEY must name the public key file" >&2; exit 2; }
	@ref="$$($(IMAGES) sign-ref)" || exit 1; \
	$(COSIGN_AUTH); \
	key=(-v "$$COSIGN_PUBLIC_KEY:/key/cosign.pub:ro"); \
	$(COSIGN_RUN) "$${auth[@]}" "$${key[@]}" $(COSIGN_IMAGE) verify --key /key/cosign.pub \
		$(COSIGN_VERIFY_FLAGS) "$$ref" >/dev/null || exit 1; \
	$(COSIGN_RUN) "$${auth[@]}" "$${key[@]}" $(COSIGN_IMAGE) verify-attestation --type cyclonedx \
		--key /key/cosign.pub $(COSIGN_VERIFY_FLAGS) "$$ref" >/dev/null || exit 1; \
	echo "image-verify: signature and lists valid for $$ref"

# ---------------------------------------------------------------------------
# Development stack (OP-09)
# ---------------------------------------------------------------------------
.PHONY: dev-up
dev-up: ## Start PostgreSQL, Keycloak, LiteLLM, local model, mail and channel stand-ins
	$(DEV_COMPOSE) up -d --wait
	$(UV_RUN) python $(DEV_DIR)/keycloak/setup_realm.py

.PHONY: dev-db
dev-db: ## Start only the development database and apply the migrations
	$(DEV_COMPOSE) up -d --wait assist-db
	$(DEV_DB_ENV) $(UV_RUN) python -m app.services.main assist-migrate

.PHONY: dev-down
dev-down: ## Stop the development stack (volumes are kept)
	$(DEV_COMPOSE) down

.PHONY: dev-reset
dev-reset: ## Stop the development stack and remove its volumes
	$(DEV_COMPOSE) down --volumes

.PHONY: dev-channels
dev-channels: ## Start the channel test servers (Matrix, Zulip, Nextcloud Talk)
	docker compose -f spikes/s4-channels/docker-compose.yml up -d --wait

.PHONY: dev-models
dev-models: ## Pull the local models of the development stack
	@for m in qwen2.5:1.5b qwen2.5:7b granite3.3:2b granite3.3:8b; do $(DEV_COMPOSE) exec -T ollama ollama pull "$$m"; done

.PHONY: demo demo-chat
demo: ## Run assist-api with page sign-in on http://localhost:56500 (needs dev-up)
	scripts/demo.sh

demo-chat: ## Matrix chat demonstration (stops without account links, see docs/demo.md)
	scripts/demo_chat.sh

.PHONY: dev-smoke
dev-smoke: ## Smoke test of the running development stack
	$(UV_RUN) pytest -m live tests/live/test_smoke.py
