"""
Daily "Offer targets" post, in two sections:

  🟢 Dropped into deal range: watchlist listings whose price dropped since
     yesterday and whose total is now at or under their price line. The
     hourly hunter only sees brand-new listings, so without this a listing
     that gets cheap later would never be flagged.
  🎯 Offer targets: watchlist pieces that have sat unsold for a while, whose
     seller already dropped the price, and that are now close enough to our
     max offer that an offer could work.

It Runs once a day, right after the daily
collect (see .github/workflows/collect.yml). Makes no Grailed requests: it
only reads data/listings.csv, which the collect just updated.

ONE RUN
0. Dropped today: listings with a price drop dated today in
   data/price_changes.csv (any age), now at or under the row's price line.
1. Stale listings: active, listed OFFER_TARGET_MIN_DAYS+ days ago, at least
   OFFER_TARGET_MIN_DROPS price drop, and we know its US shipping.
2. Pre-filter (free, watchlist.py) with the DAILY ratio, then keep only the
   "offer target" range: above the row's price line, at or under
   OFFER_TARGET_RATIO_DAILY x the 30%-return max total.
3. Claude confirms the piece (for both sections), but only for listings it hasn't been asked about
   before. Answers are saved in data/watchlist_matches.csv, so each listing
   is asked about once (a stale listing's title and photo rarely change).
4. Offer targets: compare with what the last post showed (data/offer_targets_posted.csv).
   Post only listings that are NEW to the list or DROPPED in price since then,
   plus a "plus N still listed" line. No deal-range drops and no offer-target
   changes: no post.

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


def usable(r):
    """An active Grailed listing whose total we can work out (known price and US shipping)."""
    return (r.get("platform") == "grailed" and r["status"] == "active" and r.get("listed_at")
            and r.get("shipping") is not None and r.get("last_price") is not None)


def as_listing(r, today):
    """A listings.csv row in the hunter's listing format (no seller details)."""
    return {
        "listing_id": r["listing_id"], "url": r["url"], "title": r["title"],
        "category": r["category"], "size": r.get("size") or "",
        "price": float(r["last_price"]), "shipping": float(r["shipping"]),
        "photo_url": r.get("photo_url") or "",
        "days_listed": days_listed(r, today), "price_drops": int(r.get("price_drops") or 0),
    }


def stale_listings(listings, today):
    """Usable listings old enough and with a price drop (the offer-target pool)."""
    out = []
    for r in listings.values():
        if not usable(r):
            continue  # e.g. no US shipping (or not known yet): can't work out the total
        if days_listed(r, today) < config.OFFER_TARGET_MIN_DAYS:
            continue
        if (r.get("price_drops") or 0) < config.OFFER_TARGET_MIN_DROPS:
            continue
        out.append(as_listing(r, today))
    return out


def read_price_drops(today):
    """
    {listing_id: price before today's first drop}, from data/price_changes.csv
    rows dated today where the price went down.
    """
    path = Path(config.DATA_DIR) / "price_changes.csv"
    before = {}
    if not path.exists():
        return before
    with path.open(newline="", encoding="utf-8") as f:
        for c in csv.DictReader(f):
            if c["platform"] == "grailed" and c["date"] == today.isoformat() \
                    and float(c["new_price"]) < float(c["old_price"]):
                before.setdefault(c["listing_id"], float(c["old_price"]))  # first change today = yesterday's price
    return before


def dropped_listings(listings, drops, today):
    """Usable listings that dropped in price today, each with its "old_price"."""
    out = []
    for lid, old_price in drops.items():
        r = listings.get(("grailed", lid))
        if r is None or not usable(r):
            continue
        listing = as_listing(r, today)
        if listing["price"] < old_price:  # still below yesterday's price after any later change
            out.append({**listing, "old_price": old_price})
    return out


def deal_drop_candidates(dropped, rows):
    """Keyword pre-filter, keeping only rows for which the new total is at or under the price line."""
    candidates, _ = watchlist.prefilter(dropped, rows, ratio=config.OFFER_TARGET_RATIO_DAILY)
    out = []
    for listing, maybe in candidates:
        maybe = [r for r in maybe if watchlist.total_price(listing) <= watchlist.price_line(r)]
        if maybe:
            out.append((listing, maybe))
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

def ask_claude(candidates, rows, match_fn, cache, today):
    """Ask Claude about candidates it hasn't answered before (in batches); answers go into `cache`."""
    names = {r["name"] for r in rows} | {"none"}
    # Re-ask if a saved answer names a piece no longer on the watchlist (e.g. renamed).
    to_ask = [(l, m) for l, m in candidates
              if l["listing_id"] not in cache or cache[l["listing_id"]]["watchlist_name"] not in names]
    for start in range(0, len(to_ask), config.OFFER_TARGET_CLAUDE_BATCH):
        batch = to_ask[start:start + config.OFFER_TARGET_CLAUDE_BATCH]
        for lid, a in match_fn(batch, rows).items():
            cache[lid] = {"listing_id": lid, "watchlist_name": a["watchlist_name"], "confidence": a["confidence"],
                          "reason": a["reason"], "flag": a.get("flag", ""), "asked_on": today.isoformat()}


