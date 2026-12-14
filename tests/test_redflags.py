"""Tests for the red-flag check (redflags.py). Fake Grailed and Claude: no internet, no cost."""

import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

import anthropic

import config
import offer_targets as ot
import redflags
from collectors import grailed

# conftest.py swaps add_red_flags for a do-nothing stand-in in every test;
# this keeps the real one (taken when this file is loaded, before any test runs).
REAL_ADD_RED_FLAGS = redflags.add_red_flags

ROW = {"name": "Paper Chain Necklace 20\"", "short_name": "Paper Chain", "typical": 2400.0, "notes": "20 inch only"}
LISTING = {"listing_id": "900000001", "url": "https://www.grailed.com/listings/900000001",
           "title": "Chrome Hearts paper chain 20 inch", "price": 900.0, "shipping": 15.0, "size": "one size"}

# Shaped like Grailed's listing API answer (2026-12-14), with made-up values.
GRAILED_RECORD = {
    "id": 900000001, "title": "Chrome Hearts paper chain 20 inch",
    "description": "New never worn. Copy of real one, best quality",
    "condition": "is_new", "true_created_at": "2026-12-14T02:00:12Z", "created_at": "2026-12-14T09:31:19Z",
    "was_digitally_authenticated": True,
    "photos": [{"url": f"https://media-assets.grailed.com/p{i}", "id": i} for i in range(10)],
    "seller": {"id": 999001, "username": "seller_name_here", "avatar_url": "https://x/avatar.jpg",
               "created_at": "2025-02-16T08:08:21Z", "total_bought_and_sold": 9,
               "listings_for_sale_count": 115, "is_trusted_seller": False, "country_code": "US",
               "paypal_merchant_id": "PAYPALSECRET",
               "seller_score": {"sold_count": 6, "rating_average": 4.5, "rating_count": 4}},
    "buyer_id": None,
}


class FakeGrailed:
    def __init__(self, result="ok"):
        self.result, self.asked = result, []

    def fetch_listing_details(self, listing_id):
        self.asked.append(listing_id)
        if self.result != "ok":
            return self.result, None if self.result == "not_found" else "HTTP 403"
        return "ok", grailed.listing_details(GRAILED_RECORD)


class FakeClaude:
    """Answers like the Messages API with a fixed JSON answer; remembers what it was sent."""

    def __init__(self, answer=None, stop_reason="end_turn"):
        self.answer, self.stop_reason, self.sent = answer, stop_reason, []
        self.messages = self

    def create(self, **kwargs):
        self.sent.append(kwargs)
        return SimpleNamespace(stop_reason=self.stop_reason,
                               content=[SimpleNamespace(type="text", text=json.dumps(self.answer))],
                               usage=SimpleNamespace(input_tokens=100, output_tokens=20))


def embed():
    return {"title": "🟢 Ask $900 · Paper Chain · max offer $1,400 ✅", "url": LISTING["url"], "fields": [
        {"name": "🔍 Match", "value": "Paper Chain (high): ok", "inline": False},
        {"name": "💰 Max offer", "value": "x", "inline": True}]}


HIGH = {"risk": "high", "warning_signs": ["Description says it is a copy."],
        "ask_seller": ["Close-up of the clasp stamp."]}


def test_details_keep_public_stats_and_drop_seller_identity():
    d = grailed.listing_details(GRAILED_RECORD)
    text = json.dumps(d)
    for secret in ("999001", "seller_name_here", "avatar", "PAYPALSECRET"):
        assert secret not in text
    assert d["seller_since"] == "2025-02-16" and d["seller_sold_count"] == 6
    assert d["seller_listings_for_sale"] == 115 and d["seller_rating_count"] == 4
    assert d["first_posted"] == "2026-12-14" and len(d["photo_urls"]) == 10


def test_request_has_stats_and_capped_photos_but_no_seller_identity():
    content = redflags.build_request(LISTING, ROW, grailed.listing_details(GRAILED_RECORD), date(2026, 12, 14))
    text = content[0]["text"]
    assert "account age: 1 year 9 months" in text
    assert "sales on Grailed: 6" in text and "4.5 out of 5 from 4 ratings" in text
    assert "listings for sale now: 115" in text
    assert "(38% of typical)" in text  # (900 + 15) / 2400
    assert "<<<\nNew never worn. Copy of real one, best quality\n>>>" in text
    assert [b["type"] for b in content].count("image") == config.REDFLAG_MAX_PHOTOS
    whole = json.dumps(content)
    assert "999001" not in whole and "seller_name_here" not in whole


