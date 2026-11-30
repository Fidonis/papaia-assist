"""Usage figures in assist-db (ASS-37, F-ASS-31; ADR 0056).

`assist.usage_daily` holds day, function, catalog entry, calls and different
persons, never who. `assist.usage_seen` holds the digest that counts a
person once per row, for the current and the previous day only; both are
written in one statement, so a row and its persons stay in step.
"""

from __future__ import annotations

import datetime as dt

import asyncpg

from app.core.usage import SEEN_DAYS, Cell, check, mark

_RECORD = """
WITH purged AS (
    DELETE FROM assist.usage_seen WHERE day < $5
), seen AS (
    INSERT INTO assist.usage_seen (day, mark) VALUES ($1, $4)
    ON CONFLICT DO NOTHING RETURNING 1
)
INSERT INTO assist.usage_daily (day, function, item, count, persons)
VALUES ($1, $2, $3, 1, (SELECT count(*) FROM seen))
ON CONFLICT (day, function, item) DO UPDATE
    SET count = assist.usage_daily.count + 1,
        persons = assist.usage_daily.persons + EXCLUDED.persons
"""


class DbUsage:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    async def record(self, day: dt.date, function: str, item: str, person: str) -> None:
        check(function, item)
        keep = day - dt.timedelta(days=SEEN_DAYS - 1)
        con = await asyncpg.connect(self.dsn)
        try:
            await con.execute(_RECORD, day, function, item, mark(day, function, item, person), keep)
        finally:
            await con.close()

    async def cells(self, first: dt.date, last: dt.date) -> list[Cell]:
        con = await asyncpg.connect(self.dsn)
        try:
            rows = await con.fetch(
                "SELECT day, function, item, count, persons FROM assist.usage_daily"
                " WHERE day BETWEEN $1 AND $2",
                first,
                last,
            )
        finally:
            await con.close()
        return [
            Cell(r["day"], r["function"], r["item"], int(r["count"]), int(r["persons"]))
            for r in rows
        ]
