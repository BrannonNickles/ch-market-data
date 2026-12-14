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


def test_second_run_same_day_keeps_first_raw_backup():
    first = {"search": ["run 1"]}
    second = {"search": ["run 2"]}

    # Run 1: first save, then the update with checks goes to the same file.
    path1 = storage.save_raw("grailed", "2026-12-10", first)
    first["checks"] = ["c1"]
    assert storage.save_raw("grailed", "2026-12-10", first, path=path1) == path1

    # Run 2 the same day gets its own file; run 1's backup is untouched.
    path2 = storage.save_raw("grailed", "2026-12-10", second)
    assert path1.name == "2026-12-10.json.gz"
    assert path2.name == "2026-12-10.run2.json.gz"
    assert storage.load_raw(path1) == {"search": ["run 1"], "checks": ["c1"]}
    assert storage.load_raw(path2) == second

    # A third run gets .run3, and sorting by name gives run order.
    path3 = storage.save_raw("grailed", "2026-12-10", {"search": ["run 3"]})
    assert path3.name == "2026-12-10.run3.json.gz"
    assert sorted(p.name for p in path1.parent.iterdir()) == [path1.name, path2.name, path3.name]


def test_run_log_gets_new_column_without_losing_old_rows():
    storage.append_rows("run_log.csv", ["date", "new"], [{"date": "2026-12-09", "new": 5}])
    storage.append_rows("run_log.csv", ["date", "new", "capped"], [{"date": "2026-12-10", "new": 7, "capped": "hats"}])
    log = storage.read_run_log()
    assert log == [{"date": "2026-12-09", "new": "5", "capped": ""},
                   {"date": "2026-12-10", "new": "7", "capped": "hats"}]


# --- sold/removed checks ---

def gone_listing(listings, listing_id=1, **row_kwargs):
    storage.apply_results(listings, "grailed", result([make_row(listing_id, **row_kwargs)]), "2026-12-09")
    storage.apply_results(listings, "grailed", result(gone=[str(listing_id)]), "2026-12-10")
    return listings[("grailed", str(listing_id))]


def test_sold_check_saves_real_sold_price():
    listings = {}
    row = gone_listing(listings, price=1139)
    sold = {"status": "sold", "sold_price": 880.0, "sold_at": "2025-06-30", "sold_shipping_price": 75.0}
    storage.apply_checks(listings, "grailed", {"1": sold}, "2026-12-10")
    assert row["status"] == "sold"
    assert (row["sold_price"], row["sold_at"], row["sold_shipping_price"]) == (880.0, "2025-06-30", 75.0)
    assert row["last_price"] == 1139  # asking price kept next to the sold price
    assert row["checked_at"] == "2026-12-10"
    assert not storage.needs_check(row)


def test_removed_check():
    listings = {}
    row = gone_listing(listings)
    storage.apply_checks(listings, "grailed", {"1": {"status": "removed"}}, "2026-12-10")
    assert row["status"] == "removed" and row["sold_price"] in (None, "")


def test_failed_check_retries_then_gives_up():
    listings = {}
    row = gone_listing(listings)
    for day in ("2026-12-10", "2026-12-11", "2026-12-12"):
        assert storage.needs_check(row)
        storage.apply_checks(listings, "grailed", {"1": None}, day)
    assert row["status"] == "gone"
    assert row["check_attempts"] == config.MAX_CHECK_ATTEMPTS
    assert not storage.needs_check(row)  # stops trying after 3 failures


def test_confirmed_sale_is_never_flagged_as_relist():
    listings = {}
    gone_listing(listings, 1, title="Chrome Hearts Cross Ring")
    storage.apply_checks(listings, "grailed", {"1": {"status": "sold", "sold_price": 500.0}}, "2026-12-10")
    storage.apply_results(listings, "grailed", result([make_row(2, title="Chrome Hearts Cross Ring", listed="2026-12-10")]), "2026-12-10")
    assert storage.flag_relists(listings, "2026-12-10") == 0
    assert listings[("grailed", "1")]["status"] == "sold"


