"""
Tests for the sold/removed check on gone listings. No internet needed:
the real sold listing (saved in fixtures/) and fake Grailed responses stand in.
"""

import json
from pathlib import Path

import pytest

import config
from collectors import grailed
from collectors.grailed import CHECK_FIELDS, GrailedClient, classify_listing

SOLD = json.loads((Path(__file__).parent / "fixtures" / "grailed_listing_sold.json").read_text())


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(config, "DELAY_SECONDS", 0)


# --- classify_listing: what happened to the listing? ---

def test_real_sold_listing():
    # Brannon's example: asked $1,139, sold for $880 plus $75 shipping on 2025-06-30.
    assert classify_listing("ok", SOLD) == {
        "status": "sold", "sold_price": 880.0, "sold_at": "2025-06-30", "sold_shipping_price": 75.0,
    }


def test_refunded_sale_is_not_a_sale():
    assert classify_listing("ok", {**SOLD, "deleted_via_refund": True})["status"] == "removed"


@pytest.mark.parametrize("flag", ["deleted", "expired", "hidden"])
def test_unsold_and_taken_down_is_removed(flag):
    assert classify_listing("ok", {**SOLD, "sold": False, flag: True}) == {"status": "removed"}


def test_grailed_repost_link_means_relisted():
    assert classify_listing("ok", {**SOLD, "sold": False, "reposts": [123]}) == {"status": "relisted"}
    assert classify_listing("ok", {**SOLD, "sold": False, "last_relist_path": "/listings/123"}) == {"status": "relisted"}


def test_not_found_is_removed():
    assert classify_listing("not_found", None) == {"status": "removed"}


def test_failed_check_returns_none():
    assert classify_listing("failed", "HTTP 403") is None


# --- fetch_listing: talking to Grailed ---

class FakeResponse:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.text = body if isinstance(body, str) else json.dumps(body)

    def json(self):
        return json.loads(self.text)


class FakeSession:
    def __init__(self, response):
        self.response, self.headers = response, {}

    def get(self, url, timeout):
        return self.response


def test_fetch_keeps_only_market_fields():
    # The real response also has buyer and payment details; they must never be kept.
    full = {**SOLD, "buyer_id": 999, "payment_status": "disbursed", "payment_destination": "x", "shipping_label": {}}
    client = GrailedClient(session=FakeSession(FakeResponse(200, {"data": full})))
    result, data = client.fetch_listing("79861580")
    assert result == "ok"
    assert set(data) == set(CHECK_FIELDS)
    assert "buyer_id" not in data and "payment_status" not in data


def test_fetch_404_is_not_found():
    client = GrailedClient(session=FakeSession(FakeResponse(404, {"error": {"message": "Listing not found"}})))
    assert client.fetch_listing("1") == ("not_found", None)


def test_fetch_bot_check_is_a_failure_not_removed():
    client = GrailedClient(session=FakeSession(FakeResponse(403, "<title>Just a moment...</title>")))
    assert client.fetch_listing("1") == ("failed", "HTTP 403")


# --- collect step 3: which gone listings get checked ---

class FakeClient:
    """Pretends to be Grailed: no new listings in search, a set of tracked ones vanished."""

    def __init__(self, vanished):
        self.vanished, self.fetched, self.request_count = set(vanished), [], 0

    def search_page(self, category_filter, page, before_ts=None):
        return {"hits": [], "nbPages": 0}

    def lookup(self, ids):
        return {i: (None if i in self.vanished else {"price": 100}) for i in ids}

    def fetch_listing(self, listing_id):
        self.fetched.append(listing_id)
        return "ok", {**SOLD, "id": int(listing_id)}


def test_newly_gone_checked_first_then_backlog(monkeypatch):
    monkeypatch.setattr(config, "MAX_SOLD_CHECKS_PER_RUN", 3)
    client = FakeClient(vanished={"10", "11"})
    result = grailed.collect(known_ids=["10", "11", "12"], active_ids=["10", "11", "12"],
                             unchecked_gone_ids=["5", "6"], client=client)
    assert client.fetched == ["10", "11", "5"]  # today's gone first, then the oldest waiting; cap of 3
    assert result["counts"]["sold"] == 3
    assert result["counts"]["check_backlog"] == 1  # "6" waits for the next run
    assert "buyer_id" not in json.dumps(result["raw"]["checks"])
