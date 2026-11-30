"""Kit test issuer: a minimal OIDC token issuer for CI test stacks only.

It signs access tokens shaped like those of the platform realm (``iss``,
``sub``, ``azp``, ``aud``, ``iat``, ``exp``, ``typ: Bearer``, ``roles``, and
``sid``, ``person_id``, ``auth_time`` and, on request, ``preferred_username``
for persons) with an RSA key that is generated at start, held in memory only
and lost on exit. Anyone who can reach the token endpoint gets any token, so
the issuer runs only in a disposable test stack, bound to loopback or an
internal network, and no product image ever trusts it.

Endpoints:

- ``GET /.well-known/openid-configuration``: issuer, ``jwks_uri``, ``token_endpoint``
- ``GET /jwks``: the public key
- ``POST /token`` (``application/json``): ``{sub, azp, aud, roles?, kind?, lifetime?,
  auth_age?, preferred_username?}`` answers ``{access_token, token_type, expires_in}``;
  ``auth_age`` (persons only) puts the sign-in that many seconds before ``iat``;
  ``preferred_username`` (persons only, same characters as ``sub``) becomes the claim
  of that name, which is absent without it
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import secrets
import sys
import time
from collections.abc import Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

DEFAULT_ISSUER = "https://issuer.kit.test/realms/papaia"
DEFAULT_LIFETIME = 300
MAX_LIFETIME = 3600
MAX_BODY = 4096
MAX_AUDIENCES = 4
MAX_ROLES = 16
# A day: enough for any freshness rule of the contract (at most 300 s today).
MAX_AUTH_AGE = 86_400
FIELDS = frozenset(
    {"sub", "azp", "aud", "roles", "kind", "lifetime", "auth_age", "preferred_username"}
)
REQUIRED = frozenset({"sub", "azp", "aud"})

_SUBJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@|+-]{0,127}")
_NAME = re.compile(r"[a-z][a-z0-9-]{0,62}")


class BadRequestError(ValueError):
    """The token request breaks a rule; the message names the field, never its value."""


def _names(value: object, field: str, *, limit: int, allow_empty: bool) -> list[str]:
    items = [value] if isinstance(value, str) and field == "aud" else value
    if not isinstance(items, list) or len(items) > limit or (not items and not allow_empty):
        raise BadRequestError(f"{field} must be a list of 1 to {limit} names")
    if len(set(map(str, items))) != len(items):
        raise BadRequestError(f"{field} has duplicates")
    if not all(isinstance(item, str) and _NAME.fullmatch(item) for item in items):
        raise BadRequestError(f"{field} holds a malformed name")
    return list(items)


def _person_fields(request: dict[str, Any], kind: object) -> tuple[int, str | None]:
    """``auth_age`` and ``preferred_username`` of a request; both only for persons."""
    auth_age = request.get("auth_age", 0)
    if isinstance(auth_age, bool) or not isinstance(auth_age, int):
        raise BadRequestError("auth_age must be an integer")
    if not 0 <= auth_age <= MAX_AUTH_AGE:
        raise BadRequestError(f"auth_age must be 0 to {MAX_AUTH_AGE} seconds")
    if "auth_age" in request and kind != "person":
        raise BadRequestError("auth_age is only allowed for persons")
    username = request.get("preferred_username")
    if "preferred_username" not in request:
        return auth_age, None
    # Same characters as ``sub``: a name a server can look up, never free text.
    if not isinstance(username, str) or not _SUBJECT.fullmatch(username):
        raise BadRequestError("preferred_username is malformed")
    if kind != "person":
        raise BadRequestError("preferred_username is only allowed for persons")
    return auth_age, username


def claims_for(request: object, issuer: str, now: int) -> dict[str, Any]:
    """Claims of the requested token, after strict validation of the request."""
    if not isinstance(request, dict):
        raise BadRequestError("request must be a JSON object")
    if unknown := set(request) - FIELDS:
        raise BadRequestError(f"unknown fields {sorted(unknown)}")
    if missing := REQUIRED - set(request):
        raise BadRequestError(f"missing fields {sorted(missing)}")
    sub = request["sub"]
    if not isinstance(sub, str) or not _SUBJECT.fullmatch(sub):
        raise BadRequestError("sub is malformed")
    azp = request["azp"]
    if not isinstance(azp, str) or not _NAME.fullmatch(azp):
        raise BadRequestError("azp is malformed")
    audiences = _names(request["aud"], "aud", limit=MAX_AUDIENCES, allow_empty=False)
    roles = _names(request.get("roles", []), "roles", limit=MAX_ROLES, allow_empty=True)
    kind = request.get("kind", "person")
    if kind not in ("person", "service"):
        raise BadRequestError("kind must be person or service")
    lifetime = request.get("lifetime", DEFAULT_LIFETIME)
    if isinstance(lifetime, bool) or not isinstance(lifetime, int):
        raise BadRequestError("lifetime must be an integer")
    if not 1 <= lifetime <= MAX_LIFETIME:
        raise BadRequestError(f"lifetime must be 1 to {MAX_LIFETIME} seconds")
    auth_age, username = _person_fields(request, kind)
    claims: dict[str, Any] = {
        "iss": issuer,
        "sub": sub,
        "azp": azp,
        "aud": audiences[0] if isinstance(request["aud"], str) else audiences,
        "iat": now,
        "exp": now + lifetime,
        "typ": "Bearer",
        "roles": roles,
        "jti": secrets.token_hex(12),
    }
    if kind == "person":
        claims["sid"] = secrets.token_hex(12)
        claims["person_id"] = sub
        # The sign-in of the session, as the realm sets it for interactive tokens;
        # ``auth_age`` lets a suite present a sign-in that is no longer fresh.
        claims["auth_time"] = now - auth_age
        if username is not None:
            # Servers that map the person to a backend user by name read this claim.
            claims["preferred_username"] = username
    return claims


class Issuer:
    """The signing key and the documents the endpoints serve."""

    def __init__(self, issuer: str, public_url: str) -> None:
        if not issuer.startswith("https://") or any(c.isspace() for c in issuer):
            raise ValueError("issuer must be an https URL without whitespace")
        self.issuer = issuer
        self.public_url = public_url.rstrip("/")
        self.kid = secrets.token_hex(8)
        self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def discovery(self) -> dict[str, Any]:
        return {
            "issuer": self.issuer,
            "jwks_uri": f"{self.public_url}/jwks",
            "token_endpoint": f"{self.public_url}/token",
            "id_token_signing_alg_values_supported": ["RS256"],
            "response_types_supported": ["token"],
            "subject_types_supported": ["public"],
        }

    def jwks(self) -> dict[str, Any]:
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self._key.public_key()))
        jwk.update({"kid": self.kid, "use": "sig", "alg": "RS256"})
        return {"keys": [jwk]}

    def token(self, request: object) -> dict[str, Any]:
        claims = claims_for(request, self.issuer, int(time.time()))
        value = jwt.encode(claims, self._key, algorithm="RS256", headers={"kid": self.kid})
        return {
            "access_token": value,
            "token_type": "Bearer",
            "expires_in": claims["exp"] - claims["iat"],
        }


def _handler(issuer: Issuer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "papaia-kit-test-issuer"
        sys_version = ""

        def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
            # Only method, path and status; never a header or body.
            path = self.path.split("?")[0][:64]
            sys.stderr.write(
                f"{self.command} {path} {int(code) if str(code).isdigit() else code}\n"
            )

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - base signature
            return

        def _send(self, status: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802 - http.server naming
            if self.path == "/.well-known/openid-configuration":
                self._send(200, issuer.discovery())
            elif self.path == "/jwks":
                self._send(200, issuer.jwks())
            else:
                self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802 - http.server naming
            if self.path != "/token":
                self._send(404, {"error": "not_found"})
                return
            content_type = self.headers.get("Content-Type", "").split(";")[0].strip()
            if content_type != "application/json":
                self._send(415, {"error": "expected application/json"})
                return
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._send(411, {"error": "length required"})
                return
            if not 0 < length <= MAX_BODY:
                self._send(413, {"error": f"body must be 1 to {MAX_BODY} bytes"})
                return
            try:
                request = json.loads(self.rfile.read(length).decode("utf-8"))
                self._send(200, issuer.token(request))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send(400, {"error": "body is not JSON"})
            except BadRequestError as exc:
                self._send(400, {"error": str(exc)})

    return Handler


def build_server(
    host: str, port: int, *, issuer: str = DEFAULT_ISSUER, public_url: str | None = None
) -> ThreadingHTTPServer:
    """The issuer on ``host:port`` (port 0 picks a free port); not yet serving.

    Without ``public_url`` the issuer advertises its bind address, which is
    only usable on loopback; any other bind address needs ``public_url``.
    """
    if not public_url and not _is_loopback(host):
        raise ValueError(
            "--public-url is required when the issuer binds a non-loopback address "
            "(the server under test fetches jwks_uri from it)"
        )
    state = Issuer(issuer, public_url or "")
    server = ThreadingHTTPServer((host, port), _handler(state))
    if not public_url:
        # Known only after binding when port 0 asked for a free port.
        bound_host, bound_port = server.server_address[:2]
        state.public_url = f"http://{bound_host!s}:{bound_port}"
    return server


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="issuer", description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: loopback)")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--issuer", default=DEFAULT_ISSUER, help="value of the iss claim (https)")
    parser.add_argument(
        "--public-url",
        help="base URL under which servers reach this issuer (for jwks_uri); "
        "required unless --host is a loopback address",
    )
    args = parser.parse_args(argv)
    if not args.public_url and not _is_loopback(args.host):
        parser.error("--public-url is required when --host is not a loopback address")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    server = build_server(args.host, args.port, issuer=args.issuer, public_url=args.public_url)
    host, port = server.server_address[:2]
    print(f"kit test issuer listening on {host!s}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
