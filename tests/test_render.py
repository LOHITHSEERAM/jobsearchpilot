from pilot import render

TODAY = "2026-07-26"
COUNTS = {"total": 100, "scored": 50, "new_today": 9, "review": 12,
          "approved": 5, "applied": 3, "skipped": 4, "nudge": 2}


def row(**kw):
    base = dict(id=1, title="Senior Backend Engineer", company="Razorpay",
                location="Bengaluru", source="greenhouse", posted_at="2026-07-20",
                url="https://example.com/1", score=88, verdict="Strong fit",
                matches=["Kafka at scale"], gaps=["Go-first"], status="new",
                note=None, next_action_at=None, first_seen_at="2026-07-20T08:00:00+00:00")
    base.update(kw)
    return base


def page(review=(), pipeline=(), below=(), interactive=True, view="all"):
    sections = {"review": list(review), "pipeline": list(pipeline),
                "below": list(below)}
    return render.page(sections, COUNTS, 65, interactive=interactive, view=view)


def test_page_is_self_contained():
    html = page(review=[row()])
    assert "<style>" in html
    assert "http://" not in html.split("<style>")[1].split("</style>")[0]
    assert "<script src=" not in html


def test_review_cards_carry_actions_when_interactive():
    html = page(review=[row()])
    assert 'data-job="1"' in html
    assert 'data-action="approved"' in html
    assert 'data-action="skipped"' in html


def test_static_page_says_it_is_read_only_and_how_to_act():
    html = page(review=[row()], interactive=False)
    assert "Read-only snapshot" in html
    assert "pilot serve" in html
    assert "127.0.0.1:8765" in html


def test_served_page_carries_no_read_only_banner():
    assert "Read-only snapshot" not in page(review=[row()], interactive=True)


def test_static_page_has_no_action_buttons_or_script():
    html = page(review=[row()], interactive=False)
    assert 'data-action="approved"' not in html
    assert "<script>" not in html
    assert "Open posting" in html


def test_pipeline_section_shows_status_and_note():
    html = page(pipeline=[row(id=2, status="applied", note="referral via Anil",
                              next_action_at="2099-01-01")])
    assert "referral via Anil" in html
    assert 'value="interviewing"' in html


def test_due_next_action_gets_a_nudge_badge():
    html = page(pipeline=[row(id=3, status="applied", next_action_at="2026-07-01")])
    assert "chip nudge" in html


def test_future_next_action_has_no_nudge_badge():
    html = page(pipeline=[row(id=4, status="applied", next_action_at="2099-01-01")])
    assert "chip nudge" not in html


def test_score_verdict_and_meta_render():
    html = page(review=[row()])
    assert "88" in html
    assert "Bengaluru" in html
    assert "greenhouse" in html
    assert "Strong fit" in html


def test_matches_and_gaps_render_as_chips():
    html = page(review=[row()])
    assert "Kafka at scale" in html
    assert "Go-first" in html


def test_new_badge_marks_todays_arrivals():
    assert "chip new" in page(review=[row(first_seen_at=render.today())])
    assert "chip new" not in page(review=[row(first_seen_at="2020-01-01")])


def test_page_includes_posting_links():
    assert 'href="https://example.com/1"' in page(review=[row()])


def test_counts_render_in_the_header():
    html = page()
    assert "12 to review" in html
    assert "2 need a nudge" in html


def test_empty_sections_say_so():
    html = page()
    assert "Nothing new to review" in html
    assert "No live applications yet" in html


def test_sections_are_identifiable_so_decided_cards_can_leave_the_queue():
    html = page(review=[row()], pipeline=[row(id=2, status="applied")])
    assert 'id="review"' in html
    assert 'id="pipeline"' in html


def test_undecided_cards_carry_no_state_node_so_the_script_removes_them():
    assert "chip state" not in page(review=[row()])
    assert "chip state" not in page(below=[row(id=9, score=40)])


def test_pipeline_cards_expose_the_state_node_the_script_updates():
    html = page(pipeline=[row(id=2, status="applied")])
    assert "chip state" in html


def test_nav_links_every_view_with_counts():
    html = page(review=[row()])
    for target in ("?view=all", "?view=review", "?view=approved",
                   "?view=applied", "?view=skipped", "?view=below"):
        assert target in html, target
    assert "approved (5)" in html
    assert "review (12)" in html


def test_nav_marks_the_current_view():
    assert 'class="nav-on"' in page(view="approved")


def test_pipeline_renders_before_review_in_the_default_view():
    html = page(review=[row(id=1)], pipeline=[row(id=2, status="applied")])
    assert html.index('id="pipeline"') < html.index('id="review"')


def test_a_filtered_view_drops_the_other_sections():
    html = page(review=[row(id=1)], pipeline=[row(id=2, status="applied")],
                view="approved")
    assert 'id="review"' not in html
    assert 'id="below"' not in html
    assert 'id="pipeline"' in html


def test_review_view_shows_only_the_queue():
    html = page(review=[row(id=1)], pipeline=[row(id=2, status="applied")],
                view="review")
    assert 'id="review"' in html
    assert 'id="pipeline"' not in html


def test_filtered_view_heading_names_the_status():
    assert "Approved" in page(pipeline=[row(status="approved")], view="approved")
    assert "Skipped" in page(pipeline=[row(status="skipped")], view="skipped")


def test_unknown_view_falls_back_to_all():
    html = page(review=[row(id=1)], pipeline=[row(id=2, status="applied")],
                view="nonsense")
    assert 'id="review"' in html
    assert 'id="pipeline"' in html


def test_static_page_uses_anchors_because_query_views_need_the_server():
    html = page(review=[row()], interactive=False)
    assert "?view=" not in html
    assert 'href="#review"' in html
    assert 'href="#pipeline"' in html


def test_below_threshold_section_is_labelled_and_counted():
    html = page(below=[row(id=9, score=40), row(id=10, score=30)])
    assert "below-threshold" in html
    assert "Below 65 (2)" in html


def test_page_escapes_html_in_untrusted_fields():
    html = page(review=[row(company="<script>alert(1)</script>")])
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_write_is_atomic(tmp_path):
    target = tmp_path / "index.html"
    render.write(target, "<p>hello</p>")
    assert target.read_text() == "<p>hello</p>"
    assert list(tmp_path.glob("*.tmp")) == []


def test_linkedin_jobs_get_their_own_section_with_ready_answers():
    from pilot import render as r
    row = {"id": 7, "title": "Staff Software Engineer", "company": "Rippling", "url": "https://x",
           "score": 84, "verdict": "", "matches": [], "gaps": [], "status": "new",
           "source": "linkedin", "location": "Bengaluru", "posted_at": "2026-11-20"}
    html = r.page({"review": [], "pipeline": [], "below": [], "linkedin": [row],
                   "linkedin_answers": [("Notice period", "30 days")]}, COUNTS, 65)
    assert "Apply yourself (1)" in html
    assert "<dt>Notice period</dt><dd>30 days</dd>" in html
    assert html.index("Apply yourself") < html.index("<h2>Review")


def test_no_linkedin_section_when_there_is_nothing_to_apply_to():
    from pilot import render as r
    html = r.page({"review": [], "pipeline": [], "below": [], "linkedin": []}, COUNTS, 65)
    assert "Apply yourself" not in html
