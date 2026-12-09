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
   per request). If Grailed no longer returns it, the listing is "gone".

WHAT WE CAN'T SEE
Grailed only shows sold listings to logged-in users, and listing pages are
behind a bot check. So we can't tell a sale from a seller deleting their
listing. Every disappearance is recorded as "gone", with the last asking
price we saw. See the README for why.
"""

import json
import time
from datetime import datetime

import requests

import config

PLATFORM = "grailed"
ALGOLIA_APP_ID = "MNRWEFSS2Q"
ALGOLIA_HOST = f"https://{ALGOLIA_APP_ID.lower()}-dsn.algolia.net"
KEYS_URL = "https://www.grailed.com/api/algolia/keys"
ACTIVE_INDEX = "Listing_by_date_added_production"  # active listings, newest first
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
                 "attributesToRetrieve": ["objectID", "price", "price_drops"]}
                for oid in batch
            ]}
            results = self._algolia_post("/1/indexes/*/objects", body)["results"]
            for oid, rec in zip(batch, results):
                found[oid] = rec
        return found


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
    known_ids:  every Grailed listing ID we've ever saved (to know when to stop paging)
    active_ids: the ones still marked active (to check if they're gone)

    Returns a dict:
      rows      - full rows for listings found in today's searches
      updates   - {listing_id: {"last_price": ...}} for tracked listings still up
      gone_ids  - tracked listings Grailed no longer returns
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

    new_count = sum(1 for i in rows if i not in known_ids)
    return {
        "rows": list(rows.values()),
        "updates": updates,
        "gone_ids": gone_ids,
        "raw": {"fetched_at": datetime.utcnow().isoformat() + "Z", "search": raw_search, "lookups": looked_up},
        "counts": {
            "seen_in_search": len(rows),
            "new": new_count,
            "still_active": len(updates) + len(rows),
            "gone": len(gone_ids),
            "requests": client.request_count,
            "capped": " ".join(capped),  # categories that hit MAX_PAGES_PER_CATEGORY
        },
    }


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
