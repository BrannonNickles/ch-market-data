"""
Grailed collector.

HOW GRAILED SERVES LISTINGS (checked 2026-12-09)
Grailed's website gets its listings from Algolia, a hosted search service.
The website first asks grailed.com for a temporary search key, then searches
Algolia with it. We do exactly the same thing with plain HTTP requests: no
login, no browser, just the public search the website itself uses.

WHAT ONE RUN DOES
1. New listings: for each category in config.py, search Chrome Hearts
   listings newest-first, page by page, and stop once a page holds nothing new.
2. Still up? Every listing we saved as active is looked up by ID (up to 1,000
   per request). If the search no longer returns it, the listing is "gone".
3. Sold or removed? (check(), run by the supervisor after relist detection)
   A gone listing chosen for checking is looked up once on Grailed's public
   listing address (grailed.com/api/listings/<id>, the same data the listing
   page shows logged out). That tells us if it sold, for how much and when,
   or if the seller removed it. Which listings get checked: see config.py.

WHAT WE DON'T DO
The search's sold-listings index needs a login, and listing web pages sit
behind a bot check. We use neither: no login, and nothing that gets around a
check. If the listing address ever starts blocking us, checks fail, listings
stay "gone", and Discord gets a warning.
"""

import time
from datetime import datetime, timezone

import requests

import config

PLATFORM = "grailed"
ALGOLIA_APP_ID = "MNRWEFSS2Q"
ALGOLIA_HOST = f"https://{ALGOLIA_APP_ID.lower()}-dsn.algolia.net"
KEYS_URL = "https://www.grailed.com/api/algolia/keys"
ACTIVE_INDEX = "Listing_by_date_added_production"  # active listings, newest first
LISTING_URL = "https://www.grailed.com/api/listings/{listing_id}"

# The only fields we keep from a listing check. The response also holds buyer
# and payment details (buyer ID, payment status, shipping label...), which
# have nothing to do with market prices, so they are never saved.
CHECK_FIELDS = [
    "id", "title", "price", "price_drops", "created_at",
    "sold", "sold_at", "sold_price", "sold_shipping_price", "sold_price_includes_shipping",
    "deleted", "deleted_via_refund", "expired", "hidden",
    "repost_id", "reposts", "last_relist_path",
]
HEADERS = {"User-Agent": "Mozilla/5.0 (CH Market Data personal research; one run per day)"}


# ---------------------------------------------------------------------------
# Talking to Grailed
# ---------------------------------------------------------------------------

