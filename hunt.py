"""
Hourly deal hunter: catch watchlist pieces listed well under their typical price.

ONE RUN (about 2-3 requests to Grailed, at most one request to Claude)
1. Newest listings: one search across all our collector categories, newest
   first, for listings posted since the last run (plus a 10-minute overlap).
2. Pre-filter (free): keep listings whose title and price fit a watchlist
   row (watchlist.py). Near misses are printed here, never sent anywhere.
3. Claude Haiku confirms which watchlist piece each candidate really is
   (matcher.py). Skipped entirely when there are no candidates.
4. Each confirmed match goes to the deals channel on Discord with the price,
   the typical price, how far under it is, and a suggested max offer
   (offers.py). Very cheap ones are labelled "Check authenticity", not deal.
   Ones a bit above the price line are labelled "Offer target": not a
   steal, but close enough to the max offer that an offer could work.
   Suggestions only: nothing is ever offered or sent to a seller.
5. Remember what was handled, so the next run doesn't repeat it.

The memory (state/hunt_state.json) is kept between runs by GitHub's cache,
not committed: no hourly commits, no clash with the daily data commit.

Run it yourself:
  python hunt.py --dry-run            print alerts instead of posting, don't save memory
  python hunt.py --dry-run --no-ai    same, and skip Claude (every candidate counts as a match, no red-flag check)
  python hunt.py --since-minutes 600  look further back than usual
"""

import argparse
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import alerts
import config
import matcher
import offers
import recent_alerts
import redflags
import watchlist
from collectors import grailed

DEAL_COLOR = 0x2ECC71  # green
AUTH_COLOR = 0xE67E22  # orange
OFFER_TARGET_COLOR = 0x3498DB  # blue


# ---------------------------------------------------------------------------
# Memory between runs
# ---------------------------------------------------------------------------

def load_state(path=None):
    path = Path(path or config.HUNT_STATE_FILE)
    if not path.exists():
        return {"last_run_ts": None, "handled": {}}
    return json.loads(path.read_text())


def save_state(state, path=None):
    path = Path(path or config.HUNT_STATE_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=1, sort_keys=True))


def forget_old(state, today):
    """Drop listings handled more than HUNT_MEMORY_DAYS ago."""
    cutoff = (today - timedelta(days=config.HUNT_MEMORY_DAYS)).isoformat()
    state["handled"] = {lid: d for lid, d in state["handled"].items() if d >= cutoff}


# ---------------------------------------------------------------------------
# Step 1: newest listings
# ---------------------------------------------------------------------------

def category_filter():
    """All our collector categories in one Algolia filter: (A OR B OR ...)."""
    return f"designers.id:{config.GRAILED_DESIGNER_ID} AND (" + " OR ".join(config.GRAILED_CATEGORIES.values()) + ")"


def category_of(hit):
    """Which of our categories a search result belongs to (None if none of ours)."""
    for name, filt in config.GRAILED_CATEGORIES.items():
        attr, value = filt.split(":", 1)
        if str(hit.get(attr)) == value:
            return name
    return None


def to_listing(hit):
    """
    The few fields the hunter needs from a search result. Seller details are
    left out on purpose: they're never sent to Claude or Discord.
    Returns None if we can't use the listing (not our category, no US shipping).
    """
    category = category_of(hit)
    us = ((hit.get("shipping") or {}).get("us") or {})
    if category is None or not us.get("enabled", True):
        return None
    return {
        "listing_id": str(hit["id"]),
        "url": f"https://www.grailed.com/listings/{hit['id']}",
        "title": (hit.get("title") or "").strip(),
        "category": category,
        "size": hit.get("size") or "",
        "price": float(hit["price"]),
        "shipping": float(us.get("amount") or 0),
        "photo_url": (hit.get("cover_photo") or {}).get("url", ""),
    }


def fetch_newest(client, since_ts):
    """Listings posted after since_ts, newest first, at most HUNT_MAX_PAGES pages."""
    filters = f"{category_filter()} AND created_at_i > {since_ts}"
    listings = []
    for page in range(config.HUNT_MAX_PAGES):
        res = client.search_newest(filters, page)
        hits = res.get("hits", [])
        listings += [x for x in (to_listing(h) for h in hits) if x]
        if page + 1 >= res.get("nbPages", 0):
            break
    else:
        print(f"  note: more than {config.HUNT_MAX_PAGES * config.PAGE_SIZE} new listings; only the newest were read")
    return listings


