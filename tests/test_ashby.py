import json
from pathlib import Path

from pilot.sources import ashby

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "ashby.json").read_text())


def test_parse_maps_required_fields():
    jobs = ashby.parse(FIXTURE, "Acme")
    assert jobs
    for job in jobs:
        assert job.source == "ashby"
        assert job.company == "Acme"
        assert job.source_id
        assert job.title
        assert job.url.startswith("http")


def test_parse_truncates_published_timestamp_to_date():
    payload = {"jobs": [{
        "id": "1", "title": "Senior Backend Engineer", "location": "Bengaluru",
        "jobUrl": "https://jobs.ashbyhq.com/acme/1",
        "publishedAt": "2026-07-20T10:00:00.000Z",
        "descriptionPlain": "body",
    }]}
    assert ashby.parse(payload, "Acme")[0].posted_at == "2026-07-20"


def test_parse_falls_back_to_stripped_html_description():
    payload = {"jobs": [{
        "id": "1", "title": "Senior Backend Engineer", "location": "Bengaluru",
        "jobUrl": "https://jobs.ashbyhq.com/acme/1",
        "publishedAt": "2026-07-20T10:00:00.000Z",
        "descriptionHtml": "<p>HTML body</p>",
    }]}
    assert ashby.parse(payload, "Acme")[0].jd_text == "HTML body"


def test_parse_of_empty_board_returns_nothing():
    assert ashby.parse({"jobs": []}, "Nobody") == []
