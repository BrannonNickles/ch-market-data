"""
One-off exploration script for Grailed (Phase 1, Step 1).

WHAT IT DOES
Grailed's website gets its listings from Algolia, a hosted search service.
Before writing the real collector, this script asks Algolia a few small
questions so we build on facts instead of guesses:
  1. Can a plain Python script get a search key from Grailed?
  2. Which search "indexes" (think: database tables) exist for active and sold listings?
  3. What fields does a listing have, and what are the category values?

It makes only a handful of requests, with a pause between each.

HOW TO RUN
    .venv/bin/python scripts/explore_grailed.py
"""

import json
import time
from pathlib import Path

import requests

ALGOLIA_APP_ID = "MNRWEFSS2Q"  # seen in the website's own network requests
KEYS_URL = "https://www.grailed.com/api/algolia/keys"
QUERY_URL = f"https://{ALGOLIA_APP_ID.lower()}-dsn.algolia.net/1/indexes/{{index}}/query"
PAUSE = 3  # seconds between requests, to stay gentle

# Index names to test. Two were seen on the website; the others are candidates
# we are checking, which is why this is an exploration script.
CANDIDATE_INDEXES = [
    "Listing_by_heat_production",
    "Listing_by_listing_quality_production",
    "Listing_by_date_added_production",
    "Listing_sold_production",
    "Listing_sold_by_date_production",
]

HEADERS = {"User-Agent": "Mozilla/5.0 (personal research script)"}


def get_search_key():
    """Ask Grailed for a temporary Algolia search key, the same way the website does."""
    r = requests.post(KEYS_URL, json={}, headers=HEADERS, timeout=30)
    print(f"Key request: HTTP {r.status_code}")
    r.raise_for_status()
    data = r.json()["data"]
    print(f"  got a key, expires at {data['expires_at']}")
    return data["search_key"]


def search(key, index, params):
    """Run one Algolia search and return the JSON (or None if the index doesn't exist)."""
    r = requests.post(
        QUERY_URL.format(index=index),
        headers={
            **HEADERS,
            "X-Algolia-Application-Id": ALGOLIA_APP_ID,
            "X-Algolia-API-Key": key,
            "Content-Type": "application/json",
        },
        data=json.dumps({"params": params}),
        timeout=30,
    )
    time.sleep(PAUSE)
    if r.status_code != 200:
        print(f"  {index}: HTTP {r.status_code} {r.text[:120]}")
        return None
    return r.json()


def main():
    key = get_search_key()
    time.sleep(PAUSE)

    out_dir = Path("scripts/explore_output")
    out_dir.mkdir(parents=True, exist_ok=True)

    for index in CANDIDATE_INDEXES:
        # Ask for 3 Chrome Hearts hits plus a count of every facet value
        # (facets = the filter options like category, condition, size).
        res = search(key, index, "query=chrome%20hearts&hitsPerPage=3&facets=%5B%22*%22%5D")
        if res is None:
            continue
        print(f"\n=== {index}: {res.get('nbHits')} hits ===")
        facets = res.get("facets", {})
        print("  facet names:", sorted(facets)[:60])
        for name in facets:
            if "categor" in name or "designer" in name or name in ("sold", "condition"):
                top = sorted(facets[name].items(), key=lambda kv: -kv[1])[:15]
                print(f"  {name}: {top}")
        (out_dir / f"{index}.json").write_text(json.dumps(res, indent=2))
        print(f"  saved full response to {out_dir / (index + '.json')}")


if __name__ == "__main__":
    main()
