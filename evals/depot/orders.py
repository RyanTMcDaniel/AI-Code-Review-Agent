"""Placing and cancelling orders."""

import customers
import events
import pricing
from delivery import delivery_fee


class OrderError(Exception):
    """The order cannot be accepted. The message is shown to the customer."""


def order_cents(lines, tier):
    """What the customer pays: discounted goods plus delivery."""
    goods = pricing.tier_price(pricing.total(lines), tier)
    units = sum(line["quantity"] for line in lines)
    return goods + delivery_fee(goods, units)


def place_order(customer_id, lines):
    """Price an order. Raises OrderError if the customer is unknown."""
    try:
        customer = customers.find_customer(customer_id)
    except KeyError:
        raise OrderError("unknown customer") from None
    amount = order_cents(lines, customer["tier"])
    events.record("order", customer_id)
    return {"customer": customer["name"], "lines": lines, "amount_cents": amount}


def ship_line(warehouse, line):
    """Take one line out of the warehouse and log it as shipped."""
    warehouse.take(line["sku"], line["quantity"])
    events.record("shipped", line["sku"])
    return {"sku": line["sku"], "status": "shipped"}


def return_line(warehouse, line):
    """Put a returned line back on the shelf."""
    warehouse.put(line["sku"], line["quantity"])
    events.record("returned", line["sku"])
