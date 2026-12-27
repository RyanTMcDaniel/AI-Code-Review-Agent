"""What the warehouse manager reads in the morning."""

import events
import stock


def reorder_list(levels, minimum=5):
    """One text row per SKU that is running low, in SKU order."""
    low = stock.low_items(levels, minimum)
    return [f"{sku}: {units} left" for sku, units in sorted(low.items())]


def activity(count=10):
    """The latest events, for the activity panel."""
    return events.recent(count)


def headline():
    """The most recent event as one line, or a note that nothing happened."""
    latest = activity(5)
    if not latest:
        return "Nothing yet"
    return f"Latest: {latest[0]['kind']} {latest[0]['detail']}"


def best_sellers(lines, count):
    """The SKUs with the most units sold, biggest first."""
    totals = {}
    for line in lines:
        totals[line["sku"]] = totals.get(line["sku"], 0) + line["quantity"]
    return sorted(totals, key=totals.get, reverse=True)[:count]
