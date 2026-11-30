"""Command line `assist` (FA-70): one command per operation of the table.

`ASSIST_API_URL` names the API, `ASSIST_TOKEN` holds a bearer token of the
caller. Write commands send a fresh idempotency key unless `--key` is given.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import uuid
from collections.abc import Sequence

import httpx

from app.api.operations import OPERATIONS, Operation

_PARAM = re.compile(r"\{([a-z_]+)\}")


def commands() -> dict[str, Operation]:
    return {o.cli: o for o in OPERATIONS}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="assist")
    # The command's own names stay apart from path parameters such as `group`.
    groups = parser.add_subparsers(dest="command_noun", required=True)
    by_group: dict[str, argparse._SubParsersAction[argparse.ArgumentParser]] = {}
    for op in OPERATIONS:
        group, verb = op.cli.split(" ", 1)
        if group not in by_group:
            by_group[group] = groups.add_parser(group).add_subparsers(
                dest="command_verb", required=True
            )
        sub = by_group[group].add_parser(verb, help=op.name)
        for name in _PARAM.findall(op.path):
            sub.add_argument(f"--{name.replace('_', '-')}", dest=name, required=True)
        if op.method != "GET":
            sub.add_argument("--data", default=None, help="JSON body")
            sub.add_argument("--key", default=None, help="idempotency key")
            sub.add_argument("--if-match", default=None, help="version of what is replaced")
    return parser


async def _call(
    op: Operation,
    ns: argparse.Namespace,
    base_url: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None,
) -> httpx.Response:
    path = _PARAM.sub(lambda m: str(getattr(ns, m.group(1))), op.path)
    headers = {"Authorization": f"Bearer {token}"}
    body = None
    if op.method != "GET":
        headers["Idempotency-Key"] = ns.key or uuid.uuid4().hex
        body = json.loads(ns.data) if ns.data else None
        if ns.if_match:
            headers["If-Match"] = ns.if_match
    async with httpx.AsyncClient(base_url=base_url, transport=transport) as client:
        return await client.request(op.method, path, headers=headers, json=body)


def run(
    argv: Sequence[str],
    *,
    base_url: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    ns = build_parser().parse_args(list(argv))
    op = commands()[f"{ns.command_noun} {ns.command_verb}"]
    r = asyncio.run(_call(op, ns, base_url, token, transport))
    out = r.text if r.content else ""
    if r.is_success:
        if out:
            print(out)
        return 0
    print(out, file=sys.stderr)
    return 1


def doctor(argv: Sequence[str]) -> int:
    """`assist doctor`: model fitness (AR-14) and network paths of the profile (OP-02)."""
    from pathlib import Path  # noqa: PLC0415 - only the doctor needs it

    import yaml  # noqa: PLC0415

    from app.models.fitness import report  # noqa: PLC0415
    from app.ops.network import check_network  # noqa: PLC0415

    p = argparse.ArgumentParser(prog="assist doctor")
    p.add_argument("--models", nargs="+", default=None)
    p.add_argument(
        "--results", type=Path, default=Path(os.environ.get("ASSIST_FITNESS_DIR", "fitness"))
    )
    p.add_argument("--network", type=Path, default=None, help="compose file of the profile")
    ns = p.parse_args(list(argv))
    if not (ns.models or ns.network):
        p.error("--models or --network")
    ok = True
    if ns.models:
        text, rows = report(ns.results, ns.models)
        print(text)
        ok = all(r.fit for r in rows)
    if ns.network:
        errors = check_network(yaml.safe_load(ns.network.read_text(encoding="utf-8")))
        print("network: " + ("ok" if not errors else "; ".join(errors)))
        ok = ok and not errors
    return 0 if ok else 1


def main() -> int:
    if sys.argv[1:2] == ["doctor"]:
        return doctor(sys.argv[2:])
    url = os.environ.get("ASSIST_API_URL", "")
    token = os.environ.get("ASSIST_TOKEN", "")
    if not url or not token:
        print("ASSIST_API_URL and ASSIST_TOKEN must be set", file=sys.stderr)
        return 2
    return run(sys.argv[1:], base_url=url, token=token)


if __name__ == "__main__":
    raise SystemExit(main())
