import cart
import catalog
import inventory
import orders
import pricing
import reports
import sessions
import shipping


def test_cart_totals_and_merges_lines():
    c = cart.Cart("alice", [])
    c.add("MUG", 1200)
    c.add("MUG", 1200, 2)
    assert c.total_cents() == 3600


def test_bulk_price():
    assert pricing.bulk_price_cents(100, 1) == 100
    assert pricing.bulk_price_cents(100, 20) == 1700


def test_split_payment():
    assert pricing.split_payment(900, 3) == [300, 300, 300]


def test_reserve():
    stock = inventory.Inventory({"MUG": 5})
    assert stock.reserve("MUG", 2) == 3


def test_drop_expired():
    batches = [{"expires": "2026-01-01"}, {"expires": "2026-12-01"}]
    assert inventory.drop_expired(batches, "2026-06-01") == [{"expires": "2026-12-01"}]


def test_shipping():
    assert shipping.shipping_cents(2, "domestic") == 700


def test_orders():
    store = orders.OrderStore()
    order_id = store.create("a@example.com", 1200)
    assert store.find_by_email("a@example.com") == [(order_id, "a@example.com", 1200)]


def test_session_round_trip():
    token = sessions.create_session("alice", now=0)
    assert sessions.user_for(token, now=10) == "alice"
    assert sessions.user_for(token, now=4000) is None


def test_average_order():
    assert reports.average_order_cents([(1, "a", 100), (2, "b", 300)]) == 200


def test_catalog_find_and_search():
    assert catalog.find("MUG-RED-M")[1] == "Red Mug M"
    assert len(catalog.search("red mug")) == 6
