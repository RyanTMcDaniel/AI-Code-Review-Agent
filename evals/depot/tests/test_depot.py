import customers
import delivery
import events
import importer
import invoices
import orders
import pricing
import reports
from stock import Stock

LINES = [{"sku": "MUG", "unit_cents": 1200, "quantity": 2}]


def setup_function():
    customers.clear()
    events.clear()


def test_line_price():
    assert pricing.line_cents(LINES[0]) == 2400


def test_add_and_find_customer():
    customers.add_customer("c1", "Ada", "gold")
    assert customers.find_customer("c1")["name"] == "Ada"


def test_parcels():
    assert [delivery.parcel_count(n) for n in (0, 1, 20, 21)] == [0, 1, 1, 2]


def test_ship_and_return():
    warehouse = Stock({"MUG": 5})
    assert orders.ship_line(warehouse, LINES[0])["status"] == "shipped"
    orders.return_line(warehouse, LINES[0])
    assert warehouse.levels == {"MUG": 5}


def test_read_rows():
    assert importer.read_rows(["MUG,2,12.00", ""]) == LINES


def test_money():
    assert invoices.money(1205) == "12.05"


def test_best_sellers():
    assert reports.best_sellers(LINES, 1) == ["MUG"]


def test_headline():
    assert reports.headline() == "Nothing yet"
    events.record("order", "c1")
    assert reports.headline() == "Latest: order c1"
