"""
The watchlist and the free pre-filter.

watchlist.csv lists pieces we want to catch cheap, with a typical sold price
(from Chromepedia for now: the median of recent Grailed sales where it has
8+ of them, since we resell on Grailed) and title keywords. Before any listing goes to
Claude, this file checks it cheaply against every watchlist row:

  1. Category: the listing's category fits the row (hats, jewelry, clothing).
  2. Words:    the title has any one of the row's keywords. Keyword format,
               from watchlist.csv:
                 "beanie, watch cap"   commas = alternatives, any one is enough
                 "levi + cross patch"  plus = all of these must appear
               Only a row with NO keywords falls back to its name words
               (60% of them). Name words like "trucker" or "hat" are too
               broad: "Cemetery Cross Patch Trucker Hat" matched any cross
               trucker hat that way, so keywords decide (changed 2026-12-10).
  3. Price:    price + US shipping is at or under the row's "price line": the
               LOWER of 80% of the typical sold price and usual_low (the
               bottom of the usual range: the middle half of recent Grailed
               sales, or Chromepedia's all-store range where range_source
               says "all stores").
               With no usual_low, the line is just 80% of typical.
               Example: Cemetery Cross trucker, typical $799, usual_low $612.
               80% is $639, so the line is $612: below that is cheaper than
               most Grailed buyers pay, not just cheaper than average.
               Listings a bit above the price line also pass, up to the
               "offer target" line: OFFER_TARGET_RATIO_HOURLY (or _DAILY)
               x the most we could pay in total for a 30% return. Those
               become "Offer target" alerts instead of "Possible deal".

Passes all three: a candidate (goes to Claude to confirm).
Passes category and price, shares at least one distinctive design word with
the row (not a generic one like "cross", "hoodie" or "ring": see
NEAR_MISS_GENERIC_WORDS in config.py), but not enough to pass: a "near
miss", printed in the run log so we can tune keywords. Near misses never go
to Discord.

Rows with no typical price, or marked out of collector scope, are skipped.
"""

import csv
import math
import re
from pathlib import Path

import config
import offers


def normalize(text):
    """Lowercase, drop apostrophes (levi's -> levis), and turn other punctuation into spaces."""
    text = (text or "").lower().replace("'", "").replace("’", "")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def phrase_in(phrase, title_norm):
    """
    True if the phrase appears in the (normalized) title at the start of a word.
    Spaces and hyphens inside the phrase are optional, so "t-bar" matches
    "t bar" and "tbar", and "levi" matches "levis".
    """
    parts = normalize(phrase).split()
    if not parts:
        return False
    pattern = r"\b" + r"\s*".join(re.escape(p) for p in parts)
    return re.search(pattern, title_norm) is not None


def name_words(name):
    """
    The words of a row's name worth matching: no (parenthetical) parts, no filler
    words, no single letters (the "t" of "T-Bar" would match any word starting with t).
    """
    name = re.sub(r"\(.*?\)", " ", name)
    words = []
    for w in normalize(name).split():
        if len(w) > 1 and w not in config.NAME_FILLER_WORDS and w not in words:
            words.append(w)
    return words


def parse_keywords(text):
    """'a, b + c' -> [['a'], ['b', 'c']]: a list of alternatives, each a list of must-haves."""
    groups = []
    for alt in (text or "").split(","):
        parts = [p.strip() for p in alt.split("+") if p.strip()]
        if parts:
            groups.append(parts)
    return groups


def optional_number(text):
    """'944' -> 944.0; blank -> None (unknown)."""
    text = (text or "").strip()
    return float(text) if text else None


def price_line(row):
    """
    The most a listing (price + shipping + tax) can cost and still be a possible deal:
    the lower of 80% of typical and usual_low (just 80% of typical when usual_low is blank).
    Offer math still uses the typical price; this only decides what's worth a look.
    """
    line = config.DEAL_MAX_RATIO * row["typical"]
    if row.get("usual_low") is not None:
        line = min(line, row["usual_low"])
    return line


def offer_target_line(row, ratio):
    """
    The top of the "offer target" range: ratio x the most we could pay in total
    (price + shipping + tax) for a 30% return. ratio is OFFER_TARGET_RATIO_HOURLY or _DAILY.
    """
    return ratio * offers.max_total_cost(row["typical"], config.OFFER_TARGET_RETURN)


def price_tier(total, row, ratio):
    """
    Where a total (price + shipping + tax) falls for one row:
      "deal"          at or under the price line
      "offer target"  above the price line, at or under the offer-target line
      None            above both
    """
    if total <= price_line(row):
        return "deal"
    if total <= offer_target_line(row, ratio):
        return "offer target"
    return None


