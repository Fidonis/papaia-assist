"""The register of persons of the identity provider (ASS-03, F-ASS-02 no. 5).

A notice of Flow or Studio may name a person who never opened the assistant.
The register takes the id of the identity provider on the first notice and
nothing else; an id of another format names nobody.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.core.persons import MemoryPersons, person_id

ANNA = "7f6c1a52-0d6e-4f0e-9d51-0c1f1f0a7b11"


@pytest.mark.req("SE-10")
def test_only_the_id_format_of_the_identity_provider_names_a_person() -> None:
    assert person_id(ANNA) == ANNA
    for value in (
        "",
        "anna",
        "someone-else",
        ANNA.upper(),
        ANNA + "\n",
        " " + ANNA,
        "{" + ANNA + "}",
        ANNA.replace("-", ""),
        "web:" + ANNA,
        ANNA + "/../x",
        "7f6c1a52-0d6e-4f0e-9d51-0c1f1f0a7b1g",
        7,
        None,
        ["x"],
    ):
        assert person_id(value) == "", value


@pytest.mark.req("SE-10", "DS-03")
def test_the_register_keeps_the_id_once_and_nothing_else() -> None:
    persons = MemoryPersons()

    async def run() -> tuple[bool, bool, bool, frozenset[str]]:
        first = await persons.register(ANNA)
        again = await persons.register(ANNA)
        return first, again, await persons.known(ANNA), await persons.ids()

    assert asyncio.run(run()) == (True, False, True, frozenset({ANNA}))


@pytest.mark.req("SE-10")
@pytest.mark.parametrize("value", ["", "anna", ANNA.upper()])
def test_the_register_refuses_an_id_of_another_format(value: Any) -> None:
    persons = MemoryPersons()
    with pytest.raises(ValueError, match="identity provider"):
        asyncio.run(persons.register(value))
    assert asyncio.run(persons.ids()) == frozenset()
