"""
Tests for the one-time backlog scan. Offline: Claude and Discord are stand-ins,
and every test writes to its own throwaway data folder.
"""

from datetime import date
from pathlib import Path

import pytest

import backlog
import config
import offer_targets
import watchlist

REPO = Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 10)
SWEATS = "Horseshoe Old English Sweatpants"


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WATCHLIST_CSV", str(REPO / "watchlist.csv"))  # the real watchlist
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))  # never the real data/


def row(lid, price, listed="2026-12-01", title="Chrome Hearts Horseshoe Logo Sweatpants", shipping=15.0, drops=0):
    return {"platform": "grailed", "listing_id": str(lid), "url": f"https://www.grailed.com/listings/{lid}",
            "title": title, "category": "bottoms", "size": "32", "seller_id": "999001",
            "last_price": price, "shipping": shipping, "price_drops": drops, "status": "active",
            "listed_at": listed, "photo_url": f"https://media-assets.grailed.com/{lid}"}


def listings_of(*rows):
    return {("grailed", r["listing_id"]): r for r in rows}


class FakeClaude:
    def __init__(self, answer=SWEATS):
        self.asked, self.answer = [], answer

    def __call__(self, candidates, rows):
        self.asked += [l["listing_id"] for l, _ in candidates]
        return {l["listing_id"]: {"watchlist_name": self.answer, "confidence": "high",
                                  "reason": "title and photo match", "flag": ""} for l, _ in candidates}


def sweats():
    return next(r for r in watchlist.load_watchlist() if r["name"] == SWEATS)


def run(listings, claude=None, save=True):
    sent = []
    claude = claude or FakeClaude()
    summary = backlog.run(listings=listings, match_fn=claude, send_fn=sent.append, today=TODAY, save=save)
    return summary, sent, claude


def between_ratios():
    """A total that is an offer target at the daily ratio but not at the hourly one."""
    r = sweats()
    return (watchlist.offer_target_line(r, config.OFFER_TARGET_RATIO_HOURLY)
            + watchlist.offer_target_line(r, config.OFFER_TARGET_RATIO_DAILY)) / 2


def test_ratio_depends_on_days_listed():
    total = between_ratios()
    young = row(1, total - 15, listed="2026-11-20")  # 20 days: hourly ratio, too expensive
    old = row(2, total - 15, listed="2026-11-19")    # 21 days: daily ratio, offer target
    summary, sent, claude = run(listings_of(young, old))
    assert claude.asked == ["2"]
    assert summary["by_tier"] == {"offer target": 1}


def test_sections_and_warning_line():
    r = sweats()
    deal = row(1, watchlist.price_line(r) - 15)
    auth = row(2, config.AUTH_CHECK_RATIO * r["typical"] - 15)
    target = row(3, watchlist.offer_target_line(r, config.OFFER_TARGET_RATIO_HOURLY) - 15)
    _, sent, _ = run(listings_of(deal, auth, target))
    assert len(sent) == 1
    msg = sent[0]
    assert msg["content"].startswith("**Backlog listings have sat unsold. Check authenticity and condition carefully.**")
    assert "1 check authenticity · 1 possible deals · 1 offer targets" in msg["content"]
    titles = [e["title"] for e in msg["embeds"]]
    assert titles == ["⚠️ Check authenticity (very underpriced)", "🟢 Possible deals", "🎯 Offer targets"]
    assert "listings/2" in msg["embeds"][0]["description"]
    assert "listings/1" in msg["embeds"][1]["description"]
    assert "listings/3" in msg["embeds"][2]["description"]


def test_skips_already_posted_and_saves_what_it_posted():
    r = sweats()
    a, b = row(1, watchlist.price_line(r) - 15), row(2, watchlist.price_line(r) - 20)
    offer_targets.write_csv(config.OFFER_TARGETS_POSTED_CSV, offer_targets.POSTED_COLUMNS,
                            {"1": {"listing_id": "1", "watchlist_name": SWEATS, "total": "400",
                                   "first_posted": "2026-12-09", "last_posted": "2026-12-09"}})
    _, sent, claude = run(listings_of(a, b))
    assert claude.asked == ["2"]
    posted = offer_targets.read_csv(config.OFFER_TARGETS_POSTED_CSV)
    assert set(posted) == {"1", "2"}  # kept the old one, added the new one
    assert posted["2"]["first_posted"] == TODAY.isoformat()
    assert "2" in offer_targets.read_csv(config.WATCHLIST_MATCHES_CSV)  # Claude's answer saved for the daily post


def test_claude_says_no_match():
    r = sweats()
    _, sent, _ = run(listings_of(row(1, watchlist.price_line(r) - 15)), claude=FakeClaude(answer="none"))
    assert sent == []
    assert offer_targets.read_csv(config.OFFER_TARGETS_POSTED_CSV) == {}


def test_dry_run_saves_nothing():
    r = sweats()
    _, sent, _ = run(listings_of(row(1, watchlist.price_line(r) - 15)), save=False)
    assert len(sent) == 1
    assert not (Path(config.DATA_DIR) / config.OFFER_TARGETS_POSTED_CSV).exists()


def test_long_post_splits_into_parts_within_discord_limits():
    r = sweats()
    many = [row(i, watchlist.price_line(r) - 15 - i / 10, title="Chrome Hearts Horseshoe Logo Sweatpants " + "x" * 30)
            for i in range(1, 61)]
    _, sent, _ = run(listings_of(*many))
    assert len(sent) > 1
    assert sent[1]["content"].startswith("Backlog scan (part 2 of")
    shown = sum(e["description"].count("grailed.com/listings/") for m in sent for e in m["embeds"])
    assert shown == 60  # nothing left out
    for m in sent:
        assert len(m["embeds"]) <= 10
        assert sum(len(e["title"]) + len(e["description"]) + len(e.get("footer", {}).get("text", ""))
                   for e in m["embeds"]) <= 6000
        assert all(len(e["description"]) <= 4096 and len(e["title"]) <= 256 for e in m["embeds"])