# ---------------------------------------------------------------------------
# Step 4: the alert
# ---------------------------------------------------------------------------

TIER_EMOJI = {"meets": "🟢", "deal": "🟢", "offer target": "🎯", "auth": "⚠️"}
TIER_COLOR = {"meets": DEAL_COLOR, "deal": DEAL_COLOR, "offer target": OFFER_TARGET_COLOR, "auth": AUTH_COLOR}


def alert_tier(listing, row, ratio=None):
    """
    The alert's label, first match wins:
      'auth'          total at or under AUTH_CHECK_RATIO of typical: could be fake (CLAUDE.md)
      'meets'         asking price already at or under the 30% max offer: no offer needed,
                      even if the total is above the price line
      'deal'          total at or under the price line
      'offer target'  everything else that got this far (within the offer-target line)
    """
    ratio = config.OFFER_TARGET_RATIO_HOURLY if ratio is None else ratio
    total = watchlist.total_price(listing)
    if total <= config.AUTH_CHECK_RATIO * row["typical"]:
        return "auth"
    if float(listing["price"]) <= offers.max_offer(row["typical"], config.OFFER_TARGET_RETURN,
                                                   float(listing.get("shipping") or 0)):
        return "meets"
    return watchlist.price_tier(total, row, ratio) or "offer target"


def money(x):
    return f"${x:,.0f}"


def build_alert(listing, row, match, ratio=None, listing_extras=(), now=None, extra_checks=()):
    """
    The Discord alert for one match (shared by the hourly hunter, the daily post
    and the backlog scan). Built only from this one listing's public details and
    our own numbers: never seller details, never files.

    Title: tier emoji, asking price, short piece name, and the 30% max offer, with
    ✅ when the asking price is already at or under it, or the cut it needs, e.g.
    "🎯 Ask $1,218 · Horseshoe Floral Zip-Up · max offer $1,281 ✅". Linked to the listing.
    The total cost (with shipping and tax) is in the Listing field.
    Colour by tier (alert_tier): green "meets 30% at asking" or possible deal, blue offer
    target, orange check authenticity.
    ratio: the offer-target ratio (default hourly; the daily post and the backlog
    scan pass the daily one for listings that have sat 21+ days).
    listing_extras: short bits for the Listing field, e.g. "23 days", "1 drop".
    extra_checks: more lines for "Check before offering", e.g. the possible-duplicate warning.
    The price line and offer-target line go to the Actions log, not the alert.
    """
    ratio = config.OFFER_TARGET_RATIO_HOURLY if ratio is None else ratio
    price, shipping = float(listing["price"]), float(listing.get("shipping") or 0)
    tax = offers.sales_tax(price, shipping)
    total = watchlist.total_price(listing)
    tier = alert_tier(listing, row, ratio)
    color = TIER_COLOR[tier]

    # Title compares like with like: the asking price vs. the 30% max offer (both before shipping and tax).
    offer30, offer25 = (offers.max_offer(row["typical"], r, shipping) for r in config.TARGET_RETURNS)
    cut = offers.cut_needed(price, offer30)
    vs_ask = "✅" if cut <= 0 else "(−<1%)" if cut < 0.005 else f"(−{cut:.0%})"
    label = "Meets 30% at asking · " if tier == "meets" else ""
    title = f"{TIER_EMOJI[tier]} {label}Ask {money(price)} · {row['short_name']} · max offer {money(offer30)} {vs_ask}"

    checks = []
    if tier == "auth":
        checks.append(f"At {total / row['typical']:.0%} of the typical price this could be fake. "
                      "Check authenticity before anything else.")
    checks += list(extra_checks)
    if match.get("flag"):
        checks.append(match["flag"])
    if row.get("alert_note"):
        checks.append(row["alert_note"])

    under = 1 - total / row["typical"]
    price_bits = [f"Typical {money(row['typical'])}"]
    if row.get("usual_low") is not None and row.get("usual_high") is not None:
        # Grailed-only ranges are the default; say so when the range comes from every store Chromepedia tracks.
        where = " (all stores)" if row.get("range_source") == "all stores" else ""
        price_bits.append(f"usually {money(row['usual_low'])}–{money(row['usual_high'])}{where}")
    price_bits.append(f"{under:.0%} under" if under >= 0 else f"{-under:.0%} over")

    listing_text = f"{money(price)} + {money(shipping)} ship + {money(tax)} est. tax = **{money(total)}**"
    if listing_extras:
        listing_text += "\n" + " · ".join(listing_extras)

    fees, resale_ship, kept = offers.resale(row["typical"])
    # Color/colorway Claude saw in the photo (hats and clothing), e.g. "black with white mesh".
    variant = f" · {match['variant']}" if match.get("variant") else ""
    fields = [{"name": "🔍 Match", "value": f"{row['name']}{variant} ({match['confidence']}): {match['reason']}"[:1024],
               "inline": False}]
    if checks:
        fields.append({"name": "⚠️ Check before offering", "value": "\n".join(checks)[:1024], "inline": False})
    fields += [
        {"name": "💰 Max offer", "value": f"**30%: {money(offer30)} · 25%: {money(offer25)}**", "inline": True},
        {"name": "📊 Price", "value": " · ".join(price_bits), "inline": True},
        {"name": "🏷️ Listing", "value": listing_text, "inline": False},
        {"name": "💸 Resale", "value": f"Selling at {money(row['typical'])}: ~{money(fees)} Grailed fees + "
                                      f"{money(resale_ship)} shipping, {money(kept)} kept", "inline": False},
    ]

    # Actions log only: the lines that decided the tier.
    print(f"  alert: {money(total)} | {listing['title']} | {row['name']}: {tier}, "
          f"price line {money(watchlist.price_line(row))}, "
          f"offer-target line {money(watchlist.offer_target_line(row, ratio))} (ratio {ratio})")

    embed = {
        "title": title[:256],
        "url": listing["url"],
        "color": color,
        "fields": fields,
        "footer": {"text": "Grailed · Chrome Hearts"},
        "timestamp": (now or datetime.now(timezone.utc)).isoformat(),
    }
    if listing.get("photo_url"):
        embed["image"] = {"url": listing["photo_url"]}  # large photo under the fields
    return embed


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------

