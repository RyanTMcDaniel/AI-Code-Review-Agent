"""Reading amounts typed by people."""


def parse_cents(text):
    """'12.50' as 1250. A blank field counts as 0."""
    text = text.strip()
    if not text:
        return 0
    whole, _, part = text.partition(".")
    return int(whole) * 100 + int(part.ljust(2, "0")[:2] or 0)
