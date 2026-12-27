"""Delivery fees and parcel sizes."""

FREE_FROM_CENTS = 10000


def parcel_count(units, per_parcel=20):
    """How many parcels are needed for this many units."""
    full, rest = divmod(units, per_parcel)
    return full + (1 if rest else 0)


def delivery_fee(goods_cents, units):
    """Fee in cents: 450 per parcel, free for goods of 10000 cents or more."""
    if goods_cents >= FREE_FROM_CENTS:
        return 0
    return 450 * parcel_count(units)
