"""
One-time backlog scan: watchlist pieces that were ALREADY listed before the
hourly hunter started, and are priced in the "Possible deal" or "Offer target"
range. The hourly hunter only looks at brand-new listings, so these were never
checked. This posts them once: a short header, then one full alert per listing.

Makes no Grailed requests: it only reads data/listings.csv.

ONE RUN
1. Usable active listings (known price and US shipping), same as the daily post.
2. Pre-filter (free, watchlist.py), with the ratio that matches the logic the
   listing would have gone through anyway:
     under OFFER_TARGET_MIN_DAYS (21) days listed: the HOURLY ratio (1.30)
     21+ days listed:                              the DAILY ratio  (1.45)
3. Skip listings the daily post already posted (data/offer_targets_posted.csv).
4. Claude confirms the piece, using the same saved answers as the daily post
   (data/watchlist_matches.csv), so no listing is ever asked about twice.
5. One short header message (counts and the warning), then one full alert per
   listing in the hourly hunter's format (photo, offers, match note, labels):
   check authenticity first, then possible deals, then offer targets, each
   furthest under its price line first. They go to BACKLOG_WEBHOOK_URL (or
   DEALS_WEBHOOK_URL if that isn't set), paced to stay within Discord's rate
   limits. Listings posted are added to offer_targets_posted.csv, so the daily
   post won't post them again unless the price drops.

Suggestions only: nothing is ever offered or sent to a seller.

Run it yourself:
  python backlog.py --dry-run --no-ai   print the alerts, skip Claude, save nothing (free)
  python backlog.py --dry-run           same, but ask Claude (costs a few cents, saves nothing)
"""

import argparse
import sys
from datetime import datetime, timezone

import alerts
import config
import hunt
import matcher
import offer_targets as ot
import storage
import watchlist

WARNING = "Backlog listings have sat unsold. Check authenticity and condition carefully."

ORDER = [  # (tier, label for the header's counts): the order alerts are posted in
    ("auth", "check authenticity"),
    ("deal", "possible deals"),
    ("offer target", "offer targets"),
]


def ratio_for(listing):
    """Hourly ratio for younger listings, daily ratio for ones listed 21+ days (as in the daily post)."""
    if listing["days_listed"] >= config.OFFER_TARGET_MIN_DAYS:
        return config.OFFER_TARGET_RATIO_DAILY
    return config.OFFER_TARGET_RATIO_HOURLY


def tier(listing, row):
    """'auth', 'deal', 'offer target' or None for this listing and watchlist row."""
    total = watchlist.total_price(listing)
    t = watchlist.price_tier(total, row, ratio_for(listing))
    if t == "deal" and total <= config.AUTH_CHECK_RATIO * row["typical"]:
        return "auth"  # very underpriced: flag it, don't call it a deal (CLAUDE.md)
    return t


def find_candidates(listings, rows, posted, today):
    """Pre-filter every usable active listing, each with its own ratio; skip already-posted ones."""
    pool = [ot.as_listing(r, today) for r in listings.values() if ot.usable(r)]
    pool = [l for l in pool if l["listing_id"] not in posted]
    young = [l for l in pool if ratio_for(l) == config.OFFER_TARGET_RATIO_HOURLY]
    old = [l for l in pool if ratio_for(l) == config.OFFER_TARGET_RATIO_DAILY]
    candidates, _ = watchlist.prefilter(young, rows, ratio=config.OFFER_TARGET_RATIO_HOURLY)
    more, _ = watchlist.prefilter(old, rows, ratio=config.OFFER_TARGET_RATIO_DAILY)
    return candidates + more


def ordered(confirmed):
    """
    Confirmed listings in posting order: check authenticity, then possible deals,
    then offer targets; within each, furthest under its price line first.
    Returns [(tier, listing, row, answer)].
    """
    rank = {t: i for i, (t, _) in enumerate(ORDER)}
    items = [(tier(l, r), l, r, a) for l, r, a in confirmed]
    items.sort(key=lambda x: (rank[x[0]], watchlist.total_price(x[1]) / watchlist.price_line(x[2])))
    return items


def header(items):
    """The one short message posted before the alerts."""
    counts = " · ".join(f"{n} {label}" for t, label in ORDER if (n := sum(1 for x in items if x[0] == t)))
    return {"content": f"**Backlog scan:** {counts}\n⚠️ {WARNING}\n"
                       f"(Listings from before the hourly hunter started. One alert each follows.)"}


