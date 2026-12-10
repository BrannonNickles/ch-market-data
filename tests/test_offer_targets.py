"""
Tests for the daily "Offer targets" post. Offline: Claude and Discord are
stand-ins, and every test writes to its own throwaway data folder.
"""

import json
from datetime import date
from pathlib import Path

import pytest

import config
import hunt
import offer_targets
import watchlist

REPO = Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 10)


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WATCHLIST_CSV", str(REPO / "tests/fixtures/watchlist.csv"))  # frozen copy: prices don't move under the tests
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


def alerts_in(sent):
    """The alert embeds sent (everything after the header message)."""
    return [m["embeds"][0] for m in sent if "embeds" in m]


def ids(sent):
    return [e["url"].rsplit("/", 1)[1] for e in alerts_in(sent)]


def fields(embed):
    return {f["name"]: f["value"] for f in embed["fields"]}


def run(listings, claude=None, today=TODAY, drops=None):
    sent = []
    claude = claude or FakeClaude()
    summary = offer_targets.run(listings=listings, match_fn=claude, send_fn=sent.append, today=today,
                                drops=drops or {})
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
    assert sorted(ids(sent)) == ["1", "6"]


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
    assert sorted(ids(sent)) == ["2", "3", "5"]
    e = next(e for e in alerts_in(sent) if e["url"].endswith("/5"))
    assert e["color"] == hunt.OFFER_TARGET_COLOR  # an offer target at the daily ratio (over the hourly one)


def test_header_then_full_alerts_sorted_by_days_listed():
    listings = listings_of(row(1, listed="2026-11-10", drops=2), row(2, listed="2026-08-01"))
    _, sent, _ = run(listings)
    assert sent[0] == {"content": "**Daily:** 🎯 2 offer targets new or price-dropped"}
    assert ids(sent) == ["2", "1"]  # 131 days before 30 days
    e = alerts_in(sent)[0]
    assert e["title"] == "🎯 Ask $560 · Horseshoe Sweatpants · max offer $471 (−16%)"  # shared format
    assert e["image"]["url"].endswith("/2")  # with photo
    f = fields(e)
    assert f["🏷️ Listing"] == "$560 + $15 ship + $0 est. tax = **$575**\n131 days listed · 1 drop · new offer target"
    assert f["💰 Max offer"] == "**30%: $471 · 25%: $491**"
    assert fields(alerts_in(sent)[1])["🏷️ Listing"].endswith("30 days listed · 2 drops · new offer target")
    assert "999001" not in json.dumps(sent)  # never seller details


def test_second_day_posts_only_new_or_dropped_and_counts_the_rest():
    listings = listings_of(row(1), row(2))
    run(listings)
    # Next day: 1 unchanged, 2 dropped $20, 3 is new.
    listings[("grailed", "2")]["last_price"] = 540.0
    listings.update(listings_of(row(3)))
    summary, sent, claude = run(listings, today=date(2026, 12, 11))
    assert sorted(ids(sent)) == ["2", "3"]
    why = {e["url"].rsplit("/", 1)[1]: fields(e)["🏷️ Listing"].rsplit(" · ", 1)[1] for e in alerts_in(sent)}
    assert why == {"2": "dropped from $575", "3": "new offer target"}
    assert "plus 1 offer targets still listed" in sent[0]["content"]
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


def test_daily_cap_leaves_the_rest_for_tomorrow(monkeypatch):
    monkeypatch.setattr(config, "DAILY_MAX_ALERTS", 2)
    listings = listings_of(*(row(i) for i in range(1, 6)))
    _, sent, _ = run(listings)
    assert len(alerts_in(sent)) == 2
    assert "Showing 2 of 5 today; the rest come tomorrow." in sent[0]["content"]
    _, sent2, _ = run(listings, today=date(2026, 12, 11))
    assert len(alerts_in(sent2)) == 2 and not set(ids(sent)) & set(ids(sent2))  # the next ones, not repeats


def test_failed_send_is_retried_the_next_day():
    listings = listings_of(row(1))
    offer_targets.run(listings=listings, match_fn=FakeClaude(), send_fn=lambda m: False, today=TODAY, drops={})
    _, sent, _ = run(listings, today=date(2026, 12, 11))
    assert ids(sent) == ["1"]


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



def posted_record(lid, total="575.00", day="2026-12-10"):
    return {"listing_id": str(lid), "watchlist_name": SWEATS, "total": total, "first_posted": day, "last_posted": day}


