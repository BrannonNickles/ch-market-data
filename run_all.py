"""
Supervisor: runs every collector once, merges results into data/, and alerts
Discord when something breaks or looks off.

HOW TO RUN
    .venv/bin/python run_all.py

To add a platform later (e.g. eBay in Phase 5), write collectors/ebay.py with
the same `collect(known_ids, active_ids, unchecked_gone_ids)` function and add it to COLLECTORS.
"""

import sys
import traceback
from datetime import datetime, timezone

import config
import storage
from alerts import send_discord
from collectors import grailed

# platform name -> its collect() function
COLLECTORS = {
    "grailed": grailed.collect,
}


def health_warnings(platform, counts, history):
    """
    Spot runs that "worked" but look wrong, e.g. a site change that makes the
    search return nothing. Compares today's numbers with recent runs.
    """
    warnings = []
    for field in ("seen_in_search", "still_active"):
        today = counts.get(field, 0)
        past = [int(r[field]) for r in history if r["platform"] == platform and not r.get("error") and r.get(field)]
        past = past[-config.LOW_COUNT_LOOKBACK_RUNS:]
        if today == 0:
            warnings.append(f"{platform}: {field} is 0 today")
        elif past:
            average = sum(past) / len(past)
            if today < average * config.LOW_COUNT_RATIO:
                warnings.append(f"{platform}: {field} is {today}, under {config.LOW_COUNT_RATIO:.0%} of the recent average ({average:.0f})")
    # The collector hit its page limit, so some new listings may be missing.
    if counts.get("capped"):
        warnings.append(f"{platform}: hit the page limit for {counts['capped']}; some new listings may be missed "
                        f"(raise MAX_PAGES_PER_CATEGORY in config.py if this keeps happening)")
    # Lots of listings vanishing in one day usually means our lookup broke, not a sales boom.
    checked = counts.get("still_active", 0) + counts.get("gone", 0)
    if checked >= 50 and counts.get("gone", 0) > checked * 0.5:
        warnings.append(f"{platform}: {counts['gone']} of {checked} tracked listings disappeared today")
    # Most sold/removed checks failing usually means the listing address started blocking us.
    tried, failed = counts.get("checked", 0), counts.get("check_failed", 0)
    if tried >= 5 and failed > tried * 0.5:
        warnings.append(f"{platform}: {failed} of {tried} sold/removed checks failed; listings stay 'gone' until a check works")
    if counts.get("check_backlog"):
        warnings.append(f"{platform}: {counts['check_backlog']} gone listings are waiting for a sold/removed check "
                        f"(MAX_SOLD_CHECKS_PER_RUN in config.py); they carry over to the next run")
    return warnings


def main():
    today = datetime.now(timezone.utc).date().isoformat()
    listings = storage.load_listings()
    history = storage.read_run_log()
    problems = []

    for platform, collect in COLLECTORS.items():
        known = [lid for (p, lid) in listings if p == platform]
        active = [lid for (p, lid), row in listings.items() if p == platform and row["status"] == "active"]
        unchecked = [lid for (p, lid), row in listings.items() if p == platform and storage.needs_check(row)]
        log = {"date": today, "platform": platform}
        try:
            result = collect(known, active, unchecked)
            storage.save_raw(platform, today, result["raw"])  # backup first, before any converting
            changes = storage.apply_results(listings, platform, result, today)
            storage.append_rows("price_changes.csv", storage.PRICE_CHANGE_COLUMNS, changes)
            # Relists: ones Grailed itself linked, plus our same-seller/similar-title check.
            relisted_by_grailed = sum(1 for o in result.get("checks", {}).values() if o and o["status"] == "relisted")
            relisted = relisted_by_grailed + storage.flag_relists(listings, today)
            counts = {**result["counts"], "relisted": relisted}
            log.update(counts)
            print(f"{platform}: {counts}, price changes: {len(changes)}")
            problems += health_warnings(platform, counts, history)
        except Exception as e:
            # One collector breaking must not stop the others.
            traceback.print_exc()
            log["error"] = f"{type(e).__name__}: {e}"[:300]
            problems.append(f"{platform} collector failed: {log['error']}")
        storage.append_rows("run_log.csv", storage.RUN_LOG_COLUMNS, [log])

    storage.save_listings(listings)
    print(f"Saved {len(listings)} listings to {config.DATA_DIR}/listings.csv")

    if problems:
        send_discord("⚠️ CH Market Data run on " + today + ":\n- " + "\n- ".join(problems))
    # A failed collector makes the run show red in GitHub Actions; low-count warnings don't.
    return 1 if any("failed" in p for p in problems) else 0


if __name__ == "__main__":
    sys.exit(main())
