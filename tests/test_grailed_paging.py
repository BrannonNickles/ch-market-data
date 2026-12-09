"""
Tests for reading past Grailed's 1,000-result limit, using a fake Grailed
that behaves like the real search (newest first, max 10 pages per query).
No internet needed.
"""

import pytest

import config
from collectors.grailed import fetch_new_for_category


class FakeGrailed:
    def __init__(self, n_listings):
        # Listing i was posted at time 1000 + i (higher = newer). One per second.
        self.listings = [{"id": i, "created_at_i": 1000 + i, "price": 100, "title": f"ring {i}"}
                         for i in range(n_listings)]
        self.calls = 0

    def search_page(self, category_filter, page, before_ts=None):
        self.calls += 1
        matches = [h for h in self.listings if before_ts is None or h["created_at_i"] < before_ts]
        matches.sort(key=lambda h: -h["created_at_i"])
        nb_pages = min(10, -(-len(matches) // 100))  # Grailed caps at 10 pages
        return {"hits": matches[page * 100:(page + 1) * 100] if page < 10 else [], "nbPages": nb_pages}


def run(fake, known_ids=()):
    rows = {}
    reached = fetch_new_for_category(fake, "jewelry", "x", {str(i) for i in known_ids}, rows, [])
    return rows, reached


def test_small_feed_reads_everything():
    rows, reached = run(FakeGrailed(250))
    assert len(rows) == 250 and reached


def test_gets_past_1000_with_time_windows():
    # 2,500 new listings: more than one query can return.
    rows, reached = run(FakeGrailed(2500))
    assert len(rows) == 2500 and reached


def test_stops_at_known_listings():
    fake = FakeGrailed(5000)
    known = range(0, 4850)  # only the newest 150 are new
    rows, reached = run(fake, known)
    assert reached
    assert fake.calls == 3  # page 1 all new, page 2 half new, page 3 none new -> stop
    assert {str(i) for i in range(4850, 5000)} <= set(rows)


def test_page_limit_reports_capped(monkeypatch):
    monkeypatch.setattr(config, "MAX_PAGES_PER_CATEGORY", 12)
    fake = FakeGrailed(5000)
    rows, reached = run(fake)
    assert not reached
    assert fake.calls == 12


def test_many_listings_in_same_second_does_not_loop_forever():
    fake = FakeGrailed(0)
    fake.listings = [{"id": i, "created_at_i": 5000, "price": 100, "title": "x"} for i in range(1500)]
    rows, reached = run(fake)
    assert fake.calls <= config.MAX_PAGES_PER_CATEGORY
