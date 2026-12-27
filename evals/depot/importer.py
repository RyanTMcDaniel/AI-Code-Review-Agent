"""Importing order lines from CSV rows."""

from amounts import parse_cents as to_cents


def read_row(row):
    """A 'sku,quantity,unit price' row as an order line."""
    sku, quantity, price = row.split(",")
    return {"sku": sku.strip(), "quantity": int(quantity), "unit_cents": to_cents(price)}


def deposits_cents(fields):
    """Sum of a column of deposits. Fields may be blank."""
    return sum(to_cents(field) for field in fields)


def read_rows(rows):
    return [read_row(row) for row in rows if row.strip()]
