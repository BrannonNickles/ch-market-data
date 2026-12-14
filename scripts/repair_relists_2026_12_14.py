"""
One-off repair for the relist bug fixed on 2026-12-14 (see README Roadmap).

Before the fix, a listing could be called the "repost" of a sold or removed
listing even though the seller had posted it earlier, while the old one was
still up. Those old listings were marked "relisted" and never got their
sold/removed check, so real sales were missed.

For every "relisted" listing whose partner (the listing pointing to it with
likely_relist_of) fails the new rule (storage.reposted_after_last_seen):
  - the old listing goes back to "gone" with a blank check plan, so the next
    daily collect plans and checks it like any other gone listing.
    If a Grailed check had already said "removed" (checked_at is set), it goes
    back to "removed" instead: no need to ask Grailed again.
  - the partner's likely_relist_of is cleared.
Relists Grailed itself linked (no partner in our data) are left alone.
No requests to Grailed. Running it twice changes nothing the second time.

Dry run (prints counts, saves nothing):  .venv/bin/python scripts/repair_relists_2026_12_14.py
Apply:                                    .venv/bin/python scripts/repair_relists_2026_12_14.py --apply
"""

import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import storage  # noqa: E402


def repair(listings):
    """Fix the false relists in `listings` (changed in place). Returns a Counter of what changed."""
    counts = collections.Counter()
    for new in listings.values():
        old_id = new.get("likely_relist_of")
        if not old_id:
            continue
        old = listings.get((new["platform"], str(old_id)))
        if old is None or old["status"] != "relisted":
            continue
        counts["relist pairs checked"] += 1
        if storage.reposted_after_last_seen(new, old):
            counts["kept as relisted (passes the new rule)"] += 1
            continue
        new["likely_relist_of"] = ""
        if old.get("checked_at"):
            old["status"] = "removed"  # Grailed's own check had already said removed
            counts["back to removed"] += 1
        else:
            old["status"] = "gone"
            old["check_plan"] = ""  # the next collect decides check / skip_price / skip_sample
            counts["back to gone (will be checked)"] += 1
    return counts


def main():
    apply = "--apply" in sys.argv
    listings = storage.load_listings()
    before = collections.Counter(l["status"] for l in listings.values())
    counts = repair(listings)
    after = collections.Counter(l["status"] for l in listings.values())
    for k, v in counts.items():
        print(f"{k}: {v}")
    print("status before:", dict(before))
    print("status after: ", dict(after))
    if apply:
        storage.save_listings(listings)
        print("Saved data/listings.csv")
    else:
        print("Dry run: nothing saved. Add --apply to save.")


if __name__ == "__main__":
    main()
