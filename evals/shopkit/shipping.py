"""Shipping rates."""

BASE_CENTS = {"domestic": 500, "international": 2500}
PER_KG_CENTS = {"domestic": 100, "international": 900}

_rate_cache = {}


def shipping_cents(weight_kg, zone):
    """Cost to ship a parcel of weight_kg to zone."""
    if zone not in BASE_CENTS:
        raise ValueError(f"unknown zone: {zone}")
    if weight_kg in _rate_cache:
        return _rate_cache[weight_kg]
    cost = BASE_CENTS[zone] + PER_KG_CENTS[zone] * weight_kg
    _rate_cache[weight_kg] = cost
    return cost
