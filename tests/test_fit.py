"""pilot/fit.py: choosing which bullets of the long master fit on two pages.

Page counts come from a fake here (pages grow with the number of bullets), so
these tests need no typst. test_pdf_contract.py runs the real thing.
"""

from datetime import date

import pytest

from pilot import fit, resume

SOURCE = '''#section("Professional Summary")
Engineer.

#section("Technical Skills")
*Languages:* Java

#section("Work Experience")

#job("Kotak", "Senior Software Engineer", "Sep 2026 - Present", "Bangalore")
- k1 outbox #kind("backend")
- k2 fencing #kind("backend", "platform")
- k3 keyset #kind("backend")

#job("Zeta", "Senior Software Engineer", "Aug 2024 - Aug 2026", "Hyderabad")
- z mentoring
#project("Health Aggregation", "SLI pipeline")
- h1 scatter-gather #kind("backend", "platform")
- h2 breakers #kind("platform")
#project("NEO", "agent platform")
- n1 engine #kind("ai", "platform")
- n2 routing #kind("ai")
- n3 guardrails #kind("ai")
- n4 evals #kind("ai")
- n5 durability #kind("ai", "backend")

#job("TCS", "Backend Engineer", "Jul 2019 - Jul 2022", "Hyderabad")
- t1 monolith #kind("backend")
- t2 search #kind("backend")
- t3 aem

#section("Education")
B.E.
'''


@pytest.fixture
def doc():
    return resume.parse(SOURCE)


def ids(doc, *prefixes):
    """Bullet ids by the word each test bullet starts with (k1, h2, n5...)."""
    by_word = {b["text"].split()[0]: b["id"] for b in resume.bullets(doc)}
    return [by_word[p] for p in prefixes]


def kinds_of(doc):
    return {b["id"]: b["kinds"] for b in resume.bullets(doc)}


# --- mix ----------------------------------------------------------------------------

def test_mix_keeps_the_focus_share_in_every_prefix(doc):
    rank = fit.default_rank(doc)
    kinds = kinds_of(doc)
    mixed = fit.mix(rank, kinds, "ai", 0.55)
    for n in range(1, 11):
        focus = sum("ai" in kinds[i] for i in mixed[:n])
        assert abs(focus - 0.55 * n) <= 1, (n, focus)


def test_mix_preserves_order_within_focus_and_within_the_rest(doc):
    rank = fit.default_rank(doc)
    kinds = kinds_of(doc)
    mixed = fit.mix(rank, kinds, "ai", 0.55)
    assert sorted(mixed) == sorted(rank)
    ai = [i for i in rank if "ai" in kinds[i]]
    rest = [i for i in rank if "ai" not in kinds[i]]
    assert [i for i in mixed if i in ai] == ai
    assert [i for i in mixed if i in rest] == rest


def test_mix_leads_with_the_focus(doc):
    mixed = fit.mix(fit.default_rank(doc), kinds_of(doc), "ai", 0.55)
    assert "ai" in kinds_of(doc)[mixed[0]]


def test_mix_without_a_focus_changes_nothing(doc):
    rank = fit.default_rank(doc)
    assert fit.mix(rank, kinds_of(doc), None, None) == rank


def test_when_one_side_runs_out_the_other_fills_the_rest():
    kinds = {1: ("ai",), 2: (), 3: (), 4: (), 5: ()}
    assert fit.mix([1, 2, 3, 4, 5], kinds, "ai", 0.9) == [1, 2, 3, 4, 5]


# --- ranking and choosing --------------------------------------------------------------

def test_a_model_order_comes_first_and_unknown_ids_are_ignored(doc):
    n4, k3 = ids(doc, "n4", "k3")
    rank = fit.ranking(doc, [n4, 999, k3, n4])
    assert rank[:2] == [n4, k3]
    assert sorted(rank) == sorted(b["id"] for b in resume.bullets(doc))


