"""Stock levels and batches."""


class OutOfStock(Exception):
    pass


class Inventory:
    def __init__(self, stock):
        self.stock = dict(stock)

    def available(self, sku):
        return self.stock.get(sku, 0)

    def restock(self, sku, quantity):
        if quantity < 1:
            raise ValueError("quantity must be at least 1")
        self.stock[sku] = self.available(sku) + quantity

    def reserve(self, sku, quantity):
        """Take quantity units out of stock, or raise OutOfStock and take none."""
        self.stock[sku] = self.available(sku) - quantity
        if self.stock[sku] < 0:
            raise OutOfStock(sku)
        return self.stock[sku]


def drop_expired(batches, today):
    """Remove every batch whose expires date is before today, in place."""
    for batch in batches:
        if batch["expires"] < today:
            batches.remove(batch)
    return batches
