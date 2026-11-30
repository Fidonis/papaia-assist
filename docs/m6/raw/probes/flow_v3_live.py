"""Flow's registry opener (v3) against the live development registry.

Run from a Flow checkout with its environment, next to the assistant's checkout.
"""

import asyncio
import base64
import json
from pathlib import Path

import httpx
from papaia_flow_services.secret_store import (
    RegistryLink,
    RegistrySecrets,
    SecretError,
    ServiceToken,
    one_redemption,
)

v = dict(
    x.split("=", 1)
    for x in Path("../papaia-assist/docker/dev/dev-values.conf").read_text().splitlines()
    if "=" in x and not x.startswith("#")
)

ISSUER = "http://localhost:56080/realms/papaia"


def person(u):
    r = httpx.post(
        f"{ISSUER}/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "assist-web",
            "client_secret": v["ASSIST_DEV_WEB_CLIENT_SECRET"],
            "username": u,
            "password": v["ASSIST_DEV_USER_PASSWORD"],
        },
    )
    r.raise_for_status()
    return r.json()["access_token"]


anna = person("anna")
p = anna.split(".")[1]
sub = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))["sub"]
acc = httpx.get(
    "http://127.0.0.1:56520/api/v1/me/accounts", headers={"Authorization": f"Bearer {anna}"}
).json()["accounts"][0]
print(
    "account",
    acc["id"][:8],
    acc["target"]["host"],
    acc["target"]["port"],
    "tls",
    acc["target"]["tls"],
)


class Empty:
    async def read(self, c, n):
        raise SecretError("fallback")

    async def names(self, c):
        return []


async def main():
    async with httpx.AsyncClient(base_url="http://127.0.0.1:56520") as http:
        token = ServiceToken(
            http,
            f"{ISSUER}/protocol/openid-connect/token",
            "assist-core",
            v["ASSIST_DEV_CORE_CLIENT_SECRET"],
        )

        def store(hosts, plain):
            link = RegistryLink(acc["id"], sub, sub, None, 1, hosts)

            async def links(c):
                return link

            return RegistrySecrets(
                Empty(), links, http, token, service="assist", allow_plaintext=plain
            )

        s = store(("127.0.0.1:56143",), True)
        async with one_redemption():
            names = [n["name"] for n in await s.names("mail")]
            pw = (await s.read("mail", "password")).value
        print("names", names, "password opens:", pw == "dev-only-mail")
        for label, st in (
            ("other port", store(("127.0.0.1:993",), True)),
            ("no plaintext", store(("127.0.0.1:56143",), False)),
        ):
            try:
                await st.read("mail", "password")
                print(label, "NOT refused")
            except SecretError as e:
                print(label, "refused:", e)


asyncio.run(main())