def run(client=None, match_fn=None, send_fn=None, state=None, today=None, now_ts=None, since_minutes=None,
        save_recent=True, redflag_fn=None):
    """
    One hunt. Returns a summary dict (also printed). The pieces can be swapped
    out in tests: client (Grailed), match_fn (Claude), send_fn (Discord),
    redflag_fn (the red-flag check, adds its field to an alert).
    """
    client = client or grailed.GrailedClient()
    match_fn = match_fn or matcher.match
    send_fn = send_fn or alerts.send_deal
    redflag_fn = redflag_fn or (lambda embed, l, r: redflags.add_red_flags(embed, l, r, client))
    state = state if state is not None else load_state()
    today = today or date.today()
    now_ts = now_ts or int(time.time())
    forget_old(state, today)

    rows = watchlist.load_watchlist()
    by_name = {r["name"]: r for r in rows}

    # 1. Newest listings since the last run (with overlap), or the lookback on a fresh start.
    if since_minutes is not None:
        since_ts = now_ts - since_minutes * 60
    elif state.get("last_run_ts"):
        since_ts = state["last_run_ts"] - config.HUNT_OVERLAP_MINUTES * 60
    else:
        since_ts = now_ts - config.HUNT_LOOKBACK_MINUTES * 60
    listings = fetch_newest(client, since_ts)
    fresh = [x for x in listings if x["listing_id"] not in state["handled"]]

    # 2. Free pre-filter.
    candidates, near_misses = watchlist.prefilter(fresh, rows)
    print(f"{len(listings)} new listings, {len(fresh)} not seen before, "
          f"{len(candidates)} candidates, {len(near_misses)} near misses")
    for listing, cheap_for in near_misses[:config.NEAR_MISS_LOG_LIMIT]:
        vs = "; ".join(f"{r['name']}, ${r['typical']:,.0f} typical" for r in cheap_for[:2])
        print(f"  near miss: ${watchlist.total_price(listing):,.0f} | {listing['title']} (vs {vs})")
    if len(near_misses) > config.NEAR_MISS_LOG_LIMIT:
        print(f"  ...and {len(near_misses) - config.NEAR_MISS_LOG_LIMIT} more near misses")

    # 3. Claude confirms (no request when there are no candidates).
    matches = match_fn(candidates, rows)

    # 4. Alerts, for confirmed matches still under the price line for the piece Claude picked.
    # Each one is checked against every scan's alerts from the last 24 hours for a likely duplicate.
    now = datetime.fromtimestamp(now_ts, timezone.utc)
    recent, new_recent = recent_alerts.load(now), []
    sent, dropped, targets = 0, 0, 0
    for listing, maybe in candidates:
        m = matches.get(listing["listing_id"])
        row = by_name.get(m["watchlist_name"]) if m else None
        why = drop_reason(listing, row, m)
        if why is None:
            dup = recent_alerts.find_duplicate(listing, recent)
            embed = build_alert(listing, row, m, extra_checks=[recent_alerts.warning(dup, now)] if dup else [])
            embed = redflag_fn(embed, listing, row)  # one more Grailed request + one Claude call per alert
            if send_fn(embed) is not False:
                e = recent_alerts.entry(listing, "hourly", now)
                recent.insert(0, e)
                new_recent.append(e)
            sent += 1
            targets += embed["color"] == OFFER_TARGET_COLOR
        else:
            # Log only (Actions log), never Discord: lets us see what Claude turned down and why.
            checked_vs = row["name"] if row else ", ".join(r["name"] for r in maybe)
            print(f"  dropped: ${watchlist.total_price(listing):,.0f} | {listing['title']} "
                  f"(checked vs {checked_vs}): {why}")
            dropped += 1
        state["handled"][listing["listing_id"]] = today.isoformat()

    # 5. Remember. Next run starts from this run's start time (minus the overlap).
    state["last_run_ts"] = now_ts
    if save_recent:
        recent_alerts.save("hourly", new_recent, now)
    summary = {"listings": len(listings), "candidates": len(candidates), "near_misses": len(near_misses),
               "alerts": sent, "offer_targets": targets, "dropped_by_ai": dropped, "requests": client.request_count}
    print(f"alerts sent: {sent} ({targets} offer targets), candidates dropped after Claude: {dropped}, Grailed requests: {client.request_count}")
    return summary


