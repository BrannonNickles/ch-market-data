"""Tests for turning a Grailed listing into our data format. No internet needed."""

import json
from pathlib import Path

from collectors.grailed import price_history_summary, to_row, us_shipping

HIT = json.loads((Path(__file__).parent / "fixtures" / "grailed_hit.json").read_text())


def test_to_row_maps_real_listing():
    row = to_row(HIT, "jewelry")
    assert row["platform"] == "grailed"
    assert row["listing_id"] == "114800566"
    assert row["url"] == "https://www.grailed.com/listings/114800566"
    assert row["title"] == "Chrome Hearts Small Scroll Label Silver Ring"
    assert row["category"] == "jewelry"
    assert row["condition"] == "gently_used"
    assert row["seller_id"] == "999001"
    assert row["last_price"] == 1040.0
    assert row["first_price"] == 1040.0  # no earlier prices on this listing
    assert row["price_drops"] == 0
    assert row["status"] == "active"
    assert row["listed_at"] == "2026-12-09"
    assert row["photo_url"].startswith("https://media-assets.grailed.com/")
    assert row["shipping"] == 15.0  # US shipping from the real listing


def test_us_shipping():
    assert us_shipping({"shipping": {"us": {"amount": 18.99, "enabled": True}}}) == 18.99
    assert us_shipping({"shipping": {"us": {"amount": 0, "enabled": True}}}) == 0.0  # free shipping
    assert us_shipping({"shipping": {"us": {"amount": 20, "enabled": False}}}) is None  # no US shipping
    assert us_shipping({}) is None


def test_price_history_from_grailed_list():
    # Real example seen on Grailed: price_drops [10000, 3999], current price 3999.
    assert price_history_summary([10000, 3999], 3999) == (10000, 1)


def test_price_history_counts_only_decreases():
    assert price_history_summary([500, 450, 480], 400) == (500, 2)  # 500→450 down, 450→480 up, 480→400 down


def test_price_history_empty():
    assert price_history_summary([], 640) == (640, 0)
    assert price_history_summary(None, 640) == (640, 0)