def test_an_ai_ranking_still_carries_backend_work(doc):
    """The user's rule: an AI role leads with AI work but is not ONLY AI work."""
    ai_first = ids(doc, "n1", "n2", "n3", "n4", "n5")
    rank = fit.ranking(doc, ai_first, focus="ai", share=0.55)
    top = rank[:6]
    kinds = kinds_of(doc)
    assert sum("ai" in kinds[i] for i in top) in (3, 4)
    assert any("backend" in kinds[i] and "ai" not in kinds[i] for i in top)


def test_every_employer_keeps_its_floor(doc):
    rank = fit.ranking(doc, ids(doc, "n1", "n2", "n3"))
    keep = fit.choose(doc, rank, 3)
    for job in doc["jobs"]:
        job_ids = [b["id"] for b in job["bullets"]] + \
                  [b["id"] for p in job["projects"] for b in p["bullets"]]
        assert len(keep & set(job_ids)) >= min(fit.FLOOR, len(job_ids)), job["company"]


def test_a_kept_sibling_brings_its_project_lead(doc):
    n4, n1 = ids(doc, "n4", "n1")
    keep = fit.choose(doc, [n4], 1, floor=0)
    assert keep == {n4, n1}


SUMMED = SOURCE.replace('- k1 outbox #kind("backend")',
                        '- k0 sums up #kind("backend", "summary")\n- k1 outbox #kind("backend")')


LATER = date(2030, 1, 1)          # every job in SOURCE is long past any cap by then
SOON = date(2026, 12, 1)          # Kotak "Sep 2026 - Present" is three months old


def test_a_summary_bullet_leaves_once_three_of_its_job_are_on_the_page():
    """Akamai, 2026-12-01: the Kotak summary line printed beside five of the
    six stories it sums up."""
    doc = resume.parse(SUMMED)
    k0, k1, k2, k3 = ids(doc, "k0", "k1", "k2", "k3")
    assert k0 not in fit.choose(doc, [k0, k1, k2, k3], 4, floor=0, today=LATER)
    assert k0 in fit.choose(doc, [k0, k1, k2], 3, floor=0, today=LATER)


def test_tenure_is_counted_in_whole_months_to_today():
    job = {"header": '#job("Kotak", "SSE", "Sep 2026 - Present", "Bangalore")'}
    assert fit.tenure_months(job, SOON) == 3
    assert fit.tenure_months({"header": '#job("Zeta", "SSE", "Aug 2024 - Aug 2026", "H")'}) == 24
    assert fit.tenure_months({"header": '#job("X", "SSE", "sometime", "H")'}) is None


def test_a_job_held_a_few_months_prints_at_most_three_bullets():
    """"Dont add too many points to Kotak. i have just three months. max two
    or three only for every resume" (2026-12-01)."""
    doc = resume.parse(SUMMED)
    kotak = doc["jobs"][0]
    assert fit.job_cap(kotak, SOON) == 3
    assert fit.job_cap(kotak, date(2027, 5, 1)) == 4
    assert fit.job_cap(kotak, LATER) is None
    k0, k1, k2, k3 = ids(doc, "k0", "k1", "k2", "k3")
    rank = fit.ranking(doc, [k1, k2, k3, k0])
    kept = fit.choose(doc, rank, len(rank), today=SOON)
    assert kept & {k0, k1, k2, k3} == {k1, k2, k3}


def test_a_capped_job_keeps_its_summary_when_it_is_ranked_first():
    doc = resume.parse(SUMMED)
    k0, k1, k2, k3 = ids(doc, "k0", "k1", "k2", "k3")
    kept = fit.choose(doc, fit.ranking(doc, [k0, k1, k2, k3]), 20, today=SOON)
    assert kept & {k0, k1, k2, k3} == {k0, k1, k2}


def test_a_cap_never_leaves_a_sibling_without_its_lead(doc):
    h2, h1 = ids(doc, "h2", "h1")
    zeta = doc["jobs"][1]
    position = {i: n for n, i in enumerate([h2, h1])}
    kept = fit._capped(zeta, {h2, h1}, 1, position)
    assert kept == {h1}              # room for one: the lead, never h2 without a name
    assert fit._capped(zeta, {h2, h1}, 2, position) == {h1, h2}


