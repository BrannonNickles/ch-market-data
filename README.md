# CH Market Data

A personal resale price index for Chrome Hearts. It collects listings, both for sale and sold, from resale marketplaces, matches them to a catalog of products, and tracks what each piece actually sells for and how fast it sells. The end goal is to find listings priced under market value on the pieces that sell fastest.

Think of it as an auction house flipper tool, but for Chrome Hearts.

> **Status:** Phase 1 (Grailed collector) is built. The rest is the plan, and this README gets updated as each part ships.

---

## What it will do

1. **Collect.** Pull Chrome Hearts listings from each marketplace on a schedule, save them, and when one disappears, find out whether it sold (and for how much) or was taken down. See [What we can and can't see](#what-we-can-and-cant-see).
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
| `last_price` | `1139.00` | latest asking price (USD); for a finished listing, its final asking price |
| `first_price` | `1200.00` | earliest known asking price, never overwritten |
| `price_drops` | `1` | times the asking price went down |
| `status` | `active` / `sold` / `removed` / `relisted` / `gone` | see below |
| `sold_price` | `880.00` | **real** sale price from the platform; only when sold |
| `sold_shipping_price` | `75.00` | shipping the buyer paid on top (Grailed's sold price excludes it) |
| `sold_at` | `2025-06-30` | the platform's sale date |
| `listed_at` | `2026-12-01` | when the seller posted it |
| `gone_at` | `2026-12-09` | when we noticed it leave the active listings |
| `checked_at` / `check_attempts` | date / `1` | when we confirmed sold or removed, and how many tries it took |
| `check_plan` | `check` / `skip_price` / `skip_sample` | whether this gone listing gets a sold/removed check (see below) |
| `check_sample_rate` | `0.25` | share of its category that gets checked; use it to scale counts |
| `first_seen` / `last_seen` | dates | when our collector saw it |
| `photo_url` | `https://...` | first photo |
| `likely_relist_of` | `48100021` | if this looks like a repost of an older listing |
| `product_id` | `pendant/small-cross` | filled in later by `match.py` |

**Status:**
- `active`: up for sale at the last check.
- `sold`: sold, with the platform's real sold price and date.
- `removed`: taken down without selling (deleted, expired, hidden, refunded, or no longer exists).
- `relisted`: taken down and posted again as a new listing, so not a sale. Grailed's own repost link, or the same seller posting a near-identical title within 7 days.
- `gone`: left the active listings and not (yet) confirmed. Either its check hasn't worked yet (retried each run, up to 3 times), or it was never going to be checked (see below).

**Which gone listings get a sold/removed check** (one request each, so we're choosy):
1. Relists are spotted first, from our own data, so they cost no request.
2. Last asking price under $100: no check (`skip_price`).
3. Jewelry and hats: every one is checked.
4. Tops and bottoms (men's and women's): a random 25% is checked (`skip_sample` for the rest). The pick comes from a hash of the listing ID, so it's random but repeatable. **When analysing, each checked clothing sale stands for 4 sales** (1 ÷ `check_sample_rate`).
5. At most 800 checks per run, newest first; any leftovers carry over to the next day.

All of this is set in `config.py`.

`last_price` next to `sold_price` shows how far under asking things really sell. In the first example we checked, a piece asking $1,139 sold for $880, 23% under.

Other files in `data/`:
- `price_changes.csv`: one row per price change (date, old price, new price).
- `run_log.csv`: one row per run: listings seen, new, gone, checked, sold, removed, relisted, skipped checks, failed checks, requests made, errors, any category that hit the page limit, and the size of `listings.csv`.
- `raw/<platform>/YYYY-MM-DD.json.gz`: each day's untouched responses, compressed, so we can reprocess if the field mapping changes. About 1.2 MB a day once clothing is included (see Storage upkeep in the roadmap).

## What we can and can't see

**Grailed (checked December 2026).** Logged out, plain requests, no browser.
- ✅ **Active listings, with price history:** through the same public search (Algolia) Grailed's website uses. Grailed keeps a listing's earlier prices.
- ✅ **Whether a disappeared listing sold, for how much and when:** each listing's public record at `grailed.com/api/listings/<id>`. That's the same data its listing page shows when logged out. Checked once per disappeared listing, from both a laptop and GitHub Actions.
- ❌ **Browsing all sold listings:** the search's sold-listings index needs a login, so we only learn about sales of listings we were already tracking.
- ❌ **Listing web pages:** they sit behind a bot check. We don't need them, and we don't try to get around it.

From each listing record we keep only market fields: sold or not, prices, dates, and the removed/relist flags. The record also contains buyer and payment details, which are never saved.

## Roadmap

- [x] **Phase 1: Grailed collector.** Daily run on GitHub Actions. Saves new active listings in the categories set in `config.py` (jewelry, hats, tops, bottoms, plus the women's versions), checks every tracked listing each day, and when one goes, records whether it sold (with the real sold price and date), was removed, or was relisted. *Start ASAP so data builds up.*
- [ ] **Storage upkeep, by 2027-02-09.** `listings.csv` grows ~110 MB a year and GitHub refuses files over 100 MB; raw backups grow ~440 MB a year and GitHub recommends repos under 1 GB. Each run warns on Discord once `listings.csv` passes 40 MB.
  1. Move `sold` / `removed` / `relisted` rows older than 60 days into monthly files (`data/archive/listings-YYYY-MM.csv`), so `listings.csv` stays well under 100 MB.
  2. Keep the last 90 days of raw backups in the repo and move older months to GitHub Releases (one compressed file per month), so the repo stays under 1 GB.
- [ ] **Phase 2: Catalog + matching.** About 50 products to start (rings, pendants, hats), AI matching, spot-check accuracy.
- [ ] **Phase 3: Analysis + dashboard.** Average listed vs. sold, sell-through, days to sell, top 25 movers.
- [ ] **Phase 4: Deal alerts.** Underpriced top movers → Discord with suggested offer.
- [ ] **Phase 5: More platforms.** eBay (including its sold listings), then others (Japanese marketplaces later).

## Offer math

```
net after selling = avg sold price × (1 − fee %) − shipping
max offer         = net after selling ÷ (1 + target return)
```

Example: a piece averages $800 sold, ~13% Grailed fees, $15 shipping → keep ~$681. For a 30% return on what you pay, offer up to $681 ÷ 1.3 ≈ **$524**.

"Return" here means profit as a share of what you **pay**, not of the sale price.

"Avg sold price" uses real `sold_price` values only (status `sold`), not asking prices. On Grailed it excludes the buyer's shipping.

## Ground rules

- **Be gentle with the sites.** Grailed has no public API and its terms don't allow scraping. Keep requests few and slow (one run a day), never log in or get around a login or bot check, and use this for personal research only. A daily Grailed run, once the tracked pool has filled up (a few weeks), is about 20 search requests, ~60 "still up?" lookups and up to ~700 sold/removed checks (capped at 800), all 3 seconds apart: roughly 750 requests and 40 minutes.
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

**Add a category:** add a line to `GRAILED_CATEGORIES` in `config.py` with Grailed's category value (e.g. `"outerwear": "category:outerwear"`). To check only a share of its disappearances, add it to `CHECK_SAMPLE_RATE`.

**Discord alerts** go out when a collector crashes, or when a run looks wrong without crashing: zero listings, under half the recent average, more than half of tracked listings vanishing at once, a category hitting its page limit, most sold/removed checks failing, checks piling up past the per-run limit, or `listings.csv` passing 40 MB.

**Busy days:** Grailed's search returns at most 1,000 results per query, and one bulk seller can post close to that in a day. The collector reads newest-first and, when a query runs out, starts a new one for listings posted before the oldest it just got, until it reaches listings we already have. It stops at `MAX_PAGES_PER_CATEGORY` (30 pages = 3,000 listings) per category per run and warns if it gets there.

## Project layout

```
config.py              settings: categories, request pacing, relist and alert thresholds
run_all.py             supervisor: runs collectors, merges, saves, alerts
collectors/grailed.py  Grailed collector
storage.py             data files: merge, de-dupe, price history, relist detection
alerts.py              Discord messages
scripts/explore_grailed.py   one-off script used to check how Grailed serves data
scripts/probe_listing_page.py  one-off check: can a plain request read a listing's sold data?
tests/                 tests (pytest)
.github/workflows/collect.yml  the daily GitHub Actions run
```

## Related

- **ch-monitor**: posts Chrome Hearts website drops and restocks to Discord.
- **Profit tracker**: spreadsheet of our own buys, sales and monthly profit.
