# CLAUDE.md

This project is **CH Market Data**: a personal resale price index for Chrome Hearts, built by Brannon and Brannon's cousin. The [README](README.md) is the plan: follow it, and say so whenever something we decide changes it.

## Goal

Collect Chrome Hearts listings (active and sold) from resale marketplaces, match each listing to a product in our catalog, and find the top 25 "movers" (pieces that sell fast and often). Then flag listings of those pieces priced under their average sold price, with a suggested offer for a 25–30% return on cost after fees.

## How we build it

- Python. Runs on GitHub Actions (public repo, free). Secrets go in GitHub repository secrets, never in code.
- Collecting is plain code: one collector script per platform plus a supervisor script (`run_all.py`) that runs them, merges and de-dupes the results, and alerts Discord when one breaks. No AI agents for collecting.
- AI is only for matching messy listing titles and photos to catalog products.
- Every collector saves listings in the shared data format from the README.
- Build in the README's phase order. Grailed first. Don't jump ahead unless asked.

## Rules

- Keep scraping light: few, slow requests, about one run a day. Personal research only.
- The tool only suggests offers. It never sends offers or messages by itself.
- Very underpriced listings get flagged as "check authenticity," not "deal."
- Don't guess marketplace fees, site structure or prices. Look them up, or say what needs to be checked.

## How to work with Brannon

- Brannon is a business analytics student and this is a resume project: explain what the code does and why, in plain terms, so Brannon can talk about it in an interview.
- Keep code simple and well commented. Prefer small working steps Brannon can test over big rewrites.
- When something needs Brannon to do it (GitHub settings, secrets, running a workflow), give exact click-by-click steps.
- Test code before handing it over, and say honestly what couldn't be tested.
