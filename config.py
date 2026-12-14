"""
Settings for the collectors. Change things here, not in the code.
"""

# ---------------------------------------------------------------------------
# Which Grailed categories to collect.
# Left side: our short name (saved in the `category` column).
# Right side: Grailed's filter for that category (checked against real data
# on 2026-12-09). To add a category, add a line; to drop one, put # in front.
# Chrome Hearts listings per day, measured 2026-12-09, in the comments.
# ---------------------------------------------------------------------------
GRAILED_CATEGORIES = {
    "jewelry": "category_path:accessories.jewelry_watches",  # ~485/day
    "womens_jewelry": "category:womens_jewelry",  # ~5/day
    "hats": "category_path:accessories.hats",  # ~69/day
    "tops": "category:tops",  # ~400/day: tees, hoodies, long sleeves, button-ups, sweaters...
    "womens_tops": "category:womens_tops",  # ~17/day
    "bottoms": "category:bottoms",  # ~42/day: sweats, pants, denim, shorts
    "womens_bottoms": "category:womens_bottoms",  # ~5/day
}

# Chrome Hearts' designer ID on Grailed.
GRAILED_DESIGNER_ID = "405"

# ---------------------------------------------------------------------------
# Politeness: how gently we talk to Grailed.
# ---------------------------------------------------------------------------
DELAY_SECONDS = 3  # pause between every request
PAGE_SIZE = 100  # listings per search page
# Grailed's search stops at 1,000 results (10 pages) per query. To get past that
# on busy days, the collector moves back in time windows. This is the most
# search pages it will use per category in one run; hitting it triggers a
# Discord warning, since some new listings may have been missed.
MAX_PAGES_PER_CATEGORY = 30
LOOKUP_BATCH = 1000  # listings checked per "is it still up?" request (Grailed's search allows 1000)

# When a listing disappears, we look it up once on Grailed's public listing
# address to see if it sold (and for how much) or was removed.
MAX_SOLD_CHECKS_PER_RUN = 800  # one request each (~40 min at 3 s); extras wait for the next run
MAX_CHECK_ATTEMPTS = 3  # give up on a listing after this many failed checks

# Which disappeared listings get a sold/removed check (decided once per listing):
#  - under MIN_PRICE_TO_CHECK: never checked (stays "gone")
#  - categories in CHECK_SAMPLE_RATE: only that share is checked, picked at
#    random but repeatably from the listing ID. Any category not listed: all checked.
# When analysing, each checked clothing sale stands for 1 / rate sales (1 / 0.25 = 4).
MIN_PRICE_TO_CHECK = 100
CHECK_SAMPLE_RATE = {
    "tops": 0.25,
    "womens_tops": 0.25,
    "bottoms": 0.25,
    "womens_bottoms": 0.25,
}

# ---------------------------------------------------------------------------
# Storage size: GitHub refuses files over 100 MB. Warn well before that.
# ---------------------------------------------------------------------------
LISTINGS_CSV_WARN_MB = 40

# ---------------------------------------------------------------------------
# Relist detection: a listing that goes away and comes back as a "new" one
# from the same seller isn't a sale.
# ---------------------------------------------------------------------------
RELIST_WINDOW_DAYS = 7  # how close together the old and new listing must be
RELIST_TITLE_SIMILARITY = 0.8  # 0 to 1; how alike the titles must be (1 = identical)
# An alert gets "⚠️ Possible duplicate listing (same seller?)" when another listing with the
# same asking price and a title this similar (RELIST_TITLE_SIMILARITY) was alerted by any scan
# (hourly, daily, backlog) within this many hours. See recent_alerts.py.
DUPLICATE_WINDOW_HOURS = 24

# ---------------------------------------------------------------------------
# Health check: warn on Discord when a run finds far fewer listings than usual.
# ---------------------------------------------------------------------------
LOW_COUNT_RATIO = 0.5  # warn if today's count is under half the recent average
LOW_COUNT_LOOKBACK_RUNS = 7  # how many past runs make up "recent average"

# Where data is saved.
DATA_DIR = "data"

# ---------------------------------------------------------------------------
# Hourly deal hunter (hunt.py): watches the newest listings for watchlist pieces.
# ---------------------------------------------------------------------------
WATCHLIST_CSV = "watchlist.csv"

# Which of our collector categories each watchlist category covers.
# A watchlist category not listed here (e.g. eyewear) is never matched.
WATCHLIST_CATEGORIES = {
    "hats": ["hats"],
    "jewelry": ["jewelry", "womens_jewelry"],
    "clothing": ["tops", "womens_tops", "bottoms", "womens_bottoms"],
}

# Pre-filter (free, no AI). A listing goes to Claude only if:
DEAL_MAX_RATIO = 0.80  # price + US shipping + sales tax is at most 80% of the typical sold price (or the row's usual_low, if lower), and
NAME_WORD_SHARE = 0.6  # its title has any one of its keywords (rows with no keywords: 60% of the name words).
# Words left out of name matching (they're in almost every title).
NAME_FILLER_WORDS = {"ch", "chrome", "hearts", "silver", "the", "with", "of", "and"}

