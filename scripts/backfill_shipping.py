"""
One-off: fill the new `shipping` column of data/listings.csv from the raw
backups we already have (data/raw/grailed/*.json.gz hold every search result
in full, shipping included). No requests to Grailed.

Listings not found in any backup keep a blank shipping until the daily
collect's lookup fills it in.

Run once:  .venv/bin/python scripts/backfill_shipping.py
"""

import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import storage  # noqa: E402
from collectors.grailed import us_shipping  # noqa: E402


def main():
    listings = storage.load_listings()
    shipping = {}
    # Oldest backup first, so the newest value wins.
    for path in sorted(Path(config.DATA_DIR, "raw", "grailed").glob("*.json.gz")):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            raw = json.load(f)
        for page in raw.get("search", []):
            for hit in page["response"].get("hits", []):
                shipping[str(hit["id"])] = us_shipping(hit)
    filled = 0
    for (platform, listing_id), row in listings.items():
        if platform == "grailed" and row.get("shipping") is None and listing_id in shipping:
            row["shipping"] = shipping[listing_id]
            filled += row["shipping"] is not None
    storage.save_listings(listings)
    print(f"filled shipping for {filled} of {len(listings)} listings")


if __name__ == "__main__":
    main()
