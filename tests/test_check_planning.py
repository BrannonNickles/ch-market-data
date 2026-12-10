"""
Tests for deciding which gone listings get a sold/removed check, and for the
full run order (relists before checks). No internet needed.
"""

import pytest

import config
import run_all
import storage


@pytest.fixture(autouse=True)
def temp_data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))


def gone(listing_id, category="jewelry", price=500.0, gone_at="2026-12-10", **extra):
    row = {col: "" for col in storage.LISTING_COLUMNS}
    row.update({"platform": "grailed", "listing_id": str(listing_id), "category": category,
                "last_price": price, "status": "gone", "gone_at": gone_at, "seller_id": "1",
                "title": f"item {listing_id}", "listed_at": "2026-12-01", "first_seen": "2026-12-01"})
    row.update(extra)
    return row


def as_dict(rows):
    return {("grailed", r["listing_id"]): r for r in rows}


# --- plan_checks ---

def test_jewelry_always_checked():
    listings = as_dict([gone(i) for i in range(200)])
    storage.plan_checks(listings, "grailed")
    assert all(r["check_plan"] == "check" for r in listings.values())


def test_under_100_dollars_skipped():
    listings = as_dict([gone(1, price=99.0), gone(2, price=100.0)])
    skipped = storage.plan_checks(listings, "grailed")
    assert listings[("grailed", "1")]["check_plan"] == "skip_price"
    assert listings[("grailed", "2")]["check_plan"] == "check"
    assert skipped == {"skipped_price": 1, "skipped_sample": 0}


def test_clothing_sample_is_about_25_percent():
    listings = as_dict([gone(i, category="tops") for i in range(100000, 110000)])
    storage.plan_checks(listings, "grailed")
    share = sum(r["check_plan"] == "check" for r in listings.values()) / len(listings)
    assert 0.23 < share < 0.27
    assert all(r["check_sample_rate"] == 0.25 for r in listings.values())


def test_sample_is_repeatable():
    assert all(storage.in_sample("grailed", str(i), 0.25) == storage.in_sample("grailed", str(i), 0.25)
               for i in range(1000))


def test_plan_is_decided_once():
    listings = as_dict([gone(1, category="tops", check_plan="skip_sample")])
    storage.plan_checks(listings, "grailed")
    assert listings[("grailed", "1")]["check_plan"] == "skip_sample"


def test_skipped_listings_are_never_queued():
    listings = as_dict([gone(1, check_plan="skip_price"), gone(2, check_plan="skip_sample"),
                        gone(3, check_plan="check"), gone(4, check_plan="")])  # blank = older row: still checked
    ids, backlog = storage.check_queue(listings, "grailed", 10)
    assert sorted(ids) == ["3", "4"]


def test_queue_newest_first_and_capped():
    listings = as_dict([gone(1, gone_at="2026-12-08"), gone(2, gone_at="2026-12-10"), gone(3, gone_at="2026-12-09")])
    ids, backlog = storage.check_queue(listings, "grailed", 2)
    assert ids == ["2", "3"] and backlog == 1


# --- the whole run, with a fake Grailed ---

class FakeModule:
    """Stands in for collectors.grailed: three tracked listings vanish today."""

    def __init__(self):
        self.checked = []

    def make_client(self):
        class C:
            request_count = 0
        return C()

    def collect(self, known, active, client=None):
        new_repost = {col: "" for col in ("url", "size", "condition", "photo_url")}
        new_repost.update({"platform": "grailed", "listing_id": "400", "title": "Chrome Hearts Cross Ring",
                           "category": "jewelry", "seller_id": "7", "last_price": 500.0, "first_price": 500.0,
                           "price_drops": 0, "status": "active", "listed_at": "2026-12-10"})
        return {"rows": [new_repost], "updates": {}, "gone_ids": ["100", "200", "300"],
                "raw": {}, "counts": {"seen_in_search": 1, "new": 1, "still_active": 1, "gone": 3, "capped": ""}}

    def check(self, ids, client=None):
        self.checked += list(ids)
        return {"checks": {i: {"status": "sold", "sold_price": 400.0, "sold_at": "2026-12-10",
                               "sold_shipping_price": 15.0} for i in ids}, "raw": {}}


def tracked(listing_id, **extra):
    row = {col: "" for col in storage.LISTING_COLUMNS}
    row.update({"platform": "grailed", "listing_id": listing_id, "category": "jewelry", "seller_id": "1",
                "title": f"item {listing_id}", "last_price": 500.0, "first_price": 500.0, "price_drops": 0,
                "status": "active", "listed_at": "2026-12-01", "first_seen": "2026-12-01", "check_attempts": 0})
    row.update(extra)
    return row


def test_relists_are_flagged_before_checks_and_cost_no_request():
    listings = as_dict([
        tracked("100"),                                                     # ordinary: gets checked
        tracked("200", last_price=50.0, first_price=50.0),                 # under $100: skipped
        tracked("300", seller_id="7", title="Chrome Hearts Cross Ring"),   # reposted as 400 today
    ])
    fake = FakeModule()
    counts, _ = run_all.run_platform("grailed", fake, listings, "2026-12-10")
    assert fake.checked == ["100"]
    assert listings[("grailed", "300")]["status"] == "relisted"
    assert listings[("grailed", "200")]["check_plan"] == "skip_price"
    assert listings[("grailed", "100")]["status"] == "sold"
    assert counts["checked"] == 1 and counts["skipped_price"] == 1 and counts["relisted"] == 1
    assert counts["first_run"] == ""  # jewelry was already tracked


def test_new_category_recorded_as_first_run():
    listings = as_dict([tracked("100", category="hats")])  # only hats tracked; today brings jewelry
    counts, _ = run_all.run_platform("grailed", FakeModule(), listings, "2026-12-10")
    assert counts["first_run"] == "jewelry"


# --- storage size warning ---

def test_size_warning_at_40_mb():
    assert run_all.size_warnings(12.0) == []
    assert "Storage upkeep" in run_all.size_warnings(40.5)[0]
