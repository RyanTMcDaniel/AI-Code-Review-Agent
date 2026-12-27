"""Line prices, order totals and discounts."""

TIER_PERCENT = {"standard": 0, "silver": 5, "gold": 10}


def line_cents(line):
    return line["unit_cents"] * line["quantity"]


def total(lines):
    """Sum of all lines, in cents."""
    result = 0
    for line in lines:
        result += line_cents(line)
    return result


def percent_off(amount_cents, percent):
    """amount_cents less percent, where percent runs from 0 to 100."""
    return amount_cents - amount_cents * percent // 100


def tier_price(amount_cents, tier):
    """The amount after the discount for this customer tier."""
    return percent_off(amount_cents, TIER_PERCENT[tier])
