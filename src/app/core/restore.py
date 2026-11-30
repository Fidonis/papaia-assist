"""Hold after a restore (OP-05, after Flow SE-66).

A restore sets an installation-wide stop. The stop is lifted only after the
deletion and block logs have been applied again and only by a person; both
steps are journalled.
"""

from __future__ import annotations

from app.core.stops import StopRegistry

HOLD = ("installation", "*")


class RestoreError(RuntimeError):
    pass


class RestoreHold:
    def __init__(self, stops: StopRegistry) -> None:
        self.stops = stops
        self.applied = False

    def begin(self) -> None:
        self.applied = False
        self.stops.set(*HOLD, by="system:restore")

    def logs_applied(self, *, deletion_log: int) -> None:
        self.applied = True
        self.stops.chain.append(
            "restore.logs_applied",
            actor="system:restore",
            subject="installation",
            facts={"deletions": deletion_log},
        )

    def finish(self, *, by: str) -> None:
        if not self.applied:
            raise RestoreError("deletion and block logs are not applied yet")
        if not by.startswith("person:"):
            raise RestoreError("only a person lifts the hold after a restore")
        self.stops.lift(*HOLD, by=by)
