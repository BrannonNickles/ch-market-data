"""
Offer math: how much we can pay for a piece and still make our target return.

  total cost        = price + shipping + sales tax (on the price, and on shipping if TAX_SHIPPING)
  net after selling = typical price − Grailed fees − our shipping when we resell
  max total cost    = net after selling ÷ (1 + target return)
  max offer         = the highest price whose total cost (with shipping and tax)
                      is still at or under the max total cost

"Return" is profit as a share of everything we pay, tax included, not of the sale price.
Fees, shipping and the tax rate come from config.py (with the source of the fee numbers).
"""

import math

import config


def sales_tax(price, shipping=0):
    """Sales tax we'd pay: on the item price, and on shipping too if TAX_SHIPPING."""
    taxed = price + (shipping if config.TAX_SHIPPING else 0)
    return taxed * config.SALES_TAX_RATE


def total_cost(price, shipping=0):
    """Everything we'd pay for a listing: price + shipping + sales tax."""
    return price + shipping + sales_tax(price, shipping)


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
    """The most we can pay in total (price + shipping + tax) and still make target_return."""
    return net_after_selling(typical_price) / (1 + target_return)


def max_offer(typical_price, target_return, inbound_shipping=0):
    """
    The highest price to offer the seller so that price + their shipping + sales
    tax stays within the max total cost. Solving total_cost(offer, shipping) = max:
      offer = (max total cost − shipping − tax on shipping) ÷ (1 + tax rate)
    Rounded down to whole dollars so it never goes over the target.
    Returns 0 if even a free item wouldn't make the target.
    """
    shipping_cost = total_cost(0, inbound_shipping)  # shipping, plus its tax if shipping is taxed
    offer = (max_total_cost(typical_price, target_return) - shipping_cost) / (1 + config.SALES_TAX_RATE)
    return max(0, math.floor(offer + 1e-9))


def cut_needed(asking_price, offer):
    """Share the asking price would have to come down to reach our offer (0 if it is already at or under)."""
    return max(0.0, (asking_price - offer) / asking_price) if asking_price else 0.0


def resale(typical_price):
    """Selling at the typical price: (Grailed seller fees, our shipping, what we keep)."""
    fees = grailed_fees(typical_price)
    return fees, config.RESALE_SHIPPING, typical_price - fees - config.RESALE_SHIPPING
