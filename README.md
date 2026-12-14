# CH Market Data

A personal resale price index for Chrome Hearts. It collects listings, both for sale and sold, from resale marketplaces, matches them to a catalog of products, and tracks what each piece actually sells for and how fast it sells. The end goal is to find listings priced under market value on the pieces that sell fastest.

Think of it as an auction house flipper tool, but for Chrome Hearts.

> **Status (2026-12-14):** Phase 1 (Grailed collector) is done, and Phase 2 (catch deals) is built: watchlist, hourly deal hunter, daily offer-target post, backlog scan and the red-flag check. Left in Phase 2: tuning the filters after a week of alerts. The rest is the plan (see [Roadmap](#roadmap)), and this README gets updated as each part ships.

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

**AI (Claude via the API) is used for judgment tasks only**: matching listings to products, product labeling, red-flag checks, answering questions about our data, and drafting listing text. It gets the cheapest model that does the job well (Haiku by default), and only the listing data the task needs.

## Data format

Every collector saves listings in the same shape, whatever the platform, in `data/listings.csv`:

`data/` is not part of this repo. Since 2026-12-10 it lives in a separate **private** repo, `ch-market-data-private`, because listings include seller IDs. The workflows check it out into `data/`, so the code reads and writes `data/` as before (see Setup).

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
| `shipping` | `15.00` | the seller's US shipping charge (USD), refreshed daily; blank if they don't ship to the US |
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
- `relisted`: taken down and posted again as a new listing, so not a sale. Grailed's own repost link, or the same seller posting a near-identical title within 7 days. The new listing's Grailed posting date must be on or after the last day we saw the old one live: a listing that was already up can't be the repost (fixed 2026-12-14, see the Roadmap).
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
- `run_log.csv`: one row per run: listings seen, new, gone, checked, sold, removed, relisted, skipped checks, failed checks, requests made, errors, any category that hit the page limit, the size of `listings.csv`, and any category collected for the first time (`first_run`).
- `raw/<platform>/YYYY-MM-DD.json.gz`: each day's untouched responses, compressed, so we can reprocess if the field mapping changes. A second run on the same day saves to `YYYY-MM-DD.run2.json.gz` (then `.run3`, and so on) instead of overwriting the first. About 1.2 MB a day once clothing is included (see Storage upkeep in the roadmap).

## What we can and can't see

**Grailed (checked December 2026).** Logged out, plain requests, no browser.
- ✅ **Active listings, with price history:** through the same public search (Algolia) Grailed's website uses. Grailed keeps a listing's earlier prices.
- ✅ **Whether a disappeared listing sold, for how much and when:** each listing's public record at `grailed.com/api/listings/<id>`. That's the same data its listing page shows when logged out. Checked once per disappeared listing, from both a laptop and GitHub Actions.
- ❌ **Browsing all sold listings:** the search's sold-listings index needs a login, so we only learn about sales of listings we were already tracking.
- ❌ **Listing web pages:** they sit behind a bot check. We don't need them, and we don't try to get around it.

From each listing record we keep only market fields: sold or not, prices, dates, and the removed/relist flags. The record also contains buyer and payment details, which are never saved.

## Roadmap

The end goal is one loop: collect Grailed data, learn what sells, watch for underpriced listings, and track our own profit, all running on its own with Discord as the front door. **Deals come first, using Chromepedia's prices (via `watchlist.csv`). Then our own sold data takes over, around March 2027.**

Each phase starts when its gate is met, not on a fixed date. The data gates decide when our own numbers are trustworthy enough to replace Chromepedia. (Updated Dec 9, 2026 from the CH Reselling Tech Roadmap.)

| Phase | Rough timing | Starts when |
|---|---|---|
| 1. Grailed collector | done | — |
| 2. Catch deals | Dec 2026 | the first clean daily run with tops and bottoms |
| 3. Build the base | Jan – Feb 2027 | deal alerts are running |
| 4. Own numbers | Feb – Mar 2027 | ~60 days of sold data |
| 5. Scale up | Mar 2027 on | ~90 days of sold data |

- [x] **Phase 1: Grailed collector.** Daily run on GitHub Actions. Saves new active listings in the categories set in `config.py` (jewelry, hats, tops, bottoms, plus the women's versions), checks every tracked listing each day, and when one goes, records whether it sold (with the real sold price and date), was removed, or was relisted.

**Phase 2: Catch deals.** These turn the collected data into money, so they come first.
- [x] **Watchlist.** `watchlist.csv`: 13 high-volume pieces with typical sold prices from Chromepedia, notes and title keywords. The hunter uses the 11 that have a price and are collected (Levi's cross patch jeans are skipped: price varies by patch count; Cox Ucker glasses: eyewear isn't collected).
- [x] **Hourly deal hunter** (`hunt.py`, built 2026-12-10, secrets added). A free keyword and price filter, then one Claude Haiku call per hour to confirm matches (row notes included, so gold Baby Fats are rejected and chain length is flagged). Possible deals go to `#ch-deals` with the listing, Chromepedia's typical price, the percent under, and max offers at 25% and 30% return. Estimated $0.15–$1.80 a month. Adds `keywords` to `watchlist.csv` and a near-miss log (Actions log only).
- [x] **Wallet chain category check** (2026-12-10). Grailed files Chrome Hearts wallet chains under both Jewelry (collected) and Wallets (not collected): 169 of 333 active ones are in Wallets. Adding Wallets would add about 7 listings a day, about 1 of them a wallet chain. Decided 2026-12-10: not added.
- [x] **Red-flag check on each deal** (`redflags.py`, 2026-12-14). Every alert (hourly, daily post, backlog) gets a second Claude Haiku step before it is sent. It reads the listing's own Grailed page (one request per alert): title, description, condition, posting date, the first 6 photos, and the seller's public stats (account age, sales, rating, listings for sale, trusted badge, country; never seller names or IDs). The alert gets a "🚩 Red flags" field under Match: risk (low / medium / high), the warning signs seen, and the exact photos or questions to ask the seller. High risk also puts 🚩 at the start of the title. It never says an item is authentic, and low risk says it isn't proof. If Grailed or Claude fails, the alert still goes out with "Check didn't run". The seller's description is treated as data, not instructions. Try it on one listing without Discord: `scripts/try_redflags.py`. Cost (checked 2026-12-14 on Anthropic's pricing page, platform.claude.com/docs/en/about-claude/pricing: Haiku 5.5 is $0.10 per million input tokens and $0.50 per million output tokens for prompts up to 100,000 tokens): Grailed photos are 1200×1600 (one sampled), about 2,500 tokens each by Anthropic's ⌈w/28⌉×⌈h/28⌉ rule, so 6 photos plus the text is about 16,500 input tokens, plus an estimated 300–1,500 output tokens. That's about $0.002 per alert. At the real volume (2 alerts from 12-11 to 12-14) that's about 15 alerts and $0.03 a month; even 5 alerts a day would be about $0.30 a month.
- [x] **Watchlist apparel + usual range** (2026-12-10). Six high-volume hoodies, sweatshirts, tees and sweatpants added (19 rows, 17 used). New `usual_low` / `usual_high` columns hold Chromepedia's "most sales land between" range. A listing is a possible deal only at or under the lower of 80% of typical and `usual_low` (80% of typical when blank). Offer math still uses the typical price.
- [x] **Hourly offer-target tier** (2026-12-10). A confirmed match above its price line but with a total at or under `OFFER_TARGET_RATIO_HOURLY` (1.30) × the 30%-return max total gets a blue "🎯 Offer target" alert instead of "Possible deal", showing how far the asking price is above each max offer.
- [x] **Daily "Offer targets" post** (`offer_targets.py`, 2026-12-10). Runs after the daily collect; its only Grailed requests are the red-flag check's (one per alert). Watchlist pieces listed 21+ days with at least one price drop, total within `OFFER_TARGET_RATIO_DAILY` (1.45) × the 30% max total, sorted by days listed, with link, price, drops, days listed and both max offers. Posts only new or newly price-dropped listings plus a "plus N still listed" line, and nothing on days with no changes. Since 2026-12-10: one short header (counts and "plus N still listed"), then one full hourly-style alert per listing (photo, offers, match note, labels, days listed, and the price drop or why it's posted), deal-range drops first, at most `DAILY_MAX_ALERTS` (15) a day, paced for Discord's rate limits; anything over the cap or not sent comes the next day. Claude is asked about each listing once (answers kept in `data/watchlist_matches.csv`; what was posted in `data/offer_targets_posted.csv`). Same `#ch-deals` channel for now.
- [x] **Collector saves shipping** (2026-12-10). New `shipping` column in `listings.csv`: the seller's US shipping (blank if they don't ship to the US), refreshed by the daily lookup. Existing rows were filled once from the raw backups (`scripts/backfill_shipping.py`, no requests).
- [x] **"🟢 Dropped into deal range" section** (2026-12-10). At the top of the daily post: watchlist listings of any age whose price dropped since yesterday (from `price_changes.csv`) and whose total is now at or under their price line, Claude-confirmed with the same saved answers, showing old price → new price. Very cheap ones say "check authenticity". Fills the gap where a listing got cheap after the hourly hunter saw it.
- [x] **Tighter hat keywords** (2026-12-10). Cemetery Cross trucker → `cemetery`, CH Hollywood trucker → `hollywood` (no standalone `trucker`). Rows with keywords are now decided by keywords only; name words are a fallback for rows without keywords (and still feed the near-miss log). Keyword candidates in 30 days of listings: 196 → 38.
- [x] **Alert restyle + sales tax** (2026-12-10). One alert format for the hourly hunter, daily post and backlog scan. Title compares the asking price with the 30% max offer (same basis: both before shipping and tax), e.g. "🎯 Ask $1,769 · Horseshoe Floral Zip-Up · max offer $1,352 (−23%)", or ✅ when the asking price is already at or under it; linked to the listing. When it is, the alert is labelled "🟢 Meets 30% at asking" (green), even above the price line (check authenticity still comes first). The total cost is in the Listing field; large photo; fields 🔍 Match, ⚠️ Check before offering, 💰 Max offer, 📊 Price, 🏷️ Listing (price + shipping + est. tax = total, days, drops), 💸 Resale; footer "Grailed · Chrome Hearts" with a timestamp. New `watchlist.csv` columns: `short_name` (alert titles) and `alert_note` (the part of the notes we want to see; `notes` stay for Claude). Price line and offer-target line are in the Actions log, not the alert. Sales tax added to costs, offers and tiers (see Offer math).
- [x] **One-time backlog scan** (`backlog.py`, run by hand with the "Backlog scan (one-time)" workflow). The hourly hunter only sees new listings, so watchlist pieces listed before it started were never checked. Reads `listings.csv` (its only Grailed requests are the red-flag check's, one per alert): listings under 21 days use the hourly ratio (1.30), 21+ days the daily ratio (1.45). Claude confirms with the same saved answers. Posts one short header (counts and "Backlog listings have sat unsold. Check authenticity and condition carefully."), then one full hourly-style alert per listing (photo, offers, match note, labels, days listed): grouped by the alert's label: "meets 30% at asking" first (its own count in the header), then check authenticity, possible deals and offer targets, each furthest under its price line first. Goes to the `BACKLOG_WEBHOOK_URL` secret's channel (falls back to `DEALS_WEBHOOK_URL`), about 2.5 s apart and waiting whenever Discord's rate-limit headers or a 429 say so. What it posts is saved to `offer_targets_posted.csv`, so the daily post doesn't repeat it. Free dry run (2026-12-10, with 7.5% tax): 55 keyword candidates before Claude (14 meet 30% at asking, 2 check authenticity, 14 possible deals, 25 offer targets). Ran 2026-12-10 at ~6:07 PM ET, before a fresh collect, so some listings may have sold: Claude answered 55 listings and 24 alerts were posted and saved.
- [x] **Private data repo** (2026-12-10). All collected data (`listings.csv`, raw backups, run log, Claude's answers, what was posted) moved to the private repo `ch-market-data-private`, because `listings.csv` has seller IDs and this repo is public. The daily collect and backlog workflows check it out into `data/` with `DATA_REPO_TOKEN` (a fine-grained token limited to that one repo) and push new data there; this repo's workflows only need read access. `data/` was also removed from this repo's old commits. The hourly hunter doesn't use `data/`, so it didn't change.
- [x] **Colorways** (2026-12-10). Claude now names the color/colorway it sees in the photo for hats and clothing (`variant`, saved with its answer), and the alert's Match line shows it, since titles often leave it out. A one-time Chromepedia check (colour filter on each product page: 90-day average plus the median of the last 6 months' sales) found four pieces whose colorways sell for meaningfully different prices (≥15% on the average and ≥10% on the median). Each colorway is now its own row with its own price and range: Stacked Logo Beanie (black $450, red $325, purple $417), CH Beanie (black $466, blue $356, red $344), Neck Logo Long Sleeve (black $535, white $411) and Horseshoe Floral Zip-Up (black $2,289, white $1,548). Colour rows share the same keywords, and Claude picks the row from the photo; rarer colours count as no match. The other hat and apparel rows say "all colorways count", with alert notes where one colour runs a bit lower (baseball cap red ~10%, Cemetery Cross white ~13%, Vertical Logo zip white ~14%, floral pullover white ~20% on few sales). 23 rows used now.
- [x] **Grailed prices** (2026-12-10). We resell on Grailed, and Grailed sells below the other stores Chromepedia tracks, so `typical_sold_price` is now the median of the last 6 months' Grailed sales (from Chromepedia's sold history, colour-filtered for colour rows) wherever there are 8+ of them, and `usual_low` / `usual_high` are the middle half of those sales (`range_source` = `grailed`). Rows with fewer Grailed sales keep their price and Chromepedia's all-store range, labelled "(all stores)" in alerts. 21 of 23 rows switched, most of them lower (FUCK Hollywood trucker $495 → $300, Baby Fat $1,298 → $962), so max offers and price lines dropped with them. A price is only raised after confirming the product page: the Dagger Pendant ($400 → $440) is the same silver piece. Kept: Stacked Logo Beanie (purple), only 6 Grailed sales. The 6mm Spacer was kept at first, then converted to the Forever spacer (see below). Tests now use a frozen copy of the watchlist (`tests/fixtures/watchlist.csv`), so price updates don't break them.
- [x] **Forever 6mm Spacer** (2026-12-10). The spacer row was priced from Chromepedia's busiest "6mm Spacer Ring" page, whose sales are all Forever spacers, while its note said Forever was a different item. The row is now the Forever 6mm Spacer Ring (silver): $658 typical (median of 12 Grailed sales in 6 months, Forever style only), usual $591–$821, keywords `forever + spacer, forever + ring`. The plain spacer, 3mm Forever, Forever Fuck You, NTFL and other spacer versions are different items. The backlog dry run went from 22 to 17 candidates: the 3 plain or NTFL spacers the old keywords caught no longer match, and the 2 Forever spacers listed now ($549 and $586 asking) are above the new offer-target line.
- [x] **Near misses need a design word** (2026-12-10). A near miss (cheap, right category, didn't pass the keywords; Actions log only) now has to share a distinctive design word with the row, like hollywood, cemetery, dagger, horseshoe or neck. Generic words (cross, logo, zip, floral, hoodie, tee, ring, pendant, hat and other item types; list in `NEAR_MISS_GENERIC_WORDS` in `config.py`) no longer count, and "crew neck" counts as a collar, not the Neck Logo design. On today's active listings: 3,019 near misses → 574, nearly all of them "horseshoe". Then "horseshoe" was limited: for near misses it only counts when the title also has that row's item word (sweatpants / sweat pants / joggers, crewneck / crew neck / sweatshirt, zip, pullover / hoodie; `NEAR_MISS_ITEM_WORDS` in `config.py`), so horseshoe tees, leggings and tanks stay out: 574 → 27. "Vertical" got the same rule (only with "zip" or "hoodie" for the Vertical Logo Zip Hoodie row), and "V-neck" / "v neck" / "vneck" counts as a collar like "crew neck": 27 → 11. Rows named only with generic words (CH Baseball Cap, CH Beanie) no longer log near misses.
- [x] **Possible duplicate warning** (`recent_alerts.py`, 2026-12-10). When an alert would go out for a listing with the same asking price and a very similar title (the relist test, 80% alike) to a different listing alerted in the last 24 hours by any scan (hourly, daily or backlog), the new alert gets "⚠️ Possible duplicate listing (same seller?)" with a link to the earlier one. Earlier messages are never edited. Each scan writes only its own file (`recent_alerts/hourly.csv`, `daily.csv`, `backlog.csv` in the private repo: listing ID, link, title, price, time, no seller details; 48 hours kept) and reads all three, so saves never clash. The hourly hunt now checks out just that folder with `DATA_REPO_TOKEN` and pushes its file when it sent an alert; all three workflows pull before pushing and retry up to 3 times.
- [x] **Relist fix** (2026-12-14). From 12-10 to 12-14, 629 of 839 "relisted" listings were wrong: the 7-day test used the day our collector first saw the other listing, and our first runs first-saw ~15,000 listings that had been up for weeks. Big stores' older, similar-titled listings were taken as reposts, and those listings never got their sold/removed check. Now the repost's own posting date must be on or after the old listing's last day live. The 629 were put back to "gone" (or "removed" where a check had already said so) in the private data with `scripts/repair_relists_2026_12_14.py`, so the next daily collect checks them.
- [ ] **Tune the filters after a week.** Use the near-miss log to loosen or tighten keywords, the price line (80% ratio / usual_low) and the offer-target ratios. Move offer targets to their own channel if they crowd out possible deals.

**Phase 3: Build the base.**
- [ ] **Storage upkeep, by 2027-02-09.** `listings.csv` grows ~110 MB a year and GitHub refuses files over 100 MB; raw backups grow ~440 MB a year and GitHub recommends repos under 1 GB. Each run warns on Discord once `listings.csv` passes 40 MB.
  1. Move `sold` / `removed` / `relisted` rows older than 60 days into monthly files (`data/archive/listings-YYYY-MM.csv`), so `listings.csv` stays well under 100 MB.
  2. Keep the last 90 days of raw backups in the repo and move older months to GitHub Releases (one compressed file per month), so the repo stays under 1 GB.
- [ ] **Product labeling** (replaces the old "Catalog + matching" phase). Claude Haiku tags each sold listing with the product it is, such as Dagger Pendant. This is what makes product-level stats possible.
- [x] **Profit tracker in Google Sheets** (confirmed 2026-12-14). The tracker (our buys and sales with fees, profit, return and monthly totals) is already a Google Sheet and in use. The `#ch-sales` bot will read it from there.
- [ ] **`#ch-sales` sold reports.** When a tracker row turns Sold, post the item photo, a big SOLD headline, profit or loss in green or red, return, days held, and month-to-date totals.

**Phase 4: Own numbers.** Our data replaces Chromepedia as the source of truth.
- [ ] **Own price index** (replaces the old "Analysis" phase). Per product: median sold price over 60–90 days, sales per month, days to sell, price drops before a sale, and how far under asking things sell. Ranks the **top 25 movers**.
- [ ] **Monthly watchlist refresh.** A monthly job scores products and opens a GitHub pull request proposing adds, removes and price updates. Rules: at least 5 sales in 90 days, and a warning flag on any price change over 20%. We approve with one click.
- [ ] **eBay collector.** More mispriced listings, and an official API for active listings. The best next platform.
- [ ] **Weekly digest.** One Sunday post: deals sent, sales and profit for the week, biggest price movers, and collector health.

**Phase 5: Scale up.**
- [ ] **Ask-your-data bot (`/ask`).** Ask in plain English, for example "what was the fastest-selling piece this month?" or "should I offer $500 on this link?". Claude pulls the right numbers from our data and answers with real figures. Probably a Discord bot plus the Claude API, not Managed Agents.
- [ ] **Market dashboard.** A web page of charts: price trends per product, top movers, sell-through, deal hit rate, and our own profit by month. The piece to show in interviews.
- [ ] **More platforms.** Each one is a new collector plugged into the same supervisor, data format and deal hunter. Check each platform's rules before building.

  | Source | Why add it | Notes |
  |---|---|---|
  | Mercari US, Depop, Poshmark | Casual sellers, more underpricing | Check what each allows |
  | Mercari JP, Yahoo Auctions JP | Often the lowest prices | Proxy fees, import costs and fakes cut the margin; needs a landed-cost calculator |
  | Resale stores with public sold pages | True sold prices without a login, the way Chromepedia gets them | Find candidates from Chromepedia's "Just sold" sellers |
- [ ] **Retail vs. resale drop analyzer.** Connect ch-monitor to the price index. When Chrome Hearts drops or restocks a piece, instantly show its resale value and whether buying at retail is worth it.

**Later ideas (not scheduled).**
- [ ] **Authenticity reference library.** Close-up photos of pieces we know are real (stamps, engravings, fonts), fed to the red-flag check as examples. It sharpens warnings but never replaces professional authentication.
- [ ] **Listing writer.** Give Claude our photos and details; it drafts titles, descriptions and tags tuned for Grailed, eBay and Depop search.
- [ ] **Offer outcome tracking.** Log each offer we send and whether it was accepted, so the suggested offer learns what actually works.
- [ ] **Size-aware pricing.** Rings and clothing sell differently by size. Price by product plus size once there is enough data.
- [ ] **Move to a real database.** When CSVs get slow or big, switch to SQLite or a hosted Postgres. The collectors and bots keep working; only storage changes. Required before multi-brand support adds any high-volume brand.
- [ ] **Multi-brand support.** Make the brand a setting so other brands (for example Balenciaga) can be added later without rewriting anything:
  1. **Designer filter per brand.** Brands are listed in `config.py`, each with its own Grailed designer ID (Chrome Hearts is `405` today, hard-coded as `GRAILED_DESIGNER_ID`) and its own categories.
  2. **A `brand` column in the data.** Added to `listings.csv`, `price_changes.csv` and `run_log.csv`; existing rows get `chrome_hearts`.
  3. **Per-brand watchlists.** For example `watchlists/chrome_hearts.csv` and `watchlists/balenciaga.csv`, each with its own typical prices and keywords, read by the deal hunter.
  4. **Move to a database first.** Chrome Hearts alone adds ~1,000 listings a day across our categories. A high-volume brand could multiply that, which would push the CSVs and the daily request budget well past what the current setup handles.
- [ ] **Collector status line.** The muted status channel is already live; later it can add a weekly line on requests used, file sizes and check backlog.

Every bot reads our data and posts only what we need, never raw collected data.

## Offer math

```
total cost        = price + seller's shipping + sales tax
sales tax         = tax rate × price (+ tax rate × shipping, if TAX_SHIPPING)
net after selling = sold price − Grailed fees − our shipping when we resell
max total cost    = net after selling ÷ (1 + target return)
max offer         = (max total cost − shipping − tax on shipping) ÷ (1 + tax rate)
```

Grailed's seller fees ([fees](https://support.grailed.com/hc/en-us/articles/30282580172045-What-are-the-fees), [payment processing](https://support.grailed.com/hc/en-us/articles/30299544492301-Does-Grailed-charge-a-payment-processing-fee), checked 2026-12-09): 9% commission on sales of $120 and up (6%, minimum $1.99, under $120), plus 3.49% + $0.49 US payment processing. Grailed says fees can change; they're in `config.py`.

Sales tax is part of what we pay: `SALES_TAX_RATE` in `config.py`, 7.5% (Hillsborough County, FL: 6% state + 1.5% county), on the item price, and on shipping too because `TAX_SHIPPING` is on (the cautious choice). The max offer leaves room for it, and the price tiers (price line, offer-target line) compare against the total **with** tax, so the 30% / 25% returns hold after tax.

Example: a piece sells for $800, so fees are $72 + $28.41 = $100.41, and $15 shipping → keep **$684.59**. For a 30% return on what you pay, pay at most $684.59 ÷ 1.3 = $526.61 in total. If the seller charges $15 shipping and tax is 7.5% on price and shipping: ($526.61 − $15 − $1.13) ÷ 1.075 → offer up to **$474** (total $525.67). With no tax it would be $511. Offers are rounded down to whole dollars.

"Return" here means profit as a share of what you **pay**, not of the sale price.

"Avg sold price" uses real `sold_price` values only (status `sold`), not asking prices. On Grailed it excludes the buyer's shipping.

## Ground rules

- **Be gentle with the sites.** Grailed has no public API and its terms don't allow scraping. Keep requests few and slow (the full collection once a day, plus the hourly hunter's ~2–3 search requests an hour, ~60 a day), never log in or get around a login or bot check, and use this for personal research only. A daily Grailed run, once the tracked pool has filled up (a few weeks), is about 20 search requests, ~60 "still up?" lookups and up to ~700 sold/removed checks (capped at 800), all 3 seconds apart: roughly 750 requests and 40 minutes.
- **Suggestions only.** The tool never sends offers or messages by itself. A person decides.
- **Underpriced can mean fake.** Listings far below market get flagged for an authenticity check, not called a deal.
- **No secrets in the code.** Webhook links and any keys go in GitHub repository secrets.
- **No collected data in the public repo.** It lives in the private `ch-market-data-private` repo.

## Setup

1. Public GitHub repo (unlimited free Actions minutes).
2. Add secrets (Settings → Secrets and variables → Actions → New repository secret):
   - `DISCORD_WEBHOOK_URL`: error and health alerts.
   - `DEALS_WEBHOOK_URL`: possible deals from the hourly hunter (its own channel, e.g. `#ch-deals`).
   - `BACKLOG_WEBHOOK_URL` (optional): the one-time backlog scan's alerts. Left out, they go to the deals channel.
   - `ANTHROPIC_API_KEY`: Claude API key for the hunter's matching (set a monthly spend limit in the Claude Console).
   - `DATA_REPO_TOKEN`: lets the workflows read and save the private data repo. A fine-grained token with **Contents: Read and write** on `ch-market-data-private` only (next step).
3. **Private data repo.** Create `ch-market-data-private` (Private, empty). Then a fine-grained token: GitHub → Settings → Developer settings → Fine-grained tokens → Repository access: only `ch-market-data-private`; Permissions → Repository permissions → **Contents: Read and write** (Metadata read-only is added automatically; leave everything else at No access). **It must be Contents, not Actions:** a token with Actions permission (like the cron-job.org one) fails the "Get the data (private repo)" step with a 403. Save it as the `DATA_REPO_TOKEN` secret above. It expires: renew it before the date. This repo's own workflows only need read access (each workflow sets `contents: read`).
4. Actions tab → **Daily collect** → **Run workflow** once to start collecting, and **Hourly hunt** → **Run workflow** once to check it works.
5. **Scheduling is done by cron-job.org, not GitHub** (GitHub's own schedule never fired for either workflow, checked 2026-12-10). The workflows have no `schedule:`, only the **Run workflow** trigger, so nothing runs twice.
   - Token: GitHub → Settings → Developer settings → Fine-grained tokens. Repository access: only `ch-market-data`. Permissions: **Actions: Read and write** (Metadata read-only is added automatically). It expires: renew it before the date and paste the new one into both jobs.
   - Two cron-job.org jobs, each a `POST` to `https://api.github.com/repos/BrannonNickles/ch-market-data/actions/workflows/<file>/dispatches` with body `{"ref":"main"}` and headers `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`. GitHub answers 204 when it worked.
     - `hunt.yml`: every hour at minute 37.
     - `collect.yml`: every day at 9:17, time zone America/New_York (stays 9:17 AM Eastern all year).
   - Check: Actions tab shows the runs as **workflow_dispatch**.

**Hourly hunter, on your own computer:** `python hunt.py --dry-run --no-ai` prints the alerts it would send, without Claude or Discord. Drop `--no-ai` to use Claude (needs `ANTHROPIC_API_KEY`). Add `--since-minutes 600` to look further back.

**Run it on your own computer:**
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
git clone https://github.com/BrannonNickles/ch-market-data-private.git data   # the data (needs access to the private repo)
.venv/bin/python -m pytest        # tests, no internet needed
.venv/bin/python run_all.py       # a real collection into data/
```

**Add a category:** add a line to `GRAILED_CATEGORIES` in `config.py` with Grailed's category value (e.g. `"outerwear": "category:outerwear"`). To check only a share of its disappearances, add it to `CHECK_SAMPLE_RATE`.

**Discord alerts** go out when a collector crashes, or when a run looks wrong without crashing: zero listings, under half the recent average (of normal runs only: first runs of a category and second runs on the same day are left out, and a second run on the same day isn't compared), more than half of tracked listings vanishing at once, a category hitting its page limit, most sold/removed checks failing, checks piling up past the per-run limit, or `listings.csv` passing 40 MB.

**Busy days:** Grailed's search returns at most 1,000 results per query, and one bulk seller can post close to that in a day. The collector reads newest-first and, when a query runs out, starts a new one for listings posted before the oldest it just got, until it reaches listings we already have. It stops at `MAX_PAGES_PER_CATEGORY` (30 pages = 3,000 listings) per category per run and warns if it gets there.

## Project layout

```
config.py              settings: categories, request pacing, relist and alert thresholds
run_all.py             supervisor: runs collectors, merges, saves, alerts
collectors/grailed.py  Grailed collector
storage.py             data files: merge, de-dupe, price history, relist detection
alerts.py              Discord messages (errors, and deals to their own channel)
hunt.py                hourly deal hunter: newest listings → pre-filter → Claude → deal / offer-target alerts
offer_targets.py       daily post: drops into deal range, and stale price-dropped pieces near our max offer
backlog.py             one-time scan of already-listed pieces in the deal / offer-target range
recent_alerts.py       every scan's alerts from the last day, for the "possible duplicate listing" warning
watchlist.py           reads watchlist.csv; the free keyword and price pre-filter
watchlist.csv          pieces to watch: typical sold price (Grailed median), usual range, notes, title keywords
matcher.py             Claude Haiku confirms which watchlist piece a listing is
redflags.py            Claude Haiku red-flag check on each alert: warning signs, what to ask the seller
offers.py              Grailed fees and suggested max offers
scripts/explore_grailed.py   one-off script used to check how Grailed serves data
scripts/backfill_shipping.py one-off: filled the shipping column from raw backups (2026-12-10)
scripts/try_redflags.py      run the red-flag check on one listing and print it (no Discord)
scripts/repair_relists_2026_12_14.py one-off: put the 629 false relists back to gone (2026-12-14)
scripts/probe_listing_page.py  one-off check: can a plain request read a listing's sold data?
tests/                 tests (pytest); tests/fixtures/watchlist.csv is a frozen watchlist so price updates don't break them
.github/workflows/collect.yml  the daily GitHub Actions run (data checked out from, and saved to, the private repo)
.github/workflows/backlog.yml  the one-time backlog scan (run by hand)
.github/workflows/hunt.yml     the hourly deal hunter (memory in GitHub's cache; its recent alerts saved to the private repo)
data/                  not in this repo: a clone of the private ch-market-data-private repo
```

## Related

- **ch-monitor**: posts Chrome Hearts website drops and restocks to Discord every 5 minutes.
- **Profit tracker**: a Google Sheet of our buys and sales with fees, profit, return and monthly totals (Dec 2026 to Dec 2028).
