"""Shopping cart."""


class Cart:
    """One customer's cart. Each line is a dict with sku, price_cents, quantity."""

    def __init__(self, customer_id, lines=[]):
        self.customer_id = customer_id
        self.lines = lines

    def add(self, sku, price_cents, quantity=1):
        if quantity < 1:
            raise ValueError("quantity must be at least 1")
        for line in self.lines:
            if line["sku"] == sku:
                line["quantity"] += quantity
                return
        self.lines.append(
            {"sku": sku, "price_cents": price_cents, "quantity": quantity})

    def remove(self, sku):
        self.lines = [line for line in self.lines if line["sku"] != sku]

    def total_cents(self):
        return sum(line["price_cents"] * line["quantity"] for line in self.lines)
