# CH Market Data

A personal resale price index for Chrome Hearts. It collects listings, both for sale and sold, from resale marketplaces, matches them to a catalog of products, and tracks what each piece actually sells for and how fast it sells. The end goal is to find listings priced under market value on the pieces that sell fastest.

Think of it as an auction house flipper tool, but for Chrome Hearts.

> **Status:** Phase 1 (Grailed collector) is built. The rest is the plan, and this README gets updated as each part ships.

---

## What it will do

1. **Collect.** Pull Chrome Hearts listings from each marketplace on a schedule, save them, and notice when they disappear. True sold prices where a platform shows them publicly (see [What we can and can't see](#what-we-can-and-cant-see)).
2. **Match.** Work out which product each listing is ("CH cross pendant vintage 925" and "chrome hearts small cross" are the same item).
3. **Analyze.** For each product: average listed price, average sold price, sales per month, days to sell. Rank the **top 25 movers**, the pieces that sell fast and often.
4. **Hunt.** Flag new listings of top movers priced under their average sold price, with a suggested offer that leaves a 25–30% return after fees.

## How it's built

```
                ┌─────────────────────┐
                │   run_all.py        │  supervisor: runs every collector,
                │   (supervisor)      │  merges, de-dupes, alerts on errors
                └─────────┬───────────┘
          ┌───────────────┼────────────────┐
   ┌──────▼─────┐  ┌──────▼─────┐   ┌──────▼─────┐
   │ grailed.py │  │  ebay.py   │   │  (more)    │  one collector per platform
   └──────┬─────┘  └──────┬─────┘   └──────┬─────┘
          └───────────────┼────────────────┘
                   ┌──────▼──────┐
                   │ data/       │  one shared format for every platform
                   └──────┬──────┘
                   ┌──────▼──────┐
                   │ match.py    │  AI assigns each listing to a catalog product
                   └──────┬──────┘
                   ┌──────▼──────┐
                   │ analyze.py  │  averages, sell-through, top 25 movers
                   └──────┬──────┘
                   ┌──────▼──────┐
                   │ hunt.py     │  underpriced listings + offer → Discord
                   └─────────────┘
```

**Collecting is plain code, not AI.** Each collector does the same job the same way every run, which is what a dataset that builds up over months needs. It's also free.

**AI is used for matching only**, the one step that needs judgment: reading a messy listing title (and photo) and deciding which product it is.

## Data format

Every collector saves listings in the same shape, whatever the platform, in `data/listings.csv`:

| Field | Example | Notes |
|---|---|---|
| `platform` | `grailed` | |
| `listing_id` | `48213377` | the platform's own ID |
| `url` | `https://...` | |
| `title` | `Chrome Hearts Small Cross Pendant` | as the seller wrote it |
| `category` | `jewelry` | our name for it, from `config.py` |
| `size` | `one size` | |
| `condition` | `gently_used` | |
| `seller_id` | `999001` | used to spot relists |
| `last_price` | `640.00` | latest asking price (USD); for a gone listing, its final asking price |
| `first_price` | `700.00` | earliest known asking price, never overwritten |
| `price_drops` | `1` | times the price went down |
| `status` | `active` / `gone` / `relisted` | see below |
| `listed_at` | `2026-12-01` | when the seller posted it |
| `gone_at` | `2026-12-09` | when we noticed it disappear |
| `first_seen` / `last_seen` | dates | when our collector saw it |
| `photo_url` | `https://...` | first photo |
| `likely_relist_of` | `48100021` | if this looks like a repost of an older listing |
| `product_id` | `pendant/small-cross` | filled in later by `match.py` |

**Status:** `active` = up for sale at the last check. `gone` = disappeared, which means sold *or* taken down (we can't tell which on Grailed). `relisted` = disappeared, but the same seller posted a near-identical listing within 7 days, so it's almost certainly not a sale and shouldn't count as one.

Other files in `data/`:
- `price_changes.csv`: one row per price change (date, old price, new price).
- `run_log.csv`: one row per run: listings seen, new, gone, relisted, requests made, errors, and any category that hit the page limit.
- `raw/<platform>/YYYY-MM-DD.json.gz`: each day's untouched responses, compressed, so we can reprocess if the field mapping changes.

## What we can and can't see

**Grailed (checked December 2026).** Grailed's site gets listings from a hosted search service (Algolia). Our collector uses the same public search, logged out, with no browser.
- ✅ Active listings, with price history (Grailed keeps a listing's earlier prices).
- ❌ Sold listings: Grailed only shows them to logged-in users, and we don't log in (see ground rules).
- ❌ Listing pages: they sit behind a bot check, which we don't try to get around.

So on Grailed, **"gone" + "last price" is a stand-in for "sold" + "sold price"**. It overcounts sales (some sellers just delete) and overstates prices (buyers often pay less than asking through offers). Relist flags cut the overcount. True sold prices come in Phase 5 from eBay's sold listings.

## Roadmap

- [x] **Phase 1: Grailed collector.** Daily run on GitHub Actions. Saves new active listings in the categories set in `config.py` (jewelry, women's jewelry, hats), checks every tracked listing each day, and records when it goes, with its last price, price history and relist flags. *Start ASAP so data builds up.*
- [ ] **Phase 2: Catalog + matching.** About 50 products to start (rings, pendants, hats), AI matching, spot-check accuracy.
- [ ] **Phase 3: Analysis + dashboard.** Average listed vs. sold, sell-through, days to sell, top 25 movers.
- [ ] **Phase 4: Deal alerts.** Underpriced top movers → Discord with suggested offer.
- [ ] **Phase 5: More platforms.** eBay (including its sold listings, our source of true sold prices), then others (Japanese marketplaces later).

## Offer math

```
net after selling = avg sold price × (1 − fee %) − shipping
max offer         = net after selling ÷ (1 + target return)
```

Example: a piece averages $800 sold, ~13% Grailed fees, $15 shipping → keep ~$681. For a 30% return on what you pay, offer up to $681 ÷ 1.3 ≈ **$524**.

"Return" here means profit as a share of what you **pay**, not of the sale price.

Until Phase 5 brings true sold prices, "avg sold price" from Grailed means the average **last asking price of gone listings** (not counting relists). That runs high, so treat offers from it as a ceiling.

## Ground rules

- **Be gentle with the sites.** Grailed has no public API and its terms don't allow scraping. Keep requests few and slow (one run a day), never log in or get around a login or bot check, and use this for personal research only. A daily Grailed run is about 5–30 requests, 3 seconds apart.
- **Suggestions only.** The tool never sends offers or messages by itself. A person decides.
- **Underpriced can mean fake.** Listings far below market get flagged for an authenticity check, not called a deal.
- **No secrets in the code.** Webhook links and any keys go in GitHub repository secrets.

## Setup

1. Public GitHub repo (unlimited free Actions minutes).
2. Add secrets: `DISCORD_WEBHOOK_URL` for error and deal alerts.
3. Settings → Actions → General → Workflow permissions → **Read and write**.
4. Actions tab → **Daily collect** → **Run workflow** once to start collecting. After that it runs every day at 14:17 UTC.

**Run it on your own computer:**
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest        # tests, no internet needed
.venv/bin/python run_all.py       # a real collection into data/
```

**Add a category** (e.g. hoodies): uncomment its line in `GRAILED_CATEGORIES` in `config.py`.

**Discord alerts** go out when a collector crashes, or when a run looks wrong without crashing: zero listings, under half the recent average, more than half of tracked listings vanishing at once, or a category hitting its page limit.

**Busy days:** Grailed's search returns at most 1,000 results per query, and one bulk seller can post close to that in a day. The collector reads newest-first and, when a query runs out, starts a new one for listings posted before the oldest it just got, until it reaches listings we already have. It stops at `MAX_PAGES_PER_CATEGORY` (30 pages = 3,000 listings) per category per run and warns if it gets there.

## Project layout

```
config.py              settings: categories, request pacing, relist and alert thresholds
run_all.py             supervisor: runs collectors, merges, saves, alerts
collectors/grailed.py  Grailed collector
storage.py             data files: merge, de-dupe, price history, relist detection
alerts.py              Discord messages
scripts/explore_grailed.py   one-off script used to check how Grailed serves data
tests/                 tests (pytest)
.github/workflows/collect.yml  the daily GitHub Actions run
```

## Related

- **ch-monitor**: posts Chrome Hearts website drops and restocks to Discord.
- **Profit tracker**: spreadsheet of our own buys, sales and monthly profit.
