"""
Try the red-flag check on one real Grailed listing and print what the alert
would show. Nothing is posted to Discord and nothing is saved.

  .venv/bin/python scripts/try_redflags.py LISTING_ID "Watchlist name"
  .venv/bin/python scripts/try_redflags.py LISTING_ID "Watchlist name" --no-ai   # only print what Claude would get

Makes two requests to Grailed's listing API (details, then title and price). Without
--no-ai it also makes one Claude Haiku call (about $0.002, see the README's
red-flag entry) and needs ANTHROPIC_API_KEY set.
"""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import redflags  # noqa: E402
import watchlist  # noqa: E402
from collectors import grailed  # noqa: E402


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    listing_id, name, no_ai = argv[0], argv[1], "--no-ai" in argv
    rows = {r["name"]: r for r in watchlist.load_watchlist()}
    if name not in rows:
        print(f"No watchlist row named {name!r}. Names:\n  " + "\n  ".join(rows))
        return 1
    row = rows[name]

    client = grailed.GrailedClient()
    result, details = client.fetch_listing_details(listing_id)
    if result != "ok":
        print(f"Grailed: {result} {details or ''}")
        return 1
    # The alert normally gets these from the search result; the listing page has the same price.
    _, record = client.fetch_listing(listing_id)
    listing = {"listing_id": listing_id, "title": record["title"], "price": float(record["price"]),
               "shipping": 0.0, "size": ""}

    if no_ai:
        content = redflags.build_request(listing, row, details, date.today())
        print(content[0]["text"])
        print(f"\n+ {sum(b['type'] == 'image' for b in content)} photos")
        return 0
    embed = {"title": "(alert title)", "fields": [{"name": "🔍 Match", "value": name, "inline": False}]}
    redflags.add_red_flags(embed, listing, row, client)
    print(embed["title"])
    for f in embed["fields"]:
        print(f"\n{f['name']}\n{f['value']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
