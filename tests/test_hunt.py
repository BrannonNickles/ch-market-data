"""
Tests for the hourly deal hunter: pre-filter, offer math, Claude matching,
alerts and memory. Offline: Grailed, Claude and Discord are all stand-ins,
so these cost nothing to run.
"""

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

import config
import hunt
import matcher
import offers
import watchlist

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def real_watchlist(monkeypatch):
    # Use the real watchlist.csv, wherever pytest is run from.
    monkeypatch.setattr(config, "WATCHLIST_CSV", str(REPO / "tests/fixtures/watchlist.csv"))  # frozen copy: prices don't move under the tests


def rows_by_name():
    return {r["name"]: r for r in watchlist.load_watchlist()}


def listing(title, price, category="hats", shipping=15, lid="1", **extra):
    return {"listing_id": lid, "url": f"https://www.grailed.com/listings/{lid}", "title": title,
            "category": category, "size": "", "price": float(price), "shipping": float(shipping),
            "photo_url": "https://media-assets.grailed.com/x", **extra}


# ---------------------------------------------------------------------------
# Watchlist and pre-filter
# ---------------------------------------------------------------------------

def test_rows_without_price_or_out_of_scope_are_skipped(tmp_path, monkeypatch):
    csv_path = tmp_path / "w.csv"
    csv_path.write_text(
        "name,category,typical_sold_price,in_collector_scope,checked_on,notes,keywords\n"
        "Priced Hat,hats,400,yes,2026-12-09,,trucker\n"
        "No Price Hat,hats,,yes,2026-12-09,,trucker\n"
        "Glasses,eyewear,1440,no,2026-12-09,,cox ucker\n"
    )
    names = [r["name"] for r in watchlist.load_watchlist(csv_path)]
    assert names == ["Priced Hat"]


def real_rows():
    """The real watchlist.csv (other tests use the frozen copy in tests/fixtures)."""
    return {r["name"]: r for r in watchlist.load_watchlist(REPO / "watchlist.csv")}


def test_real_watchlist_loads_priced_in_scope_rows():
    rows = real_rows()
    assert "Cox Ucker Glasses" not in rows  # eyewear: not collected
    assert "Cross Patch Levi's Jeans (light blue)" not in rows  # price cleared: skipped
    assert len(rows) == 23
    # Colorways that sell for different prices are their own rows (2026-12-10).
    assert rows["Horseshoe Chest Floral Cross Sleeve Zip-Up Hoodie (white)"]["short_name"] == "Horseshoe Floral Zip-Up (white)"
    assert "white is a separate row" in rows["Neck Logo Old English Sleeve Pocket Long Sleeve (black)"]["notes"]
    assert "all colorways count" in rows["CH Hollywood Patch Trucker Hat"]["notes"]
    assert "White sells ~20% lower (few sales)." in rows["Horseshoe Chest & Back Floral Cross Sleeve Pullover Hoodie"]["alert_note"]


def test_real_watchlist_uses_grailed_medians():
    # 2026-12-10: typical = median of the last 6 months' Grailed sales where there are 8+,
    # usual range = the middle half of those sales.
    rows = real_rows()
    fuck = rows["FUCK Hollywood USA Box Patch Trucker Hat"]
    assert (fuck["typical"], fuck["usual_low"], fuck["usual_high"], fuck["range_source"]) == (300, 239, 380, "grailed")
    assert rows["Baby Fat Pendant"]["typical"] == 962
    assert rows["Dagger Pendant (silver)"]["typical"] == 440  # raised only after confirming the same product page
    # Under 8 Grailed sales, or a doubtful product page: price kept, range from all stores.
    purple = rows["Stacked Logo Acrylic Watch Cap (purple)"]
    assert (purple["typical"], purple["range_source"]) == (417, "all stores")
    # The spacer row is the Forever 6mm spacer (what Chromepedia's "6mm spacer" sales actually are).
    forever = rows["Forever 6mm Spacer Ring (silver)"]
    assert (forever["typical"], forever["usual_low"], forever["usual_high"], forever["range_source"]) == (658, 591, 821, "grailed")
    assert "6mm Spacer Ring (silver)" not in rows
    assert watchlist.words_match(forever, "Chrome Hearts Forever Ring 6mm")
    assert watchlist.words_match(forever, "Chrome Hearts Forever Spacer Ring US9.5")
    assert not watchlist.words_match(forever, "Chrome Hearts 6mm Spacer Ring")  # plain spacer: different item
    assert "plain 6mm spacer" in forever["notes"]
    assert all(r["range_source"] in ("grailed", "all stores") for r in rows.values())
    assert not any("(usually $" in r["notes"] for r in rows.values())  # old ranges gone from the notes


def test_all_store_range_is_labelled_in_the_alert():
    rows = real_rows()
    purple = rows["Stacked Logo Acrylic Watch Cap (purple)"]
    l = listing("Chrome Hearts stacked beanie", 300, category="hats")
    assert "usually $330–$435 (all stores)" in fields_of(hunt.build_alert(l, purple, match(purple["name"])))["📊 Price"]
    fuck = rows["FUCK Hollywood USA Box Patch Trucker Hat"]
    price = fields_of(hunt.build_alert(l, fuck, match(fuck["name"])))["📊 Price"]
    assert "usually $239–$380 ·" in price and "all stores" not in price


