"""Browser-like run: anna signs in, grants Assist her sign-in, the gate keeps it."""

import html
import re
from pathlib import Path

import httpx

v = dict(
    line.split("=", 1)
    for line in Path("docker/dev/dev-values.conf").read_text().splitlines()
    if "=" in line and not line.startswith("#")
)
B = "http://localhost:56500"
jar: dict[str, dict[str, str]] = {}


def keep(resp):
    # like a browser on localhost: Secure cookies also over http
    host = resp.request.url.host + str(resp.request.url.port)
    for raw in resp.headers.get_list("set-cookie"):
        name, _, rest = raw.partition("=")
        value = rest.split(";", 1)[0]
        if value and "Max-Age=0" not in raw:
            jar.setdefault(host, {})[name.strip()] = value
        else:
            jar.setdefault(host, {}).pop(name.strip(), None)


def add(req):
    host = req.url.host + str(req.url.port)
    if jar.get(host):
        req.headers["cookie"] = "; ".join(f"{k}={v}" for k, v in jar[host].items())


c = httpx.Client(
    follow_redirects=False, timeout=20, event_hooks={"request": [add], "response": [keep]}
)


def follow(r, stop=None):
    while r.is_redirect:
        loc = r.headers["location"]
        if stop and loc.startswith(stop):
            return r
        r = c.get(httpx.URL(str(r.url)).join(loc))
    return r


def login(r):
    form = re.search(r'action="([^"]+)"', r.text).group(1)
    return c.post(
        html.unescape(form),
        data={"username": "anna", "password": v["ASSIST_DEV_USER_PASSWORD"], "credentialId": ""},
    )


page = follow(c.get(f"{B}/connections"))
if "localhost:56080" in str(page.url):
    page = follow(login(page))
print(
    "connections page",
    page.status_code,
    "grant button:",
    'action="/connections/grant"' in page.text,
    "revoke button:",
    'action="/connections/grant/revoke"' in page.text,
)
if 'action="/connections/grant/revoke"' in page.text:
    r = c.post(f"{B}/connections/grant/revoke", data={"csrf": jar["localhost56500"]["assist_csrf"]})
    page = follow(r)
    print("revoked first:", r.status_code, 'action="/connections/grant"' in page.text)
csrf = jar["localhost56500"]["assist_csrf"]
r = c.post(f"{B}/connections/grant", data={"csrf": csrf})
print("grant start", r.status_code, r.headers["location"].split("?")[0])
r = follow(r)
if "localhost:56080" in str(r.url):
    r = follow(login(r))
print("after callback", r.status_code, str(r.url))
print("granted shown:", 'action="/connections/grant/revoke"' in r.text)
