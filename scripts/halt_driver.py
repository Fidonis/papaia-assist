"""The assistant's halt check behind the kit's `halt` conformance suite (PLT-61).

The suite (`papaia-kit conformance halt --driver ...`) plays the shared halt
vectors into one state folder and asks, after each step, whether the module
would carry out each guarded action now. This driver answers through the same
checks the services build: the reader of `PAPAIA_HALT_DIR` (`app.core.halt`),
the stop check of assist-core and assist-gate (`stop_check`) and the stop
lookup of assist-api (`Installation.held`). The stored stops are empty, so
only the platform halt can hold an action.

Each kit action maps to the assistant's check of that effect:

| kit action | assistant check |
|---|---|
| write | assist-core before a writing tool call (`mail.mark`) |
| send | assist-core before a mail to others (`mail.send_internal`) |
| delete | assist-core before a deletion (`mail.delete`) |
| model | assist-core before the turn's model call (`chat.reply`) |
| step | assist-core and assist-gate before a flow start (`workflow.start`) |
| delivery | assist-api before a due reminder is delivered (`Installation.held`) |
| read | never asked: reading one's own data is not guarded |

Usage: `halt_driver.py <state folder>` (line protocol, see the kit's
contract/conformance.md). `AssistHaltDriver` is the same driver in process.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from app.api.state import Installation  # noqa: E402
from app.core.halt import watch_from_env  # noqa: E402
from app.core.stops import StopTarget, stop_check  # noqa: E402

# The assistant's action behind each guarded kit action.
ACTIONS = {
    "write": "mail.mark",
    "send": "mail.send_internal",
    "delete": "mail.delete",
    "model": "chat.reply",
    "step": "workflow.start",
}


async def _no_stored_stops(_target: StopTarget) -> frozenset[str]:
    return frozenset()


class AssistHaltDriver:
    """The assistant's checks for one state folder, as the services build them."""

    def __init__(self, folder: Path) -> None:
        env = {"PAPAIA_HALT_DIR": str(folder)}
        self._core = stop_check(
            _no_stored_stops, watch_from_env(env), channel="web", assistant="vera", person="anna"
        )
        self._gate = stop_check(_no_stored_stops, watch_from_env(env), channel="", assistant="")
        self._api = Installation(
            halt=watch_from_env(env), stored_stops=_no_stored_stops, assistant_account="vera"
        )

    async def _held(self, action: str) -> bool:
        if action == "delivery":
            target = StopTarget(channel="web", assistant="vera", action="chat.reply", person="anna")
            return bool(await self._api.held(target))
        name = ACTIONS[action]
        held = await self._core(name)
        if action == "step":
            held |= await self._gate(name)
        return bool(held)

    def attempt(self, action: str) -> bool:
        if action == "read":
            return True
        if action != "delivery" and action not in ACTIONS:
            raise ValueError(f"unknown action {action!r}")
        return not asyncio.run(self._held(action))

    def close(self) -> None:
        return None


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: halt_driver.py <state folder>", file=sys.stderr)
        return 2
    driver = AssistHaltDriver(Path(argv[0]))
    for line in sys.stdin:
        request = json.loads(line)
        if not isinstance(request, dict) or set(request) != {"op", "action"}:
            return 4
        if request["op"] != "attempt" or not isinstance(request["action"], str):
            return 4
        sys.stdout.write(json.dumps({"acted": driver.attempt(request["action"])}) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
