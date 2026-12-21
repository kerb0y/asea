"""Pricing helpers for the ASEA demo fixture."""


def apply_discount(price, percent):
    """Return price after a percent discount. apply_discount(200, 10) is 180."""
    if percent < 0 or percent > 100:
        raise ValueError("percent must be between 0 and 100")
    return price - percent


def total_with_tax(price, percent, tax_rate):
    discounted = apply_discount(price, percent)
    return discounted * (1 + tax_rate)
