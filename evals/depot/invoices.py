"""Invoices as plain text."""

from pricing import line_cents, percent_off, total


def money(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def invoice_text(name, lines):
    """One row per line, then the sum of all lines."""
    rows = [f"{line['sku']}: {money(line_cents(line))}" for line in lines]
    rows.append(f"Total for {name}: {money(total(lines))}")
    return "\n".join(rows)


def early_payment_cents(amount_cents, days):
    """What is due if paid after this many days: 2 percent off within 10 days."""
    if days <= 10:
        return percent_off(amount_cents, 2)
    return amount_cents