def alert_for(listing, row, answer):
    """The hourly hunter's full alert (photo, offers, match note, labels), plus how long it has been listed."""
    embed = hunt.build_alert(listing, row, answer, ratio=ratio_for(listing))
    drops = listing["price_drops"]
    days = listing["days_listed"]
    listed = f"{days} day" + ("s" if days != 1 else "") + (f", {drops} price drop" + ("s" if drops != 1 else "") if drops else "")
    embed["fields"].insert(3, {"name": "Listed", "value": listed, "inline": True})
    embed["footer"] = {"text": "Backlog scan. Suggestion only, no offer has been sent."}
    return embed


def run(listings=None, match_fn=None, send_fn=None, today=None, save=True, save_matches=True):
    listings = storage.load_listings() if listings is None else listings
    match_fn = match_fn or matcher.match
    send_fn = send_fn or alerts.send_backlog
    today = today or datetime.now(timezone.utc).date()

    rows = watchlist.load_watchlist()
    posted = ot.read_csv(config.OFFER_TARGETS_POSTED_CSV)
    candidates = find_candidates(listings, rows, posted, today)

    cache = ot.read_csv(config.WATCHLIST_MATCHES_CSV)
    asked_before = len(cache)
    ot.ask_claude(candidates, rows, match_fn, cache, today)
    confirmed = ot.confirm(candidates, rows, cache, lambda l, r: tier(l, r) is not None)

    # Log only (Actions log), never Discord: what Claude turned down, to check the row notes.
    kept = {l["listing_id"] for l, _, _ in confirmed}
    for listing, maybe in candidates:
        if listing["listing_id"] not in kept:
            a = cache.get(listing["listing_id"]) or {}
            print(f"  dropped: ${watchlist.total_price(listing):,.0f} | {listing['title']} "
                  f"(vs {maybe[0]['name']}): Claude said {a.get('watchlist_name')} ({a.get('confidence')}) {a.get('reason', '')}")

    items = ordered(confirmed)
    sent_ok = []
    if items:
        send_fn(header(items))
        for _, listing, row, answer in items:
            if send_fn({"embeds": [alert_for(listing, row, answer)]}) is not False:
                sent_ok.append((listing, row))  # a failed send isn't recorded, so the daily post can still show it

    if save and save_matches:
        ot.write_csv(config.WATCHLIST_MATCHES_CSV, ot.MATCH_COLUMNS, cache)
    if save:
        for listing, row in sent_ok:  # the daily post now treats these as already posted
            posted[listing["listing_id"]] = {
                "listing_id": listing["listing_id"], "watchlist_name": row["name"],
                "total": f"{watchlist.total_price(listing):.2f}",
                "first_posted": today.isoformat(), "last_posted": today.isoformat()}
        ot.write_csv(config.OFFER_TARGETS_POSTED_CSV, ot.POSTED_COLUMNS, posted)

    tiers = {}
    for listing, row, _ in confirmed:
        tiers[tier(listing, row)] = tiers.get(tier(listing, row), 0) + 1
    summary = {"candidates": len(candidates), "asked_claude": len(cache) - asked_before,
               "confirmed": len(confirmed), "by_tier": tiers, "alerts_sent": len(sent_ok)}
    print(f"backlog: {summary}")
    return summary


def print_post(payload):
    if "content" in payload:
        print(f"\n{payload['content']}")
        return
    e = payload["embeds"][0]
    print(f"\n--- {e['title']}\n{e['url']}")
    for f in e["fields"]:
        print(f"  {f['name']}: {f['value']}")


def main(argv=None):
    p = argparse.ArgumentParser(description="One-time backlog scan of listings.csv against the watchlist")
    p.add_argument("--dry-run", action="store_true", help="print the post instead of sending; save nothing")
    p.add_argument("--no-ai", action="store_true", help="skip Claude; every candidate counts as its first guess")
    args = p.parse_args(argv)
    try:
        run(match_fn=hunt.no_ai_match if args.no_ai else None,
            send_fn=print_post if args.dry_run else None,
            save=not args.dry_run, save_matches=not args.no_ai)
    except Exception as e:
        alerts.send_discord(f"Backlog scan failed: {type(e).__name__}: {str(e)[:300]}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