def test_keywords_and_name_words():
    rows = rows_by_name()
    beanie = rows["CH Acrylic Watch Cap (black)"]
    assert watchlist.words_match(beanie, "Chrome Hearts Knit Beanie Black")
    assert watchlist.words_match(beanie, "CHROME HEARTS WATCHCAP")  # "watch cap" without the space
    assert not watchlist.words_match(beanie, "Chrome Hearts Trucker Hat")

    chain = rows["Paper Chain T-Bar Wallet Chain"]
    assert watchlist.words_match(chain, "Chrome Hearts PaperChain Necklace 24")
    assert watchlist.words_match(chain, "chrome hearts tbar chain")

    dagger = rows["Dagger Pendant (silver)"]
    assert watchlist.words_match(dagger, "Chrome Hearts Dagger Ring")  # Claude sorts rings out


def test_trucker_alone_no_longer_matches_the_hat_rows():
    rows = rows_by_name()
    cemetery, hollywood = rows["Cemetery Cross Patch Trucker Hat"], rows["CH Hollywood Patch Trucker Hat"]
    assert watchlist.words_match(cemetery, "Chrome Hearts Cemetery Cross Trucker")
    assert watchlist.words_match(hollywood, "Chrome Hearts Hollywood Trucker Hat")
    # Real titles that used to match through "trucker" or the row's name words:
    assert not watchlist.words_match(cemetery, "King taco triple cross trucker hat")
    assert not watchlist.words_match(cemetery, "Chrome Hearts Matty Boy Chomper Patch Trucker Hat")
    assert not watchlist.words_match(hollywood, "Chrome Hearts Box Patch Trucker Hat")
    assert not watchlist.words_match(hollywood, "Chrome Hearts Trucker Hat")


def test_name_words_only_for_rows_without_keywords(tmp_path):
    csv_path = tmp_path / "w.csv"
    csv_path.write_text(
        "name,category,typical_sold_price,in_collector_scope,checked_on,notes,keywords\n"
        "Cemetery Cross Patch Trucker Hat,hats,874,yes,2026-12-09,,cemetery\n"
        "Matty Boy Chomper Patch Trucker Hat,hats,600,yes,2026-12-09,,\n"
    )
    with_kw, no_kw = watchlist.load_watchlist(csv_path)
    assert with_kw["keywords_only"] and not no_kw["keywords_only"]
    title = "Chrome Hearts Cross Patch Trucker Hat"  # 4 of the Cemetery row's 5 name words, no "cemetery"
    assert not watchlist.words_match(with_kw, title)
    assert watchlist.words_match(no_kw, "Chrome Hearts Matty Boy Chomper Trucker")  # 4 of 6 name words (60%)


def test_plus_keyword_needs_all_words(tmp_path):
    # The Levi's row is skipped (no price), so test the "+" rule on a priced copy of it.
    csv_path = tmp_path / "w.csv"
    csv_path.write_text(
        "name,category,typical_sold_price,in_collector_scope,checked_on,notes,keywords\n"
        "Cross Patch Levi's Jeans (light blue),clothing,1000,yes,2026-12-09,,levi + cross patch\n"
    )
    levi = watchlist.load_watchlist(csv_path)[0]
    assert levi["keywords_only"]
    assert watchlist.words_match(levi, "Chrome Hearts Levi's cross patch denim")
    assert not watchlist.words_match(levi, "Chrome Hearts cross patch jeans")
    assert not watchlist.words_match(levi, "Levi's 501 jeans")


def test_neck_logo_row():
    neck = rows_by_name()["Neck Logo Old English Sleeve Pocket Long Sleeve (black)"]
    assert watchlist.words_match(neck, "Chrome Hearts neck logo L/S tee")
    assert not watchlist.words_match(neck, "Chrome Hearts old english long sleeve")


def test_prefilter_price_line_and_near_misses():
    rows = list(rows_by_name().values())
    cheap = listing("Chrome Hearts Hollywood Trucker", 250, lid="1")  # 265 <= 0.8 * 375
    pricey = listing("Chrome Hearts Hollywood Trucker", 300, lid="2")  # 315 > 300 for Hollywood
    odd = listing("Chrome Hearts Horseshoe Knitted Hat", 200, lid="3")  # "knit" matches knitted
    miss = listing("Chrome Hearts Horseshoe Hat", 200, lid="4")  # cheap, but no matching words
    ring = listing("Chrome Hearts Hollywood Trucker", 100, category="jewelry", lid="5")  # wrong category

    candidates, near = watchlist.prefilter([cheap, pricey, odd, miss, ring], rows)
    cand = {l["listing_id"]: [r["name"] for r in rs] for l, rs in candidates}
    assert "CH Hollywood Patch Trucker Hat" in cand["1"]
    assert "CH Hollywood Patch Trucker Hat" not in cand.get("2", [])
    assert "3" in cand
    # 2 is too pricey for Hollywood, but cheap enough for the FUCK Hollywood row and
    # shares its design word "hollywood": a near miss (log only).
    # 4 is cheap for the hat rows but shares only the generic word "hat": not logged.
    # 5 is cheap for the jewelry rows but shares no word with them: not logged at all.
    assert {l["listing_id"]: [r["name"] for r in rs] for l, rs in near} == {
        "2": ["FUCK Hollywood USA Box Patch Trucker Hat"]}
    assert "5" not in cand


