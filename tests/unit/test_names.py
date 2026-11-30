"""The name of an assistant: default Fido, changeable, never misleading (FA-03, FA-05)."""

from __future__ import annotations

import pytest

from app.core.names import DEFAULT_NAME, AssistantNameError, check_name


def test_the_default_name_is_fido() -> None:
    assert DEFAULT_NAME == "Fido"


@pytest.mark.req("FA-79", "FA-05")
@pytest.mark.parametrize("name", ["Fido", "Lotte", "Anne-Marie", "Büro Süd", "Max 2"])
def test_plain_names_are_accepted(name: str) -> None:
    assert check_name(name, others=()) == name


@pytest.mark.req("FA-79", "FA-05")
@pytest.mark.parametrize(
    "name",
    [
        "",
        "F",
        "x" * 25,
        "Fido!",
        "<b>Fido</b>",
        "@fido",
        "  ",
        "Fido\nKI",
        "Admin",
        "System",
        "Support",
    ],
)
def test_odd_or_official_sounding_names_are_refused(name: str) -> None:
    with pytest.raises(AssistantNameError):
        check_name(name, others=())


@pytest.mark.req("FA-05", "SE-06")
def test_the_name_of_a_person_in_the_installation_is_refused() -> None:
    with pytest.raises(AssistantNameError):
        check_name("ben", others=("Ben", "Anna"))


def test_surrounding_spaces_are_removed() -> None:
    assert check_name("  Lotte ", others=()) == "Lotte"
