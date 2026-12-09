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

# ---------------------------------------------------------------------------
# Health check: warn on Discord when a run finds far fewer listings than usual.
# ---------------------------------------------------------------------------
LOW_COUNT_RATIO = 0.5  # warn if today's count is under half the recent average
LOW_COUNT_LOOKBACK_RUNS = 7  # how many past runs make up "recent average"

# Where data is saved.
DATA_DIR = "data"
