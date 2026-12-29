"""Create or update the development realm of papaia Assist (OP-09).

Synthetic persons only. Idempotent: existing objects are updated, not
duplicated. Reads the fixed development values (ADR 0004).

Realm ``papaia`` (as in the core), access tokens 300 s:

* ``assist-gate`` and ``assist-web`` authenticate with ``private_key_jwt`` as in an
  installation (ASS-39-A1): the key pairs are made once under ``docker/dev/keys/``
  (ignored by git) and their public sets registered here; neither has a secret.
* ``assist-gate`` — confidential client of the gate. It is the only client
  that holds standing grants (offline sessions) and exchanges tokens per step
  (Standard Token Exchange V2). It is no audience itself: as in the core's
  realm there is no scope ``aud-assist-gate``, and the sync there removes one.
* ``assist-web`` — sign-in of the web workspace. Its tokens carry the
  audience ``assist-api`` and the client roles of ``assist-api``
  (``assist-user``, ``assist-admin``) through the default scope
  ``aud-assist-api``; that is what the API verifier checks.
* ``assist-api`` — resource server of the REST surface and the pages; no flows.
* ``mcp-wiki``, ``mcp-docs``, ``mcp-knowledge-map``, ``flow``,
  ``papaia-studio-assist`` — resource servers (targets); each has an optional
  scope ``aud-<target>`` on ``assist-gate``. The gate's default scope
  ``person-id`` puts ``person_id`` into every exchanged token (ADR 0036).
* ``assist-svc-<name>`` — service identities of team and function assistants
  (SE-05), created by the tests that need them.

Usage: uv run python docker/dev/keycloak/setup_realm.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import httpx

DEV_DIR = Path(__file__).resolve().parent.parent
# The development key helper (scripts/) and the product's key code (src/).
sys.path[:0] = [str(DEV_DIR.parents[1] / "scripts"), str(DEV_DIR.parents[1] / "src")]
from dev_identity import dev_key_folder  # noqa: E402

from app.auth.client_key import JWKS_FILE  # noqa: E402

REALM = "papaia"
# "flow": audience of papaia Flow for workflow starts with the person's token (ADR 0029).
# "papaia-studio-assist": the assistant channel of papaia Studio (ADR 0036); in
# installations the core's realm template carries it (proposal CORE-P03).
TARGETS = ("mcp-wiki", "mcp-docs", "mcp-knowledge-map", "flow", "papaia-studio-assist")
ROLES = (
    "user",
    # Module roles of the assistant, realm roles in the flat `roles` claim (security 1.3).
    "assist-member",
    "assist-admin",
    "papaia-admin",
    "finance",
    "wiki-editor",
    "project-x",
    # Approves targets of the connection registry, two different holders (papaia ADR 0021).
    "connect-admin",
    # Roles papaia Flow reads for workflow starts with the person's token (ADR 0029).
    "flow-user",
    "flow-author",
    "flow-reviewer",
    "flow-admin",
)
# Synthetic persons (OS-04). first name, last name, roles.
PERSONS = {
    "anna": ("Anna", "Adler", ["user", "assist-member", "finance", "project-x", "flow-user"]),
    "ben": ("Ben", "Brandt", ["user", "assist-member", "project-x", "flow-user", "flow-reviewer"]),
    "cem": ("Cem", "Celik", ["user", "assist-member", "flow-user", "flow-author"]),
    "dora": (
        "Dora",
        "Dietz",
        ["user", "assist-member", "wiki-editor", "connect-admin", "flow-user", "flow-reviewer"],
    ),
    "erik": (
        "Erik",
        "Engel",
        [
            "user",
            "assist-member",
            "assist-admin",
            "papaia-admin",
            "connect-admin",
            "flow-user",
            "flow-admin",
        ],
    ),
}
# Client roles of assist-api per person: everyone uses, erik administers.
API_ROLES = ("assist-user", "assist-admin")
API_ROLES_OF = {p: ["assist-user", *(["assist-admin"] if p == "erik" else [])] for p in PERSONS}


def read_env() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in (DEV_DIR / "dev-values.conf").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            values[key] = value
    return values


class Admin:
    def __init__(self, base: str, password: str) -> None:
        self.base = base
        token = httpx.post(
            f"{base}/realms/master/protocol/openid-connect/token",
            data={
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": "admin",
                "password": password,
            },
            timeout=30,
        )
        token.raise_for_status()
        self.client = httpx.Client(
            base_url=f"{base}/admin/realms",
            headers={"Authorization": f"Bearer {token.json()['access_token']}"},
            timeout=30,
        )

    def get(self, path: str) -> Any:
        r = self.client.get(path)
        r.raise_for_status()
        return r.json()

    def post(self, path: str, body: Any) -> httpx.Response:
        r = self.client.post(path, json=body)
        if r.status_code not in (201, 204, 409):
            raise RuntimeError(f"POST {path}: {r.status_code} {r.text}")
        return r

    def put(self, path: str, body: Any) -> None:
        r = self.client.put(path, json=body)
        if r.status_code not in (200, 204):
            raise RuntimeError(f"PUT {path}: {r.status_code} {r.text}")

    def client_uuid(self, client_id: str) -> str:
        found = self.get(f"/{REALM}/clients?clientId={client_id}")
        return str(found[0]["id"])

    def scope_id(self, name: str) -> str:
        for scope in self.get(f"/{REALM}/client-scopes"):
            if scope["name"] == name:
                return str(scope["id"])
        raise KeyError(name)


def roles_mapper() -> dict[str, Any]:
    return {
        "name": "realm-roles",
        "protocol": "openid-connect",
        "protocolMapper": "oidc-usermodel-realm-role-mapper",
        "config": {
            "claim.name": "roles",
            "multivalued": "true",
            "jsonType.label": "String",
            "access.token.claim": "true",
            "id.token.claim": "true",
            "userinfo.token.claim": "true",
        },
    }


def api_scope() -> dict[str, Any]:
    """Audience assist-api plus the client roles of assist-api under resource_access."""
    scope = audience_scope("assist-api")
    scope["protocolMappers"].append(
        {
            "name": "assist-api-roles",
            "protocol": "openid-connect",
            "protocolMapper": "oidc-usermodel-client-role-mapper",
            "config": {
                "usermodel.clientRoleMapping.clientId": "assist-api",
                "claim.name": "resource_access.${client_id}.roles",
                "multivalued": "true",
                "jsonType.label": "String",
                "access.token.claim": "true",
                "id.token.claim": "false",
            },
        }
    )
    return scope


def audience_scope(target: str) -> dict[str, Any]:
    return {
        "name": f"aud-{target}",
        "protocol": "openid-connect",
        "attributes": {"include.in.token.scope": "true", "display.on.consent.screen": "false"},
        "protocolMappers": [
            {
                "name": f"audience-{target}",
                "protocol": "openid-connect",
                "protocolMapper": "oidc-audience-mapper",
                "config": {
                    "included.client.audience": target,
                    "access.token.claim": "true",
                    "id.token.claim": "false",
                },
            }
        ],
    }


def person_scope() -> dict[str, Any]:
    """The id of the person as the claim papaia Flow separates duties by (Flow ADR 0069)."""
    return {
        "name": "person-id",
        "protocol": "openid-connect",
        "attributes": {"include.in.token.scope": "false", "display.on.consent.screen": "false"},
        "protocolMappers": [
            {
                "name": "person_id",
                "protocol": "openid-connect",
                "protocolMapper": "oidc-usermodel-property-mapper",
                "config": {
                    "user.attribute": "id",
                    "claim.name": "person_id",
                    "jsonType.label": "String",
                    "access.token.claim": "true",
                    "id.token.claim": "true",
                    "userinfo.token.claim": "true",
                },
            }
        ],
    }


def registry_scope() -> dict[str, Any]:
    """Audience of the connection registry: it accepts only tokens meant for it."""
    return {
        "name": "aud-papaia-connect",
        "protocol": "openid-connect",
        "attributes": {"include.in.token.scope": "false", "display.on.consent.screen": "false"},
        "protocolMappers": [
            {
                "name": "audience-papaia-connect",
                "protocol": "openid-connect",
                "protocolMapper": "oidc-audience-mapper",
                "config": {
                    "included.custom.audience": "papaia-connect",
                    "access.token.claim": "true",
                    "id.token.claim": "false",
                },
            }
        ],
    }


def key_client(client_id: str) -> dict[str, Any]:
    """Client authentication with the development key pair of the client (private_key_jwt)."""
    jwks = (dev_key_folder(client_id) / JWKS_FILE).read_text(encoding="utf-8")
    return {
        "clientAuthenticatorType": "client-jwt",
        "attributes": {
            "use.jwks.url": "false",
            "use.jwks.string": "true",
            "jwks.string": json.dumps(json.loads(jwks)),
            "token.endpoint.auth.signing.alg": "ES256",
        },
    }


def ensure_client(admin: Admin, body: dict[str, Any]) -> str:
    existing = admin.get(f"/{REALM}/clients?clientId={body['clientId']}")
    if existing:
        uuid = str(existing[0]["id"])
        admin.put(f"/{REALM}/clients/{uuid}", {**existing[0], **body})
        return uuid
    admin.post(f"/{REALM}/clients", body)
    return admin.client_uuid(body["clientId"])


def setup(base: str, env: dict[str, str]) -> None:
    admin = Admin(base, env["ASSIST_DEV_KC_ADMIN_PASSWORD"])
    admin.post(
        "",
        {
            "realm": REALM,
            "enabled": True,
            "accessTokenLifespan": 240,
            "ssoSessionIdleTimeout": 1800,
            "ssoSessionMaxLifespan": 36000,
            "offlineSessionIdleTimeout": 2592000,
        },
    )
    admin.put(
        f"/{REALM}",
        {
            "realm": REALM,
            "enabled": True,
            # As the core sets its realm: short tokens, and a refresh token is good for
            # one use, so every renewal of a grant answers with the next one.
            "accessTokenLifespan": 240,
            "revokeRefreshToken": True,
            "refreshTokenMaxReuse": 0,
            # Approval by a tap (CIBA, ADR 0027): the gate polls; a request
            # lives two minutes; the person is named by user name.
            "attributes": {
                "cibaBackchannelTokenDeliveryMode": "poll",
                "cibaExpiresIn": "120",
                "cibaInterval": "2",
                "cibaAuthRequestedUserHint": "login_hint",
            },
        },
    )
    for role in ROLES:
        admin.post(f"/{REALM}/roles", {"name": role})

    for target in TARGETS:
        ensure_client(
            admin,
            {
                "clientId": target,
                "enabled": True,
                "publicClient": False,
                "standardFlowEnabled": False,
                "directAccessGrantsEnabled": False,
                "serviceAccountsEnabled": False,
                "fullScopeAllowed": False,
            },
        )
        admin.post(f"/{REALM}/client-scopes", audience_scope(target))
    # A realm set up before: the core gives no exchange client an audience of its own.
    for scope in admin.get(f"/{REALM}/client-scopes"):
        if scope["name"] == "aud-assist-gate":
            admin.client.delete(f"/{REALM}/client-scopes/{scope['id']}").raise_for_status()
    # The connection registry as a target of the gate: the gate exchanges the
    # person's standing grant for a token with the registry as only audience
    # (ADR 0027), so the registry sees the person, not only the service.
    ensure_client(
        admin,
        {
            "clientId": "papaia-connect",
            "enabled": True,
            "publicClient": False,
            "standardFlowEnabled": False,
            "directAccessGrantsEnabled": False,
            "serviceAccountsEnabled": False,
            "fullScopeAllowed": False,
        },
    )
    admin.post(f"/{REALM}/client-scopes", registry_scope())
    admin.post(f"/{REALM}/client-scopes", person_scope())

    gate = ensure_client(
        admin,
        {
            "clientId": "assist-gate",
            "enabled": True,
            "publicClient": False,
            "clientAuthenticatorType": "client-jwt",
            "standardFlowEnabled": True,
            # Development only: the harness signs synthetic persons in with
            # their password instead of a browser (stands in for the code flow).
            "directAccessGrantsEnabled": True,
            "serviceAccountsEnabled": False,
            "fullScopeAllowed": True,
            "redirectUris": ["http://localhost:56500/*"],
            "attributes": {
                "standard.token.exchange.enabled": "true",
                "use.refresh.tokens": "true",
                "oidc.ciba.grant.enabled": "true",
                **key_client("assist-gate")["attributes"],
            },
            "protocolMappers": [roles_mapper()],
        },
    )
    _set_scopes(
        admin,
        gate,
        default=["basic", "acr", "person-id"],
        optional=[
            "offline_access",
            "aud-papaia-connect",
            *(f"aud-{t}" for t in TARGETS),
        ],
    )

    api = ensure_client(
        admin,
        {
            "clientId": "assist-api",
            "enabled": True,
            "publicClient": False,
            "standardFlowEnabled": False,
            "directAccessGrantsEnabled": False,
            "serviceAccountsEnabled": False,
            "fullScopeAllowed": False,
        },
    )
    for role in API_ROLES:
        admin.post(f"/{REALM}/clients/{api}/roles", {"name": role})
    admin.post(f"/{REALM}/client-scopes", api_scope())

    # Service account of assist-core: fetches accounts of persons without a
    # standing grant from the connection registry (ADR 0020, 0027).
    core = ensure_client(
        admin,
        {
            "clientId": "assist-core",
            "enabled": True,
            "publicClient": False,
            "secret": env["ASSIST_DEV_CORE_CLIENT_SECRET"],
            "standardFlowEnabled": False,
            "directAccessGrantsEnabled": False,
            "serviceAccountsEnabled": True,
            "fullScopeAllowed": False,
        },
    )
    _set_scopes(admin, core, default=["basic", "aud-papaia-connect"], optional=[])

    web = ensure_client(
        admin,
        {
            "clientId": "assist-web",
            "enabled": True,
            "publicClient": False,
            "clientAuthenticatorType": "client-jwt",
            "standardFlowEnabled": True,
            "directAccessGrantsEnabled": True,
            "redirectUris": ["http://localhost:56500/*"],
            "attributes": {
                **key_client("assist-web")["attributes"],
                "pkce.code.challenge.method": "S256",
                # Sign-out returns to the module without a question (SE-56).
                "post.logout.redirect.uris": "+",
            },
            "protocolMappers": [roles_mapper()],
        },
    )
    _set_scopes(
        admin,
        web,
        default=[
            "basic",
            "acr",
            "profile",
            "email",
            "roles",
            "aud-assist-api",
            "aud-papaia-connect",
        ],
        optional=[],
    )

    # Development only: Flow's command line signs synthetic persons in with
    # their password to author and release the demonstration workflows.
    cli = ensure_client(
        admin,
        {
            "clientId": "flow-dev-cli",
            "enabled": True,
            "publicClient": True,
            "standardFlowEnabled": False,
            "directAccessGrantsEnabled": True,
            "fullScopeAllowed": True,
            "protocolMappers": [roles_mapper()],
        },
    )
    _set_scopes(admin, cli, default=["basic", "acr", "aud-flow", "person-id"], optional=[])

    for username, (first, last, roles) in PERSONS.items():
        admin.post(
            f"/{REALM}/users",
            {
                "username": username,
                "firstName": first,
                "lastName": last,
                "email": f"{username}@example.test",
                "emailVerified": True,
                "enabled": True,
                "credentials": [
                    {
                        "type": "password",
                        "value": env["ASSIST_DEV_USER_PASSWORD"],
                        "temporary": False,
                    }
                ],
            },
        )
        uid = admin.get(f"/{REALM}/users?username={username}&exact=true")[0]["id"]
        role_reprs = [admin.get(f"/{REALM}/roles/{r}") for r in roles]
        admin.post(f"/{REALM}/users/{uid}/role-mappings/realm", role_reprs)
        api_reprs = [admin.get(f"/{REALM}/clients/{api}/roles/{r}") for r in API_ROLES_OF[username]]
        admin.post(f"/{REALM}/users/{uid}/role-mappings/clients/{api}", api_reprs)


def _set_scopes(admin: Admin, uuid: str, *, default: list[str], optional: list[str]) -> None:
    current_default = admin.get(f"/{REALM}/clients/{uuid}/default-client-scopes")
    current_optional = admin.get(f"/{REALM}/clients/{uuid}/optional-client-scopes")
    for scope in current_default:
        if scope["name"] not in default:
            admin.client.delete(f"/{REALM}/clients/{uuid}/default-client-scopes/{scope['id']}")
    for scope in current_optional:
        if scope["name"] not in optional:
            admin.client.delete(f"/{REALM}/clients/{uuid}/optional-client-scopes/{scope['id']}")
    for name in default:
        admin.put(f"/{REALM}/clients/{uuid}/default-client-scopes/{admin.scope_id(name)}", {})
    for name in optional:
        admin.put(f"/{REALM}/clients/{uuid}/optional-client-scopes/{admin.scope_id(name)}", {})


def main() -> int:
    env = read_env()
    port = env.get("ASSIST_DEV_KC_PORT", "56080")
    setup(f"http://127.0.0.1:{port}", env)
    print(f"realm {REALM}: clients, scopes and {len(PERSONS)} synthetic persons ready")
    return 0


if __name__ == "__main__":
    sys.exit(main())