def test_price_line_is_lower_of_80_percent_and_usual_low():
    rows = rows_by_name()
    assert watchlist.price_line(rows["Baby Fat Pendant"]) == 944  # 80% of 1298 = 1038.4, usual_low lower
    assert watchlist.price_line(rows["Paper Chain T-Bar Wallet Chain"]) == pytest.approx(1548.8)  # 80% lower than 1585
    assert watchlist.price_line(rows["CH Hollywood Patch Trucker Hat"]) == 300  # no usual_low: 80% of 375


def test_usual_low_tightens_the_price_line():
    row = rows_by_name()["Baby Fat Pendant"]
    hourly = config.OFFER_TARGET_RATIO_HOURLY
    # Baby Fat: $1,000 + $15 = $1,015 is under 80% of typical ($1,038) but over usual_low ($944),
    # so it's no longer a possible deal; it's an offer target instead.
    over = listing("Chrome Hearts Baby Fat Pendant", 1000, category="jewelry", lid="1")
    at = listing("Chrome Hearts Baby Fat Pendant", 929, category="jewelry", lid="2")  # 929 + 15 = 944: at the line
    assert watchlist.price_tier(watchlist.total_price(at), row, hourly) == "deal"
    assert watchlist.price_tier(watchlist.total_price(over), row, hourly) == "offer target"


def test_offer_target_range_boundaries():
    row = rows_by_name()["Horseshoe Old English Sweatpants"]  # typical $741, price line $488
    cap = offers.max_total_cost(741, 0.30)
    hourly, daily = config.OFFER_TARGET_RATIO_HOURLY, config.OFFER_TARGET_RATIO_DAILY
    assert (hourly, daily) == (1.30, 1.45)
    assert watchlist.offer_target_line(row, hourly) == pytest.approx(1.30 * cap)
    assert watchlist.price_tier(488, row, hourly) == "deal"
    assert watchlist.price_tier(488.01, row, hourly) == "offer target"
    assert watchlist.price_tier(1.30 * cap, row, hourly) == "offer target"  # at the line counts
    assert watchlist.price_tier(1.30 * cap + 1, row, hourly) is None
    assert watchlist.price_tier(1.30 * cap + 1, row, daily) == "offer target"  # daily reaches further
    assert watchlist.price_tier(1.45 * cap + 1, row, daily) is None


def test_ratio_comes_from_config(monkeypatch):
    row = rows_by_name()["Horseshoe Old English Sweatpants"]
    listing_ = listing("Chrome Hearts Horseshoe Sweatpants", 600, category="bottoms")  # $615 total
    assert watchlist.prefilter([listing_], [row])[0]  # 615 <= 1.30 x 487
    monkeypatch.setattr(config, "OFFER_TARGET_RATIO_HOURLY", 1.0)
    assert watchlist.prefilter([listing_], [row])[0] == []


def test_drop_reason_uses_both_lines():
    row = rows_by_name()["Baby Fat Pendant"]
    target = listing("Chrome Hearts Baby Fat Pendant", 1000, category="jewelry")  # offer target: alert
    assert hunt.drop_reason(target, row, match(row["name"])) is None
    pricey = listing("Chrome Hearts Baby Fat Pendant", 1300, category="jewelry")  # over both lines
    assert hunt.drop_reason(pricey, row, match(row["name"])).startswith(
        "over Baby Fat Pendant's $944 price line and $1,120 offer-target line")


