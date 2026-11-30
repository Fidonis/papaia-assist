"""The kit's conformance programme me-v2 against a test instance of assist-api (ME-19-A3).

Starts on the loopback, each on a free port:

* the kit's test issuer (vendor/papaia-kit/testing/issuer.py, digest in
  vendor/papaia-kit/testing/kit-testing.lock), which signs any token it is
  asked for and therefore never leaves this process group;
* assist-api as the image starts it (`app.services.main.build("assist-api")`):
  the kit's check chain trusts that issuer through its JWKS, the allow list
  releases My area's client `papaia-me` for the audience `assist-api`, and the
  stores are the in-process ones of an installation without a database;

then runs `papaia-kit conformance me-v2` with the add-on's declaration
(deploy/papaia-addon/papaia-app.yaml) against `/api/v2/me` and stops both. The
programme writes once (a settings write and a deletion) and so runs against
this test instance only. The exit code is the programme's; 2 when the instance
does not come up.

Usage: uv run --locked python scripts/me_conformance.py [--junit FILE]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "vendor" / "papaia-kit" / "testing" / "kit-testing.lock"
ISSUER = ROOT / "vendor" / "papaia-kit" / "testing" / "issuer.py"
DECLARATION = ROOT / "deploy" / "papaia-addon" / "papaia-app.yaml"
HOST = "127.0.0.1"
# The `iss` of the issuer's tokens; the module compares it exactly.
ISS = "https://issuer.kit.test/realms/papaia"
AUDIENCE = "assist-api"
ROLE = "assist-member"
SUBJECT = "kit-conformance-person"
START_S = 30.0
# Only what a Python process needs; no setting or secret of the calling shell.
PASS_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT", "VIRTUAL_ENV")
# Runs assist-api on a socket it binds itself and prints the port first.
SERVE = """
import socket, sys, uvicorn
from app.services.main import build
sock = socket.socket()
sock.bind((sys.argv[1], 0))
sock.listen()
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(build("assist-api"), log_level="warning")).run(sockets=[sock])
"""


class InstanceError(RuntimeError):
    """The issuer or the module did not come up."""


def check_issuer() -> None:
    """The vendored issuer is the kit's file of the locked commit."""
    lock = tomllib.loads(LOCK.read_text(encoding="utf-8"))
    for entry in lock["files"]:
        digest = hashlib.sha256((ROOT / entry["path"]).read_bytes()).hexdigest()
        if digest != entry["sha256"]:
            raise InstanceError(f"{entry['path']} does not match kit-testing.lock")


def _env(**extra: str) -> dict[str, str]:
    return {k: os.environ[k] for k in PASS_ENV if k in os.environ} | extra


def _port(stream: IO[str] | None, what: str) -> int:
    line = stream.readline() if stream is not None else ""
    try:
        return int(line.strip().rsplit(":", 1)[-1])
    except ValueError:
        raise InstanceError(f"{what} did not report its port") from None


def _wait(url: str, status: int) -> None:
    deadline = time.monotonic() + START_S
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as reply:  # noqa: S310 - loopback http only
                got = reply.status
        except urllib.error.HTTPError as exc:
            got = exc.code
        except OSError:
            got = 0
        if got == status:
            return
        time.sleep(0.2)
    raise InstanceError(f"{url} did not answer {status} within {START_S:.0f} s")


@contextmanager
def _process(args: list[str], env: dict[str, str]) -> Iterator[subprocess.Popen[str]]:
    proc = subprocess.Popen(args, env=env, cwd=ROOT, stdout=subprocess.PIPE, text=True)  # noqa: S603
    try:
        yield proc
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@contextmanager
def instance(work: Path) -> Iterator[tuple[str, str]]:
    """Issuer and assist-api on the loopback: (issuer URL, module API base)."""
    check_issuer()
    with _process([sys.executable, str(ISSUER), "--host", HOST, "--port", "0"], _env()) as issuer:
        issuer_url = f"http://{HOST}:{_port(issuer.stdout, 'the issuer')}"
        _wait(f"{issuer_url}/jwks", 200)
        allowlist = work / "azp-allowlist.json"
        allowlist.write_text(
            json.dumps(
                {"version": 1, "audiences": {AUDIENCE: {"papaia-me": ["read", "write", "delete"]}}}
            ),
            encoding="utf-8",
        )
        env = _env(
            PYTHONPATH=str(ROOT / "src"),
            ASSIST_OIDC_ISSUER=ISS,
            ASSIST_OIDC_JWKS_URL=f"{issuer_url}/jwks",
            ASSIST_AZP_ALLOWLIST=str(allowlist),
            # No revocation list in the test instance: an empty folder of its own.
            ASSIST_REVOCATIONS_DIR=str(work / "revocations"),
        )
        with _process([sys.executable, "-c", SERVE, HOST], env) as api:
            base = f"http://{HOST}:{_port(api.stdout, 'assist-api')}/api/v2/me"
            # Without a token the module API answers 401: the check chain is up.
            _wait(base, 401)
            yield issuer_url, base


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--junit", type=Path, help="write the result as JUnit XML")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="assist-me-v2-") as tmp:
        work = Path(tmp)
        (work / "revocations").mkdir()
        try:
            with instance(work) as (issuer_url, base):
                command = [
                    sys.executable,
                    "-m",
                    "papaia_kit.cli",
                    "conformance",
                    "me-v2",
                    str(DECLARATION),
                    "--url",
                    base,
                    "--issuer",
                    issuer_url,
                    "--audience",
                    AUDIENCE,
                    "--role",
                    ROLE,
                    "--subject",
                    SUBJECT,
                ]
                if args.junit:
                    command += ["--junit", str(args.junit)]
                return subprocess.run(command, cwd=ROOT, check=False).returncode  # noqa: S603
        except InstanceError as exc:
            print(f"me-conformance: {exc}", file=sys.stderr)
            return 2


if __name__ == "__main__":
    sys.exit(main())