def load_watchlist(path=None):
    """Read watchlist.csv. Returns only rows the hunter can use (priced and in scope)."""
    path = Path(path or config.WATCHLIST_CSV)
    rows = []
    with path.open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if not (r.get("typical_sold_price") or "").strip():
                continue  # no price yet: can't judge a deal
            if (r.get("in_collector_scope") or "").strip().lower() == "no":
                continue
            categories = config.WATCHLIST_CATEGORIES.get(r["category"].strip())
            if not categories:
                continue  # e.g. eyewear: we don't collect it
            keywords = parse_keywords(r.get("keywords"))
            rows.append({
                "name": r["name"].strip(),
                "category": r["category"].strip(),
                "our_categories": categories,
                "typical": float(r["typical_sold_price"]),
                # Chromepedia's "most sales land between" range; None where we don't have it.
                "usual_low": optional_number(r.get("usual_low")),
                "usual_high": optional_number(r.get("usual_high")),
                # "grailed" (middle half of Grailed sales) or "all stores" (Chromepedia's range across every store).
                "range_source": (r.get("range_source") or "").strip(),
                "checked_on": (r.get("checked_on") or "").strip(),
                "notes": (r.get("notes") or "").strip(),  # for Claude (and us)
                "short_name": (r.get("short_name") or "").strip() or r["name"].strip(),  # alert titles
                "alert_note": (r.get("alert_note") or "").strip(),  # the part of the notes shown in alerts
                "keywords": keywords,
                "name_words": name_words(r["name"]),
                # A "+" keyword means "only these exact combinations count".
                # Rows with keywords are decided by them alone (see step 2 above).
                "keywords_only": bool(keywords),
            })
    return rows


def words_match(row, title):
    """Does the title name this watchlist piece closely enough to be worth asking Claude?"""
    t = normalize(title)
    for group in row["keywords"]:
        if all(phrase_in(p, t) for p in group):
            return True
    if row["keywords_only"] or not row["name_words"]:
        return False
    found = sum(1 for w in row["name_words"] if phrase_in(w, t))
    return found >= max(1, math.ceil(config.NAME_WORD_SHARE * len(row["name_words"])))


def near_miss_text(text):
    """
    Normalized text for the near-miss check. "crew neck" and "v-neck" / "v neck"
    / "vneck" are collars (crewneck, vneck), not the Neck Logo design.
    """
    text = re.sub(r"\bcrew neck\b", "crewneck", normalize(text))
    return re.sub(r"\bv ?neck\b", "vneck", text)


def distinctive(phrase):
    """True if the word or phrase has a word that isn't generic (config.NEAR_MISS_GENERIC_WORDS) or filler."""
    skip = config.NEAR_MISS_GENERIC_WORDS | config.NAME_FILLER_WORDS | {"crewneck", "vneck"}
    return any(w not in skip for w in near_miss_text(phrase).split())


def shares_a_word(row, title):
    """
    Does the title contain at least one of the row's distinctive design words
    (from its name or keywords)? For near misses only. Generic words like
    "cross", "hoodie" or "ring" don't count: they'd log every cheap hoodie.
    """
    t = near_miss_text(title)
    words = list(row["name_words"]) + [p for group in row["keywords"] for p in group]
    for w in words:
        if not distinctive(w) or not phrase_in(w, t):
            continue
        # "horseshoe" and "vertical" only count with the row's item word (sweatpants, zip...).
        if normalize(w) in config.NEAR_MISS_ITEM_WORD_ONLY:
            if not any(phrase_in(i, t) for i in item_words(row)):
                continue
        return True
    return False


def item_words(row):
    """The row's item-type words for the horseshoe / vertical rule (config.NEAR_MISS_ITEM_WORDS), or [] if none."""
    for fragment, words in config.NEAR_MISS_ITEM_WORDS:
        if fragment.lower() in row["name"].lower():
            return words
    return []


def total_price(listing):
    """What we'd pay in total: asking price + the seller's US shipping + sales tax."""
    return offers.total_cost(float(listing["price"]), float(listing.get("shipping") or 0))


def prefilter(listings, rows, ratio=None):
    """
    Split listings into candidates and near misses.

    listings: dicts with listing_id, title, category, price, shipping (see hunt.py)
    ratio:    offer-target ratio (default: the hourly one). A listing is cheap
              enough for a row if it is a possible deal OR an offer target.
    Returns (candidates, near_misses):
      candidates:  [(listing, [rows it might be])]
      near_misses: [(listing, [rows it was cheap enough for])]
    """
    ratio = config.OFFER_TARGET_RATIO_HOURLY if ratio is None else ratio
    candidates, near_misses = [], []
    for listing in listings:
        total = total_price(listing)
        cheap_for, matches = [], []
        for row in rows:
            if listing["category"] not in row["our_categories"]:
                continue
            if price_tier(total, row, ratio) is None:
                continue
            if words_match(row, listing["title"]):
                matches.append(row)
            elif shares_a_word(row, listing["title"]):
                cheap_for.append(row)  # related but didn't pass: worth seeing when tuning keywords
        if matches:
            candidates.append((listing, matches))
        elif cheap_for:
            near_misses.append((listing, cheap_for))
    return candidates, near_misses
