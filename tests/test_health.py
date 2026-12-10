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


def run(date, seen, first_run="", error=""):
    return {"platform": "grailed", "date": date, "seen_in_search": str(seen), "still_active": "13000",
            "error": error, "first_run": first_run}


def test_tonights_false_alarm_is_gone():
    # 2026-12-10: the second collect of the day saw 1,800 against an average
    # pulled up by the first tops/bottoms run (10,861). No warning now.
    history = [run("2026-12-09", 2631, "hats jewelry womens_jewelry"),
               run("2026-12-10", 10861, "bottoms tops womens_bottoms womens_tops")]
    counts = {"seen_in_search": 1800, "still_active": 13519, "gone": 67}
    assert health_warnings("grailed", counts, history, "2026-12-10") == []


def test_first_runs_and_repeats_left_out_of_average():
    from run_all import normal_runs
    history = [run("2026-12-09", 2631),                         # very first run: out
               run("2026-12-10", 10861, "tops bottoms"),        # first run of a category: out
               run("2026-12-10", 1800),                         # same-day repeat: out
               run("2026-12-11", 3000), run("2026-12-12", 3200, error="boom"),  # error: out
               run("2026-12-13", 2800)]
    assert [r["date"] for r in normal_runs("grailed", history)] == ["2026-12-11", "2026-12-13"]


def test_low_day_still_warns_against_normal_runs():
    history = [run("2026-12-09", 2631, "hats"), run("2026-12-10", 10861, "tops"),
               run("2026-12-11", 3000), run("2026-12-12", 3000)]
    counts = {"seen_in_search": 1000, "still_active": 13000, "gone": 10}
    warnings = health_warnings("grailed", counts, history, "2026-12-13")
    assert len(warnings) == 1 and "recent average (3000)" in warnings[0]


def test_repeat_run_not_compared_but_zero_still_warns():
    history = [run("2026-12-09", 2631, "hats"), run("2026-12-11", 3000), run("2026-12-12", 3000)]
    small = {"seen_in_search": 200, "still_active": 13000, "gone": 5}
    assert health_warnings("grailed", small, history, "2026-12-12") == []
    zero = {"seen_in_search": 0, "still_active": 13000, "gone": 5}
    assert any("seen_in_search is 0" in w for w in health_warnings("grailed", zero, history, "2026-12-12"))
