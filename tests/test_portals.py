"""Applying on Naukri and Instahyre: reading the page, limits, eligibility."""
import pytest

from pilot import apply, db, portals

from tests.test_apply import FACTS_P, POLICY, add


@pytest.mark.parametrize("labels,url,signed_in,body,state", [
    (["Quick apply"], "https://www.naukri.com/job-listings-x-1", None, "", "open"),
    (["Apply now"], "https://www.instahyre.com/job-1-x/", True, "", "open"),
    (["Apply now"], "https://www.instahyre.com/job-1-x/", False, "", "login"),
    (["Applied"], "https://www.naukri.com/job-listings-x-1", None, "", "applied"),
    (["Application sent!"], "https://www.instahyre.com/job-1-x/", True, "", "applied"),
    (["Applied jobs 29", "Apply now"], "https://www.instahyre.com/job-1-x/", True, "", "open"),
    (["Apply on company site"], "https://www.naukri.com/job-listings-x-1", None, "", "external"),
    (["Login to apply"], "https://www.naukri.com/job-listings-x-1", None, "", "login"),
    ([], "https://www.naukri.com/nlogin/login?URL=x", None, "", "login"),
    (["Apply"], "https://www.naukri.com/job-listings-x-1", None,
     "This job is no longer available", "closed"),
    (["Applied"], "https://www.naukri.com/job-listings-x-1", None,
     "This job is no longer available", "applied"),
    ([""], "https://www.naukri.com/job-listings-x-1", None, "", "unknown"),
])
def test_portal_state(labels, url, signed_in, body, state):
    assert portals.portal_state(labels, url, signed_in, body) == state


def test_a_dialog_with_recruiter_questions_is_told_apart_from_other_dialogs():
    assert portals.dialog_kind([]) == "none"
    assert portals.dialog_kind(["What is your notice period?"]) == "questions"
    assert portals.dialog_kind(["Please answer a few questions from the recruiter"]) == "questions"
    assert portals.dialog_kind(["Download our app"]) == "other"


def test_daily_limit_reads_a_number_a_per_portal_map_or_the_default():
    assert portals.daily_limit({}, "naukri") == portals.DEFAULT_DAILY_LIMIT
    assert portals.daily_limit({"portal_daily_limit": 5}, "naukri") == 5
    assert portals.daily_limit({"portal_daily_limit": {"naukri": 3}}, "naukri") == 3
    assert portals.daily_limit({"portal_daily_limit": {"naukri": 3}}, "instahyre") == \
        portals.DEFAULT_DAILY_LIMIT


@pytest.fixture
def conn():
    connection = db.connect(":memory:")
    apply.ensure_schema(connection)
    return connection


def _applied(conn, job_id, status="confirmed", clicked=1, mode="live"):
    conn.execute("INSERT INTO applications (job_id, mode, status, plan, problems, clicked_submit,"
                 " created_at, updated_at) VALUES (?, ?, ?, '{}', '[]', ?, ?, ?)",
                 (job_id, mode, status, clicked, db.now(), db.now()))
    conn.commit()


def test_naukri_is_applyable_and_instahyre_and_linkedin_are_not(conn):
    naukri_job = add(conn, "Expressrcm", "Senior Software Engineer", source="naukri")
    add(conn, "Cognite", "Senior Software Engineer - AI Platform", source="instahyre")
    add(conn, "Rippling", "Staff Software Engineer", source="linkedin")
    take, skipped = apply.eligible(conn, FACTS_P)
    assert {j["id"] for j in take} == {naukri_job}
    assert any(j["company"] == "Cognite" and "Instahyre" in why for j, why in skipped)
    assert any(j["company"] == "Rippling" and "LinkedIn" in why for j, why in skipped)


def test_applied_today_counts_only_sent_live_applications_on_that_portal(conn):
    sent = add(conn, "A", "Senior Software Engineer", source="naukri")
    unsent = add(conn, "B", "Senior Software Engineer", source="naukri")
    dry = add(conn, "C", "Senior Software Engineer", source="naukri")
    other = add(conn, "D", "Senior Software Engineer", source="instahyre")
    _applied(conn, sent)
    _applied(conn, unsent, status="questions")
    _applied(conn, dry, status="ready", clicked=0, mode="dry")
    _applied(conn, other)
    assert portals.applied_today(conn, "naukri") == 1
    assert portals.applied_today(conn, "instahyre") == 1


