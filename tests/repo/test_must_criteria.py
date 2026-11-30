"""Every MUSS criterion to a test and a passing run (ASS-40-A1, ASS-40-A4).

scripts/must_criteria.py reads docs/must-criteria.yaml, collects the criterion
ids the tests cite and writes docs/must-criteria.md. `make lint` fails while a
criterion has no citing test in `make test`; the CI job "Tests" hands its JUnit
report to the script, which fails unless every criterion has a cited test that
passed and no cited test failed or was skipped.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import must_criteria as mc
import pytest

ROOT = Path(__file__).resolve().parents[2]


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")
    return path


# --- citations ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "ids"),
    [
        ("ASS-95-A2: undo", {"ASS-95-A2"}),
        ("(ASS-96-A1..A3, ASS-97-A1)", {"ASS-96-A1", "ASS-96-A2", "ASS-96-A3", "ASS-97-A1"}),
        ("ASS-92-A9/A10", {"ASS-92-A9", "ASS-92-A10"}),
        ("ASS-90-A1…A3", {"ASS-90-A1", "ASS-90-A2", "ASS-90-A3"}),
        ("ASS-94-A1, A3", {"ASS-94-A1", "ASS-94-A3"}),
        ("def test_ass_95_a3_wishes()", {"ASS-95-A3"}),
        ("F-ASS-95 and ASS-90 without a criterion", set()),
        ("PASS-91-A1", set()),
    ],
)
def test_citations_are_read_with_ranges_and_lists(text: str, ids: set[str]) -> None:
    assert mc.cited(text) == ids


def test_a_test_cites_by_its_source_comment_section_class_and_module(tmp_path: Path) -> None:
    _write(
        tmp_path / "tests" / "unit" / "test_x.py",
        '''
        """Module (ASS-91-A1)."""

        import pytest

        # ---------------------------------------------------------------------
        # ASS-92-A1: the section.
        # ---------------------------------------------------------------------


        def test_in_the_section() -> None:
            assert True


        # ASS-93-A1: right above.
        @pytest.mark.req("SE-01")
        def test_with_a_comment_above() -> None:
            # ASS-94-A1 in the body.
            assert True


        # --- ASS-95-A1: an inline section ---


        class TestGroup:
            """ASS-96-A1."""

            def test_in_a_class(self) -> None:
                assert True
        ''',
    )
    tests = {t.node.split("::", 1)[1]: t.ids for t in mc.collect(tmp_path / "tests", tmp_path)}
    assert tests == {
        "test_in_the_section": {"ASS-91-A1", "ASS-92-A1"},
        "test_with_a_comment_above": {"ASS-91-A1", "ASS-92-A1", "ASS-93-A1", "ASS-94-A1"},
        "TestGroup::test_in_a_class": {"ASS-91-A1", "ASS-95-A1", "ASS-96-A1"},
    }


def test_tests_of_other_suites_are_known_by_their_marks(tmp_path: Path) -> None:
    _write(
        tmp_path / "tests" / "live" / "test_live.py",
        """
        import pytest

        pytestmark = [pytest.mark.live]


        def test_live() -> None:
            # ASS-91-A1
            assert True
        """,
    )
    _write(
        tmp_path / "tests" / "unit" / "test_unit.py",
        """
        import pytest


        @pytest.mark.roundtrip
        def test_round_trip() -> None:
            # ASS-91-A1
            assert True


        @pytest.mark.parametrize("x", [1])
        def test_here(x: int) -> None:
            # ASS-91-A1
            assert x
        """,
    )
    found = {
        t.node.rsplit("::", 1)[1]: t.elsewhere for t in mc.collect(tmp_path / "tests", tmp_path)
    }
    assert found == {"test_live": True, "test_round_trip": True, "test_here": False}


# --- the register ---------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "requirements: {ASS-01: [A1]}\nwaived: [ASS-91-A2]\n",
        "requirements: {ASS-01: [A1], ASS-01x: [A1]}\n",
        "requirements: {ASS-01: []}\n",
        "requirements: {ASS-01: [A1, A1]}\n",
        "requirements: {ASS-01: [A1, deferred]}\n",
        "requirements: {ASS-01: [{id: A1, deviation: later}]}\n",
        "requirements: {}\n",
        "- ASS-91-A1\n",
    ],
)
def test_the_register_holds_criteria_only_and_no_deviation(tmp_path: Path, text: str) -> None:
    path = _write(tmp_path / "must.yaml", text)
    with pytest.raises(mc.RegisterError):
        mc.load_register(path)


def test_the_register_lists_every_must_requirement_of_the_module() -> None:
    criteria = mc.load_register()
    reqs = {c.rsplit("-", 1)[0] for c in criteria}
    musts = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, *range(13, 20), *range(21, 26)}
    musts |= {28, 29, 30, 31, *range(34, 43), 44, 46, 47}
    assert reqs == {f"ASS-{n:02d}" for n in musts}
    # SOLL and KANN criteria are not in it.
    # Ids are put together here so that this test cites none of them.
    soll = {f"ASS-{r}-A{a}" for r, a in ((12, 1), (20, 1), (26, 1), (42, 5), (45, 1))}
    assert not soll & set(criteria)
    # Added by the reviews and the change list.
    added = {f"ASS-{r}-A{a}" for r, a in ((9, 4), (17, 5), (22, 12), (22, 13), (23, 6), (42, 6))}
    added = {c.replace("ASS-9-", "ASS-09-") for c in added}
    assert added <= set(criteria)


# --- the run --------------------------------------------------------------------


def _junit(path: Path, cases: str) -> Path:
    return _write(path, f'<testsuites><testsuite name="pytest">{cases}</testsuite></testsuites>')


def _links(*nodes: str) -> dict[str, list[mc.Test]]:
    return {"ASS-91-A1": [mc.Test(n, {"ASS-91-A1"}) for n in nodes]}


def test_a_criterion_passes_when_a_cited_test_passed(tmp_path: Path) -> None:
    report = _junit(
        tmp_path / "r.xml",
        '<testcase classname="tests.repo.test_must_criteria" name="test_x[a]"/>'
        '<testcase classname="tests.repo.test_must_criteria" name="test_x[b]"/>',
    )
    outcomes = mc.read_junit([report], ROOT)
    assert outcomes == {"tests/repo/test_must_criteria.py::test_x": {"passed"}}
    assert mc.run_errors(_links("tests/repo/test_must_criteria.py::test_x"), outcomes) == []


@pytest.mark.parametrize("outcome", ["<failure/>", "<error/>", "<skipped/>"])
def test_a_cited_test_that_did_not_pass_fails_the_check(tmp_path: Path, outcome: str) -> None:
    node = "tests/repo/test_must_criteria.py::test_x"
    report = _junit(
        tmp_path / "r.xml",
        '<testcase classname="tests.repo.test_must_criteria" name="test_y"/>'
        f'<testcase classname="tests.repo.test_must_criteria" name="test_x[a]">{outcome}</testcase>'
        '<testcase classname="tests.repo.test_must_criteria" name="test_x[b]"/>',
    )
    other = "tests/repo/test_must_criteria.py::test_y"
    [error] = mc.run_errors(_links(other, node), mc.read_junit([report], ROOT))
    assert node in error


def test_a_criterion_whose_tests_did_not_run_fails_the_check(tmp_path: Path) -> None:
    report = _junit(tmp_path / "r.xml", '<testcase classname="tests.repo.test_ci" name="test_a"/>')
    [error] = mc.run_errors(
        _links("tests/repo/test_must_criteria.py::test_x"), mc.read_junit([report], ROOT)
    )
    assert error == "ASS-91-A1: no cited test passed in the given run"


def test_a_class_in_the_report_is_part_of_the_node(tmp_path: Path) -> None:
    report = _junit(
        tmp_path / "r.xml",
        '<testcase classname="tests.repo.test_must_criteria.TestGroup" name="test_in"/>',
    )
    assert mc.read_junit([report], ROOT) == {
        "tests/repo/test_must_criteria.py::TestGroup::test_in": {"passed"}
    }


def test_a_missing_report_fails_the_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert mc.main(["--junit", str(tmp_path / "none.xml")]) == 1
    assert "no report" in capsys.readouterr().err


# --- the repository --------------------------------------------------------------


def test_every_must_criterion_is_cited_by_a_test_of_make_test() -> None:
    criteria = mc.load_register()
    links = mc.by_criterion(criteria, mc.collect())
    bare = [c for c, tests in links.items() if not any(not t.elsewhere for t in tests)]
    assert bare == []


def test_the_table_is_up_to_date() -> None:
    criteria = mc.load_register()
    table = mc.render(criteria, mc.by_criterion(criteria, mc.collect()))
    assert mc.TABLE.read_text(encoding="utf-8") == table
