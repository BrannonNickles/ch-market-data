# CLAUDE.md

This project is **CH Market Data**: a personal resale price index for Chrome Hearts, built by Brannon and Brannon's cousin. The [README](README.md) is the plan: follow it, and say so whenever something we decide changes it.

## Goal

Collect Chrome Hearts listings (active and sold) from resale marketplaces, match each listing to a product in our catalog, and find the top 25 "movers" (pieces that sell fast and often). Then flag listings of those pieces priced under their average sold price, with a suggested offer for a 25–30% return on cost after fees.

## How we build it

- Python. Runs on GitHub Actions (public repo, free). Secrets go in GitHub repository secrets, never in code.
- Collecting is plain code: one collector script per platform plus a supervisor script (`run_all.py`) that runs them, merges and de-dupes the results, and alerts Discord when one breaks. No AI agents for collecting.
- AI (Claude via the API) is for judgment tasks only: matching listings to products, product labeling, red-flag checks, answering questions about our data, and drafting listing text. Collecting stays plain code. Use the cheapest model that does the job well (Haiku by default).
- When sending listing data to Claude, send only what the task needs. For red-flag checks, send public seller stats (feedback count, account age, listing count), never seller names or IDs.
- Every collector saves listings in the shared data format from the README.
- Build in the README's phase order. Grailed first. Don't jump ahead unless asked.

## Rules

- Keep scraping light: few, slow requests. The full collection runs once a day; the hourly deal hunter only reads the newest listings (~2–3 requests an hour). Personal research only.
- The tool only suggests offers. It never sends offers or messages by itself.
- Very underpriced listings get flagged as "check authenticity," not "deal."
- Don't guess marketplace fees, site structure or prices. Look them up, or say what needs to be checked.

## How to work with Brannon

- Brannon is a business analytics student and this is a resume project: explain what the code does and why, in plain terms, so Brannon can talk about it in an interview.
- Keep code simple and well commented. Prefer small working steps Brannon can test over big rewrites.
- When something needs Brannon to do it (GitHub settings, secrets, running a workflow), give exact click-by-click steps.
- Test code before handing it over, and say honestly what couldn't be tested.

## Current state and gotchas (as of 2026-12-14)

- **Built:** Grailed collector (`run_all.py`), hourly deal hunter (`hunt.py`), daily offer-target post (`offer_targets.py`), one-time backlog scan (`backlog.py`), red-flag check on every alert (`redflags.py`). Phase 2 is built except tuning the filters (due around 2026-12-17). The README roadmap has the details and dates.
- **Data is private.** Collected data lives in the private repo `ch-market-data-private`, cloned locally into `data/` (gitignored here). Workflows check it out with the `DATA_REPO_TOKEN` secret (fine-grained, that repo only, Contents: Read and write). Never commit data or real seller IDs to this public repo. Tests use the fake seller ID 999001.
- **Schedules come from cron-job.org,** not GitHub's `schedule:`. It triggers each workflow's "Run workflow" button: collect at 9:17, hunt at minute 37 every hour.
- **Tests:** `.venv/bin/python -m pytest -q`. They use the frozen `tests/fixtures/watchlist.csv`, not the real watchlist, and a temp data folder (`tests/conftest.py`). Sales tax is off by default in tests.
- **Watchlist prices** (`watchlist.csv`): typical = median of the last 6 months of Grailed sales on Chromepedia when there are 8+ of them, otherwise "all stores". Never raise a row's price without confirming it is the same product.
- **Near misses** (log only, never Discord) need a distinctive design word: `NEAR_MISS_GENERIC_WORDS` and `NEAR_MISS_ITEM_WORDS` in `config.py`. "Horseshoe" and "vertical" count only with the row's item word; "crew neck" and "V-neck" are collars.
- **Possible-duplicate warning:** every scan writes its own `recent_alerts/<scan>.csv` in the private repo and reads all three. The workflows pull before pushing and retry.
- **Daily posted records** (`offer_targets_posted.csv`) are kept until the listing sells, is removed or is relisted. Don't prune them on any other rule.
- **Relists** need the repost's Grailed posting date (`listed_at`) on or after the old listing's `last_seen`. Before 2026-12-14 they didn't, and 629 false relists were repaired.
- **Still to check:** the first daily collect after the relist repair (2026-12-15) checks the repaired listings: expect a heavier run and more sold. Also Haiku's colour (`variant`) answers and the first real red-flag answers in alerts.
- **Still to do (Brannon):** send the GitHub Support message to purge the old data history from the public repo; the cousin re-clones this repo (history was rewritten) and gets added to the private repo.
