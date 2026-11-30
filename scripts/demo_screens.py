"""Screenshots for the demonstration walkthrough (docs/demo/rundgang.md).

Two kinds of picture, both from the running development stack:

- web: signs in as anna at assist-api (make demo, port 56500) through the
  identity provider of the stack and photographs /settings and /transparency;
- chat: reads the rooms of the chat demonstration (make demo-chat) from the
  Matrix server as anna and draws them as a plain chat log. The text of every
  message is shown exactly as stored on the server; the layout is our own.

A headless Chrome takes the pictures (path in CHROME). Usage:
  uv run --locked python scripts/demo_screens.py web|chat OUT_DIR
"""

from __future__ import annotations

import html
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import papaia_kit

CHROME = os.environ.get("CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
WEB = "http://localhost:56500"
HS = "http://127.0.0.1:56601"
VALUES = Path(__file__).resolve().parent.parent / "docker" / "dev" / "dev-values.conf"
STATE = Path(os.environ.get("DEMO_STATE", "/tmp/papaia-assist-demo/env"))  # noqa: S108
MARK = "de.fidonis.assist.mark"
WIDTH = 900


def shoot(page: Path, out: Path, height: int) -> None:
    out.unlink(missing_ok=True)
    profile = tempfile.mkdtemp(prefix="demo-chrome-")  # never the user's profile
    proc = subprocess.Popen(  # noqa: S603 - fixed program, own arguments
        [
            CHROME,
            "--headless=new",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--disable-gpu",
            "--hide-scrollbars",
            "--force-device-scale-factor=2",
            f"--window-size={WIDTH},{height}",
            f"--screenshot={out.resolve()}",
            page.as_uri(),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    # Headless Chrome sometimes keeps running after it wrote the picture.
    size, deadline = -1, time.monotonic() + 120
    while time.monotonic() < deadline and proc.poll() is None:
        now = out.stat().st_size if out.exists() else -1
        if now > 0 and now == size:
            break
        size = now
        time.sleep(1)
    proc.kill()
    proc.wait()
    if not out.exists() or out.stat().st_size == 0:
        raise SystemExit(f"no screenshot written: {out}")
    print(out)


def _dev_value(name: str) -> str:
    for line in VALUES.read_text().splitlines():
        if line.startswith(name + "="):
            return line.split("=", 1)[1]
    raise SystemExit(f"{name} missing in {VALUES}")


def web(out: Path) -> None:
    c = httpx.Client(follow_redirects=True, timeout=30, headers={"Accept-Language": "de"})
    r = c.get(f"{WEB}/signin", params={"next": "/settings"})
    form = re.search(r'<form[^>]+action="([^"]+)"', r.text)
    if form is None:
        raise SystemExit("no sign-in form from the identity provider")
    # The identity provider marks its cookies Secure; on plain http in the
    # development stack they are passed on explicitly.
    jar = "; ".join(f"{k.name}={k.value}" for k in c.cookies.jar if k.port is None)
    r = c.post(
        html.unescape(form.group(1)),
        data={"username": "anna", "password": _dev_value("ASSIST_DEV_USER_PASSWORD")},
        headers={"Cookie": jar},
    )
    r.raise_for_status()
    sheets = {}
    for href in (f"/_kit/{papaia_kit.__version__}/css/papaia-kit.css", "/static/assist.css"):
        sheet = c.get(WEB + href)
        sheet.raise_for_status()
        sheets[href] = sheet.text
    with tempfile.TemporaryDirectory() as tmp:
        for path, height in (("/chat", 1100), ("/settings", 1700), ("/transparency", 900)):
            page = c.get(WEB + path)
            page.raise_for_status()
            # Assets need the session: the stylesheet is embedded, scripts are left out.
            text = page.text
            for href, css in sheets.items():
                link = f'<link rel="stylesheet" href="{href}">'
                text = text.replace(link, f"<style>{css}</style>")
            text = re.sub(r'<script src="/(?:static|_kit)/[^"]+"[^>]*></script>', "", text)
            f = Path(tmp) / f"{path.strip('/')}.html"
            f.write_text(text)
            shoot(f, out / f"web-{path.strip('/')}.png", height)


_CSS = """
body{margin:0;background:#eef1f4;font:15px/1.5 -apple-system,'Segoe UI',sans-serif;color:#1d2329}
.win{margin:20px;background:#fff;border-radius:10px;box-shadow:0 1px 4px rgba(0,0,0,.12)}
.head{padding:14px 20px;border-bottom:1px solid #e3e7eb;font-weight:600}
.head small{display:block;font-weight:400;color:#66707a}
.log{padding:12px 20px 20px}
.m{margin:12px 0;max-width:86%}
.m.vera{margin-left:0}.m.me{margin-left:auto}
.who{font-size:12px;color:#66707a;margin-bottom:2px}
.b{padding:9px 13px;border-radius:12px;white-space:pre-wrap;background:#f1f3f5}
.me .b{background:#dbeafe}.vera .b{background:#ecfdf5;border:1px solid #c7eedb}
.badge{display:inline-block;font-size:11px;padding:0 6px;margin-left:6px;border-radius:8px;
background:#065f46;color:#fff}
"""


def _messages(c: httpx.Client, room: str) -> list[dict[str, Any]]:
    r = c.get(f"/_matrix/client/v3/rooms/{room}/messages", params={"dir": "b", "limit": 200})
    r.raise_for_status()
    events = [e for e in r.json().get("chunk", []) if e.get("type") == "m.room.message"]
    return list(reversed(events))


def _page(title: str, sub: str, events: list[dict[str, Any]], me: str) -> tuple[str, int]:
    rows, lines = [], 0
    for e in events:
        who = e["sender"].split(":")[0].lstrip("@")
        side = "me" if e["sender"] == me else ("vera" if who == "vera" else "other")
        when = datetime.fromtimestamp(e["origin_server_ts"] / 1000, UTC).strftime("%H:%M")
        body = e["content"].get("body", "")
        badge = '<span class="badge">KI</span>' if MARK in e["content"] else ""
        rows.append(
            f'<div class="m {side}"><div class="who">{html.escape(who.capitalize())}{badge}'
            f' · {when} UTC</div><div class="b">{html.escape(body)}</div></div>'
        )
        lines += 2 + sum(1 + len(p) // 80 for p in body.split("\n"))
    doc = (
        f"<!doctype html><meta charset=utf-8><style>{_CSS}</style><div class=win>"
        f"<div class=head>{html.escape(title)}<small>{html.escape(sub)}</small></div>"
        f"<div class=log>{''.join(rows)}</div></div>"
    )
    return doc, 140 + lines * 23 + len(events) * 30


def chat(out: Path) -> None:
    s = dict(line.split("=", 1) for line in STATE.read_text().splitlines() if "=" in line)
    c = httpx.Client(
        base_url=HS, timeout=30, headers={"Authorization": f"Bearer {s['DEMO_ANNA_TOKEN']}"}
    )
    me = c.get("/_matrix/client/v3/account/whoami").json()["user_id"]
    rooms = (
        ("dm", s["DEMO_DM_ROOM"], "Direktnachricht Anna – Vera", "nur Anna und Vera im Raum"),
        ("group", s["DEMO_GROUP_ROOM"], "Gruppenraum Projekt", "Anna, Ben und Vera im Raum"),
    )
    with tempfile.TemporaryDirectory() as tmp:
        for name, room, title, sub in rooms:
            doc, height = _page(title, sub, _messages(c, room), me)
            f = Path(tmp) / f"{name}.html"
            f.write_text(doc)
            shoot(f, out / f"chat-{name}.png", height)


if __name__ == "__main__":
    target = Path(sys.argv[2])
    target.mkdir(parents=True, exist_ok=True)
    {"web": web, "chat": chat}[sys.argv[1]](target)
