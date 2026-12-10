"""
Supervisor: runs every collector once, merges results into data/, and alerts
Discord when something breaks or looks off.

HOW TO RUN
    .venv/bin/python run_all.py

ORDER OF ONE RUN, PER PLATFORM
1. collect(): new listings + which tracked ones are gone
2. relist detection (no requests): same-seller reposts become "relisted"
3. plan_checks(): decide which gone listings get a sold/removed check
   (price floor and clothing sample, see config.py)
4. check(): one request per planned listing, newest first, capped per run
5. relist detection again, for listings the check said were removed

To add a platform later (e.g. eBay in Phase 4), write collectors/ebay.py with
the same collect(), check() and make_client() functions and add it to COLLECTORS.
"""

import sys
import traceback
from datetime import datetime, timezone

import config
import storage
from alerts import send_discord
from collectors import grailed

# platform name -> its collector module
COLLECTORS = {
    "grailed": grailed,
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


def size_warnings(listings_csv_mb):
    """listings.csv must stay under GitHub's 100 MB file limit; warn early."""
    if listings_csv_mb >= config.LISTINGS_CSV_WARN_MB:
        return [f"data/listings.csv is {listings_csv_mb:.1f} MB (warning level {config.LISTINGS_CSV_WARN_MB} MB, "
                f"GitHub's limit is 100 MB). Time to do the README's 'Storage upkeep' item."]
    return []


def run_platform(platform, module, listings, today):
    """Run one platform's collector start to finish. Returns (counts, number of price changes)."""
    client = module.make_client()
    known = [lid for (p, lid) in listings if p == platform]
    active = [lid for (p, lid), row in listings.items() if p == platform and row["status"] == "active"]

    # 1. New listings and which tracked ones are gone.
    result = module.collect(known, active, client=client)
    # Backup first, before any converting. A second run on the same day gets its own file.
    raw_path = storage.save_raw(platform, today, result["raw"])
    changes = storage.apply_results(listings, platform, result, today)
    storage.append_rows("price_changes.csv", storage.PRICE_CHANGE_COLUMNS, changes)

    # 2. Relists first: these cost no request.
    relisted = storage.flag_relists(listings, today)

    # 3 + 4. Decide which gone listings to check, then check them (newest first, capped).
    skipped = storage.plan_checks(listings, platform)
    queue, backlog = storage.check_queue(listings, platform, config.MAX_SOLD_CHECKS_PER_RUN)
    checked = module.check(queue, client=client)
    storage.apply_checks(listings, platform, checked["checks"], today)
    result["raw"]["checks"] = checked["raw"]
    storage.save_raw(platform, today, result["raw"], path=raw_path)  # same file again, now with the checks

    # 5. Listings the check called "removed" may be reposts too.
    relisted += storage.flag_relists(listings, today)

    outcomes = [o["status"] if o else "failed" for o in checked["checks"].values()]
    relisted += outcomes.count("relisted")  # ones Grailed itself linked to a repost
    counts = {
        **result["counts"], **skipped,
        "checked": len(outcomes), "sold": outcomes.count("sold"), "removed": outcomes.count("removed"),
        "check_failed": outcomes.count("failed"), "check_backlog": backlog,
        "relisted": relisted, "requests": client.request_count,
    }
    return counts, len(changes)


def main():
    today = datetime.now(timezone.utc).date().isoformat()
    listings = storage.load_listings()
    history = storage.read_run_log()
    problems, logs = [], []

    for platform, module in COLLECTORS.items():
        log = {"date": today, "platform": platform}
        try:
            counts, n_changes = run_platform(platform, module, listings, today)
            log.update(counts)
            print(f"{platform}: {counts}, price changes: {n_changes}")
            problems += health_warnings(platform, counts, history)
        except Exception as e:
            # One collector breaking must not stop the others.
            traceback.print_exc()
            log["error"] = f"{type(e).__name__}: {e}"[:300]
            problems.append(f"{platform} collector failed: {log['error']}")
        logs.append(log)

    storage.save_listings(listings)
    size_mb = storage.file_size_mb("listings.csv")
    print(f"Saved {len(listings)} listings to {config.DATA_DIR}/listings.csv ({size_mb} MB)")
    problems += size_warnings(size_mb)
    for log in logs:
        log["listings_csv_mb"] = size_mb
    storage.append_rows("run_log.csv", storage.RUN_LOG_COLUMNS, logs)

    if problems:
        send_discord("⚠️ CH Market Data run on " + today + ":\n- " + "\n- ".join(problems))
    # A failed collector makes the run show red in GitHub Actions; low-count warnings don't.
    return 1 if any("failed" in p for p in problems) else 0


if __name__ == "__main__":
    sys.exit(main())