def test_posted_records_kept_until_sold_or_removed():
    # 2026-12-10: the daily post wiped the backlog scan's records for listings
    # that weren't on its own list. Now only finished listings lose theirs.
    offer_targets.write_csv(config.OFFER_TARGETS_POSTED_CSV, offer_targets.POSTED_COLUMNS, {
        "2": posted_record(2), "3": posted_record(3), "4": posted_record(4),
        "5": posted_record(5), "6": posted_record(6), "7": posted_record(7)})
    listings = listings_of(
        row(1),                                   # on today's list: posted and recorded
        row(2, listed="2026-12-08", drops=0),     # backlog alert, too new for the list: kept
        row(3, status="gone"),                    # gone, waiting for its sold/removed check: kept
        row(4, status="sold"), row(5, status="removed"), row(6, status="relisted"))  # finished: dropped
    # 7 isn't in listings at all: kept (we can't tell it's finished)
    run(listings)
    assert sorted(offer_targets.read_csv(config.OFFER_TARGETS_POSTED_CSV)) == ["1", "2", "3", "7"]


def test_backlog_alert_not_reposted_when_it_joins_the_daily_list():
    # The backlog alerted listing 1 while it was too new for the daily list.
    offer_targets.write_csv(config.OFFER_TARGETS_POSTED_CSV, offer_targets.POSTED_COLUMNS, {"1": posted_record(1)})
    _, sent, _ = run(listings_of(row(1, listed="2026-12-08", drops=0)))
    assert ids(sent) == []
    # Weeks later it's 21+ days old with a price drop, at the same total: still listed, not "new".
    summary, sent, _ = run(listings_of(row(1, listed="2026-12-08", drops=1)), today=date(2026, 12, 30))
    assert ids(sent) == [] and summary["still_listed"] == 1

# ---------------------------------------------------------------------------
# 🟢 Dropped into deal range
# ---------------------------------------------------------------------------

def test_drop_into_deal_range_comes_first():
    listings = listings_of(
        row(1, price=450, listed="2026-12-01", drops=1),  # $465 total <= $488 price line, dropped from $600
        row(2, price=560),                                # an offer target
    )
    _, sent, _ = run(listings, drops={"1": 600.0})
    assert sent[0]["content"] == "**Daily:** 🟢 1 dropped into deal range · 🎯 1 offer targets new or price-dropped"
    assert ids(sent) == ["1", "2"]
    deal = alerts_in(sent)[0]
    assert deal["title"].startswith("🟢 ")
    f = fields(deal)
    assert f["🏷️ Listing"].endswith("\n9 days listed · 1 drop · dropped $600 → $450 today")


def test_drop_that_stays_above_the_price_line_is_not_in_the_deal_section():
    listings = listings_of(row(1, price=520, listed="2026-12-01"))  # $535: dropped, still over $488
    summary, sent, _ = run(listings, drops={"1": 600.0})
    assert summary["deal_drops"] == 0 and sent == []  # 9 days old: not an offer target either


def test_deal_drop_needs_claude_and_uses_the_saved_answers():
    listings = listings_of(row(1, price=450, listed="2026-12-01"))
    summary, sent, _ = run(listings, claude=FakeClaude(answer="none"), drops={"1": 600.0})
    assert summary["deal_drops"] == 0 and sent == []
    # Next day it drops again: the saved "none" is used, Claude isn't asked again.
    listings[("grailed", "1")]["last_price"] = 400.0
    summary, sent, claude = run(listings, drops={"1": 450.0}, today=date(2026, 12, 11))
    assert summary["deal_drops"] == 0 and claude.asked == []


def test_very_cheap_drop_says_check_authenticity():
    listings = listings_of(row(1, price=250, listed="2026-12-01"))  # $265 <= 40% of $741
    _, sent, _ = run(listings, drops={"1": 600.0})
    e = alerts_in(sent)[0]
    assert e["title"].startswith("⚠️ ") and e["color"] == hunt.AUTH_COLOR
    assert "could be fake" in fields(e)["⚠️ Check before offering"]


def test_price_drops_are_read_from_todays_price_changes(tmp_path):
    (tmp_path / "price_changes.csv").write_text(
        "platform,listing_id,date,old_price,new_price\n"
        "grailed,1,2026-12-09,700,650\n"   # yesterday: ignored
        "grailed,1,2026-12-10,650,600\n"   # today's first change: yesterday's price was 650
        "grailed,1,2026-12-10,600,450\n"
        "grailed,2,2026-12-10,400,500\n"   # a rise: not a drop
    )
    assert offer_targets.read_price_drops(TODAY) == {"1": 650.0}
    listings = listings_of(row(1, price=450, listed="2026-12-01"))
    summary = offer_targets.run(listings=listings, match_fn=FakeClaude(), send_fn=lambda e: None, today=TODAY)
    assert summary["deal_drops"] == 1


def test_claude_color_is_saved_with_the_answer():
    cache = {}
    claude = lambda batch, rows: {l["listing_id"]: {"watchlist_name": SWEATS, "confidence": "high",
                                                    "reason": "photo", "flag": "", "variant": "grey"} for l, _ in batch}
    offer_targets.ask_claude([(row(1), [])], [], claude, cache, TODAY)
    offer_targets.write_csv(config.WATCHLIST_MATCHES_CSV, offer_targets.MATCH_COLUMNS, cache)
    assert offer_targets.read_csv(config.WATCHLIST_MATCHES_CSV)["1"]["variant"] == "grey"
