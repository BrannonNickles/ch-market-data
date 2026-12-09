# CH Market Data

A personal resale price index for Chrome Hearts. It collects listings, both for sale and sold, from resale marketplaces, matches them to a catalog of products, and tracks what each piece actually sells for and how fast it sells. The end goal is to find listings priced under market value on the pieces that sell fastest.

Think of it as an auction house flipper tool, but for Chrome Hearts.

> **Status:** planning. Nothing below is built yet. This README is the plan, and gets updated as each part ships.

---

## What it will do

1. **Collect.** Pull Chrome Hearts listings (for sale and sold) from each marketplace on a schedule and save them.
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

Every collector saves listings in the same shape, whatever the platform:

| Field | Example | Notes |
|---|---|---|
| `platform` | `grailed` | |
| `listing_id` | `48213377` | the platform's own ID |
| `url` | `https://...` | |
| `title` | `Chrome Hearts Small Cross Pendant` | as the seller wrote it |
| `category` | `jewelry` | platform's category if it has one |
| `size` | `OS` | |
| `condition` | `used` | |
| `price` | `640.00` | current asking price (USD) |
| `status` | `active` / `sold` / `removed` | |
| `sold_price` | `600.00` | only when sold |
| `listed_at` | `2026-12-01` | |
| `sold_at` | `2026-12-09` | only when sold |
| `first_seen` / `last_seen` | dates | when our collector saw it |
| `photo_url` | `https://...` | first photo |
| `product_id` | `pendant/small-cross` | filled in later by `match.py` |

## Roadmap

- [ ] **Phase 1: Grailed collector.** Daily run on GitHub Actions, saves active + sold listings. *Start ASAP so sales data builds up.*
- [ ] **Phase 2: Catalog + matching.** About 50 products to start (rings, pendants, hats), AI matching, spot-check accuracy.
- [ ] **Phase 3: Analysis + dashboard.** Average listed vs. sold, sell-through, days to sell, top 25 movers.
- [ ] **Phase 4: Deal alerts.** Underpriced top movers → Discord with suggested offer.
- [ ] **Phase 5: More platforms.** eBay, then others (Japanese marketplaces later).

## Offer math

```
net after selling = avg sold price × (1 − fee %) − shipping
max offer         = net after selling ÷ (1 + target return)
```

Example: a piece averages $800 sold, ~13% Grailed fees, $15 shipping → keep ~$681. For a 30% return on what you pay, offer up to $681 ÷ 1.3 ≈ **$524**.

"Return" here means profit as a share of what you **pay**, not of the sale price.

## Ground rules

- **Be gentle with the sites.** Grailed has no public API and its terms don't allow scraping. Keep requests few and slow (one run a day), don't scrape while signed in to the account you buy and sell with, and use this for personal research only.
- **Suggestions only.** The tool never sends offers or messages by itself. A person decides.
- **Underpriced can mean fake.** Listings far below market get flagged for an authenticity check, not called a deal.
- **No secrets in the code.** Webhook links and any keys go in GitHub repository secrets.

## Setup (once Phase 1 is built)

1. Public GitHub repo (unlimited free Actions minutes).
2. Add secrets: `DISCORD_WEBHOOK_URL` for error and deal alerts.
3. Settings → Actions → General → Workflow permissions → **Read and write**.
4. Actions tab → run the workflow once to start collecting.

## Related

- **ch-monitor**: posts Chrome Hearts website drops and restocks to Discord.
- **Profit tracker**: spreadsheet of our own buys, sales and monthly profit.