# Words too common on Chrome Hearts listings to make a "near miss" on their own:
# item types (hoodie, tee, ring...) and motifs on most pieces (cross, floral,
# logo...). A near miss needs a shared design word that isn't here, e.g.
# hollywood, cemetery, dagger, horseshoe, stacked, forever, neck, paper.
NEAR_MISS_GENERIC_WORDS = {
    # motifs and details found on most pieces
    "cross", "floral", "logo", "patch", "box", "old", "english", "embroidered", "lettering", "letters",
    "usa", "chest", "back", "sleeve", "sleeves", "pocket", "long", "up", "acrylic", "t",
    # item types
    "zip", "hoodie", "pullover", "crew", "crewneck", "sweatshirt", "sweat", "sweatpants", "pants", "joggers",
    "tee", "shirt", "ring", "pendant", "chain", "wallet", "hat", "cap", "trucker", "baseball", "dad",
    "beanie", "watch", "knit",
}

# "horseshoe" and "vertical" (logo) are on lots of Chrome Hearts pieces (tees,
# leggings, tanks, crop tops...), so for near misses they only count when the
# title also has the row's item word. Matched against the row name: the first
# fragment the name contains wins. A row not listed here never gets a near
# miss from these words.
NEAR_MISS_ITEM_WORD_ONLY = {"horseshoe", "horse shoe", "vertical"}
NEAR_MISS_ITEM_WORDS = [
    ("Vertical Logo", ["zip", "hoodie"]),
    ("Sweatpants", ["sweatpants", "sweat pants", "joggers"]),
    ("Crewneck", ["crewneck", "crew neck", "sweatshirt"]),
    ("Zip-Up", ["zip"]),
    ("Pullover", ["pullover", "hoodie"]),
]

# "Offer target": a confirmed match priced ABOVE its price line (so not a possible
# deal), but whose total is at or under this many times the 30%-return max total
# (max offer + shipping). Close enough that an offer could work.
# Daily is looser: sellers who have waited 21+ days and already dropped the price
# are more likely to accept a deeper offer.
OFFER_TARGET_RATIO_HOURLY = 1.30  # hourly hunter, brand-new listings
OFFER_TARGET_RATIO_DAILY = 1.45  # daily post, stale price-dropped listings
OFFER_TARGET_RETURN = 0.30  # which max offer the ratios multiply (the stricter one)

# Daily "Offer targets" post (offer_targets.py, runs after the daily collect).
OFFER_TARGET_MIN_DAYS = 21  # listed at least this many days
OFFER_TARGET_MIN_DROPS = 1  # and the seller has dropped the price at least once
DAILY_MAX_ALERTS = 15  # daily post: at most this many alerts a day; any extra are posted the next day
OFFER_TARGET_CLAUDE_BATCH = 25  # candidates per Claude request
WATCHLIST_MATCHES_CSV = "watchlist_matches.csv"  # in data/: Claude's answer per listing, asked once
OFFER_TARGETS_POSTED_CSV = "offer_targets_posted.csv"  # in data/: what the last post showed, and at what price

# Alerts at or under this share of the typical price say "Check authenticity",
# never "deal": very cheap often means fake.
AUTH_CHECK_RATIO = 0.40

HUNT_LOOKBACK_MINUTES = 90  # first run (or after the saved state is lost): look this far back
HUNT_OVERLAP_MINUTES = 10  # each run re-reads the last 10 minutes so nothing slips between runs
HUNT_MAX_PAGES = 3  # at most 300 newest listings per run (~43 are posted an hour)
HUNT_MEMORY_DAYS = 7  # remember listings already sent to Claude or alerted for this long
NEAR_MISS_LOG_LIMIT = 50  # near misses printed per run (Actions log only, never Discord)
HUNT_STATE_FILE = "state/hunt_state.json"  # kept between runs by GitHub's cache, never committed

# Claude: cheapest model that does the job well (see CLAUDE.md).
MATCH_MODEL = "claude-haiku-5-5"
MATCH_CONFIDENCE_KEEP = {"high", "medium"}  # "low" and "none" are dropped
REDFLAG_MODEL = "claude-haiku-5-5"  # red-flag check on each alert (redflags.py)
REDFLAG_MAX_PHOTOS = 6  # photos sent per red-flag check (listings often have 10+; the first few show the piece)

# ---------------------------------------------------------------------------
# Sales tax we pay when we buy: Hillsborough County, FL (6% state + 1.5% county
# surtax), set 2026-12-10. TAX_SHIPPING: our choice to also tax the seller's
# shipping charge (the cautious option: lower offers).
# Tax is part of our total cost, so it lowers the max offer and is counted in
# the price tiers (the 30% / 25% returns stay true after tax).
SALES_TAX_RATE = 0.075  # 7.5% = 6% Florida + 1.5% Hillsborough County
TAX_SHIPPING = True  # also tax the seller's shipping charge

# ---------------------------------------------------------------------------
# Offer math. Grailed's seller fees, from Grailed's help pages, checked 2026-12-09:
#   https://support.grailed.com/hc/en-us/articles/30282580172045-What-are-the-fees
#   https://support.grailed.com/hc/en-us/articles/30299544492301-Does-Grailed-charge-a-payment-processing-fee
# Grailed says fees can change: re-check these now and then.
# ---------------------------------------------------------------------------
GRAILED_COMMISSION = 0.09  # sales of $120 and up
GRAILED_COMMISSION_UNDER_120 = 0.06  # sales under $120 ...
GRAILED_COMMISSION_MIN = 1.99  # ... with this minimum
GRAILED_PROCESSING_RATE = 0.0349  # US payment processing ...
GRAILED_PROCESSING_FIXED = 0.49  # ... plus this per sale
RESALE_SHIPPING = 15  # what we'd pay to ship it when we resell (README example value)
TARGET_RETURNS = (0.30, 0.25)  # profit as a share of what we pay
