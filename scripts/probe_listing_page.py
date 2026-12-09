"""
Access test (one-off): can a plain script read a public Grailed listing page?

Makes exactly two requests, 3 seconds apart, for one known sold listing:
  1. the listing web page
  2. Grailed's JSON address for the same listing
and reports whether each returned the listing data or a bot check.
It does NOT try to get past a bot check: if one appears, the answer is "no".

HOW TO RUN
    .venv/bin/python scripts/probe_listing_page.py
"""

import sys
import time

import requests

LISTING_ID = "79861580"  # a sold listing Brannon checked in a logged-out browser
URLS = {
    "page": f"https://www.grailed.com/listings/{LISTING_ID}",
    "json": f"https://www.grailed.com/api/listings/{LISTING_ID}",
}
HEADERS = {"User-Agent": "Mozilla/5.0 (CH Market Data personal research; one run per day)"}


def main():
    any_ok = False
    for name, url in URLS.items():
        r = requests.get(url, headers=HEADERS, timeout=30)
        body = r.text
        challenged = "Just a moment" in body or r.headers.get("cf-mitigated") == "challenge"
        has_sold_data = "soldPrice" in body or "sold_price" in body
        ok = r.status_code == 200 and has_sold_data and not challenged
        any_ok = any_ok or ok
        print(f"{name}: HTTP {r.status_code} | bot check: {challenged} | sold data present: {has_sold_data} | {'OK' if ok else 'BLOCKED/NO DATA'}")
        if ok and name == "json":
            data = r.json().get("data", {})
            fields = ["sold", "sold_price", "sold_at", "sold_shipping_price", "sold_price_includes_shipping",
                      "price", "deleted", "expired", "hidden", "repost_id", "reposts", "last_relist_path"]
            for f in fields:  # only market fields; never buyer or payment details
                print(f"    {f}: {data.get(f, '(not in response)')}")
        time.sleep(3)
    return 0 if any_ok else 1


if __name__ == "__main__":
    sys.exit(main())
