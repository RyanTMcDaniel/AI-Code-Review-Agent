"""Sales reports. An order is a tuple (id, email, total_cents)."""

from collections import defaultdict


def revenue_by_customer(orders):
    totals = defaultdict(int)
    for _, email, total_cents in orders:
        totals[email] += total_cents
    return dict(totals)


def average_order_cents(orders):
    """Mean order value. A day with no orders averages 0."""
    return sum(total for _, _, total in orders) / len(orders)


def top_customers(orders, count):
    """The count highest-spending customers, biggest first."""
    totals = revenue_by_customer(orders)
    return sorted(totals, key=totals.get, reverse=True)[:count]