class GrailedClient:
    """Holds the search key and makes polite requests (always pausing between them)."""

    def __init__(self, session=None):
        self.session = session or requests.Session()
        self.session.headers.update(HEADERS)
        self.key = None
        self.request_count = 0

    def _pause(self):
        time.sleep(config.DELAY_SECONDS)

    def get_key(self):
        """Ask grailed.com for a temporary Algolia search key, like the website does."""
        r = self.session.post(KEYS_URL, json={}, timeout=30)
        self.request_count += 1
        r.raise_for_status()
        self.key = r.json()["data"]["search_key"]
        self._pause()

    def _algolia_post(self, path, body):
        if self.key is None:
            self.get_key()
        r = self.session.post(
            ALGOLIA_HOST + path,
            headers={"X-Algolia-Application-Id": ALGOLIA_APP_ID, "X-Algolia-API-Key": self.key},
            json=body,
            timeout=30,
        )
        self.request_count += 1
        self._pause()
        r.raise_for_status()
        return r.json()

    def search_page(self, category_filter, page, before_ts=None):
        """
        One page of Chrome Hearts listings in one category, newest first.
        before_ts: only listings posted before this moment (Unix timestamp).
        """
        filters = f"designers.id:{config.GRAILED_DESIGNER_ID} AND {category_filter}"
        if before_ts is not None:
            filters += f" AND created_at_i < {before_ts}"
        params = f"query=&hitsPerPage={config.PAGE_SIZE}&page={page}&filters={requests.utils.quote(filters)}"
        return self._algolia_post(f"/1/indexes/{ACTIVE_INDEX}/query", {"params": params})

    def search_newest(self, filters, page=0):
        """One page of the newest listings matching an Algolia filter (used by the hourly hunter)."""
        params = f"query=&hitsPerPage={config.PAGE_SIZE}&page={page}&filters={requests.utils.quote(filters)}"
        return self._algolia_post(f"/1/indexes/{ACTIVE_INDEX}/query", {"params": params})

    def lookup(self, listing_ids):
        """
        Look listings up by ID. Returns {listing_id: small record or None}.
        None means Grailed no longer has it as an active listing.
        """
        found = {}
        ids = [str(i) for i in listing_ids]
        for start in range(0, len(ids), config.LOOKUP_BATCH):
            batch = ids[start:start + config.LOOKUP_BATCH]
            body = {"requests": [
                {"indexName": ACTIVE_INDEX, "objectID": oid,
                 # Only ask for what we need, to keep responses (and backups) small.
                 "attributesToRetrieve": ["objectID", "price", "price_drops", "shipping"]}
                for oid in batch
            ]}
            results = self._algolia_post("/1/indexes/*/objects", body)["results"]
            for oid, rec in zip(batch, results):
                found[oid] = rec
        return found

    def fetch_listing(self, listing_id):
        """
        One listing's public record. Returns (result, data):
          ("ok", {...only CHECK_FIELDS...})
          ("not_found", None)   Grailed says the listing doesn't exist anymore
          ("failed", "reason")  anything else (blocked, server error...); try again next run
        """
        result, data = self._get_listing(listing_id)
        if result != "ok":
            return result, data
        return "ok", {k: data.get(k) for k in CHECK_FIELDS}

    def fetch_listing_details(self, listing_id):
        """
        What the red-flag check needs from one listing (redflags.py), same answers
        as fetch_listing. One request. Only public listing details and the seller's
        public stats: never their name, ID, photo or payment details.
        """
        result, data = self._get_listing(listing_id)
        if result != "ok":
            return result, data
        return "ok", listing_details(data)

    def _get_listing(self, listing_id):
        """GET one listing from Grailed's listing API (always pausing after). Returns (result, full data)."""
        try:
            r = self.session.get(LISTING_URL.format(listing_id=listing_id), timeout=30)
        except requests.RequestException as e:
            self.request_count += 1
            self._pause()
            return "failed", type(e).__name__
        self.request_count += 1
        self._pause()
        if r.status_code == 404:
            return "not_found", None
        if r.status_code != 200 or "Just a moment" in r.text:
            return "failed", f"HTTP {r.status_code}"
        try:
            data = r.json()["data"]
        except (ValueError, KeyError):
            return "failed", "unexpected response"
        return "ok", data


def listing_details(data):
    """
    The red-flag check's slice of a listing record (fields seen in Grailed's
    listing API on 2026-12-14). Seller: public stats only, never name, ID or
    avatar. Account age is worked out later from `seller_since`.
    """
    seller = data.get("seller") or {}
    score = seller.get("seller_score") or {}
    return {
        "description": (data.get("description") or "").strip(),
        "condition": data.get("condition") or "",
        "photo_urls": [p["url"] for p in data.get("photos") or [] if p.get("url")],
        "first_posted": (data.get("true_created_at") or data.get("created_at") or "")[:10],
        "digitally_authenticated": bool(data.get("was_digitally_authenticated")),
        "seller_since": (seller.get("created_at") or "")[:10],
        "seller_sold_count": score.get("sold_count"),
        "seller_bought_and_sold": seller.get("total_bought_and_sold"),
        "seller_rating": score.get("rating_average"),
        "seller_rating_count": score.get("rating_count"),
        "seller_listings_for_sale": seller.get("listings_for_sale_count"),
        "seller_trusted": bool(seller.get("is_trusted_seller")),
        "seller_country": seller.get("country_code") or seller.get("location") or "",
    }