def test_apparel_keywords_need_a_design_word():
    rows = rows_by_name()
    sweats = rows["Horseshoe Old English Sweatpants"]
    assert watchlist.words_match(sweats, "Chrome Hearts Horseshoe Logo Sweatpants Black")
    assert watchlist.words_match(sweats, "Chrome Hearts Horseshoe Sweat Pants L")
    assert not watchlist.words_match(sweats, "Chrome Hearts Sweatpants Black")  # garment word alone: no
    assert not watchlist.words_match(sweats, "Chrome Hearts Horseshoe Hoodie")

    zip_hoodie = rows["Vertical Logo Old English Sleeve Zip Hoodie"]
    assert watchlist.words_match(zip_hoodie, "Chrome Hearts Vertical Logo Zip Up Hoodie")
    assert not watchlist.words_match(zip_hoodie, "Chrome Hearts Vertical Logo Hoodie")
    assert not watchlist.words_match(zip_hoodie, "Chrome Hearts Zip Up Hoodie")

    floral_zip = rows["Horseshoe Chest Floral Cross Sleeve Zip-Up Hoodie (black)"]
    pullover = rows["Horseshoe Chest & Back Floral Cross Sleeve Pullover Hoodie"]
    assert watchlist.words_match(floral_zip, "CHROME HEARTS Floral Cross Horseshoe Zip Hoodie")
    assert watchlist.words_match(pullover, "Chrome Hearts Horseshoe floral Hoodie")
    assert not watchlist.words_match(pullover, "Chrome Hearts Hoodie Black")

    crew = rows["Horseshoe Crewneck Sweatshirt with Floral Cross Sleeves"]
    assert watchlist.words_match(crew, "Chrome Hearts Horseshoe Crewneck")
    assert not watchlist.words_match(crew, "Chrome Hearts Crewneck Sweatshirt")

    tee = rows["Neck Logo Pocket Tee"]
    assert watchlist.words_match(tee, "Chrome hearts neck logo shirt")
    assert not watchlist.words_match(tee, "Chrome Hearts Pocket Tee")


def test_near_miss_titles_now_match():
    # Two real titles the near-miss log caught on 2026-12-10.
    rows = rows_by_name()
    floral_zip = rows["Horseshoe Chest Floral Cross Sleeve Zip-Up Hoodie (black)"]
    tee = rows["Neck Logo Pocket Tee"]
    assert watchlist.words_match(floral_zip, "Chrome hearts floral hoodie Zip-Up")
    assert watchlist.words_match(tee, "Chrome hearts T-Shirt Neckline Script")
    assert watchlist.words_match(tee, "Chrome Hearts Neck Script Tee")
    assert not watchlist.words_match(floral_zip, "Chrome Hearts Floral Hoodie")  # no zip: not this row
    assert "confirm from the photo" in floral_zip["notes"]  # Claude is told to check the print
    # Both are cheap enough to reach Claude (offer targets at the hourly ratio).
    hoodie = listing("Chrome hearts floral hoodie Zip-Up", 1769, category="tops", shipping=0)
    shirt = listing("Chrome hearts T-Shirt Neckline Script", 294, category="tops", shipping=0, lid="2")
    cand = {l["listing_id"]: [r["name"] for r in rs] for l, rs in watchlist.prefilter([hoodie, shirt], list(rows.values()))[0]}
    assert floral_zip["name"] in cand["1"] and tee["name"] in cand["2"]


# ---------------------------------------------------------------------------
# Offer math
# ---------------------------------------------------------------------------

def test_offer_math_readme_example():
    # $800 typical: 800 - 9% - 3.49% - $0.49 - $15 shipping = $684.59
    assert offers.net_after_selling(800) == pytest.approx(684.59)
    assert offers.max_offer(800, 0.30) == 526  # 684.59 / 1.3 = 526.6, rounded down
    assert offers.max_offer(800, 0.25) == 547
    assert offers.max_offer(800, 0.30, inbound_shipping=15) == 511


def test_fees_under_120_use_lower_commission_with_minimum():
    assert offers.grailed_fees(100) == pytest.approx(6 + 3.49 + 0.49)
    assert offers.grailed_fees(20) == pytest.approx(1.99 + 0.698 + 0.49)


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------

def match(name, confidence="high", flag=""):
    return {"watchlist_name": name, "confidence": confidence, "reason": "title and photo match", "flag": flag}


def fields_of(embed):
    return {f["name"]: f["value"] for f in embed["fields"]}


def test_alert_tier_emoji_colour_and_no_suggestion_line():
    row = rows_by_name()["CH Hollywood Patch Trucker Hat"]
    deal = hunt.build_alert(listing("Hollywood trucker", 250), row, match(row["name"]))
    assert deal["title"].startswith("🟢 ") and deal["color"] == hunt.DEAL_COLOR
    fake = hunt.build_alert(listing("Hollywood trucker", 135), row, match(row["name"]))  # 150 = 40% of 375
    assert fake["title"].startswith("⚠️ ") and fake["color"] == hunt.AUTH_COLOR
    assert "could be fake" in fields_of(fake)["⚠️ Check before offering"]
    for e in (deal, fake):
        assert e["footer"]["text"] == "Grailed · Chrome Hearts" and e["timestamp"]
        assert "Suggestion only" not in json.dumps(e)


