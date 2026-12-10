"""
Tests for the possible-duplicate warning (recent_alerts.py): an alert for a
listing with the same asking price and a very similar title to a listing that
any scan (hourly, daily, backlog) alerted in the last 24 hours. Offline, and
every test writes to its own throwaway data folder (conftest.py).
"""

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

import backlog
import config
import hunt
import offer_targets
import recent_alerts
import watchlist

REPO = Path(__file__).resolve().parent.parent
WARNING = "⚠️ Possible duplicate listing (same seller?)"
SWEATS = "Horseshoe Old English Sweatpants"
NOW = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def frozen_watchlist(monkeypatch):
    monkeypatch.setattr(config, "WATCHLIST_CSV", str(REPO / "tests/fixtures/watchlist.csv"))


def listing(lid, title="Chrome Hearts Horseshoe Logo Sweatpants", price=400.0):
    return {"listing_id": str(lid), "url": f"https://www.grailed.com/listings/{lid}", "title": title, "price": price}


def earlier(lid, hours_ago, source="hourly", **kw):
    """A saved alert from `hours_ago` hours before NOW."""
    e = recent_alerts.entry(listing(lid, **kw), source, NOW - timedelta(hours=hours_ago))
    recent_alerts.save(source, [e], NOW - timedelta(hours=hours_ago))


def check_lines(embed):
    return next((f["value"] for f in embed["fields"] if f["name"] == "⚠️ Check before offering"), "")


# ---------------------------------------------------------------------------
# The rule
# ---------------------------------------------------------------------------

def test_same_price_and_similar_title_from_another_listing_is_a_duplicate():
    earlier(1, hours_ago=3)
    recent = recent_alerts.load(NOW)
    dup = recent_alerts.find_duplicate(listing(2, title="Chrome Hearts Horseshoe Logo Sweatpants Size 32"), recent)
    assert dup["listing_id"] == "1"
    line = recent_alerts.warning(dup, NOW)
    assert line.startswith(WARNING)
    assert "(https://www.grailed.com/listings/1)" in line and "3h ago (hourly hunt)" in line


def test_different_price_title_or_same_listing_is_not_a_duplicate():
    earlier(1, hours_ago=3)
    recent = recent_alerts.load(NOW)
    assert recent_alerts.find_duplicate(listing(2, price=410.0), recent) is None  # different price
    assert recent_alerts.find_duplicate(listing(2, title="Chrome Hearts Dagger Pendant"), recent) is None
    assert recent_alerts.find_duplicate(listing(1), recent) is None  # the same listing again (e.g. a price drop)


def test_only_the_last_24_hours_count_and_old_rows_are_dropped():
    earlier(1, hours_ago=30)
    assert recent_alerts.load(NOW) == []  # 30h ago: kept in the file, but too old to warn about
    earlier(2, hours_ago=60)  # saving drops rows older than 48h (row 2 is new, so it's kept here)...
    recent_alerts.save("hourly", [], NOW)  # ...and the next save at NOW drops it
    kept = [r["listing_id"] for r in recent_alerts._read("hourly")]
    assert kept == ["1"]


def test_every_scan_reads_all_three_files_but_writes_its_own():
    earlier(1, hours_ago=1, source="hourly")
    earlier(2, hours_ago=2, source="daily", title="Chrome Hearts Dagger Pendant")
    earlier(3, hours_ago=3, source="backlog", title="Chrome Hearts Cemetery Trucker")
    assert [r["source"] for r in recent_alerts.load(NOW)] == ["hourly", "daily", "backlog"]  # newest first
    assert sorted(p.name for p in recent_alerts.path("hourly").parent.iterdir()) == ["backlog.csv", "daily.csv", "hourly.csv"]


def test_saved_file_has_no_seller_details():
    recent_alerts.save("hourly", [recent_alerts.entry(dict(listing(1), seller_id="999001"), "hourly", NOW)], NOW)
    text = recent_alerts.path("hourly").read_text()
    assert "999001" not in text
    assert text.splitlines()[0] == "listing_id,url,title,price,alerted_at,source"


# ---------------------------------------------------------------------------
# In each scan
# ---------------------------------------------------------------------------

class FakeGrailed:
    def __init__(self, hits):
        self.hits, self.request_count = hits, 0

    def search_newest(self, filters, page=0):
        self.request_count += 1
        return {"hits": self.hits if page == 0 else [], "nbPages": 1}


def hit(lid, title, price):
    return {"id": lid, "title": title, "price": price, "category": "accessories", "category_path": "accessories.hats",
            "size": "one size", "shipping": {"us": {"amount": 15, "enabled": True}},
            "cover_photo": {"url": f"https://media-assets.grailed.com/{lid}"}, "user": {"id": 999001}}


