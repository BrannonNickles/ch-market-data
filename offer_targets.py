"""
Daily "Offer targets" post: watchlist pieces that have sat unsold for a while,
whose seller already dropped the price, and that are now close enough to our
max offer that an offer could work. Runs once a day, right after the daily
collect (see .github/workflows/collect.yml). Makes no Grailed requests: it
only reads data/listings.csv, which the collect just updated.

ONE RUN
1. Stale listings: active, listed OFFER_TARGET_MIN_DAYS+ days ago, at least
   OFFER_TARGET_MIN_DROPS price drop, and we know its US shipping.
2. Pre-filter (free, watchlist.py) with the DAILY ratio, then keep only the
   "offer target" range: above the row's price line, at or under
   OFFER_TARGET_RATIO_DAILY x the 30%-return max total.
3. Claude confirms the piece, but only for listings it hasn't been asked about
   before. Answers are saved in data/watchlist_matches.csv, so each listing
   is asked about once (a stale listing's title and photo rarely change).
4. Compare with what the last post showed (data/offer_targets_posted.csv).
   Post only listings that are NEW to the list or DROPPED in price since then,
   plus a "plus N still listed" line. No changes: no post.

Suggestions only: nothing is ever offered or sent to a seller.

Run it yourself:
  python offer_targets.py --dry-run            print the post, don't save anything
  python offer_targets.py --dry-run --no-ai    same, and skip Claude
"""

import argparse
import csv
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import alerts
import config
import hunt
import matcher
import offers
import storage
import watchlist

OFFER_TARGET_COLOR = hunt.OFFER_TARGET_COLOR
MATCH_COLUMNS = ["listing_id", "watchlist_name", "confidence", "reason", "flag", "asked_on"]
POSTED_COLUMNS = ["listing_id", "watchlist_name", "total", "first_posted", "last_posted"]


# ---------------------------------------------------------------------------
# Small CSV files in data/
# ---------------------------------------------------------------------------

def read_csv(name):
    path = Path(config.DATA_DIR) / name
    if not path.exists():
        return {}
    with path.open(newline="", encoding="utf-8") as f:
        return {r["listing_id"]: r for r in csv.DictReader(f)}


def write_csv(name, columns, rows):
    path = Path(config.DATA_DIR) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for lid in sorted(rows, key=lambda x: int(x) if x.isdigit() else x):
            writer.writerow(rows[lid])


# ---------------------------------------------------------------------------
# Step 1 + 2: stale listings in the offer-target range
# ---------------------------------------------------------------------------

def days_listed(row, today):
    return (today - date.fromisoformat(row["listed_at"])).days


def stale_listings(listings, today):
    """
    Active Grailed listings old enough, with a price drop, and known US shipping,
    in the hunter's listing format (no seller details).
    """
    out = []
    for (platform, _), r in listings.items():
        if platform != "grailed" or r["status"] != "active" or not r.get("listed_at"):
            continue
        if r.get("shipping") is None or r.get("last_price") is None:
            continue  # no US shipping (or not known yet): can't work out the total
        if days_listed(r, today) < config.OFFER_TARGET_MIN_DAYS:
            continue
        if (r.get("price_drops") or 0) < config.OFFER_TARGET_MIN_DROPS:
            continue
        out.append({
            "listing_id": r["listing_id"], "url": r["url"], "title": r["title"],
            "category": r["category"], "size": r.get("size") or "",
            "price": float(r["last_price"]), "shipping": float(r["shipping"]),
            "photo_url": r.get("photo_url") or "",
            "days_listed": days_listed(r, today), "price_drops": int(r["price_drops"]),
        })
    return out


def in_target_range(listing, row):
    total = watchlist.total_price(listing)
    return watchlist.price_tier(total, row, config.OFFER_TARGET_RATIO_DAILY) == "offer target"


def candidates_in_range(stale, rows):
    """Keyword pre-filter, keeping only rows for which the listing is an offer target."""
    candidates, _ = watchlist.prefilter(stale, rows, ratio=config.OFFER_TARGET_RATIO_DAILY)
    out = []
    for listing, maybe in candidates:
        maybe = [r for r in maybe if in_target_range(listing, r)]
        if maybe:
            out.append((listing, maybe))
    return out


# ---------------------------------------------------------------------------
# Step 3: Claude, once per listing
# ---------------------------------------------------------------------------

def confirm(candidates, rows, match_fn, cache, today):
    """
    Ask Claude about candidates it hasn't answered before (in batches), save the
    answers in `cache`, and return the confirmed offer targets:
    [(listing, row, answer)].
    """
    names = {r["name"] for r in rows} | {"none"}
    # Re-ask if a saved answer names a piece no longer on the watchlist (e.g. renamed).
    to_ask = [(l, m) for l, m in candidates
              if l["listing_id"] not in cache or cache[l["listing_id"]]["watchlist_name"] not in names]
    for start in range(0, len(to_ask), config.OFFER_TARGET_CLAUDE_BATCH):
        batch = to_ask[start:start + config.OFFER_TARGET_CLAUDE_BATCH]
        for lid, a in match_fn(batch, rows).items():
            cache[lid] = {"listing_id": lid, "watchlist_name": a["watchlist_name"], "confidence": a["confidence"],
                          "reason": a["reason"], "flag": a.get("flag", ""), "asked_on": today.isoformat()}

    by_name = {r["name"]: r for r in rows}
    confirmed = []
    for listing, _ in candidates:
        a = cache.get(listing["listing_id"])
        row = by_name.get(a["watchlist_name"]) if a else None
        if row is None or a["confidence"] not in config.MATCH_CONFIDENCE_KEEP:
            continue
        if listing["category"] not in row["our_categories"] or not in_target_range(listing, row):
            continue  # Claude picked a row the price or category doesn't fit
        confirmed.append((listing, row, a))
    return confirmed