def test_age_text():
    assert redflags.age_text(21) == "1 year 9 months"
    assert redflags.age_text(24) == "2 years"
    assert redflags.age_text(0) == "0 months"


def test_months_between():
    assert redflags.months_between("2025-02-16", date(2026, 12, 14)) == 21
    assert redflags.months_between("2026-11-14", date(2026, 12, 14)) == 1
    assert redflags.months_between("", date(2026, 12, 14)) is None


def test_high_risk_adds_field_after_match_and_flags_the_title():
    g, c = FakeGrailed(), FakeClaude(HIGH)
    e = REAL_ADD_RED_FLAGS(embed(), LISTING, ROW, g, c, today=date(2026, 12, 14))
    names = [f["name"] for f in e["fields"]]
    assert names[0] == "🔍 Match" and names[1].startswith("🚩 Red flags")
    value = e["fields"][1]["value"]
    assert "Risk: **high**" in value and "• Description says it is a copy." in value
    assert "Ask the seller for:\n• Close-up of the clasp stamp." in value
    assert e["title"].startswith("🚩 🟢 Ask $900")
    assert g.asked == ["900000001"]
    sent = c.sent[0]
    assert sent["model"] == config.REDFLAG_MODEL
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert "never say an item is authentic" in sent["system"]


def test_low_risk_says_it_is_not_proof_and_keeps_the_title():
    c = FakeClaude({"risk": "low", "warning_signs": [], "ask_seller": ["Photo of the stamp."]})
    e = REAL_ADD_RED_FLAGS(embed(), LISTING, ROW, FakeGrailed(), c, today=date(2026, 12, 14))
    assert "not proof it's real" in e["fields"][1]["value"]
    assert not e["title"].startswith("🚩")


def test_grailed_failure_still_sends_the_alert_without_asking_claude():
    c = FakeClaude(HIGH)
    e = REAL_ADD_RED_FLAGS(embed(), LISTING, ROW, FakeGrailed("failed"), c)
    assert "Check didn't run (Grailed: HTTP 403)" in e["fields"][1]["value"]
    assert c.sent == []


def test_claude_stopping_early_still_sends_the_alert():
    e = REAL_ADD_RED_FLAGS(embed(), LISTING, ROW, FakeGrailed(), FakeClaude(HIGH, stop_reason="refusal"),
                           today=date(2026, 12, 14))
    assert "Check didn't run (Claude stopped early (refusal))" in e["fields"][1]["value"]
    assert not e["title"].startswith("🚩")


def test_claude_api_error_still_sends_the_alert():
    class Broken(FakeClaude):
        def create(self, **kwargs):
            raise anthropic.APIConnectionError(request=None)
    e = REAL_ADD_RED_FLAGS(embed(), LISTING, ROW, FakeGrailed(), Broken(), today=date(2026, 12, 14))
    assert "Check didn't run (Claude error (APIConnectionError))" in e["fields"][1]["value"]


def test_daily_and_backlog_send_loop_runs_the_check_on_every_alert():
    checked, sent = [], []

    def fake_check(e, listing, row):
        checked.append((listing["listing_id"], row["name"]))
        return e
    items = [(lid, dict(LISTING, listing_id=lid, price=900.0 + int(lid)), ROW, lambda c: embed())
             for lid in ("1", "2")]
    ids = ot.send_with_duplicate_check(items, sent.append, "daily", now=datetime(2026, 12, 14, tzinfo=timezone.utc),
                                       save=False, redflag_fn=fake_check)
    assert ids == ["1", "2"] and checked == [("1", ROW["name"]), ("2", ROW["name"])]


def test_instructions_do_not_treat_a_copy_of_the_receipt_as_a_replica():
    # Seen live (2026-12-14): "Copy of reciept will be included" on a normal listing.
    assert '"copy of the receipt" is normal' in redflags.INSTRUCTIONS
