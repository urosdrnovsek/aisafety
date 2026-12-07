from __future__ import annotations

from pathlib import Path

import pytest

from cleanroom.analysis.injection.engine import Engine, load_ruleset
from cleanroom.config import Config

UNSEEN_FIXTURES = Path(__file__).resolve().parent.parent.parent / "unseen" / "tests" / "fixtures"


@pytest.fixture(scope="session")
def ruleset():
    return load_ruleset()


@pytest.fixture(scope="session")
def engine(ruleset):
    return Engine(ruleset)


@pytest.fixture()
def cfg() -> Config:
    return Config()


@pytest.fixture(autouse=True)
def _reproducible(monkeypatch):
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1767225600")
