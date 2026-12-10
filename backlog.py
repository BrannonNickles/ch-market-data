"""
One-time backlog scan: watchlist pieces that were ALREADY listed before the
hourly hunter started, and are priced in the "Possible deal" or "Offer target"
range. The hourly hunter only looks at brand-new listings, so these were never
checked. This posts them once, as one summary message to #ch-deals.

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
5. One Discord post: the warning line on top, then three sections (if it is
   too long for one message, the rest follows as "part 2", "part 3"...): check authenticity, possible deals,
   offer targets. Listings posted are added to offer_targets_posted.csv, so the
   daily post won't post them again unless the price drops.

Suggestions only: nothing is ever offered or sent to a seller.

Run it yourself:
  python backlog.py --dry-run --no-ai   print the post, skip Claude, save nothing (free)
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
import offers
import storage
import watchlist

WARNING = "Backlog listings have sat unsold. Check authenticity and condition carefully."
MAX_CHARS = 5800  # Discord: all embeds in one message together max out at 6000 characters

EMBED_MAX = 4000  # one embed's description maxes out at 4096

SECTIONS = [  # (key, heading, label for the counts line, colour)
    ("auth", "⚠️ Check authenticity (very underpriced)", "check authenticity", hunt.AUTH_COLOR),
    ("deal", "🟢 Possible deals", "possible deals", hunt.DEAL_COLOR),
    ("offer target", "🎯 Offer targets", "offer targets", hunt.OFFER_TARGET_COLOR),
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


def line_for(listing, row):
    """One compact line: title link, total, our price line, max offer at a 30% return, age."""
    total = watchlist.total_price(listing)
    offer = offers.max_offer(row["typical"], config.OFFER_TARGET_RETURN, listing["shipping"])
    title = listing["title"][:50].replace("[", "(").replace("]", ")")
    drops = f" · {listing['price_drops']} drop" + ("s" if listing["price_drops"] != 1 else "") \
        if listing["price_drops"] else ""
    return (f"**[{title}]({listing['url']})** ${total:,.0f} total · line ${watchlist.price_line(row):,.0f} · "
            f"max offer ${offer:,} · {listing['days_listed']}d{drops}\n↳ {row['name']}")


def build_post(confirmed):
    """
    The post as a list of Discord messages. Usually one; if the listings don't
    fit in Discord's limits, the rest go in "part 2", "part 3"... right after,
    so nothing is silently left out. confirmed: [(listing, row, answer)].
    The warning line is on top of the first message. Within a section, the
    cheapest compared with its price line comes first.
    """
    by_tier = {key: [] for key, _, _, _ in SECTIONS}
    for listing, row, _ in confirmed:
        by_tier[tier(listing, row)].append((listing, row))
    for items in by_tier.values():
        items.sort(key=lambda x: watchlist.total_price(x[0]) / watchlist.price_line(x[1]))
    if not confirmed:
        return []

    # 1. Each section's lines, packed into embeds of at most EMBED_MAX characters.
    embeds = []
    for key, heading, _, colour in SECTIONS:
        chunk = []
        for listing, row in by_tier[key]:
            line = line_for(listing, row)
            if chunk and len("\n\n".join(chunk + [line])) > EMBED_MAX:
                embeds.append({"title": heading, "description": "\n\n".join(chunk), "color": colour})
                heading, chunk = heading.split(" (")[0] + " (continued)", []
            chunk.append(line)
        if chunk:
            embeds.append({"title": heading, "description": "\n\n".join(chunk), "color": colour})

    # 2. Embeds packed into messages: at most 10 embeds and MAX_CHARS characters each.
    messages, current, size = [], [], 0
    for e in embeds:
        n = len(e["title"]) + len(e["description"])
        if current and (size + n > MAX_CHARS - 300 or len(current) == 10):  # 300: room for the footer
            messages.append(current)
            current, size = [], 0
        current.append(e)
        size += n
    messages.append(current)

    counts = " · ".join(f"{len(by_tier[k])} {label}" for k, _, label, _ in SECTIONS if by_tier[k])
    out = []
    for i, group in enumerate(messages, 1):
        part = f" (part {i} of {len(messages)})" if len(messages) > 1 else ""
        content = f"**{WARNING}**\nBacklog scan: {counts}{part}" if i == 1 else f"Backlog scan{part}"
        out.append({"content": content, "embeds": group})
    out[-1]["embeds"][-1]["footer"] = {
        "text": "One-time scan of listings from before the hourly hunter started. "
                "Max offer = 30% return after Grailed fees. Suggestion only, no offer sent."}
    return out


def run(listings=None, match_fn=None, send_fn=None, today=None, save=True, save_matches=True):
    listings = storage.load_listings() if listings is None else listings
    match_fn = match_fn or matcher.match
    send_fn = send_fn or alerts.send_deals
    today = today or datetime.now(timezone.utc).date()

    rows = watchlist.load_watchlist()
    posted = ot.read_csv(config.OFFER_TARGETS_POSTED_CSV)
    candidates = find_candidates(listings, rows, posted, today)

    cache = ot.read_csv(config.WATCHLIST_MATCHES_CSV)
    asked_before = len(cache)
    ot.ask_claude(candidates, rows, match_fn, cache, today)
    confirmed = ot.confirm(candidates, rows, cache, lambda l, r: tier(l, r) is not None)

    for message in build_post(confirmed):
        send_fn(message)

    if save and save_matches:
        ot.write_csv(config.WATCHLIST_MATCHES_CSV, ot.MATCH_COLUMNS, cache)
    if save:
        for listing, row, _ in confirmed:  # the daily post now treats these as already posted
            posted[listing["listing_id"]] = {
                "listing_id": listing["listing_id"], "watchlist_name": row["name"],
                "total": f"{watchlist.total_price(listing):.2f}",
                "first_posted": today.isoformat(), "last_posted": today.isoformat()}
        ot.write_csv(config.OFFER_TARGETS_POSTED_CSV, ot.POSTED_COLUMNS, posted)

    tiers = {}
    for listing, row, _ in confirmed:
        tiers[tier(listing, row)] = tiers.get(tier(listing, row), 0) + 1
    summary = {"candidates": len(candidates), "asked_claude": len(cache) - asked_before,
               "confirmed": len(confirmed), "by_tier": tiers}
    print(f"backlog: {summary}")
    return summary


def print_post(message):
    print(message["content"])
    for e in message["embeds"]:
        print(f"\n=== {e['title']} ===\n{e['description']}")
        if e.get("footer"):
            print(f"-- {e['footer']['text']}")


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
