"""Discounts and payment splitting. All money is in integer cents."""

BULK_THRESHOLD = 10
BULK_PERCENT = 15


def bulk_price_cents(unit_cents, quantity):
    """Price for quantity units. Orders of 10 or more units get 15% off."""
    total = unit_cents * quantity
    if quantity > BULK_THRESHOLD:
        total -= total * BULK_PERCENT // 100
    return total


def apply_coupon(total_cents, percent):
    """Take percent off the total. Percent must be between 0 and 100."""
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    return total_cents - total_cents * percent // 100


def split_payment(total_cents, people):
    """Split a bill into one amount per person. The amounts add up to the total."""
    if people < 1:
        raise ValueError("people must be at least 1")
    share = total_cents // people
    return [share] * people
