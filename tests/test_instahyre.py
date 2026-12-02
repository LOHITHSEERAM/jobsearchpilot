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


DETAIL = {"id": 447739, "title": "Senior Software Engineer - Backend", "is_active": True,
          "hiring_company_name": "Sigmoid", "locations": ["Bangalore"], "workex_min": 3,
          "workex_max": 6, "keywords": ["Java", "Python", "System design"],
          "description": "<html><body><p><strong>Responsibilities:</strong></p><ul><li>Own and "
                         "deliver modules end-to-end.</li></ul></body></html>"}


def test_the_full_posting_replaces_the_summary():
    text = instahyre.describe_detail(DETAIL, {"company_tagline": "Data engineering", "employee_count": 500})
    assert text.startswith(instahyre.FULL)
    assert "Own and deliver modules end-to-end." in text and "<li>" not in text
    assert "Experience required: 3-6 years" in text
    assert "Java, Python, System design" in text
    assert "Data engineering" in text and "500" in text


def test_no_description_means_no_full_posting():
    assert instahyre.describe_detail({"title": "x", "description": "  "}) is None
    assert instahyre.describe_detail(None) is None


class _Response:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class _Client:
    def __init__(self, bodies):
        self.bodies, self.calls = bodies, []

    def get(self, url):
        job_id = url.rstrip("/").rsplit("/", 1)[-1]
        self.calls.append(job_id)
        status, body = self.bodies.get(job_id, (404, None))
        return _Response(status, body)


def test_describe_all_reuses_known_postings_drops_closed_ones_and_respects_the_budget(monkeypatch):
    monkeypatch.setattr(instahyre, "_delay", lambda: None)
    monkeypatch.setattr(instahyre, "_known", lambda: {"1": instahyre.FULL + " stored"})
    jobs = instahyre.parse({"objects": [
        {"id": i, "title": "Backend Engineer", "locations": "Bangalore", "public_url": f"https://x/{i}",
         "employer": {"company_name": f"Co{i}"}} for i in (1, 2, 3, 4)]})
    client = _Client({"2": (200, DETAIL), "3": (200, {**DETAIL, "is_active": False})})
    kept = instahyre.describe_all(client, jobs, {}, log=None, budget=2)
    by_id = {job.source_id: job for job in kept}
    assert set(by_id) == {"1", "2", "4"}                        # 3 is closed
    assert by_id["1"].jd_text == instahyre.FULL + " stored"     # known: not fetched again
    assert by_id["2"].jd_text.startswith(instahyre.FULL)
    assert "listing summary" in by_id["4"].jd_text.lower()      # past the budget: summary kept
    assert client.calls == ["2", "3"]
