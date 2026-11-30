"""The platform-wide emergency halt, read through the kit's `HaltGuard` (PLT-61, OPS-20, KE-15).

The core's host command writes `halt.json` into the platform's state folder by
renaming a complete file into place. Every service of the assistant that acts
(assist-api, assist-core, assist-gate) gets the folder read-only in
`PAPAIA_HALT_DIR` and holds one `papaia_kit.halt.HaltGuard`; the module keeps
no reader of its own, so it stops on the same state with the same rules as
every other module (kit contract/halt.md). The guard costs one `stat` per
question, parses the file again on change and at least every 5 s, and fails
closed. The stop checks ask it first, before any database (`app.core.stops`).

A halt shows up as the scope `SCOPE` next to the module's own stops; the
refusals and their records stay those of the stops (ADR 0068).
"""

from __future__ import annotations

from collections.abc import Mapping

from papaia_kit.halt import HaltGuard

__all__ = ["SCOPE", "HaltGuard", "watch_from_env"]

# The scope a halt shows up as next to the module's own stops.
SCOPE = "platform"


def watch_from_env(env: Mapping[str, str]) -> HaltGuard | None:
    """The guard for `PAPAIA_HALT_DIR`; None while the module runs stand-alone.

    The folder must be an absolute path. With `PAPAIA_MODE=suite` a missing
    folder is a start error (`ValueError`), as the kit decides.
    """
    guard = HaltGuard.from_env(env)
    return guard if guard.enabled else None
