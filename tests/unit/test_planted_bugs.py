"""The planted-bug eval is only worth its answer key, so check the key.

One test per planted bug shows that the bug really misbehaves, against what
the function's own docstring promises. The rest check the grader.
"""

import importlib.util
import random
import subprocess
import sys

import pytest

from evals import grade

BUGS = {b["id"]: b for b in grade.load_bugs()}


def load(name):
    """A fresh copy of a shopkit module, so tests share no module state."""
    spec = importlib.util.spec_from_file_location(f"shopkit_{name}", grade.REPO / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def shared_default_list():
    Cart = load("cart").Cart
    Cart("alice").add("MUG", 1200)
    return Cart("bob").lines != []


def bulk_off_by_one():
    return load("pricing").bulk_price_cents(100, 10) != 850


def split_loses_cents():
    return sum(load("pricing").split_payment(1000, 3)) != 1000


def reserve_corrupts_stock():
    inventory = load("inventory")
    stock = inventory.Inventory({"MUG": 1})
    with pytest.raises(inventory.OutOfStock):
        stock.reserve("MUG", 5)
    return stock.available("MUG") != 1


def remove_while_iterating():
    batches = [{"expires": "2026-01-01"}, {"expires": "2026-01-02"}]
    return load("inventory").drop_expired(batches, "2026-06-01") != []


def cache_ignores_zone():
    shipping = load("shipping")
    return shipping.shipping_cents(2, "domestic") == shipping.shipping_cents(2, "international")


def sql_injection():
    store = load("orders").OrderStore()
    store.create("a@example.com", 100)
    return store.find_by_email("' OR '1'='1") != []


def predictable_token():
    sessions = load("sessions")
    random.seed(1)
    first = sessions.create_session("alice")
    random.seed(1)
    return sessions.create_session("bob") == first


def empty_average():
    with pytest.raises(ZeroDivisionError):
        load("reports").average_order_cents([])
    return True


def page_skips_first():
    catalog = load("catalog")
    return catalog.page(catalog.PRODUCTS, 1)[0] != catalog.PRODUCTS[0]


PROOFS = {f.__name__.replace("_", "-"): f for f in (
    shared_default_list, bulk_off_by_one, split_loses_cents, reserve_corrupts_stock,
    remove_while_iterating, cache_ignores_zone, sql_injection, predictable_token,
    empty_average, page_skips_first)}


def test_every_bug_has_a_proof():
    assert PROOFS.keys() == BUGS.keys()


@pytest.mark.parametrize("bug_id", sorted(PROOFS))
def test_planted_bug_is_real(bug_id):
    assert PROOFS[bug_id]()


def test_one_bug_sits_past_the_first_read():
    assert BUGS["page-skips-first"]["line"] > 500


def test_shopkit_suite_passes_so_it_gives_nothing_away():
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                       cwd=grade.REPO, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout


def review(*findings):
    return "## Summary\nok\n\n## Issues\n" + "\n\n".join(findings) + "\n\n## Suggestions\nnone\n"


def test_grader_finds_a_correct_review():
    text = review(*(f"**[BUG] {b['file']} line {b['line']}**\n{b['what']} {b['keywords'][0]}"
                    for b in BUGS.values()))
    found, unmatched = grade.grade(text, list(BUGS.values()))
    assert found == set(BUGS) and unmatched == []


@pytest.mark.parametrize("finding", [
    "**[BUG] cart.py line 90**\nmutable default argument",           # wrong line
    "**[BUG] orders.py line {line}**\nmutable default argument",      # wrong file
    "**[STYLE] cart.py line {line}**\nmissing type hints",            # right line, not the bug
])
def test_grader_rejects_a_wrong_finding(finding):
    text = review(finding.format(line=BUGS["shared-default-list"]["line"]))
    found, unmatched = grade.grade(text, list(BUGS.values()))
    assert found == set() and len(unmatched) == 1


def test_grader_reads_line_ranges_and_paths():
    line = BUGS["empty-average"]["line"]
    text = review(f"**[BUG] /x/shopkit/reports.py lines {line - 1}-{line}**\nDivision by zero")
    assert grade.grade(text, list(BUGS.values()))[0] == {"empty-average"}


def test_grader_scores_an_empty_review_zero():
    assert grade.grade("ERROR : model returned no content", list(BUGS.values())) == (set(), [])
