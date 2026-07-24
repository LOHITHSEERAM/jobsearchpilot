import json
from pathlib import Path

from pilot.sources import greenhouse

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "greenhouse.json").read_text())


def test_strip_html_unescapes_then_removes_tags():
    raw = "&lt;p&gt;Build &amp;amp; scale&lt;/p&gt;&lt;p&gt;Kafka&lt;/p&gt;"
    assert greenhouse.strip_html(raw) == "Build & scale\n\nKafka"


def test_strip_html_turns_breaks_into_newlines():
    assert greenhouse.strip_html("&lt;p&gt;a&lt;br/&gt;b&lt;/p&gt;") == "a\nb"


def test_strip_html_handles_none_and_empty():
    assert greenhouse.strip_html(None) == ""
    assert greenhouse.strip_html("") == ""


def test_parse_maps_every_required_field():
    jobs = greenhouse.parse(FIXTURE, "Razorpay")
    assert jobs
    for job in jobs:
        assert job.source == "greenhouse"
        assert job.company == "Razorpay"
        assert job.source_id
        assert job.title
        assert job.url.startswith("http")


def test_parse_extracts_location_and_date():
    job = greenhouse.parse(FIXTURE, "Razorpay")[0]
    assert job.location
    assert job.posted_at is None or len(job.posted_at) == 10


def test_parse_produces_readable_jd_text():
    job = greenhouse.parse(FIXTURE, "Razorpay")[0]
    assert len(job.jd_text) > 200
    assert "<p>" not in job.jd_text
    assert "&lt;" not in job.jd_text


def test_parse_of_empty_board_returns_nothing():
    assert greenhouse.parse({"jobs": []}, "Nobody") == []
