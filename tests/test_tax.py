"""
Sales tax in the offer math: tax is part of what we pay, so the max offer
must leave room for it and the 30% / 25% returns must still hold after tax.
"""

from pathlib import Path

import pytest

import config
import hunt
import offers
import watchlist

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def tax_on(monkeypatch):
    monkeypatch.setattr(config, "SALES_TAX_RATE", 0.07)  # overrides conftest's "no tax" default
    monkeypatch.setattr(config, "TAX_SHIPPING", True)
    monkeypatch.setattr(config, "WATCHLIST_CSV", str(REPO / "tests/fixtures/watchlist.csv"))  # frozen copy: prices don't move under the tests


def test_tax_on_price_and_shipping_only_if_set(monkeypatch):
    assert offers.sales_tax(1000, 20) == pytest.approx(71.40)
    assert offers.total_cost(1000, 20) == pytest.approx(1091.40)
    monkeypatch.setattr(config, "TAX_SHIPPING", False)
    assert offers.sales_tax(1000, 20) == pytest.approx(70.00)
    assert offers.total_cost(1000, 20) == pytest.approx(1090.00)


@pytest.mark.parametrize("tax_shipping", [True, False])
@pytest.mark.parametrize("typical,shipping", [(741, 15), (2055, 0), (375, 25), (1936, 40)])
@pytest.mark.parametrize("target", [0.30, 0.25])
def test_max_offer_keeps_the_return_true_after_tax(monkeypatch, tax_shipping, typical, shipping, target):
    monkeypatch.setattr(config, "TAX_SHIPPING", tax_shipping)
    offer = offers.max_offer(typical, target, shipping)
    cost = offers.total_cost(offer, shipping)
    net = offers.net_after_selling(typical)
    assert (net - cost) / cost >= target  # the return holds with tax paid
    assert offers.total_cost(offer + 1, shipping) > offers.max_total_cost(typical, target)  # and $1 more breaks it


def test_tax_lowers_the_max_offer():
    with_tax = offers.max_offer(741, 0.30, 15)
    config.SALES_TAX_RATE = 0.0
    assert with_tax < offers.max_offer(741, 0.30, 15)


def test_price_tiers_use_the_total_with_tax():
    row = next(r for r in watchlist.load_watchlist() if r["name"] == "Horseshoe Old English Sweatpants")
    line = watchlist.price_line(row)  # $488 (usual_low)
    listing = {"price": 460.0, "shipping": 15.0}  # $475 before tax, $508.25 with 7% on both
    assert 460 + 15 <= line < watchlist.total_price(listing)
    assert watchlist.price_tier(watchlist.total_price(listing), row, config.OFFER_TARGET_RATIO_HOURLY) == "offer target"


def test_alert_shows_estimated_tax():
    row = next(r for r in watchlist.load_watchlist() if r["name"] == "Horseshoe Old English Sweatpants")
    l = {"listing_id": "1", "url": "https://www.grailed.com/listings/1", "title": "Horseshoe sweatpants",
         "category": "bottoms", "price": 560.0, "shipping": 15.0, "photo_url": ""}
    match = {"watchlist_name": row["name"], "confidence": "high", "reason": "ok", "flag": ""}
    f = {x["name"]: x["value"] for x in hunt.build_alert(l, row, match)["fields"]}
    assert f["🏷️ Listing"] == "$560 + $15 ship + $40 est. tax = **$615**"
    o30 = offers.max_offer(741, 0.30, 15)
    assert f"30%: ${o30:,}" in f["💰 Max offer"]