def confirm(candidates, rows, cache, fits):
    """
    The candidates Claude confirmed, as [(listing, row, answer)]: the piece Claude
    named must be on the watchlist, with enough confidence, in the right
    category, and fits(listing, row) must hold for that row's prices.
    """
    by_name = {r["name"]: r for r in rows}
    confirmed = []
    for listing, _ in candidates:
        a = cache.get(listing["listing_id"])
        row = by_name.get(a["watchlist_name"]) if a else None
        if row is None or a["confidence"] not in config.MATCH_CONFIDENCE_KEEP:
            continue
        if listing["category"] not in row["our_categories"] or not fits(listing, row):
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


def deal_line(listing, row):
    """One "dropped into deal range" listing: old price -> new price, and our numbers."""
    total = watchlist.total_price(listing)
    check_auth = total <= config.AUTH_CHECK_RATIO * row["typical"]
    offer_bits = [f"{t:.0%}: ${offers.max_offer(row['typical'], t, listing['shipping']):,}"
                  for t in config.TARGET_RETURNS]
    title = listing["title"][:60].replace("[", "(").replace("]", ")")
    label = "⚠️ check authenticity, " if check_auth else ""  # very cheap may mean fake (CLAUDE.md)
    return (f"**[{title}]({listing['url']})** ({label}price line ${watchlist.price_line(row):,.0f})\n"
            f"${listing['old_price']:,.0f} → **${listing['price']:,.0f}** + ${listing['shipping']:,.0f} = ${total:,.0f} · "
            f"{listing['days_listed']} days · max offer {' / '.join(offer_bits)}\n"
            f"↳ {row['name']}, typical ${row['typical']:,.0f}")


def build_post(deal_drops, changed, still_listed):
    """
    The Discord embed, or None when there is nothing to report.
    deal_drops: [(listing, row, answer)] dropped into the deal range today (top section)
    changed:    [(listing, row, answer, why)] offer targets new or price-dropped
    """
    if not deal_drops and not changed:
        return None
    room = config.OFFER_TARGET_MAX_LINES
    lines = []
    if deal_drops:
        shown = deal_drops[:room]
        room -= len(shown)
        lines.append("**🟢 Dropped into deal range**")
        lines += [deal_line(l, r) for l, r, _ in shown]
        if len(deal_drops) > len(shown):
            lines.append(f"…and {len(deal_drops) - len(shown)} more dropped into deal range")
    if changed or still_listed:
        lines.append("**🎯 Offer targets**")
        shown = changed[:max(room, 0)]
        lines += [line_for(l, r, why) for l, r, _, why in shown]
        extra = len(changed) - len(shown)
        if extra:
            lines.append(f"…and {extra} more new or price-dropped")
        lines.append(f"plus {still_listed} still listed (unchanged since the last post)")
    parts = []
    if deal_drops:
        parts.append(f"🟢 {len(deal_drops)} dropped into deal range")
    if changed:
        parts.append(f"🎯 {len(changed)} offer targets new or price-dropped")
    return {
        "title": "Daily: " + " · ".join(parts),
        "description": "\n\n".join(lines)[:4000],  # Discord's limit is 4096
        "color": hunt.DEAL_COLOR if deal_drops else OFFER_TARGET_COLOR,
        "footer": {"text": f"Offer targets: listed {config.OFFER_TARGET_MIN_DAYS}+ days with a price drop. "
                           "Suggestion only, no offer has been sent."},
    }


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------

def run(listings=None, match_fn=None, send_fn=None, today=None, save=True, save_matches=True, drops=None):
    """
    One daily pass. Returns a summary dict. Pieces can be swapped out in tests.
    save_matches=False keeps stand-in answers (--no-ai) out of the saved Claude answers.
    drops: {listing_id: price before today's drop}; read from price_changes.csv when None.
    """
    listings = storage.load_listings() if listings is None else listings
    match_fn = match_fn or matcher.match
    send_fn = send_fn or alerts.send_deal
    today = today or datetime.now(timezone.utc).date()

    rows = watchlist.load_watchlist()
    drops = read_price_drops(today) if drops is None else drops
    deal_candidates = deal_drop_candidates(dropped_listings(listings, drops, today), rows)
    stale = stale_listings(listings, today)
    candidates = candidates_in_range(stale, rows)

    # One set of Claude questions for both sections (a listing is only asked once, ever).
    cache = read_csv(config.WATCHLIST_MATCHES_CSV)
    asked_before = len(cache)
    merged = {}
    for listing, maybe in deal_candidates + candidates:
        _, have = merged.setdefault(listing["listing_id"], (listing, []))
        have += [r for r in maybe if r not in have]
    ask_claude(list(merged.values()), rows, match_fn, cache, today)

    deal_drops = confirm(deal_candidates, rows, cache,
                         lambda l, r: watchlist.total_price(l) <= watchlist.price_line(r))
    deal_drops.sort(key=lambda x: -x[0]["days_listed"])
    confirmed = confirm(candidates, rows, cache, in_target_range)

    posted = read_csv(config.OFFER_TARGETS_POSTED_CSV)
    changed, unchanged = changes_since_last_post(confirmed, posted)
    post = build_post(deal_drops, changed, len(unchanged))
    if post:
        send_fn(post)

    if save and save_matches:
        write_csv(config.WATCHLIST_MATCHES_CSV, MATCH_COLUMNS, cache)
    if save:
        write_csv(config.OFFER_TARGETS_POSTED_CSV, POSTED_COLUMNS, new_posted_state(confirmed, posted, today))

    summary = {"dropped_today": len(drops), "deal_drops": len(deal_drops), "stale": len(stale), "candidates": len(candidates), "asked_claude": len(cache) - asked_before,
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