def test_alert_title_fields_and_photo():
    row = rows_by_name()["Horseshoe Old English Sweatpants"]
    l = listing("Horseshoe sweatpants", 560, category="bottoms")
    target = hunt.build_alert(l, row, match(row["name"]))
    # $741 typical, $15 shipping (no tax in this test): 30% max offer $471 = 16% under the $560 asking price.
    assert target["title"] == "🎯 Ask $560 · Horseshoe Sweatpants · max offer $471 (−16%)"
    assert target["url"] == l["url"] and target["color"] == hunt.OFFER_TARGET_COLOR
    assert target["image"] == {"url": l["photo_url"]} and "thumbnail" not in target
    assert [f["name"] for f in target["fields"]] == [
        "🔍 Match", "⚠️ Check before offering", "💰 Max offer", "📊 Price", "🏷️ Listing", "💸 Resale"]
    f = fields_of(target)
    assert f["💰 Max offer"] == "**30%: $471 · 25%: $491**"
    assert f["📊 Price"] == "Typical $741 · usually $488–$907 · 22% under"
    assert f["🏷️ Listing"] == "$560 + $15 ship + $0 est. tax = **$575**"
    fees, ship, kept = offers.resale(741)
    assert f["💸 Resale"] == f"Selling at $741: ~${fees:,.0f} Grailed fees + $15 shipping, ${kept:,.0f} kept"
    assert f["⚠️ Check before offering"] == row["alert_note"]  # only the user-facing note
    assert "sold last 12 months" not in json.dumps(target)  # Claude-only parts of the notes stay out
    inline = {x["name"]: x["inline"] for x in target["fields"]}
    assert inline["💰 Max offer"] and inline["📊 Price"] and not inline["🏷️ Listing"]


def test_price_and_offer_target_lines_go_to_the_log_not_the_alert(capsys):
    row = rows_by_name()["Horseshoe Old English Sweatpants"]
    embed = hunt.build_alert(listing("Horseshoe sweatpants", 560, category="bottoms"), row, match(row["name"]))
    text = json.dumps(embed)
    assert "Price line" not in text and "Offer-target line" not in text
    out = capsys.readouterr().out
    assert "price line $488" in out
    assert f"offer-target line ${1.30 * offers.max_total_cost(741, 0.30):,.0f}" in out


def test_asking_at_or_under_max_offer_meets_30_percent_even_above_the_price_line():
    row = rows_by_name()["Horseshoe Old English Sweatpants"]  # 30% max offer with $15 shipping: $471
    meets = hunt.build_alert(listing("Horseshoe sweatpants", 471, category="bottoms", shipping=15), row, match(row["name"]))
    # $486 total is just under the $488 price line; same label either side of it:
    assert meets["title"] == "🟢 Meets 30% at asking · Ask $471 · Horseshoe Sweatpants · max offer $471 ✅"
    assert meets["color"] == hunt.DEAL_COLOR
    zip_up = rows_by_name()["Horseshoe Chest Floral Cross Sleeve Zip-Up Hoodie (black)"]  # price line $1,450 (usual_low)
    above_line = listing("Floral zip up hoodie", 1500, category="tops", shipping=0)
    assert watchlist.total_price(above_line) > watchlist.price_line(zip_up)
    e = hunt.build_alert(above_line, zip_up, match(zip_up["name"]))
    assert e["title"] == "🟢 Meets 30% at asking · Ask $1,500 · Horseshoe Floral Zip-Up (black) · max offer $1,528 ✅"  # no tax in tests
    assert e["color"] == hunt.DEAL_COLOR
    # $1 over the max offer: no longer "meets", and the title shows the cut.
    over = hunt.build_alert(listing("Horseshoe sweatpants", 472, category="bottoms", shipping=15), row, match(row["name"]))
    assert over["title"] == "🟢 Ask $472 · Horseshoe Sweatpants · max offer $471 (−<1%)"


def test_check_authenticity_beats_meets_30_percent():
    row = rows_by_name()["CH Hollywood Patch Trucker Hat"]
    fake = hunt.build_alert(listing("Hollywood trucker", 135), row, match(row["name"]))
    assert fake["title"].startswith("⚠️ Ask $135") and fake["color"] == hunt.AUTH_COLOR


def test_listing_extras_and_no_check_field_when_nothing_to_check():
    row = rows_by_name()["CH Hollywood Patch Trucker Hat"]  # no alert note
    e = hunt.build_alert(listing("Hollywood trucker", 250), row, match(row["name"]), listing_extras=["23 days listed", "1 drop"])
    f = fields_of(e)
    assert "⚠️ Check before offering" not in f
    assert f["🏷️ Listing"].endswith("\n23 days listed · 1 drop")


def test_alert_never_contains_seller_details():
    row = rows_by_name()["Dagger Pendant (silver)"]
    l = listing("CH dagger pendant", 200, category="jewelry", seller_id="999001", seller_name="somebody")
    text = json.dumps(hunt.build_alert(l, row, match(row["name"])))
    assert "999001" not in text and "somebody" not in text


def test_flag_and_notes_reach_the_alert():
    row = rows_by_name()["Paper Chain T-Bar Wallet Chain"]
    l = listing("paper chain necklace", 1000, category="jewelry")
    embed = hunt.build_alert(l, row, match(row["name"], flag="18 inch chain"))
    check = fields_of(embed)["⚠️ Check before offering"]
    assert "18 inch chain" in check                       # Claude's flag
    assert "Price varies by length" in check              # the row's alert note
    assert "Grailed files wallet chains" not in check     # not the notes meant for Claude


