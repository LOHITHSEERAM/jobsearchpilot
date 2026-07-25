import pytest

from pilot.sources import browser


def test_budget_allows_up_to_the_limit():
    budget = browser.PageBudget(3)
    for _ in range(3):
        budget.spend()
    assert budget.remaining == 0


def test_budget_raises_past_the_limit():
    budget = browser.PageBudget(2)
    budget.spend()
    budget.spend()
    with pytest.raises(browser.BudgetExceeded):
        budget.spend()


def test_budget_reports_remaining():
    budget = browser.PageBudget(5)
    budget.spend()
    assert budget.remaining == 4


def test_human_delay_sleeps_within_the_configured_range(monkeypatch):
    slept = []
    monkeypatch.setattr(browser.time, "sleep", slept.append)
    for _ in range(50):
        browser.human_delay(2.0, 5.0)
    assert all(2.0 <= s <= 5.0 for s in slept)
    assert len(set(slept)) > 1
