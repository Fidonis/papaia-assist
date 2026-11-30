"""Render the add-on's join overrides with a checkout of the core (run by the core's Python).

Usage: python core_render_probe.py <core root> <config dir> <assist bundle> [<flow bundle>]
       python core_render_probe.py <core> <config> --without <assist bundle> [<flow bundle>]

Seeds a configuration folder as `papaia-ctl setup` does, registers the bundles
as active add-ons, runs the core's checks of the assistant's manifest and
renders the add-on overrides. Prints one JSON document: the verdicts, the
override files of the assistant by name, the resolved network names and what
the core warned. Writes only below the configuration folder; starts nothing.

Both forms also print what the installation holds of each module: the
providers of the catalog's sources (the `exposes:` of the installed add-ons
and active core profiles), the modules the realm sync plans clients for, and
the add-on override files. With `--without` the assistant's bundle is not
registered (ASS-39-A3): it is only read for the names to look for.
"""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    core, config = Path(argv[1]), Path(argv[2])
    without = argv[3] == "--without"
    rest = argv[4:] if without else argv[3:]
    assist = Path(rest[0])
    flow = Path(rest[1]) if len(rest) > 1 else None
    sys.path.insert(0, str(core / "tools"))
    import yaml  # noqa: PLC0415

    # The core's own modules, from its checkout (not a dependency of the assistant).
    names = (
        "catalog",
        "cli_addon",
        "compat",
        "deployment",
        "envtree",
        "gen_override",
        "realm_sync",
    )
    catalog, cli_addon, compat, deployment, envtree, gen_override, realm_sync = (
        importlib.import_module(f"lib.{name}") for name in names
    )

    envtree.init(config, core, env_name="papaia")
    deployed = deployment.load(config) or {}
    addons = [] if without else [{"name": "papaia-assist", "path": str(assist), "active": True}]
    if flow is not None:
        addons.insert(0, {"name": "papaia-flow", "path": str(flow), "active": True})
    deployed["addons"] = addons
    (config / "deployment.yaml").write_text(yaml.safe_dump(deployed), encoding="utf-8")
    installed = {
        "providers": sorted({s.provider for s in catalog.installation_sources(config, core)}),
        "catalog_ids": sorted(
            {d["id"] for s in catalog.installation_sources(config, core) for d in s.section}
        ),
        "realm_modules": sorted({m.name for m in realm_sync.load_modules(config, core)}),
    }
    if without:
        with contextlib.redirect_stderr(io.StringIO()):
            gen_override.generate_addon_join_overrides(config, core)
        files = sorted(p.name for p in config.rglob("*.yml")) + sorted(
            p.name for p in config.rglob("*.yaml")
        )
        print(json.dumps({**installed, "files": files}))
        return 0

    manifest, _ = deployment.load_addon_manifest(assist)
    verdict = compat.evaluate_addon(
        "papaia-assist", manifest, compat.resolve_core_target(core), addon_path=assist
    )
    active = {a["name"]: None for a in addons}
    required = compat.evaluate_required_addons("papaia-assist", manifest, active)
    offer = cli_addon.join_offer_result("papaia-assist", manifest, deployed, core)
    warnings = io.StringIO()
    with contextlib.redirect_stderr(warnings):
        gen_override.generate_addon_join_overrides(config, core)
    overrides = {
        path.name: yaml.safe_load(path.read_text(encoding="utf-8"))
        for path in deployment.addon_override_files(config, "papaia-assist")
    }
    flow_app = ""
    if flow is not None:
        flow_manifest, _ = deployment.load_addon_manifest(flow)
        flow_app = compat._with_defaults(flow_manifest["networks"]["app_network"])  # noqa: SLF001
    print(
        json.dumps(
            {
                "status": verdict.status,
                "reason": verdict.reason,
                "required": None if required is None else required.status,
                "required_reason": None if required is None else required.reason,
                "offer": None if offer is None else offer.reason,
                "overrides": overrides,
                "modules": compat._with_defaults("${PAPAIA_PROJECT:-papaia}-papaia-flow-modules"),  # noqa: SLF001
                "flow_app": flow_app,
                "warnings": warnings.getvalue(),
                **installed,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
