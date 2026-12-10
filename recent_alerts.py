"""
Recent alerts from all three scans (hourly hunter, daily post, backlog scan),
so a new alert can warn about a likely duplicate listing: the same asking
price and a very similar title to a listing alerted in the last 24 hours.
That's usually one seller posting the same piece twice.

WHERE IT LIVES
data/recent_alerts/hourly.csv, daily.csv and backlog.csv, in the private data
repo. Each scan reads all three but writes only its own file, so two scans
saving at the same time (the hourly hunt during the daily collect) never edit
the same file and git can always combine their saves.

WHAT IS SAVED
Only what the warning needs: listing ID, link, title, asking price, when it was
alerted and by which scan. No seller details. Rows older than KEEP_HOURS are
dropped each time a scan saves its file.

Already-sent Discord messages are never edited: only the new alert gets the warning.
"""

import csv
from datetime import datetime, timedelta
from pathlib import Path

import config
import storage

COLUMNS = ["listing_id", "url", "title", "price", "alerted_at", "source"]
SOURCES = ("hourly", "daily", "backlog")
KEEP_HOURS = 48  # rows kept in each file (the warning only looks back DUPLICATE_WINDOW_HOURS)


def path(source):
    return Path(config.DATA_DIR) / "recent_alerts" / f"{source}.csv"


def _read(source):
    p = path(source)
    if not p.exists():
        return []
    with p.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load(now):
    """Every scan's alerts from the last DUPLICATE_WINDOW_HOURS, newest first."""
    since = now - timedelta(hours=config.DUPLICATE_WINDOW_HOURS)
    rows = []
    for source in SOURCES:
        for r in _read(source):
            r["when"] = datetime.fromisoformat(r["alerted_at"])
            if since <= r["when"] <= now:
                rows.append(r)
    return sorted(rows, key=lambda r: r["when"], reverse=True)


def entry(listing, source, now):
    """The record for one sent alert (added to the in-memory list right away, so one run can't post two duplicates unwarned)."""
    return {"listing_id": str(listing["listing_id"]), "url": listing.get("url") or "", "title": listing["title"],
            "price": f"{float(listing['price']):.2f}", "alerted_at": now.isoformat(), "source": source, "when": now}


def find_duplicate(listing, recent):
    """
    The most recent earlier alert for a DIFFERENT listing with the same asking
    price and a very similar title (same test as relist detection:
    RELIST_TITLE_SIMILARITY), or None. `recent` comes from load(), newest first.
    """
    for r in recent:
        if r["listing_id"] == str(listing["listing_id"]):
            continue  # the same listing alerted again (e.g. a price drop) isn't a duplicate
        if abs(float(r["price"]) - float(listing["price"])) < 0.005 and storage.titles_similar(r["title"], listing["title"]):
            return r
    return None


def warning(dup, now):
    """The line for the alert's "Check before offering" field."""
    hours = max(0, (now - dup["when"]).total_seconds() / 3600)
    ago = "under an hour ago" if hours < 1 else f"{hours:.0f}h ago"
    source = {"hourly": "hourly hunt", "daily": "daily post", "backlog": "backlog scan"}.get(dup["source"], dup["source"])
    title = dup["title"] if len(dup["title"]) <= 60 else dup["title"][:57] + "..."
    link = f"[{title}]({dup['url']})" if dup.get("url") else title
    return f"⚠️ Possible duplicate listing (same seller?): same price and a very similar title to {link}, alerted {ago} ({source})."


def save(source, new_entries, now):
    """Add this scan's sent alerts to its own file and drop rows older than KEEP_HOURS."""
    keep_since = now - timedelta(hours=KEEP_HOURS)
    old = _read(source)
    rows = [r for r in old if datetime.fromisoformat(r["alerted_at"]) >= keep_since]
    if not new_entries and len(rows) == len(old):
        return  # nothing new and nothing expired: leave the file alone (no empty commits)
    rows += [{k: e[k] for k in COLUMNS} for e in new_entries]
    p = path(source)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