def drop_reason(listing, row, match):
    """Why a candidate gets no alert, in one line; None if it should get one."""
    if match is None:
        return "Claude gave no answer for it"
    if match["watchlist_name"] == "none":
        return f"Claude: not a watchlist piece. {match['reason']}"
    if row is None:
        return f"Claude named an unknown piece ({match['watchlist_name']})"
    if match["confidence"] not in config.MATCH_CONFIDENCE_KEEP:
        return f"Claude: {match['confidence']} confidence. {match['reason']}"
    if listing["category"] not in row["our_categories"]:
        return f"wrong category for {row['name']}. Claude: {match['reason']}"
    if watchlist.price_tier(watchlist.total_price(listing), row, config.OFFER_TARGET_RATIO_HOURLY) is None:
        return (f"over {row['name']}'s ${watchlist.price_line(row):,.0f} price line and "
                f"${watchlist.offer_target_line(row, config.OFFER_TARGET_RATIO_HOURLY):,.0f} offer-target line. "
                f"Claude: {match['reason']}")
    return None


def no_redflags(embed, listing, row):
    """Stand-in for the red-flag check (--no-ai): no Grailed request, no Claude call, alert unchanged."""
    return embed


def no_ai_match(candidates, rows):
    """Stand-in for Claude (--no-ai): every candidate counts as its first pre-filter guess."""
    return {
        listing["listing_id"]: {"watchlist_name": maybe[0]["name"], "confidence": "medium",
                                "reason": "pre-filter only (no AI)", "flag": ""}
        for listing, maybe in candidates
    }


def print_alert(embed):
    print(json.dumps(embed, indent=1, ensure_ascii=False))


def main(argv=None):
    p = argparse.ArgumentParser(description="Hourly watchlist deal hunter")
    p.add_argument("--dry-run", action="store_true", help="print alerts instead of posting; don't save memory")
    p.add_argument("--no-ai", action="store_true", help="skip Claude; every candidate counts as a match")
    p.add_argument("--since-minutes", type=int, help="look this many minutes back instead of since the last run")
    args = p.parse_args(argv)

    state = load_state()
    try:
        run(match_fn=no_ai_match if args.no_ai else None,
            send_fn=print_alert if args.dry_run else None,
            state=state, since_minutes=args.since_minutes, save_recent=not args.dry_run,
            redflag_fn=no_redflags if args.no_ai else None)
    except Exception as e:
        # Errors go to the error channel as text only: never listing data.
        alerts.send_discord(f"Hourly hunt failed: {type(e).__name__}: {str(e)[:300]}")
        return 1
    if not args.dry_run:
        save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
