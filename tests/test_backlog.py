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
    monkeypatch.setattr(config, "WATCHLIST_CSV", str(REPO / "tests/fixtures/watchlist.csv"))  # frozen copy: prices don't move under the tests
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


def test_header_then_one_full_alert_each_in_order():
    r = sweats()
    line = watchlist.price_line(r)
    deal_close = row(1, line - 15)                      # just under the price line
    deal_far = row(4, line - 115)                       # asking $373 <= $471 max offer: "meets 30%", posted first
    auth = row(2, config.AUTH_CHECK_RATIO * r["typical"] - 15)
    target = row(3, watchlist.offer_target_line(r, config.OFFER_TARGET_RATIO_HOURLY) - 15)
    _, sent, _ = run(listings_of(deal_close, auth, target, deal_far))
    head, *alerts = sent
    assert "Backlog listings have sat unsold. Check authenticity and condition carefully." in head["content"]
    assert "1 meet 30% at asking · 1 check authenticity · 1 possible deals · 1 offer targets" in head["content"]
    assert [a["embeds"][0]["url"].rsplit("/", 1)[1] for a in alerts] == ["4", "2", "1", "3"]
    titles = [a["embeds"][0]["title"] for a in alerts]
    assert titles[0].startswith("🟢 Meets 30% at asking") and titles[1].startswith("⚠️ ")
    assert titles[2].startswith("🟢 Ask") and titles[3].startswith("🎯 ")
    e = alerts[0]["embeds"][0]
    assert e["image"]["url"].endswith("/4")  # photo
    names = [f["name"] for f in e["fields"]]
    assert {"🔍 Match", "💰 Max offer", "📊 Price", "🏷️ Listing", "💸 Resale"} <= set(names)
    listing_field = next(f["value"] for f in e["fields"] if f["name"] == "🏷️ Listing")
    assert listing_field.endswith("\n9 days listed")


def test_old_listing_alert_uses_daily_ratio(capsys):
    total = between_ratios()
    old = row(2, total - 15, listed="2026-11-01")
    _, sent, _ = run(listings_of(old))
    e = sent[1]["embeds"][0]
    assert e["title"].startswith("🎯 ")
    line = f"offer-target line ${watchlist.offer_target_line(sweats(), config.OFFER_TARGET_RATIO_DAILY):,.0f}"
    assert line in capsys.readouterr().out  # the line used is in the Actions log, not the alert


def test_failed_send_is_not_recorded_as_posted():
    r = sweats()
    sent = []

    def flaky(payload):
        sent.append(payload)
        return "embeds" not in payload or not payload["embeds"][0]["url"].endswith("/1")

    backlog.run(listings=listings_of(row(1, watchlist.price_line(r) - 15), row(2, watchlist.price_line(r) - 20)),
                match_fn=FakeClaude(), send_fn=flaky, today=TODAY)
    assert set(offer_targets.read_csv(config.OFFER_TARGETS_POSTED_CSV)) == {"2"}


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
    assert len(sent) == 2  # header + one alert
    assert not (Path(config.DATA_DIR) / config.OFFER_TARGETS_POSTED_CSV).exists()


def test_webhook_falls_back_to_deals(monkeypatch):
    import alerts
    monkeypatch.delenv("BACKLOG_WEBHOOK_URL", raising=False)
    monkeypatch.setenv("DEALS_WEBHOOK_URL", "https://deals.example")
    assert alerts.backlog_webhook() == "https://deals.example"
    monkeypatch.setenv("BACKLOG_WEBHOOK_URL", "https://backlog.example")
    assert alerts.backlog_webhook() == "https://backlog.example"


class Resp:
    def __init__(self, status=204, headers=None, body=None):
        self.status_code, self.headers, self.body = status, headers or {}, body or {}
        self.ok = status < 400

    def json(self):
        return self.body


def test_pacing_waits_on_429_and_when_bucket_is_empty():
    import alerts
    answers = [Resp(429, body={"retry_after": 1.2}),
               Resp(204, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset-After": "1.5"})]
    waits = []
    ok = alerts.post_paced("https://x", {"content": "hi"}, sleep=waits.append, post=lambda *a, **k: answers.pop(0))
    assert ok
    assert waits == [1.2 + 0.5, 1.5 + 0.5, alerts.POST_GAP_SECONDS]


def test_pacing_gives_up_after_repeated_429s():
    import alerts
    waits = []
    ok = alerts.post_paced("https://x", {"content": "hi"}, sleep=waits.append,
                           post=lambda *a, **k: Resp(429, body={"retry_after": 1}))
    assert not ok
    assert len(waits) == alerts.MAX_RATE_LIMIT_RETRIES + 1
