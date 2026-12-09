"""Tests for merging, price history, gone listings and relist detection. No internet needed."""

import pytest

import config
import storage


def make_row(listing_id, price=500.0, title="Chrome Hearts Cross Ring", seller="1", listed="2026-12-01", **extra):
    row = {
        "platform": "grailed", "listing_id": str(listing_id), "url": f"u/{listing_id}",
        "title": title, "category": "jewelry", "size": "one size", "condition": "used",
        "seller_id": seller, "last_price": price, "first_price": price, "price_drops": 0,
        "status": "active", "listed_at": listed, "photo_url": "",
    }
    row.update(extra)
    return row


def result(rows=(), updates=None, gone=()):
    return {"rows": list(rows), "updates": updates or {}, "gone_ids": list(gone)}


@pytest.fixture(autouse=True)
def temp_data_dir(tmp_path, monkeypatch):
    """Every test writes to its own throwaway folder, never the real data/."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))


def test_new_listing_gets_dates():
    listings = {}
    storage.apply_results(listings, "grailed", result([make_row(1)]), "2026-12-09")
    row = listings[("grailed", "1")]
    assert row["first_seen"] == row["last_seen"] == "2026-12-09"
    assert row["status"] == "active"


def test_same_listing_twice_is_not_duplicated():
    listings = {}
    storage.apply_results(listings, "grailed", result([make_row(1)]), "2026-12-09")
    storage.apply_results(listings, "grailed", result([make_row(1)]), "2026-12-10")
    assert len(listings) == 1
    assert listings[("grailed", "1")]["first_seen"] == "2026-12-09"
    assert listings[("grailed", "1")]["last_seen"] == "2026-12-10"


def test_price_drop_is_counted_and_logged_first_price_kept():
    listings = {}
    storage.apply_results(listings, "grailed", result([make_row(1, price=500)]), "2026-12-09")
    changes = storage.apply_results(listings, "grailed", result(updates={"1": {"last_price": 450.0}}), "2026-12-10")
    row = listings[("grailed", "1")]
    assert row["last_price"] == 450.0
    assert row["first_price"] == 500.0
    assert row["price_drops"] == 1
    assert changes == [{"platform": "grailed", "listing_id": "1", "date": "2026-12-10", "old_price": 500.0, "new_price": 450.0}]


def test_price_increase_is_logged_but_not_a_drop():
    listings = {}
    storage.apply_results(listings, "grailed", result([make_row(1, price=500)]), "2026-12-09")
    changes = storage.apply_results(listings, "grailed", result([make_row(1, price=550)]), "2026-12-10")
    assert listings[("grailed", "1")]["price_drops"] == 0
    assert len(changes) == 1


def test_gone_listing_keeps_last_price():
    listings = {}
    storage.apply_results(listings, "grailed", result([make_row(1, price=500)]), "2026-12-09")
    storage.apply_results(listings, "grailed", result(gone=["1"]), "2026-12-12")
    row = listings[("grailed", "1")]
    assert row["status"] == "gone"
    assert row["gone_at"] == "2026-12-12"
    assert row["last_price"] == 500.0


def test_gone_listing_that_reappears_is_active_again():
    listings = {}
    storage.apply_results(listings, "grailed", result([make_row(1)]), "2026-12-09")
    storage.apply_results(listings, "grailed", result(gone=["1"]), "2026-12-10")
    storage.apply_results(listings, "grailed", result([make_row(1)]), "2026-12-11")
    assert listings[("grailed", "1")]["status"] == "active"
    assert listings[("grailed", "1")]["gone_at"] == ""


def test_relist_same_seller_similar_title_is_flagged():
    listings = {}
    storage.apply_results(listings, "grailed", result([make_row(1, title="Chrome Hearts Cross Ring Size 8")]), "2026-12-01")
    storage.apply_results(listings, "grailed", result(gone=["1"]), "2026-12-05")
    storage.apply_results(listings, "grailed",
                          result([make_row(2, title="Chrome Hearts Cross Ring sz 8", listed="2026-12-05")]), "2026-12-05")
    assert storage.flag_relists(listings, "2026-12-05") == 1
    assert listings[("grailed", "1")]["status"] == "relisted"
    assert listings[("grailed", "2")]["likely_relist_of"] == "1"


def test_different_seller_is_not_a_relist():
    listings = {}
    storage.apply_results(listings, "grailed", result([make_row(1, seller="1")]), "2026-12-01")
    storage.apply_results(listings, "grailed", result(gone=["1"]), "2026-12-05")
    storage.apply_results(listings, "grailed", result([make_row(2, seller="2", listed="2026-12-05")]), "2026-12-05")
    assert storage.flag_relists(listings, "2026-12-05") == 0
    assert listings[("grailed", "1")]["status"] == "gone"


def test_different_title_same_seller_is_not_a_relist():
    listings = {}
    storage.apply_results(listings, "grailed", result([make_row(1, title="Chrome Hearts Cross Ring")]), "2026-12-01")
    storage.apply_results(listings, "grailed", result(gone=["1"]), "2026-12-05")
    storage.apply_results(listings, "grailed",
                          result([make_row(2, title="Chrome Hearts Horseshoe Trucker Hat", listed="2026-12-05")]), "2026-12-05")
    assert storage.flag_relists(listings, "2026-12-05") == 0


def test_csv_round_trip(tmp_path):
    listings = {}
    storage.apply_results(listings, "grailed", result([make_row(1, price=640.5), make_row(22)]), "2026-12-09")
    storage.save_listings(listings)
    loaded = storage.load_listings()
    assert loaded[("grailed", "1")]["last_price"] == 640.5
    assert loaded[("grailed", "22")]["price_drops"] == 0
    assert loaded.keys() == listings.keys()


def test_raw_backup_round_trip():
    payload = {"search": [{"hits": [{"id": 1}]}]}
    path = storage.save_raw("grailed", "2026-12-09", payload)
    assert path.name == "2026-12-09.json.gz"
    assert storage.load_raw(path) == payload


def test_run_log_gets_new_column_without_losing_old_rows():
    storage.append_rows("run_log.csv", ["date", "new"], [{"date": "2026-12-09", "new": 5}])
    storage.append_rows("run_log.csv", ["date", "new", "capped"], [{"date": "2026-12-10", "new": 7, "capped": "hats"}])
    log = storage.read_run_log()
    assert log == [{"date": "2026-12-09", "new": "5", "capped": ""},
                   {"date": "2026-12-10", "new": "7", "capped": "hats"}]
