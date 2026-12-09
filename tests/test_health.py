"""Tests for the 'this run looks wrong' warnings. No internet needed."""

from run_all import health_warnings


def past_runs(values):
    return [{"platform": "grailed", "seen_in_search": str(v), "still_active": str(v * 10), "error": ""} for v in values]


def test_normal_run_no_warning():
    counts = {"seen_in_search": 100, "still_active": 1000, "gone": 20}
    assert health_warnings("grailed", counts, past_runs([100, 110, 90])) == []


def test_zero_listings_warns_even_on_first_run():
    warnings = health_warnings("grailed", {"seen_in_search": 0, "still_active": 0, "gone": 0}, [])
    assert len(warnings) == 2


def test_far_below_average_warns():
    counts = {"seen_in_search": 30, "still_active": 1000, "gone": 10}
    warnings = health_warnings("grailed", counts, past_runs([100, 100, 100]))
    assert len(warnings) == 1 and "seen_in_search is 30" in warnings[0]


def test_mass_disappearance_warns():
    counts = {"seen_in_search": 100, "still_active": 100, "gone": 900}
    warnings = health_warnings("grailed", counts, [])
    assert any("disappeared" in w for w in warnings)


def test_page_limit_warns():
    counts = {"seen_in_search": 3000, "still_active": 3000, "gone": 0, "capped": "jewelry"}
    warnings = health_warnings("grailed", counts, [])
    assert any("page limit for jewelry" in w for w in warnings)


def test_most_checks_failing_warns():
    counts = {"seen_in_search": 100, "still_active": 1000, "gone": 10, "checked": 10, "check_failed": 8}
    assert any("checks failed" in w for w in health_warnings("grailed", counts, []))


def test_check_backlog_warns():
    counts = {"seen_in_search": 100, "still_active": 1000, "gone": 10, "check_backlog": 40}
    assert any("waiting for a sold/removed check" in w for w in health_warnings("grailed", counts, []))