# ---------------------------------------------------------------------------
# Step 4: what changed since the last post, and the post itself
# ---------------------------------------------------------------------------

def changes_since_last_post(confirmed, posted):
    """
    Split confirmed targets into (changed, unchanged). Changed = new to the list,
    or total lower than when last posted. Each changed item carries a "why".
    """
    changed, unchanged = [], []
    for listing, row, a in confirmed:
        before = posted.get(listing["listing_id"])
        total = watchlist.total_price(listing)
        if before is None:
            changed.append((listing, row, a, "new"))
        elif total < float(before["total"]):
            changed.append((listing, row, a, f"dropped from ${float(before['total']):,.0f}"))
        else:
            unchanged.append((listing, row, a))
    # Longest-listed first: those sellers have waited longest.
    changed.sort(key=lambda x: -x[0]["days_listed"])
    return changed, unchanged


def new_posted_state(confirmed, posted, today):
    """What the list holds now (listings that left it are dropped)."""
    state = {}
    for listing, row, _ in confirmed:
        before = posted.get(listing["listing_id"]) or {}
        state[listing["listing_id"]] = {
            "listing_id": listing["listing_id"], "watchlist_name": row["name"],
            "total": f"{watchlist.total_price(listing):.2f}",
            "first_posted": before.get("first_posted") or today.isoformat(),
            "last_posted": today.isoformat(),
        }
    return state


def line_for(listing, row, why):
    """One listing in the post. Public listing details and our numbers only."""
    total = watchlist.total_price(listing)
    offer_bits = []
    for target in config.TARGET_RETURNS:
        offer = offers.max_offer(row["typical"], target, listing["shipping"])
        offer_bits.append(f"{target:.0%}: ${offer:,}")
    drops = f"{listing['price_drops']} drop" + ("s" if listing["price_drops"] != 1 else "")
    gap = offers.asking_vs_offer(listing["price"], offers.max_offer(row["typical"], config.OFFER_TARGET_RETURN,
                                                                     listing["shipping"]))
    title = listing["title"][:60].replace("[", "(").replace("]", ")")
    return (f"**[{title}]({listing['url']})** ({why})\n"
            f"${listing['price']:,.0f} + ${listing['shipping']:,.0f} = ${total:,.0f} · {drops} · "
            f"{listing['days_listed']} days · max offer {' / '.join(offer_bits)} · {gap}\n"
            f"↳ {row['name']}, typical ${row['typical']:,.0f}")


def build_post(changed, still_listed):
    """The Discord embed, or None when nothing changed."""
    if not changed:
        return None
    shown = changed[:config.OFFER_TARGET_MAX_LINES]
    lines = [line_for(l, r, why) for l, r, _, why in shown]
    extra = len(changed) - len(shown)
    if extra:
        lines.append(f"…and {extra} more new or price-dropped")
    lines.append(f"plus {still_listed} still listed (unchanged since the last post)")
    return {
        "title": f"🎯 Offer targets: {len(changed)} new or price-dropped",
        "description": "\n\n".join(lines)[:4000],  # Discord's limit is 4096
        "color": OFFER_TARGET_COLOR,
        "footer": {"text": f"Listed {config.OFFER_TARGET_MIN_DAYS}+ days with a price drop. "
                           "Suggestion only, no offer has been sent."},
    }


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------

def run(listings=None, match_fn=None, send_fn=None, today=None, save=True, save_matches=True):
    """
    One daily pass. Returns a summary dict. Pieces can be swapped out in tests.
    save_matches=False keeps stand-in answers (--no-ai) out of the saved Claude answers.
    """
    listings = storage.load_listings() if listings is None else listings
    match_fn = match_fn or matcher.match
    send_fn = send_fn or alerts.send_deal
    today = today or datetime.now(timezone.utc).date()

    rows = watchlist.load_watchlist()
    stale = stale_listings(listings, today)
    candidates = candidates_in_range(stale, rows)
    cache = read_csv(config.WATCHLIST_MATCHES_CSV)
    asked_before = len(cache)
    confirmed = confirm(candidates, rows, match_fn, cache, today)

    posted = read_csv(config.OFFER_TARGETS_POSTED_CSV)
    changed, unchanged = changes_since_last_post(confirmed, posted)
    post = build_post(changed, len(unchanged))
    if post:
        send_fn(post)

    if save and save_matches:
        write_csv(config.WATCHLIST_MATCHES_CSV, MATCH_COLUMNS, cache)
    if save:
        write_csv(config.OFFER_TARGETS_POSTED_CSV, POSTED_COLUMNS, new_posted_state(confirmed, posted, today))

    summary = {"stale": len(stale), "candidates": len(candidates), "asked_claude": len(cache) - asked_before,
               "confirmed": len(confirmed), "posted": len(changed), "still_listed": len(unchanged)}
    print(f"offer targets: {summary}")
    return summary


def main(argv=None):
    p = argparse.ArgumentParser(description="Daily offer-targets post")
    p.add_argument("--dry-run", action="store_true", help="print the post instead of sending; save nothing")
    p.add_argument("--no-ai", action="store_true", help="skip Claude; every candidate counts as its first guess")
    args = p.parse_args(argv)
    try:
        run(match_fn=hunt.no_ai_match if args.no_ai else None,
            send_fn=hunt.print_alert if args.dry_run else None,
            save=not args.dry_run, save_matches=not args.no_ai)
    except Exception as e:
        # Errors go to the error channel as text only: never listing data.
        alerts.send_discord(f"Daily offer targets failed: {type(e).__name__}: {str(e)[:300]}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
