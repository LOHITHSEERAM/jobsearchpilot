import json
from pathlib import Path

from pilot.sources import lever

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "lever.json").read_text())


def test_parse_maps_required_fields():
    jobs = lever.parse(FIXTURE, "Acme")
    assert jobs
    for job in jobs:
        assert job.source == "lever"
        assert job.company == "Acme"
        assert job.source_id
        assert job.title
        assert job.url.startswith("http")


def test_parse_converts_epoch_millis_to_iso_date():
    assert lever.epoch_to_date(1784937600000) == "2026-07-25"
    assert lever.epoch_to_date(None) is None
    assert lever.epoch_to_date(0) is None


def test_parse_prefers_plain_description():
    payload = [{
        "id": "abc",
        "text": "Senior Backend Engineer",
        "categories": {"location": "Bengaluru"},
        "hostedUrl": "https://jobs.lever.co/acme/abc",
        "createdAt": 1753401600000,
        "descriptionPlain": "Plain text body",
        "description": "<p>HTML body</p>",
    }]
    assert lever.parse(payload, "Acme")[0].jd_text == "Plain text body"


def test_parse_falls_back_to_stripped_html():
    payload = [{
        "id": "abc",
        "text": "Senior Backend Engineer",
        "categories": {"location": "Bengaluru"},
        "hostedUrl": "https://jobs.lever.co/acme/abc",
        "createdAt": 1753401600000,
        "description": "<p>HTML body</p>",
    }]
    assert lever.parse(payload, "Acme")[0].jd_text == "HTML body"


def test_parse_handles_missing_categories():
    payload = [{"id": "a", "text": "Senior Backend Engineer",
                "hostedUrl": "https://x/y", "createdAt": None}]
    assert lever.parse(payload, "Acme")[0].location is None


def test_parse_of_empty_board_returns_nothing():
    assert lever.parse([], "Nobody") == []
