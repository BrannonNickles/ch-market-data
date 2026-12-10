"""
Send ONE test alert to Discord, to see the alert format before it goes live.

Uses a real listing from data/listings.csv (an offer target from the daily
post's list, or the first backlog candidate) and our own numbers. No Grailed
or Claude requests: the "match" is the keyword pre-filter's guess, marked as a test.

The webhook link is a secret, so it is never typed on the command line or saved:
  python scripts/send_test_alert.py [listing_id]
asks for it (input hidden), or reads BACKLOG_WEBHOOK_URL if it is already set.
"""

import getpass
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import alerts  # noqa: E402
import backlog  # noqa: E402
import offer_targets as ot  # noqa: E402
import storage  # noqa: E402
import watchlist  # noqa: E402


EXAMPLE_ID = "112558914"  # "CHROME HEARTS Floral Logo Zip Up Hoodie Size XS", an offer target in the backlog


def pick(today, listing_id=EXAMPLE_ID):
    """The given listing if it is still a candidate, else the first offer target with an alert note."""
    listings = storage.load_listings()
    rows = watchlist.load_watchlist()
    candidates = backlog.find_candidates(listings, rows, {}, today)
    candidates.sort(key=lambda c: (c[0]["listing_id"] != listing_id, not c[1][0]["alert_note"],
                                   backlog.tier(c[0], c[1][0]) != "offer target"))
    return candidates[0][0], candidates[0][1][0]


def main():
    today = datetime.now(timezone.utc).date()
    listing, row = pick(today, *sys.argv[1:2])
    match = {"watchlist_name": row["name"], "confidence": "medium",
             "reason": "TEST ALERT: keyword match only, Claude was not asked.", "flag": ""}
    embed = ot.full_alert(listing, row, match, backlog.ratio_for(listing))
    url = os.environ.get("BACKLOG_WEBHOOK_URL") or getpass.getpass("Paste the #ch-backlog webhook URL (hidden): ").strip()
    if not url:
        print("No webhook URL given; nothing sent.")
        return 1
    ok = alerts.post_paced(url, {"content": "Test alert (new format). Not a real alert.", "embeds": [embed]})
    print("Sent." if ok else "Not sent: see the message above.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