def test_no_project_takes_more_than_its_share_of_the_page(monkeypatch, doc):
    """2026-12-01: an AI cut gave all ten AI slots to NEO and dropped FlowSense."""
    monkeypatch.setattr(fit, "MAX_PER_PROJECT", 3)
    n1, n2, n3, n4, n5 = ids(doc, "n1", "n2", "n3", "n4", "n5")
    kept = fit.choose(doc, fit.ranking(doc, [n5, n4, n3, n2, n1]), 20)
    assert kept & {n1, n2, n3, n4, n5} == {n1, n5, n4}     # the lead + the best two


def test_capped_out_bullets_rank_last_so_they_never_take_a_place_in_the_mix(monkeypatch, doc):
    monkeypatch.setattr(fit, "MAX_PER_PROJECT", 3)
    n1, n2, n3, n4, n5 = ids(doc, "n1", "n2", "n3", "n4", "n5")
    assert fit.ranking(doc, [n1, n2, n3, n4, n5])[-2:] == [n4, n5]
    mixed = fit.ranking(doc, [n1, n2, n3, n4, n5], focus="ai", share=0.9)
    assert mixed[:3] == [n1, n2, n3]      # the AI places go to bullets that can print


def test_a_capped_job_ranks_its_extra_bullets_last():
    doc = resume.parse(SUMMED)
    k0, k1, k2, k3 = ids(doc, "k0", "k1", "k2", "k3")
    assert fit.ranking(doc, [k1, k2, k3, k0], today=SOON)[-1] == k0
    assert fit.ranking(doc, [k1, k2, k3, k0], today=LATER)[3] == k0


def test_the_page_stops_at_the_bullet_budget_even_with_room_left(doc):
    text, keep = fit.cut(doc, count=pages_by_bullets(50), max_bullets=8)
    assert len(keep) == 8
    assert sum(line.startswith("- ") for line in text.splitlines()) == 8


def test_project_order_puts_the_focus_richest_project_first(doc):
    names = {p["id"]: p["name"] for p in resume.projects(doc)}
    assert [names[i] for i in fit.project_order(doc, "ai")] == ["NEO", "Health Aggregation"]
    assert [names[i] for i in fit.project_order(doc, "platform")] == [
        "Health Aggregation", "NEO"]


# --- cutting to the page budget ----------------------------------------------------------

def pages_by_bullets(per_page):
    """A fake typst: pages = ceil(bullets / per_page)."""
    def count(text):
        bullets = sum(1 for line in text.splitlines() if line.startswith("- "))
        return -(-bullets // per_page)
    return count


def test_cut_keeps_the_most_bullets_that_fit(doc):
    text, keep = fit.cut(doc, count=pages_by_bullets(4), max_pages=2)
    assert len(keep) == 8
    assert pages_by_bullets(4)(text) == 2


def test_cut_keeps_everything_when_it_already_fits(doc):
    text, keep = fit.cut(doc, count=pages_by_bullets(50))
    assert len(keep) == len(resume.bullets(doc))


def test_cut_sends_nothing_shorter_when_typst_is_missing(doc):
    text, keep = fit.cut(doc, count=lambda text: None)
    assert len(keep) == len(resume.bullets(doc))


def test_cut_text_is_set_with_keep_whole(doc):
    text, _ = fit.cut(doc, count=pages_by_bullets(50))
    assert "#box[h1 scatter-gather]" in text or "#box[scatter-gather]" in text


def test_an_ai_cut_keeps_backend_and_every_employer(doc):
    text, keep = fit.cut(doc, ids(doc, "n1", "n2", "n3", "n4", "n5"),
                         count=pages_by_bullets(5), max_pages=2, focus="ai", share=0.55)
    kinds = kinds_of(doc)
    assert any("ai" in kinds[i] for i in keep)
    assert any("backend" in kinds[i] and "ai" not in kinds[i] for i in keep)
    for company in ("Kotak", "Zeta", "TCS"):
        assert f'#job("{company}"' in text