def test_a_questionnaire_left_unanswered_may_be_tried_again(conn):
    job = add(conn, "A", "Senior Software Engineer", source="naukri")
    _applied(conn, job, status="questions")
    assert [j["id"] for j in apply.eligible(conn, FACTS_P)[0]] == [job]


def test_the_portal_limit_holds_back_the_rest(conn):
    jobs = [add(conn, f"Co{i}", "Senior Software Engineer", source="naukri") for i in range(4)]
    _applied(conn, jobs[0])
    rows = [dict(conn.execute("SELECT * FROM jobs WHERE id = ?", (i,)).fetchone()) for i in jobs[1:]]
    attemptable = [(row, portals.Naukri(row)) for row in rows]
    skipped = []
    kept = apply._within_portal_limits(conn, {**POLICY, "portal_daily_limit": 2}, attemptable, skipped)
    assert [row["id"] for row, _ in kept] == [jobs[1]]
    assert len(skipped) == 2 and "limit of 2 a day" in skipped[0][1]


def test_the_greeting_is_not_a_question_and_only_new_questions_count():
    bots = ["Hi Sai, thank you for showing interest. Kindly answer all the recruiter's questions.",
            "How many years of experience do you have in Fullstack Development?"]
    assert portals.current_question(bots) == (1, bots[1])
    assert portals.current_question(bots, 1) is None                  # already answered
    assert portals.current_question(bots[:1]) is None                 # greeting alone
    # A resumed questionnaire opens on a question, with no greeting before it.
    assert portals.current_question(["How many years of experience do you have in AI?"]) == \
        (0, "How many years of experience do you have in AI?")
    bots.append("What is your notice period?")
    assert portals.current_question(bots, 1) == (2, "What is your notice period?")


def test_a_chatbot_question_becomes_a_required_planner_field():
    text = portals.chat_field("What is your current CTC?", {"text": True}, 1)
    assert text == {"key": "chat1", "label": "What is your current CTC?", "kind": "text",
                    "options": [], "required": True}
    radio = portals.chat_field("Notice period?", {"radios": ["Immediate", "1 month"]}, 2)
    assert radio["kind"] == "radio" and radio["options"] == ["Immediate", "1 month"]
    multi = portals.chat_field("Which of these?", {"checks": ["Java", "Go"]}, 3)
    assert multi["kind"] == "checkbox"


def test_chatbot_questions_are_answered_from_the_facts_or_not_at_all():
    from pilot import forms
    from tests.test_forms import FACTS, JOB
    notice = portals.chat_field("What is your notice period?",
                                {"radios": ["Immediate", "15 days", "1 month", "3 months"]}, 1)
    assert forms.plan([notice], FACTS, JOB)["fills"][0]["value"] == "1 month"
    unknown = portals.chat_field("Do you hold a valid passport for travel to Mars?",
                                 {"radios": ["Yes", "No"]}, 2)
    assert not forms.plan([unknown], FACTS, JOB)["fills"]


# --- Naukri's "Similar opportunities" page after a successful click ----------

POSTING = "https://www.naukri.com/job-listings-sr-software-engineer-motorola-051126934185"


class SimilarJobsPage:
    """Where Naukri left the pilot after Motorola's click on 2026-12-01: a page
    of similar jobs and no confirmation. Opening the posting again shows the
    button as it now stands."""

    def __init__(self, button_after):
        self.url = "https://www.naukri.com/myapply/saveApply?strJobsarr=%5B051126934185%5D"
        self.button_after = button_after
        self.opened = []

    def wait_for_timeout(self, ms):
        pass

    def goto(self, url, **kw):
        self.opened.append(url)
        self.url = url

    def evaluate(self, script):
        if script == portals.LABELS_JS:
            return [self.button_after] if self.opened else []
        if script == portals.CHAT_JS:
            return None
        return ""


def test_naukri_confirms_by_reopening_the_posting_after_it_moves_on():
    page = SimilarJobsPage("Applied")
    assert portals.Naukri({"url": POSTING}).wait_outcome(page) == "confirmed"
    assert page.opened == [POSTING]


def test_naukri_stays_unknown_when_the_reopened_posting_is_not_applied():
    # The fake page has no locator(): any second click would raise here.
    assert portals.Naukri({"url": POSTING}).wait_outcome(SimilarJobsPage("Apply")) == "unknown"
