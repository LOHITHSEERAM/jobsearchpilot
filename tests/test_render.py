from pilot import render

ROWS = [
    {"id": 1, "score": 92, "title": "Senior Backend Engineer", "company": "Razorpay",
     "location": "Bengaluru", "source": "greenhouse", "posted_at": "2026-07-23",
     "url": "https://example.com/1", "verdict": "Strong fit",
     "matches": ["Kafka at scale"], "gaps": [], "first_seen_at": "2026-07-25T08:00:00+00:00"},
    {"id": 2, "score": 40, "title": "Backend Engineer", "company": "Acme",
     "location": "Hyderabad", "source": "lever", "posted_at": "2026-07-10",
     "url": "https://example.com/2", "verdict": "CRUD heavy",
     "matches": [], "gaps": ["no scale signal"], "first_seen_at": "2026-07-20T08:00:00+00:00"},
]
COUNTS = {"total": 200, "scored": 2, "new_today": 1}


def test_page_is_self_contained():
    html = render.page(ROWS, COUNTS, 65)
    assert "<style>" in html
    assert "http://" not in html.split("<style>")[1].split("</style>")[0]
    assert "<script src=" not in html


def test_page_shows_high_scorers_above_the_fold():
    html = render.page(ROWS, COUNTS, 65)
    top, below = html.split("below-threshold")
    assert "Razorpay" in top
    assert "Acme" not in top


def test_page_includes_apply_links():
    html = render.page(ROWS, COUNTS, 65)
    assert 'href="https://example.com/1"' in html


def test_page_escapes_html_in_untrusted_fields():
    rows = [dict(ROWS[0], company="<script>alert(1)</script>")]
    html = render.page(rows, COUNTS, 65)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_page_renders_matches_and_gaps_as_chips():
    html = render.page(ROWS, COUNTS, 65)
    assert "Kafka at scale" in html
    assert "no scale signal" in html


def test_page_handles_no_results():
    html = render.page([], {"total": 0, "scored": 0, "new_today": 0}, 65)
    assert "No roles" in html


def test_write_is_atomic(tmp_path):
    target = tmp_path / "index.html"
    render.write(target, "<p>hello</p>")
    assert target.read_text() == "<p>hello</p>"
    assert list(tmp_path.glob("*.tmp")) == []
