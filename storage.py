"""
Saving and updating the dataset.

FILES (all in data/)
  listings.csv       one row per listing, every platform, kept up to date
  price_changes.csv  one row every time a listing's price changes (never edited, only added to)
  run_log.csv        one row per collector per run: how many listings it saw
  raw/<platform>/YYYY-MM-DD.json.gz   that day's untouched responses, compressed
                                      (a second run that day: YYYY-MM-DD.run2.json.gz, and so on)

A listing is identified by (platform, listing_id), so the same ID on two
different sites never gets mixed up, and the same listing seen twice is
never saved twice (that's the "de-dupe").

STATUS
  active    still up for sale the last time we checked
  sold      sold; sold_price / sold_at / sold_shipping_price are Grailed's real numbers
  removed   taken down without selling (deleted, expired, hidden, refunded)
  relisted  taken down and put up again as a new listing, so not a sale
            (Grailed's own repost link, or same seller + near-identical title soon after)
  gone      disappeared, but our sold/removed check hasn't worked yet
            (it's retried each run, up to MAX_CHECK_ATTEMPTS times)
"""

import csv
import gzip
import hashlib
import json
from datetime import date, timedelta
from difflib import SequenceMatcher
from pathlib import Path

import config

LISTING_COLUMNS = [
    "platform", "listing_id", "url", "title", "category", "size", "condition",
    "seller_id", "last_price", "shipping", "first_price", "price_drops", "status",
    "listed_at", "gone_at", "sold_price", "sold_shipping_price", "sold_at",
    "checked_at", "check_attempts", "check_plan", "check_sample_rate",
    "first_seen", "last_seen", "photo_url",
    "likely_relist_of", "product_id",
]
PRICE_CHANGE_COLUMNS = ["platform", "listing_id", "date", "old_price", "new_price"]
RUN_LOG_COLUMNS = ["date", "platform", "seen_in_search", "new", "still_active", "gone", "relisted", "requests",
                   "error", "capped", "checked", "sold", "removed", "check_failed", "check_backlog",
                   "skipped_price", "skipped_sample", "listings_csv_mb", "first_run"]

NUMBER_COLUMNS = {"last_price": float, "shipping": float, "first_price": float, "price_drops": int,
                  "sold_price": float, "sold_shipping_price": float, "check_attempts": int,
                  "check_sample_rate": float}

# Statuses that mean "this listing is finished" (we stop checking it).
FINAL_STATUSES = ("sold", "removed", "relisted")


def data_path(name):
    return Path(config.DATA_DIR) / name


# ---------------------------------------------------------------------------
# Reading and writing CSV files
# ---------------------------------------------------------------------------

def load_listings(path=None):
    """Read listings.csv into a dict keyed by (platform, listing_id)."""
    path = Path(path or data_path("listings.csv"))
    listings = {}
    if not path.exists():
        return listings
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            for col, kind in NUMBER_COLUMNS.items():
                row[col] = kind(row[col]) if row.get(col) not in (None, "") else None
            listings[(row["platform"], row["listing_id"])] = row
    return listings


