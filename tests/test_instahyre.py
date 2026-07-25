from pilot.sources import instahyre

PAYLOAD = {
    "objects": [
        {
            "id": 435162,
            "title": "AI Engineer",
            "locations": "Bangalore",
            "public_url": "https://www.instahyre.com/job-435162-ai-engineer-at-oolka-bangalore/",
            "keywords": ["Java", "LLMs", "Distributed Systems", "Kafka", "Redis"],
            "employer": {
                "company_name": "Oolka",
                "company_tagline": "Democratizing financial inclusion",
                "company_founded": 2023,
                "employee_count": 10,
                "instahyre_note": "Oolka is a credit score builder platform.",
            },
        },
        {
            "id": 1,
            "title": "Senior Backend Engineer",
            "locations": "Bangalore,Chennai,Hyderabad",
            "public_url": "https://www.instahyre.com/job-1-x/",
            "keywords": [],
            "employer": {"company_name": "Acme"},
        },
    ],
    "meta": {"total_count": 2, "next": None},
}


def test_parse_maps_required_fields():
    jobs = instahyre.parse(PAYLOAD)
    assert len(jobs) == 2
    for job in jobs:
        assert job.source == "instahyre"
        assert job.source_id
        assert job.title
        assert job.company
        assert job.url.startswith("http")


def test_parse_reads_company_from_employer_block():
    assert instahyre.parse(PAYLOAD)[0].company == "Oolka"


def test_parse_keeps_the_full_location_string():
    assert instahyre.parse(PAYLOAD)[1].location == "Bangalore,Chennai,Hyderabad"


def test_synthesized_description_carries_keywords_and_company_context():
    text = instahyre.parse(PAYLOAD)[0].jd_text
    assert "Java" in text
    assert "Distributed Systems" in text
    assert "Oolka" in text
    assert "credit score builder" in text


def test_synthesized_description_flags_that_it_is_not_a_full_posting():
    text = instahyre.parse(PAYLOAD)[0].jd_text
    assert "listing summary" in text.lower()


def test_parse_survives_a_missing_employer_block():
    payload = {"objects": [{"id": 9, "title": "Backend Engineer",
                            "locations": "Bangalore",
                            "public_url": "https://x/y"}]}
    job = instahyre.parse(payload)[0]
    assert job.company == "Unknown"
    assert job.jd_text


def test_parse_has_no_posted_date_available():
    assert all(job.posted_at is None for job in instahyre.parse(PAYLOAD))


def test_parse_of_empty_payload_returns_nothing():
    assert instahyre.parse({"objects": []}) == []
