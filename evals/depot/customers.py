"""Customer records, kept in memory."""

_customers = {}


def add_customer(customer_id, name, tier="standard"):
    if customer_id in _customers:
        raise ValueError(f"customer already exists: {customer_id}")
    _customers[customer_id] = {"id": customer_id, "name": name, "tier": tier}


def find_customer(customer_id):
    """The customer record. Raises KeyError if there is no such customer."""
    return _customers[customer_id]


def clear():
    _customers.clear()