def save_listings(listings, path=None):
    """Write all listings back to listings.csv, sorted so the file changes as little as possible."""
    path = Path(path or data_path("listings.csv"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=LISTING_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for key in sorted(listings, key=lambda k: (k[0], int(k[1]) if k[1].isdigit() else k[1])):
            writer.writerow({c: ("" if listings[key].get(c) is None else listings[key].get(c)) for c in LISTING_COLUMNS})


def append_rows(name, columns, rows):
    """Add rows to the end of a log-style CSV (creating it with a header the first time)."""
    path = data_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.exists()
    if not is_new:
        # If we've added a column since the file was made, rewrite it with the
        # new header first (old rows get a blank in the new column).
        with path.open(newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            old_columns, old_rows = reader.fieldnames, list(reader)
        if old_columns != columns:
            with path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(old_rows)
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        if is_new:
            writer.writeheader()
        writer.writerows(rows)


def read_run_log():
    path = data_path("run_log.csv")
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def new_raw_path(platform, day):
    """Pick a raw backup file name for a new run that won't overwrite an earlier run's backup.

    The first run of the day gets YYYY-MM-DD.json.gz. If that already exists (a second
    run the same day, e.g. a manual run plus a late scheduled one), it gets
    YYYY-MM-DD.run2.json.gz, then .run3, and so on. These names sort in run order.
    """
    path = data_path(f"raw/{platform}/{day}.json.gz")
    run = 2
    while path.exists():
        path = data_path(f"raw/{platform}/{day}.run{run}.json.gz")
        run += 1
    return path


def save_raw(platform, day, payload, path=None):
    """Save a run's untouched responses as compressed JSON so we can reprocess them later.

    Leave `path` out on a run's first save: a new file is picked that never overwrites
    an earlier run's backup. Pass the returned path back in to update that same file
    later in the same run (e.g. after adding the sold checks).
    """
    if path is None:
        path = new_raw_path(platform, day)
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(payload, f)
    return path


def load_raw(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Merging a collector's results into the dataset
# ---------------------------------------------------------------------------

def _record_price(listing, new_price, today, price_changes):
    """If the price moved, log it and count it if it went down."""
    old_price = listing.get("last_price")
    if old_price is not None and new_price != old_price:
        price_changes.append({
            "platform": listing["platform"], "listing_id": listing["listing_id"],
            "date": today, "old_price": old_price, "new_price": new_price,
        })
        if new_price < old_price:
            listing["price_drops"] = (listing.get("price_drops") or 0) + 1
    listing["last_price"] = new_price


def apply_results(listings, platform, result, today):
    """
    Merge one collector's results into `listings` (changed in place).
    Returns the list of price changes made today.
    """
    price_changes = []

    # Listings found in today's search: add new ones, refresh existing ones.
    for row in result["rows"]:
        key = (platform, row["listing_id"])
        existing = listings.get(key)
        if existing is None:
            new = {col: "" for col in LISTING_COLUMNS}  # every column present, blank by default
            new.update(row)
            new.update({"first_seen": today, "last_seen": today, "check_attempts": 0})
            listings[key] = new
            continue
        _record_price(existing, row["last_price"], today, price_changes)
        # Refresh details a seller can edit; keep first_price, price_drops and our dates.
        for col in ("url", "title", "category", "size", "condition", "seller_id", "photo_url"):
            existing[col] = row[col]
        if "shipping" in row:  # a collector that doesn't report shipping leaves it as is
            existing["shipping"] = row["shipping"]
        existing["last_seen"] = today
        if existing["status"] != "active":  # it came back (e.g. seller re-enabled it)
            existing["status"] = "active"
            for col in ("gone_at", "sold_price", "sold_shipping_price", "sold_at", "checked_at",
                        "check_plan", "check_sample_rate"):
                existing[col] = ""
            existing["check_attempts"] = 0

    # Tracked listings that are still up: update price and last_seen.
    for listing_id, update in result["updates"].items():
        listing = listings.get((platform, str(listing_id)))
        if listing is None:
            continue
        _record_price(listing, update["last_price"], today, price_changes)
        if "shipping" in update:  # US shipping can change too (None = no US shipping)
            listing["shipping"] = update["shipping"]
        listing["last_seen"] = today

    # Tracked listings that disappeared.
    for listing_id in result["gone_ids"]:
        listing = listings.get((platform, str(listing_id)))
        if listing is not None and listing["status"] == "active":
            listing["status"], listing["gone_at"] = "gone", today

    return price_changes


# ---------------------------------------------------------------------------
# Sold/removed checks: which gone listings to check, and saving the answers
# ---------------------------------------------------------------------------

def in_sample(platform, listing_id, rate):
    """
    Is this listing in the random sample? We turn the listing ID into a number
    between 0 and 1 with a hash (a scrambling function), and take it if that
    number is under `rate`. It behaves like a coin flip, but the same listing
    always gets the same answer, so reruns and tests are repeatable.
    """
    if rate >= 1:
        return True
    digest = hashlib.sha256(f"{platform}:{listing_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64 < rate


def plan_checks(listings, platform):
    """
    Decide, once per gone listing, whether it gets a sold/removed check:
      check        yes
      skip_price   no: last asking price under MIN_PRICE_TO_CHECK
      skip_sample  no: its category is sampled (CHECK_SAMPLE_RATE) and it wasn't picked
    Runs after relist detection, so listings already called relists are never planned.
    Returns {"skipped_price": n, "skipped_sample": n} for the run log.
    """
    skipped = {"skipped_price": 0, "skipped_sample": 0}
    for listing in listings.values():
        if listing["platform"] != platform or listing["status"] != "gone" or listing.get("check_plan"):
            continue
        rate = config.CHECK_SAMPLE_RATE.get(listing.get("category"), 1.0)
        listing["check_sample_rate"] = rate
        if (listing.get("last_price") or 0) < config.MIN_PRICE_TO_CHECK:
            listing["check_plan"] = "skip_price"
            skipped["skipped_price"] += 1
        elif not in_sample(platform, listing["listing_id"], rate):
            listing["check_plan"] = "skip_sample"
            skipped["skipped_sample"] += 1
        else:
            listing["check_plan"] = "check"
    return skipped


def needs_check(listing):
    """A gone listing planned for checking whose check hasn't worked yet and hasn't used up its tries."""
    return (listing["status"] == "gone"
            and listing.get("check_plan") in ("check", "", None)  # blank = from before plans existed
            and (listing.get("check_attempts") or 0) < config.MAX_CHECK_ATTEMPTS)


def check_queue(listings, platform, limit):
    """
    Listings to check this run: most recently gone first, then older ones still
    waiting. Returns (ids to check now, how many wait for the next run).
    """
    waiting = [l for l in listings.values() if l["platform"] == platform and needs_check(l)]
    waiting.sort(key=lambda l: (l.get("gone_at") or "", int(l["listing_id"]) if l["listing_id"].isdigit() else 0),
                 reverse=True)
    ids = [l["listing_id"] for l in waiting]
    return ids[:limit], max(0, len(ids) - limit)


def apply_checks(listings, platform, checks, today):
    """Save sold/removed answers. `checks` is {listing_id: outcome, or None if the check failed}."""
    for listing_id, outcome in checks.items():
        listing = listings.get((platform, str(listing_id)))
        if listing is None or listing["status"] != "gone":
            continue
        listing["check_attempts"] = (listing.get("check_attempts") or 0) + 1
        if outcome is None:
            continue  # check failed; stays "gone" and is retried next run (up to MAX_CHECK_ATTEMPTS)
        listing["status"] = outcome["status"]
        listing["checked_at"] = today
        if outcome["status"] == "sold":
            listing["sold_price"] = outcome.get("sold_price")
            listing["sold_shipping_price"] = outcome.get("sold_shipping_price")
            listing["sold_at"] = outcome.get("sold_at") or ""


def file_size_mb(name):
    path = data_path(name)
    return round(path.stat().st_size / 1e6, 2) if path.exists() else 0.0


# ---------------------------------------------------------------------------
# Relist detection
# ---------------------------------------------------------------------------

def titles_similar(a, b):
    ratio = SequenceMatcher(None, (a or "").lower(), (b or "").lower()).ratio()
    return ratio >= config.RELIST_TITLE_SIMILARITY


def posted_after(new, old):
    """
    Was `new` posted after `old`? Grailed's listing IDs count up over time, so a
    bigger ID is a newer listing; that's more precise than the posting date,
    which has no time of day. Falls back to the date for IDs that aren't numbers.
    """
    if new["listing_id"].isdigit() and old["listing_id"].isdigit():
        return int(new["listing_id"]) > int(old["listing_id"])
    return new["listed_at"] >= old["listed_at"]


def reposted_after_last_seen(new, old):
    """
    Was `new` posted on or after the last day we saw `old` up for sale?
    A seller can only repost an item after taking the old listing down, so the
    repost's posting date (Grailed's own date, `listed_at`) can't be earlier
    than the last day the old listing was still live. Same day counts: the seller
    may have deleted and reposted after that day's collect.

    Why this matters: our first runs picked up ~15,000 listings that had been up
    for weeks, all "first seen" the same days. Without this rule, a big store's
    older listing with a similar title (another trucker cap, or the matching
    bracelet to a necklace) got called the repost of whatever of theirs sold,
    and that sale was never checked. A missing date means we can't tell: no relist.
    """
    last_live = old.get("last_seen") or old.get("gone_at") or ""
    posted = new.get("listed_at") or ""
    return bool(last_live and posted) and posted >= last_live


def flag_relists(listings, today):
    """
    A seller who deletes a listing and posts it again isn't making a sale.
    For each listing that went "gone" or "removed" recently (never "sold": a
    confirmed sale stays a sale), look for another listing from
    the same seller, first seen within RELIST_WINDOW_DAYS of it going, with a
    very similar title, that the seller posted on or after the last day the
    old one was still up (reposted_after_last_seen). If found:
    old -> "relisted", new.likely_relist_of = old ID.
    Returns how many were flagged.
    """
    window = timedelta(days=config.RELIST_WINDOW_DAYS)
    today_d = date.fromisoformat(today)

    # Group listings by seller so we only compare a seller's own listings.
    by_seller = {}
    for listing in listings.values():
        if listing.get("seller_id"):
            by_seller.setdefault((listing["platform"], listing["seller_id"]), []).append(listing)

    flagged = 0
    for old in listings.values():
        if old["status"] not in ("gone", "removed") or not old.get("seller_id") or not old.get("gone_at"):
            continue
        gone_d = date.fromisoformat(old["gone_at"])
        if today_d - gone_d > window:
            continue  # too long ago to still be looking
        for new in by_seller[(old["platform"], old["seller_id"])]:
            if new is old or new.get("likely_relist_of") or not new.get("first_seen"):
                continue
            seen_d = date.fromisoformat(new["first_seen"])
            if not posted_after(new, old):
                continue  # a repost has to be newer than the listing it replaces
            if not reposted_after_last_seen(new, old):
                continue  # it was already up while the old one was still listed, so it can't be its repost
            if abs(seen_d - gone_d) <= window and titles_similar(old["title"], new["title"]):
                old["status"] = "relisted"
                new["likely_relist_of"] = old["listing_id"]
                flagged += 1
                break
    return flagged
