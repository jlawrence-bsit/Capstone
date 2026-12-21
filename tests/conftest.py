"""Shared setup for the tests. Run from the project folder:  .venv\\Scripts\\python -m pytest tests -v"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
for path in (str(ROOT), str(TESTS)):
    if path not in sys.path:
        sys.path.insert(0, path)

import proposal_fixtures  # noqa: E402

GENERATED = proposal_fixtures.OUT
SAMPLE = TESTS / "fixtures" / "sample_proposal.docx"  # the real proposal, when it is added


@pytest.fixture(scope="session")
def generated():
    """The test proposals, made once per run."""
    proposal_fixtures.build()
    return GENERATED


def read(name):
    return (GENERATED / name).read_bytes()