def test_hunter_listing_has_no_seller_fields():
    hit = json.loads((REPO / "tests/fixtures/grailed_hit.json").read_text())
    l = hunt.to_listing(hit)
    assert l["category"] == "jewelry"
    assert l["shipping"] == 15
    assert "seller_id" not in l and "user" not in l


# ---------------------------------------------------------------------------
# Claude matching (fake client: no API calls)
# ---------------------------------------------------------------------------

class FakeMessages:
    def __init__(self, answer, stop_reason="end_turn"):
        self.answer, self.stop_reason, self.calls = answer, stop_reason, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            stop_reason=self.stop_reason,
            content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=json.dumps(self.answer))],
            usage=SimpleNamespace(input_tokens=900, output_tokens=120),
        )


def fake_claude(answer, stop_reason="end_turn"):
    return SimpleNamespace(messages=FakeMessages(answer, stop_reason))


def test_matcher_parses_answer_and_sends_notes_not_sellers():
    rows = list(rows_by_name().values())
    bf = rows_by_name()["Baby Fat Pendant"]
    c1 = listing("CH baby fat pendant silver", 900, category="jewelry", lid="11", seller_id="999001")
    c2 = listing("CH baby fat pendant 22k gold", 900, category="jewelry", lid="12")
    client = fake_claude({"matches": [
        {"listing_id": "11", "watchlist_name": "Baby Fat Pendant", "confidence": "high", "reason": "silver", "flag": ""},
        {"listing_id": "12", "watchlist_name": "none", "confidence": "high", "reason": "gold version", "flag": ""},
        {"listing_id": "99", "watchlist_name": "Baby Fat Pendant", "confidence": "high", "reason": "not asked", "flag": ""},
    ]})
    result = matcher.match([(c1, [bf]), (c2, [bf])], rows, client=client)
    assert list(result) == ["11", "12"]  # unknown ID ignored
    assert result["12"]["watchlist_name"] == "none"  # gold one rejected, reason kept for the log
    assert result["12"]["reason"] == "gold version"

    call = client.messages.calls[0]
    assert call["model"] == "claude-haiku-5-5"
    sent = json.dumps(call["messages"])
    assert "silver only, gold/stone versions priced much higher" in sent  # row notes go to Claude
    assert "999001" not in sent  # seller never does
    assert {"type": "image", "source": {"type": "url", "url": "https://media-assets.grailed.com/x"}} in call["messages"][0]["content"]


def test_matcher_makes_no_call_without_candidates():
    client = fake_claude({"matches": []})
    assert matcher.match([], list(rows_by_name().values()), client=client) == {}
    assert client.messages.calls == []


def test_matcher_gives_nothing_on_refusal():
    rows = list(rows_by_name().values())
    l = listing("CH dagger pendant", 200, category="jewelry")
    client = fake_claude({"matches": []}, stop_reason="refusal")
    assert matcher.match([(l, rows[:1])], rows, client=client) == {}


# ---------------------------------------------------------------------------
# A whole run (fake Grailed, fake Claude, fake Discord)
# ---------------------------------------------------------------------------

class FakeGrailed:
    def __init__(self, hits):
        self.hits, self.request_count, self.filters = hits, 0, []

    def search_newest(self, filters, page=0):
        self.request_count += 1
        self.filters.append(filters)
        return {"hits": self.hits, "nbPages": 1}


def hit(lid, title, price, path="accessories.hats", category="accessories", user_id=999001):
    return {"id": lid, "title": title, "price": price, "category": category, "category_path": path,
            "size": "one size", "shipping": {"us": {"amount": 15, "enabled": True}},
            "cover_photo": {"url": f"https://media-assets.grailed.com/{lid}"}, "user": {"id": user_id}}


def test_full_run_alerts_once_and_remembers(capsys):
    hits = [
        hit(1, "Chrome Hearts Hollywood Trucker Hat", 250),  # candidate, Claude confirms -> alert
        hit(2, "Chrome Hearts Cemetery Trucker", 300),  # candidate, Claude says low -> dropped
        hit(3, "Chrome Hearts Fuck You Hat", 200),  # near miss ("fuck", FUCK Hollywood row): printed only
        hit(4, "Chrome Hearts Hoodie", 200, path="tops.sweatshirts_hoodies", category="tops"),  # nothing
    ]
    sent, asked = [], []

    def fake_match(candidates, rows):
        asked.append([l["listing_id"] for l, _ in candidates])
        return {"1": match("CH Hollywood Patch Trucker Hat"),
                "2": match("Cemetery Cross Patch Trucker Hat", confidence="low")}

    state = {"last_run_ts": None, "handled": {}}
    summary = hunt.run(client=FakeGrailed(hits), match_fn=fake_match, send_fn=sent.append,
                       state=state, today=date(2026, 12, 10), now_ts=1_800_000_000)
    assert summary["alerts"] == 1 and summary["dropped_by_ai"] == 1 and summary["offer_targets"] == 0
    assert sent[0]["url"] == "https://www.grailed.com/listings/1"
    assert "999001" not in json.dumps(sent)
    out = capsys.readouterr().out
    assert "near miss: $215 | Chrome Hearts Fuck You Hat" in out  # in the log...
    assert all("Fuck You" not in json.dumps(e) for e in sent)  # ...never in Discord
    # The candidate Claude dropped is logged with title, price, row and reason, and never posted.
    assert ("  dropped: $315 | Chrome Hearts Cemetery Trucker (checked vs Cemetery Cross Patch Trucker Hat): "
            "Claude: low confidence. title and photo match") in out
    assert all("Cemetery" not in json.dumps(e) for e in sent)
    assert state["handled"] == {"1": "2026-12-10", "2": "2026-12-10"}
    assert state["last_run_ts"] == 1_800_000_000

    # Next run sees the same listings (overlap): nothing is re-sent or re-asked.
    sent.clear()
    hunt.run(client=FakeGrailed(hits), match_fn=fake_match, send_fn=sent.append,
             state=state, today=date(2026, 12, 10), now_ts=1_800_003_600)
    assert sent == []
    assert asked[-1] == []


