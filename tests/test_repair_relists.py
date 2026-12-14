"""Tests for the one-off 2026-12-14 relist repair. No internet needed."""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "repair", Path(__file__).resolve().parent.parent / "scripts" / "repair_relists_2026_12_14.py")
repair = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repair)


def row(listing_id, status, listed_at, last_seen="2026-12-11", **extra):
    r = {"platform": "grailed", "listing_id": str(listing_id), "status": status, "listed_at": listed_at,
         "last_seen": last_seen, "gone_at": "2026-12-12", "likely_relist_of": "", "check_plan": "",
         "checked_at": ""}
    r.update(extra)
    return r


def as_dict(*rows):
    return {("grailed", r["listing_id"]): r for r in rows}


def test_partner_posted_earlier_goes_back_to_gone():
    listings = as_dict(row(1, "relisted", "2026-11-20"), row(2, "active", "2026-11-28", likely_relist_of="1"))
    repair.repair(listings)
    assert listings[("grailed", "1")]["status"] == "gone"
    assert listings[("grailed", "2")]["likely_relist_of"] == ""


def test_already_checked_goes_back_to_removed():
    listings = as_dict(row(1, "relisted", "2026-11-20", checked_at="2026-12-12"),
                       row(2, "active", "2026-11-28", likely_relist_of="1"))
    repair.repair(listings)
    assert listings[("grailed", "1")]["status"] == "removed"


def test_real_repost_is_kept_and_second_run_changes_nothing():
    listings = as_dict(row(1, "relisted", "2026-11-20"), row(2, "active", "2026-12-11", likely_relist_of="1"),
                       row(3, "relisted", "2026-11-20"), row(4, "active", "2026-11-01", likely_relist_of="3"))
    repair.repair(listings)
    assert listings[("grailed", "1")]["status"] == "relisted"
    assert listings[("grailed", "2")]["likely_relist_of"] == "1"
    assert repair.repair(listings)["back to gone (will be checked)"] == 0