def hollywood(candidates, rows):
    return {l["listing_id"]: {"watchlist_name": "CH Hollywood Patch Trucker Hat", "confidence": "high",
                              "reason": "title and photo match", "flag": ""} for l, _ in candidates}


def test_hourly_hunt_warns_on_the_second_copy_in_the_same_run():
    hits = [hit(1, "Chrome Hearts Hollywood Trucker Hat Black", 250),
            hit(2, "Chrome Hearts Hollywood Trucker Hat - Black", 250)]
    sent = []
    hunt.run(client=FakeGrailed(hits), match_fn=hollywood, send_fn=sent.append,
             state={"last_run_ts": None, "handled": {}}, today=date(2026, 12, 10), now_ts=int(NOW.timestamp()))
    assert len(sent) == 2
    assert WARNING not in json.dumps(sent[0], ensure_ascii=False)  # the first alert is left as it was
    assert check_lines(sent[1]).startswith(WARNING)
    assert "(https://www.grailed.com/listings/1)" in check_lines(sent[1])
    # Both are saved for the other scans to see.
    assert [r["listing_id"] for r in recent_alerts._read("hourly")] == ["1", "2"]


def test_hourly_dry_run_saves_nothing():
    hunt.run(client=FakeGrailed([hit(1, "Chrome Hearts Hollywood Trucker Hat", 250)]), match_fn=hollywood,
             send_fn=lambda e: None, state={"last_run_ts": None, "handled": {}}, today=date(2026, 12, 10),
             now_ts=int(NOW.timestamp()), save_recent=False)
    assert not recent_alerts.path("hourly").exists()


def data_row(lid, price, title="Chrome Hearts Horseshoe Logo Sweatpants", listed="2026-11-01", drops=1):
    return {"platform": "grailed", "listing_id": str(lid), "url": f"https://www.grailed.com/listings/{lid}",
            "title": title, "category": "bottoms", "size": "32", "seller_id": "999001",
            "last_price": price, "shipping": 15.0, "price_drops": drops, "status": "active",
            "listed_at": listed, "photo_url": f"https://media-assets.grailed.com/{lid}"}


def sweats_claude(candidates, rows):
    return {l["listing_id"]: {"watchlist_name": SWEATS, "confidence": "high",
                              "reason": "title and photo match", "flag": ""} for l, _ in candidates}


def sweats_target_price():
    r = next(r for r in watchlist.load_watchlist() if r["name"] == SWEATS)
    return round(watchlist.offer_target_line(r, config.OFFER_TARGET_RATIO_HOURLY) - 30)


def test_backlog_warns_about_an_hourly_alert():
    price = sweats_target_price()
    earlier(1, hours_ago=5, source="hourly", title="Chrome Hearts Horseshoe Logo Sweatpants", price=float(price))
    sent = []
    backlog.run(listings={("grailed", "7"): data_row(7, price, title="Chrome Hearts Horseshoe Logo Sweatpants 32")},
                match_fn=sweats_claude, send_fn=sent.append, today=date(2026, 12, 10), now=NOW)
    alert = sent[1]["embeds"][0]
    assert check_lines(alert).startswith(WARNING) and "5h ago (hourly hunt)" in check_lines(alert)
    assert [r["listing_id"] for r in recent_alerts._read("backlog")] == ["7"]


def test_daily_post_warns_about_a_backlog_alert_and_dry_run_saves_nothing():
    price = sweats_target_price()
    earlier(1, hours_ago=20, source="backlog", price=float(price))
    sent = []
    offer_targets.run(listings={("grailed", "8"): data_row(8, price)}, match_fn=sweats_claude, send_fn=sent.append,
                      today=date(2026, 12, 10), drops={}, now=NOW, save=False)
    alert = sent[1]["embeds"][0]
    assert check_lines(alert).startswith(WARNING) and "(backlog scan)" in check_lines(alert)
    assert not recent_alerts.path("daily").exists()  # save=False (dry run): nothing written


def test_no_warning_when_nothing_similar_was_alerted():
    price = sweats_target_price()
    earlier(1, hours_ago=2, source="hourly", title="Chrome Hearts Dagger Pendant", price=float(price))
    sent = []
    offer_targets.run(listings={("grailed", "8"): data_row(8, price)}, match_fn=sweats_claude, send_fn=sent.append,
                      today=date(2026, 12, 10), drops={}, now=NOW)
    assert WARNING not in json.dumps(sent, ensure_ascii=False)
    assert [r["listing_id"] for r in recent_alerts._read("daily")] == ["8"]
