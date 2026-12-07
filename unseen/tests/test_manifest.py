"""One parametrised test per fixture in tests/fixtures/manifest.toml."""

from __future__ import annotations

import pytest

from tests.manifest import FIXTURES, check, load

CASES = load()


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_fixture(case) -> None:
    outcome = check(case)
    assert not outcome.problems, "; ".join(outcome.problems)


def test_every_fixture_is_in_the_manifest() -> None:
    listed = {c.file for c in CASES}
    on_disk = {
        str(p.relative_to(FIXTURES))
        for p in FIXTURES.rglob("*")
        if p.is_file() and p.name != "manifest.toml"
    }
    assert on_disk == listed


def test_enough_negative_fixtures() -> None:
    assert sum(c.negative for c in CASES) >= 8