def test_removed_then_reposted_is_flagged_as_relist():
    listings = {}
    gone_listing(listings, 1, title="Chrome Hearts Cross Ring")
    storage.apply_checks(listings, "grailed", {"1": {"status": "removed"}}, "2026-12-10")
    storage.apply_results(listings, "grailed", result([make_row(2, title="Chrome Hearts Cross Ring", listed="2026-12-10")]), "2026-12-10")
    assert storage.flag_relists(listings, "2026-12-10") == 1
    assert listings[("grailed", "1")]["status"] == "relisted"


def test_old_csv_without_new_columns_still_loads(tmp_path):
    path = tmp_path / "old.csv"
    path.write_text("platform,listing_id,title,last_price,first_price,price_drops,status\n"
                    "grailed,7,Ring,500.0,500.0,0,gone\n")
    row = storage.load_listings(path)[("grailed", "7")]
    assert row["check_attempts"] is None and storage.needs_check(row)


def test_older_listing_is_never_a_relist_of_a_newer_one():
    # Seen live: a seller has two near-identical caps; the newer one vanished.
    # The older one (smaller ID) must not be called its repost.
    listings = {}
    storage.apply_results(listings, "grailed", result([
        make_row(100, title="Chrome Hearts CH Embroidered Baseball Cap", listed="2026-12-09"),
        make_row(200, title="Chrome Hearts CH Embroidered Baseball Cap", listed="2026-12-09"),
    ]), "2026-12-09")
    storage.apply_results(listings, "grailed", result(gone=["200"]), "2026-12-09")
    assert storage.flag_relists(listings, "2026-12-09") == 0
    assert listings[("grailed", "200")]["status"] == "gone"


def test_shipping_is_saved_and_updated_but_not_wiped_by_a_lookup_without_it():
    listings = {}
    storage.apply_results(listings, "grailed", result([make_row(1, shipping=15.0)]), "2026-12-09")
    assert listings[("grailed", "1")]["shipping"] == 15.0
    storage.apply_results(listings, "grailed", result(updates={"1": {"last_price": 500.0, "shipping": 20.0}}), "2026-12-10")
    assert listings[("grailed", "1")]["shipping"] == 20.0
    storage.apply_results(listings, "grailed", result(updates={"1": {"last_price": 500.0}}), "2026-12-11")
    assert listings[("grailed", "1")]["shipping"] == 20.0


def test_seller_listing_posted_earlier_is_not_a_relist():
    # Seen live (2026-12-12): a big store's cap sold, and an older cap of theirs with
    # a similar title, posted weeks before and still up, was called its repost.
    # Our collector first saw both on the same first run, so "first seen" can't tell them apart.
    listings = {}
    storage.apply_results(listings, "grailed", result([
        make_row(100, title="Chrome Hearts Trucker Cap Leather Patch Hat", listed="2026-11-20"),
        make_row(200, title="Chrome Hearts Trucker Cap with Leather Patch", listed="2026-11-28"),
    ]), "2026-12-09")
    storage.apply_results(listings, "grailed", result(gone=["100"]), "2026-12-12")
    assert storage.flag_relists(listings, "2026-12-12") == 0
    assert listings[("grailed", "100")]["status"] == "gone"  # so it still gets its sold/removed check
    assert listings[("grailed", "200")]["likely_relist_of"] in ("", None)


def test_repost_on_the_last_day_seen_is_a_relist():
    # Deleted and reposted the same day, after that day's collect: still a relist.
    listings = {}
    storage.apply_results(listings, "grailed", result([make_row(1, title="Chrome Hearts Cross Ring")]), "2026-12-09")
    storage.apply_results(listings, "grailed", result([make_row(1, title="Chrome Hearts Cross Ring")]), "2026-12-10")
    storage.apply_results(listings, "grailed",
                          result([make_row(2, title="Chrome Hearts Cross Ring", listed="2026-12-10")], gone=["1"]),
                          "2026-12-11")
    assert listings[("grailed", "1")]["last_seen"] == "2026-12-10"
    assert storage.flag_relists(listings, "2026-12-11") == 1
    assert listings[("grailed", "1")]["status"] == "relisted"


def test_repost_without_a_posting_date_is_not_a_relist():
    listings = {}
    gone_listing(listings, 1, title="Chrome Hearts Cross Ring")
    storage.apply_results(listings, "grailed", result([make_row(2, title="Chrome Hearts Cross Ring", listed="")]), "2026-12-10")
    assert storage.flag_relists(listings, "2026-12-10") == 0
