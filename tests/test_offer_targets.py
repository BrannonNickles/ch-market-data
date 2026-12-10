"""
Tests for the daily "Offer targets" post. Offline: Claude and Discord are
stand-ins, and every test writes to its own throwaway data folder.
"""

import json
from datetime import date
from pathlib import Path

import pytest

import config
import offer_targets
import watchlist

REPO = Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 10)


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WATCHLIST_CSV", str(REPO / "watchlist.csv"))  # the real watchlist
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))  # never the real data/


def row(lid, title="Chrome Hearts Horseshoe Logo Sweatpants", price=560.0, shipping=15.0,
        listed="2026-11-01", drops=1, status="active", category="bottoms", seller="999001"):
    return {"platform": "grailed", "listing_id": str(lid), "url": f"https://www.grailed.com/listings/{lid}",
            "title": title, "category": category, "size": "32", "seller_id": seller,
            "last_price": price, "shipping": shipping, "price_drops": drops, "status": status,
            "listed_at": listed, "photo_url": f"https://media-assets.grailed.com/{lid}"}


def listings_of(*rows):
    return {("grailed", r["listing_id"]): r for r in rows}


SWEATS = "Horseshoe Old English Sweatpants"


class FakeClaude:
    """Says every candidate is its first pre-filter guess, and records what it was asked."""

    def __init__(self, answer=SWEATS, confidence="high"):
        self.asked, self.answer, self.confidence = [], answer, confidence

    def __call__(self, candidates, rows):
        self.asked.append([l["listing_id"] for l, _ in candidates])
        return {l["listing_id"]: {"watchlist_name": self.answer, "confidence": self.confidence,
                                  "reason": "title and photo match", "flag": ""} for l, _ in candidates}


def run(listings, claude=None, today=TODAY):
    sent = []
    claude = claude or FakeClaude()
    summary = offer_targets.run(listings=listings, match_fn=claude, send_fn=sent.append, today=today)
    return summary, sent, claude


def test_only_stale_price_dropped_listings_with_shipping_count():
    listings = listings_of(
        row(1),                                  # 39 days, 1 drop, $575 total: offer target
        row(2, listed="2026-11-25"),             # only 15 days
        row(3, drops=0),                         # never dropped
        row(4, shipping=None),                   # no US shipping known
        row(5, status="sold"),                   # not active
        row(6, listed="2026-11-19"),             # exactly 21 days: counts
    )
    summary, sent, _ = run(listings)
    assert summary["confirmed"] == 2
    text = sent[0]["description"]
    assert "/listings/1)" in text and "/listings/6)" in text
    for lid in (2, 3, 4, 5):
        assert f"/listings/{lid})" not in text


def test_only_the_offer_target_range_with_the_daily_ratio():
    cap = 1.45 * __import__("offers").max_total_cost(741, 0.30)  # top of the daily range
    listings = listings_of(
        row(1, price=470),                       # $485 total: under the $488 price line (a deal, not a target)
        row(2, price=560),                       # in range
        row(3, price=cap - 15),                  # exactly at the daily line: counts
        row(4, price=cap - 14),                  # $1 over
        row(5, price=650),                       # over the hourly 1.30 line but under daily 1.45
    )
    _, sent, _ = run(listings)
    text = sent[0]["description"]
    assert [lid for lid in "12345" if f"/listings/{lid})" in text] == ["2", "3", "5"]


def test_sorted_by_days_listed_with_all_the_numbers():
    listings = listings_of(row(1, listed="2026-11-10", drops=2), row(2, listed="2026-08-01"))
    _, sent, _ = run(listings)
    text = sent[0]["description"]
    assert text.index("/listings/2)") < text.index("/listings/1)")  # 131 days before 30 days
    first = text.split("\n\n")[0]
    # price + shipping = total, drops, days, both max offers ($741 typical, $15 shipping), gap
    assert "$560 + $15 = $575 · 1 drop · 131 days · max offer 30%: $471 / 25%: $491 · asking is $89 above" in first
    assert "2 drops · 30 days" in text
    assert sent[0]["title"] == "🎯 Offer targets: 2 new or price-dropped"
    assert "999001" not in json.dumps(sent)  # never seller details


def test_second_day_posts_only_new_or_dropped_and_counts_the_rest():
    listings = listings_of(row(1), row(2))
    run(listings)
    # Next day: 1 unchanged, 2 dropped $20, 3 is new.
    listings[("grailed", "2")]["last_price"] = 540.0
    listings.update(listings_of(row(3)))
    summary, sent, claude = run(listings, today=date(2026, 12, 11))
    text = sent[0]["description"]
    assert "/listings/1)" not in text
    assert "/listings/2)** (dropped from $575)" in text
    assert "/listings/3)** (new)" in text
    assert "plus 1 still listed" in text
    assert claude.asked == [["3"]]  # 1 and 2 were answered yesterday: not asked again


def test_no_changes_no_post():
    listings = listings_of(row(1))
    run(listings)
    summary, sent, claude = run(listings, today=date(2026, 12, 11))
    assert sent == [] and summary["still_listed"] == 1
    assert claude.asked == []  # nothing new: no Claude request either


def test_price_rise_is_not_a_change():
    listings = listings_of(row(1))
    run(listings)
    listings[("grailed", "1")]["last_price"] = 600.0
    _, sent, _ = run(listings, today=date(2026, 12, 11))
    assert sent == []


def test_claude_none_or_low_confidence_is_left_out_and_remembered():
    listings = listings_of(row(1))
    summary, sent, claude = run(listings, claude=FakeClaude(answer="none"))
    assert sent == [] and summary["confirmed"] == 0
    _, _, claude2 = run(listings, today=date(2026, 12, 11))
    assert claude2.asked == []  # the "none" answer is saved: not asked again
    summary, _, _ = run(listings_of(row(2)), claude=FakeClaude(confidence="low"))
    assert summary["confirmed"] == 0


def test_claude_is_asked_in_batches(monkeypatch):
    monkeypatch.setattr(config, "OFFER_TARGET_CLAUDE_BATCH", 2)
    listings = listings_of(*(row(i) for i in range(1, 6)))
    _, _, claude = run(listings)
    assert [len(b) for b in claude.asked] == [2, 2, 1]


def test_long_lists_are_capped(monkeypatch):
    monkeypatch.setattr(config, "OFFER_TARGET_MAX_LINES", 2)
    _, sent, _ = run(listings_of(*(row(i) for i in range(1, 6))))
    text = sent[0]["description"]
    assert text.count("/listings/") == 2
    assert "…and 3 more new or price-dropped" in text
    assert len(text) <= 4000


def test_dry_run_with_no_ai_saves_nothing(capsys):
    listings = listings_of(row(1))
    offer_targets.run(listings=listings, match_fn=FakeClaude(), send_fn=lambda e: None, today=TODAY,
                      save=False)
    assert offer_targets.read_csv(config.WATCHLIST_MATCHES_CSV) == {}
    assert offer_targets.read_csv(config.OFFER_TARGETS_POSTED_CSV) == {}
    offer_targets.run(listings=listings, match_fn=FakeClaude(), send_fn=lambda e: None, today=TODAY,
                      save_matches=False)
    assert offer_targets.read_csv(config.WATCHLIST_MATCHES_CSV) == {}  # stand-in answers never saved
    assert list(offer_targets.read_csv(config.OFFER_TARGETS_POSTED_CSV)) == ["1"]
