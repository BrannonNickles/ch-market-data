"""
Offer math: how much we can pay for a piece and still make our target return.

  net after selling = typical price − Grailed fees − our shipping when we resell
  max total cost    = net after selling ÷ (1 + target return)
  max offer         = max total cost − the shipping the seller charges us

"Return" is profit as a share of what we pay, not of the sale price.
Fees and shipping come from config.py (with the source of the fee numbers).
Sales tax a buyer may pay on top is not included.
"""

import math

import config


def grailed_fees(sale_price):
    """Grailed's seller fees on one sale: commission plus payment processing."""
    if sale_price >= 120:
        commission = sale_price * config.GRAILED_COMMISSION
    else:
        commission = max(sale_price * config.GRAILED_COMMISSION_UNDER_120, config.GRAILED_COMMISSION_MIN)
    processing = sale_price * config.GRAILED_PROCESSING_RATE + config.GRAILED_PROCESSING_FIXED
    return commission + processing


def net_after_selling(typical_price):
    """What we keep if we resell at the typical price."""
    return typical_price - grailed_fees(typical_price) - config.RESALE_SHIPPING


def max_total_cost(typical_price, target_return):
    """The most we can pay in total (price + shipping to us) and still make target_return."""
    return net_after_selling(typical_price) / (1 + target_return)


def max_offer(typical_price, target_return, inbound_shipping=0):
    """
    The highest price to offer the seller, after their shipping charge.
    Rounded down to whole dollars so it never goes over the target.
    Returns 0 if even a free item wouldn't make the target.
    """
    return max(0, math.floor(max_total_cost(typical_price, target_return) - inbound_shipping))


def asking_vs_offer(asking_price, offer):
    """
    How the seller's asking price (before shipping) compares with our max offer,
    in words: "$84 above" / "$20 under" / "at it". Used in alerts so we can see
    at a glance how big a cut we'd be asking for.
    """
    gap = round(asking_price - offer)
    if gap > 0:
        return f"asking is ${gap:,} above ({gap / asking_price:.0%} cut needed)"
    if gap < 0:
        return f"asking is ${-gap:,} under"
    return "asking is right at it"
