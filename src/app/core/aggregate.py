"""Figures only as aggregates over a minimum group (DS-06, Flow P-34).

No figure is reported for fewer persons than the minimum group, so no
output describes what a single person does.
"""

from __future__ import annotations

from collections.abc import Mapping

MIN_GROUP = 5


def aggregate(per_person: Mapping[str, float]) -> dict[str, float] | None:
    if len(per_person) < MIN_GROUP:
        return None
    total = float(sum(per_person.values()))
    return {"count": len(per_person), "sum": total, "mean": total / len(per_person)}
