"""Every test runs as the made-up candidate in tests/fixtures: that
applicant.yaml, master resume and the committed scoring-examples template.
Never the real files of whoever runs the suite - the filter, the searches and
the scorer all read them, so results would depend on whose machine it is."""
from pathlib import Path

import pytest

from pilot import applicant, scorer

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def candidate(monkeypatch):
    monkeypatch.setattr(applicant, "PATH", FIXTURES / "applicant.yaml")
    monkeypatch.setenv("PILOT_RESUME", str(FIXTURES / "resume.typ"))
    monkeypatch.setattr(scorer, "EXAMPLES_PATH", scorer.ROOT / "scoring-examples.example.md")
    applicant.settings.cache_clear()