def test_search_window_uses_last_run_minus_overlap():
    g = FakeGrailed([])
    state = {"last_run_ts": 1_800_000_000, "handled": {}}
    hunt.run(client=g, match_fn=lambda c, r: {}, send_fn=lambda e: None, state=state,
             today=date(2026, 12, 10), now_ts=1_800_003_600)
    assert f"created_at_i > {1_800_000_000 - 600}" in g.filters[0]
    assert "designers.id:405 AND (" in g.filters[0]


def test_memory_forgets_after_a_week():
    state = {"handled": {"old": "2026-12-01", "new": "2026-12-09"}}
    hunt.forget_old(state, date(2026, 12, 10))
    assert state["handled"] == {"new": "2026-12-09"}


def test_unrelated_cheap_listing_is_not_a_near_miss():
    rows = list(rows_by_name().values())
    ring = listing("Chrome Hearts Scroll Band Ring", 300, category="jewelry", lid="7")  # only generic "ring"
    earring = listing("Chrome Hearts Plus Stud Earring", 300, category="jewelry", lid="8")  # shares nothing
    _, near = watchlist.prefilter([ring, earring], rows)
    assert near == []


def test_near_miss_needs_a_distinctive_design_word():
    rows = list(rows_by_name().values())
    generic = [  # share only generic words (cross, logo, zip, floral, hoodie, tee, ...) with a row
        listing("Chrome Hearts Cross Logo Zip Hoodie", 600, category="tops", lid="1"),
        listing("Chrome Hearts Floral Tee", 200, category="tops", lid="2"),
        listing("Chrome Hearts Cross Pendant", 250, category="jewelry", lid="3"),
        listing("Chrome Hearts Crew Neck Sweatshirt", 400, category="tops", lid="4"),  # crew neck is a collar, not Neck Logo
    ]
    _, near = watchlist.prefilter(generic, rows)
    assert near == []
    design = listing("Chrome Hearts Baby Ring", 250, category="jewelry", lid="5")  # "baby": Baby Fat's design word
    _, near = watchlist.prefilter([design], rows)
    assert [r["name"] for _, rs in near for r in rs] == ["Baby Fat Pendant"]


def test_distinctive_words():
    assert watchlist.distinctive("hollywood") and watchlist.distinctive("neck logo")
    assert not watchlist.distinctive("cross") and not watchlist.distinctive("watch cap")
    assert not watchlist.distinctive("ch cap")  # filler + generic
    assert not watchlist.distinctive("crew neck")


def test_drop_reasons():
    row = rows_by_name()["Dagger Pendant (silver)"]
    l = listing("CH dagger ring", 200, category="jewelry")
    assert hunt.drop_reason(l, None, None) == "Claude gave no answer for it"
    none = {"watchlist_name": "none", "confidence": "high", "reason": "it is a ring", "flag": ""}
    assert hunt.drop_reason(l, None, none) == "Claude: not a watchlist piece. it is a ring"
    assert hunt.drop_reason(l, row, match(row["name"])) is None


def test_single_letters_are_not_name_words():
    chain = rows_by_name()["Paper Chain T-Bar Wallet Chain"]
    assert chain["name_words"] == ["paper", "chain", "bar", "wallet"]
    assert not watchlist.shares_a_word(chain, "Chrome Hearts Trucker")


def test_hat_row_notes_reach_claude():
    rows = rows_by_name()
    cem, hol = rows["Cemetery Cross Patch Trucker Hat"], rows["CH Hollywood Patch Trucker Hat"]
    c1 = listing("Chrome Hearts King Taco Cemetery Trucker", 500, lid="21")
    c2 = listing("Chrome Hearts Hollywood Trucker", 250, lid="22")
    sent = json.dumps(matcher.build_request([(c1, [cem]), (c2, [hol])], [cem, hol]))
    assert "other cemetery designs (King Taco, 4th of July" in sent and "treat as no match" in sent
    assert "the FUCK Hollywood box patch trucker and other Hollywood designs are different items" in sent