def classify_listing(result, data):
    """
    Turn a listing check into what happened to the listing:
      sold      sold, with Grailed's real sold price and date
      removed   taken down without selling (deleted, expired, hidden, refunded, or not found)
      relisted  Grailed itself links it to a newer repost of the same item
    Returns None if the check failed (we'll try again next run).
    """
    if result == "not_found":
        return {"status": "removed"}
    if result != "ok":
        return None
    if data.get("sold") and not data.get("deleted_via_refund"):
        return {
            "status": "sold",
            "sold_price": float(data["sold_price"]) if data.get("sold_price") is not None else None,
            "sold_at": (data.get("sold_at") or "")[:10],
            # Grailed's sold price usually excludes shipping (sold_price_includes_shipping = false);
            # the buyer's shipping is saved separately so the two never get mixed up.
            "sold_shipping_price": float(data["sold_shipping_price"]) if data.get("sold_shipping_price") is not None else None,
        }
    # Not sold. Grailed's own repost links mean the seller put it up again as a new listing.
    if data.get("reposts") or data.get("last_relist_path"):
        return {"status": "relisted"}
    return {"status": "removed"}


# ---------------------------------------------------------------------------
# Converting Grailed's format into ours
# ---------------------------------------------------------------------------

def price_history_summary(history, current_price):
    """
    Grailed keeps a list of a listing's earlier prices (`price_drops`), e.g.
    [10000, 3999] for a listing now at 3999. From it we take:
      - first_price: the earliest price we know of
      - drops: how many times the price went down
    """
    prices = [p for p in (history or []) if p is not None] + [current_price]
    # Remove repeats in a row (e.g. [100, 80, 80] -> [100, 80]).
    steps = [p for i, p in enumerate(prices) if i == 0 or p != prices[i - 1]]
    drops = sum(1 for a, b in zip(steps, steps[1:]) if b < a)
    return steps[0], drops


def us_shipping(hit):
    """
    What the seller charges to ship to the US, or None if they don't ship to the US
    (or the result doesn't say). Same field the hourly hunter reads.
    """
    us = (hit.get("shipping") or {}).get("us") or {}
    if not us or not us.get("enabled", True) or us.get("amount") is None:
        return None
    return float(us["amount"])


def to_row(hit, category):
    """Turn one Grailed search result into a row in our shared data format."""
    first_price, drops = price_history_summary(hit.get("price_drops"), hit["price"])
    created = hit.get("created_at") or ""
    return {
        "platform": PLATFORM,
        "listing_id": str(hit["id"]),
        "url": f"https://www.grailed.com/listings/{hit['id']}",
        "title": hit.get("title", "").strip(),
        "category": category,
        "size": hit.get("size", ""),
        "condition": (hit.get("condition") or "").replace("is_", ""),  # "is_gently_used" -> "gently_used"
        "seller_id": str((hit.get("user") or {}).get("id", "")),
        "last_price": float(hit["price"]),
        "shipping": us_shipping(hit),
        "first_price": float(first_price),
        "price_drops": drops,
        "status": "active",
        "listed_at": created[:10],  # keep just the date, e.g. 2026-12-09
        "photo_url": (hit.get("cover_photo") or {}).get("url", ""),
    }


# ---------------------------------------------------------------------------
# One full run
# ---------------------------------------------------------------------------

