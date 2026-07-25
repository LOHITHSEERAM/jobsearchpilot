from pathlib import Path

from pilot.sources import linkedin

FIXTURE = (Path(__file__).parent / "fixtures" / "linkedin_cards.html").read_text()


def test_parse_cards_finds_jobs():
    assert len(linkedin.parse_cards(FIXTURE)) >= 3


def test_parse_cards_sets_source_and_fields():
    for job in linkedin.parse_cards(FIXTURE):
        assert job.source == "linkedin"
        assert job.url.startswith("http")
        assert job.title
        assert job.company
        assert job.location


def test_parse_cards_reads_iso_date_from_time_element():
    for job in linkedin.parse_cards(FIXTURE):
        assert job.posted_at is None or len(job.posted_at) == 10


def test_parse_cards_strips_tracking_parameters_from_urls():
    for job in linkedin.parse_cards(FIXTURE):
        assert "?" not in job.url
        assert "trackingId" not in job.url


def test_source_id_is_the_numeric_posting_id():
    for job in linkedin.parse_cards(FIXTURE):
        assert job.source_id.isdigit(), job.source_id


def test_source_id_extraction_handles_tracking_parameters():
    url = "https://in.linkedin.com/jobs/view/senior-backend-engineer-at-acme-4123456789?refId=xyz&trk=abc"
    assert linkedin.job_id(url) == "4123456789"


def test_source_id_extraction_handles_encoded_titles():
    url = "https://in.linkedin.com/jobs/view/sr-software-engineer-%E2%80%93-backend-nodejs-at-renesas-electronics-4436488460"
    assert linkedin.job_id(url) == "4436488460"


def test_parse_cards_leaves_jd_text_empty_for_the_first_pass():
    assert all(not job.jd_text for job in linkedin.parse_cards(FIXTURE))


def test_parse_cards_on_empty_html_returns_nothing():
    assert linkedin.parse_cards("<html><body></body></html>") == []


def test_parse_jd_extracts_description_text():
    html = ('<html><body><div class="show-more-less-html__markup">'
            '<p>Own the ledger service.</p><p>Kafka and Kubernetes.</p>'
            '</div></body></html>')
    text = linkedin.parse_jd(html)
    assert "Own the ledger service." in text
    assert "Kafka and Kubernetes." in text


def test_parse_jd_returns_empty_when_description_is_missing():
    assert linkedin.parse_jd("<html><body></body></html>") == ""