def test_match_line_shows_the_color_claude_saw():
    row = rows_by_name()["CH Hollywood Patch Trucker Hat"]
    l = listing("Chrome Hearts Hollywood trucker", 300, category="hats")
    with_color = hunt.build_alert(l, row, {**match(row["name"]), "variant": "black with white mesh"})
    assert fields_of(with_color)["🔍 Match"] == \
        "CH Hollywood Patch Trucker Hat · black with white mesh (high): title and photo match"
    no_color = hunt.build_alert(l, row, match(row["name"]))  # jewelry, no photo, or an old saved answer
    assert fields_of(no_color)["🔍 Match"] == "CH Hollywood Patch Trucker Hat (high): title and photo match"


def test_matcher_must_answer_a_variant():
    rows = list(rows_by_name().values())
    item = matcher.answer_schema(rows)["properties"]["matches"]["items"]
    assert item["properties"]["variant"] == {"type": "string"} and "variant" in item["required"]
    assert "color or colorway you see in the photo" in matcher.INSTRUCTIONS


def test_horseshoe_needs_the_rows_item_word():
    rows = rows_by_name()
    sweats = rows["Horseshoe Old English Sweatpants"]
    crew = rows["Horseshoe Crewneck Sweatshirt with Floral Cross Sleeves"]
    zip_up = rows["Horseshoe Chest Floral Cross Sleeve Zip-Up Hoodie (black)"]
    pullover = rows["Horseshoe Chest & Back Floral Cross Sleeve Pullover Hoodie"]
    # Horseshoe on something else (tee, leggings, tank): not a near miss for any of them.
    for row in (sweats, crew, zip_up, pullover):
        assert not watchlist.shares_a_word(row, "Chrome Hearts Horseshoe Tee")
        assert not watchlist.shares_a_word(row, "Chrome Hearts Horseshoe Logo Leggings")
    # With the row's own item word it counts.
    assert watchlist.shares_a_word(sweats, "Chrome Hearts Horseshoe Joggers")
    assert watchlist.shares_a_word(sweats, "Chrome Hearts Horse Shoe Sweat Pants")
    assert watchlist.shares_a_word(crew, "Chrome Hearts Horseshoe Crew Neck")
    assert watchlist.shares_a_word(zip_up, "Chrome Hearts Horseshoe Thermal Zip Up")
    assert watchlist.shares_a_word(pullover, "Chrome Hearts Horseshoe Hoodie")
    # ...but only its own: a horseshoe zip-up isn't a near miss for the sweatpants row.
    assert not watchlist.shares_a_word(sweats, "Chrome Hearts Horseshoe Zip Up")
    # Other design words are unaffected.
    assert watchlist.shares_a_word(rows["Baby Fat Pendant"], "Chrome Hearts Baby Ring")


def test_vertical_needs_zip_or_hoodie():
    vertical = rows_by_name()["Vertical Logo Old English Sleeve Zip Hoodie"]
    for title in ("Chrome Hearts Vertical Logo Tee", "Chrome Hearts Womens vertical logo crop top",
                  "Chrome Hearts Kids Black Vertical Logo Sweatpants"):
        assert not watchlist.shares_a_word(vertical, title)
    assert watchlist.shares_a_word(vertical, "Chrome Hearts Vertical Logo Hoodie")
    assert watchlist.shares_a_word(vertical, "Chrome Hearts Vertical Zip Up")


def test_v_neck_is_a_collar_not_neck_logo():
    neck = rows_by_name()["Neck Logo Old English Sleeve Pocket Long Sleeve (black)"]
    for title in ("Chrome Hearts Scroll Cross V-Neck Black", "MATTY BOY SNOT SPIT V NECK", "Chrome Hearts Vneck tee"):
        assert not watchlist.shares_a_word(neck, title)
    assert watchlist.shares_a_word(neck, "Chrome Hearts neck logo tee")  # the real design word still counts
    assert not watchlist.distinctive("v neck")


def test_each_alert_gets_the_red_flag_check_before_it_is_sent():
    hits = [hit(1, "Chrome Hearts Hollywood Trucker Hat", 250)]
    sent, checked = [], []

    def fake_check(embed, listing, row):
        checked.append((listing["listing_id"], row["name"]))
        embed["fields"].insert(1, {"name": "🚩 Red flags (test)", "value": "Risk: **low**", "inline": False})
        return embed
    hunt.run(client=FakeGrailed(hits), match_fn=lambda c, r: {"1": match("CH Hollywood Patch Trucker Hat")},
             send_fn=sent.append, state={"last_run_ts": None, "handled": {}}, today=date(2026, 12, 10),
             now_ts=1_800_000_000, redflag_fn=fake_check)
    assert checked == [("1", "CH Hollywood Patch Trucker Hat")]
    assert sent[0]["fields"][1]["name"] == "🚩 Red flags (test)"


def test_no_ai_skips_the_red_flag_check():
    e = {"title": "t", "fields": []}
    assert hunt.no_redflags(e, {}, {}) is e and e == {"title": "t", "fields": []}