def collect(known_ids, active_ids, client=None):
    """
    Steps 1 and 2: new listings, and which tracked ones are gone.
    (Step 3, the sold/removed check, is check() below; the supervisor runs it
    after relist detection so reposts cost no request.)

    known_ids:  every Grailed listing ID we've ever saved (to know when to stop paging)
    active_ids: the ones still marked active (to check if they're gone)

    Returns a dict:
      rows      - full rows for listings found in today's searches
      updates   - {listing_id: {"last_price": ..., "shipping": ...}} for tracked listings still up
      gone_ids  - tracked listings the search no longer returns
      raw       - untouched Grailed responses, for the daily backup
      counts    - numbers for the run log and health check
    """
    client = client or GrailedClient()
    known_ids = {str(i) for i in known_ids}
    rows, raw_search, capped = {}, [], []

    # Step 1: new listings, newest first, per category.
    for category, category_filter in config.GRAILED_CATEGORIES.items():
        reached_known = fetch_new_for_category(client, category, category_filter, known_ids, rows, raw_search)
        if not reached_known:
            capped.append(category)

    # Step 2: is every tracked active listing still up? (Skip ones we just saw.)
    to_check = [i for i in active_ids if str(i) not in rows]
    looked_up = client.lookup(to_check) if to_check else {}
    updates, gone_ids = {}, []
    for oid, rec in looked_up.items():
        if rec is None:
            gone_ids.append(oid)
        else:
            updates[oid] = {"last_price": float(rec["price"])}
            if "shipping" in rec:  # only overwrite shipping when Grailed actually sent it
                updates[oid]["shipping"] = us_shipping(rec)

    new_count = sum(1 for i in rows if i not in known_ids)
    return {
        "rows": list(rows.values()),
        "updates": updates,
        "gone_ids": gone_ids,
        "raw": {"fetched_at": datetime.now(timezone.utc).isoformat(), "search": raw_search, "lookups": looked_up},
        "counts": {
            "seen_in_search": len(rows),
            "new": new_count,
            "still_active": len(updates) + len(rows),
            "gone": len(gone_ids),
            "capped": " ".join(capped),  # categories that hit MAX_PAGES_PER_CATEGORY
        },
    }


def check(listing_ids, client=None):
    """
    Sold or removed? One request per listing, in the order given.
    The supervisor decides which listings to check (relists and skipped ones
    are left out before we get here, so they cost no request).

    Returns {"checks": {listing_id: outcome or None}, "raw": {listing_id: kept fields}}.
    """
    client = client or GrailedClient()
    checks, raw = {}, {}
    for listing_id in listing_ids:
        result, data = client.fetch_listing(listing_id)
        raw[str(listing_id)] = {"result": result, "data": data}
        checks[str(listing_id)] = classify_listing(result, data)
    return {"checks": checks, "raw": raw}


# The supervisor makes one client per run and passes it to collect() and
# check(), so the search key is fetched once and requests are counted together.
make_client = GrailedClient


def fetch_new_for_category(client, category, category_filter, known_ids, rows, raw_search):
    """
    Read one category newest-first until we reach listings we already have.

    Grailed's search only goes 10 pages (1,000 listings) deep per query. If all
    10 pages are new, we start a fresh query for listings posted *before* the
    oldest one we just got, and keep going. Think of it as flipping back
    through the feed in chunks.

    Adds rows into `rows`. Returns True if we reached known listings (or the
    end of the feed), False if we stopped at MAX_PAGES_PER_CATEGORY.
    """
    before_ts = None  # None = start from the newest listing
    pages_used = 0
    while pages_used < config.MAX_PAGES_PER_CATEGORY:
        oldest_ts = None
        for page in range(10):  # Grailed's limit per query
            if pages_used >= config.MAX_PAGES_PER_CATEGORY:
                return False
            res = client.search_page(category_filter, page, before_ts)
            pages_used += 1
            raw_search.append({"category": category, "page": page, "before_ts": before_ts, "response": res})
            hits = res.get("hits", [])
            new_on_page = 0
            for hit in hits:
                row = to_row(hit, category)
                rows[row["listing_id"]] = row
                if row["listing_id"] not in known_ids:
                    new_on_page += 1
                ts = hit.get("created_at_i")
                if ts is not None:
                    oldest_ts = ts if oldest_ts is None else min(oldest_ts, ts)
            if new_on_page == 0 or not hits:
                return True  # caught up with what we already have
            if page + 1 >= res.get("nbPages", 0):
                if page + 1 < 10:
                    return True  # end of the feed
                break  # used all 10 pages: move to the next time window
        # Next window: everything posted before the oldest listing we just saw.
        # (+1 so listings posted in that same second aren't skipped; repeats are harmless.)
        if oldest_ts is None or (before_ts is not None and oldest_ts + 1 >= before_ts):
            return True  # can't move further back; stop rather than loop forever
        before_ts = oldest_ts + 1
    return False
