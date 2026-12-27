"""Stock levels per SKU."""


class Stock:
    def __init__(self, levels):
        self.levels = dict(levels)

    def take(self, sku, quantity):
        """Remove quantity units. Raises ValueError, and removes none, if short."""
        if quantity > self.levels.get(sku, 0):
            raise ValueError(f"not enough stock: {sku}")
        self.levels[sku] -= quantity

    def put(self, sku, quantity):
        """Add quantity units."""
        self.levels[sku] = self.levels.get(sku, 0) + quantity


def low_items(levels, minimum):
    """SKUs below minimum, as a dict of SKU to units left."""
    return {sku: units for sku, units in levels.items() if units < minimum}
