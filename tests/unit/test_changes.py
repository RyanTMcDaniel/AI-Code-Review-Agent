"""The edits are only worth their answer key, so check the key.

For each bug, one check that holds before the edit and fails after it. For the
harmless edits, one check that holds both times. The click checks need a clone
in benchmarks/_repos and are skipped without one.
"""

import subprocess
import sys

import pytest

from evals import changes
from graph import build

CHANGES = {c["id"]: c for c in changes.load("depot")}
CLICK = {c["id"]: c for c in changes.load("click")}
LINES = "[{'sku': 'MUG', 'unit_cents': 1200, 'quantity': 2}]"

CHECKS = {
    "find-returns-none": f"""
import orders
try: orders.place_order('nobody', {LINES})
except orders.OrderError: pass""",
    "fee-in-dollars": f"import orders; assert orders.order_cents({LINES}, 'standard') == 2850",
    "low-items-list": "import reports; assert reports.reorder_list({'MUG': 1}) == ['MUG: 1 left']",
    "blank-is-none": "import importer; assert importer.deposits_cents(['1.50', '']) == 150",
    "take-returns-false": f"""
import orders, stock
try: shipped = orders.ship_line(stock.Stock({{}}), {LINES}[0])
except ValueError: shipped = None
assert shipped is None""",
    "total-is-a-pair": f"""
import invoices, orders
assert invoices.invoice_text('Ada', {LINES}).endswith('24.00')
assert orders.order_cents({LINES}, 'gold') == 2610""",
    "oldest-first": """
import events, reports
events.record('order', 'c1'); events.record('order', 'c2')
assert reports.headline() == 'Latest: order c2'""",
    "percent-as-fraction": "import invoices; assert invoices.early_payment_cents(10000, 5) == 9800",
    "harmless-sum": f"import pricing; assert pricing.total({LINES} * 2) == 4800; "
                    "assert pricing.total([]) == 0",
    "harmless-round-up": "import delivery; assert [delivery.parcel_count(n, 7) for n in range(30)]"
                         " == [-(-n // 7) for n in range(30)]",
}

CLICK_CHECKS = {
    "bool-false-not-none": """
from click.testing import CliRunner
@click.command()
@click.option('--on', type=bool)
def cli(on): pass
assert CliRunner().invoke(cli, ['--on', 'banana']).exit_code == 2""",
    "join-options-order": """
from click.testing import CliRunner
@click.command()
@click.option('--name', '-n')
def cli(name): pass
assert '-n, --name TEXT' in CliRunner().invoke(cli, ['--help']).output""",
    "stream-flag-flipped": """
with click.open_file('-', 'w'): pass
import sys; assert not sys.stdout.closed; print('still open')""",
    "source-as-text": """
from click.shell_completion import _is_incomplete_argument
cmd = click.Command('c', params=[click.Argument(['a'])])
assert not _is_incomplete_argument(cmd.make_context('c', ['x']), cmd.params[0])""",
    "short-help-counts-words": """
cmd = click.Command('c', help='several words of help text ' * 5)
assert len(cmd.get_short_help_str(45)) <= 45""",
    "filename-comes-quoted": """
try: click.Path(exists=True).convert('nope', None, None)
except click.BadParameter as e: assert "Path 'nope' does" in e.message""",
    "empty-envvar-kept": """
from click.testing import CliRunner
@click.command()
@click.option('--n', type=int, envvar='N')
def cli(n): pass
assert CliRunner().invoke(cli, [], env={'N': ''}).exit_code == 0""",
    "resolve-returns-none": """
from click.shell_completion import _resolve_context
assert _resolve_context(click.Group('g'), {}, 'g', ['typo', 'x']).info_name == 'g'""",
    "harmless-sort-key": """
import itertools
from click.core import iter_params_for_processing
ps = [click.Option(['--a']), click.Option(['--b'], is_eager=True), click.Option(['--c'])]
def expected(order):
    at = lambda p: order.index(p) if p in order else float('inf')
    return sorted(ps, key=lambda p: (not p.is_eager, at(p)))
for n in range(5):
    for order in itertools.product(ps, repeat=n):
        assert iter_params_for_processing(list(order), ps) == expected(list(order))""",
    "harmless-split-opt": """
from click.parser import _split_opt
assert [_split_opt(o) for o in ('--ab', '-a', '/a', '++x', 'ab', '-', '--', '')] == [
    ('--', 'ab'), ('-', 'a'), ('/', 'a'), ('++', 'x'), ('', 'ab'), ('-', ''), ('--', ''), ('', '')]""",
}


def holds(check, repo):
    p = subprocess.run([sys.executable, "-B", "-c", check], cwd=repo, capture_output=True, text=True)
    assert p.returncode in (0, 1), p.stderr
    return p.returncode == 0


@pytest.fixture
def depot(tmp_path):
    changes.copy_repo("depot", tmp_path / "depot")
    return tmp_path / "depot"


def test_every_edit_has_a_check():
    assert CHECKS.keys() == CHANGES.keys()
    assert CLICK_CHECKS.keys() == CLICK.keys()


@pytest.mark.parametrize("change_id", sorted(CHANGES))
def test_edit_breaks_what_it_says_and_nothing_gives_it_away(depot, change_id):
    change = CHANGES[change_id]
    assert holds(CHECKS[change_id], depot)
    before = build.build(depot)["nodes"]
    changes.apply(change, depot)
    after = build.build(depot)["nodes"]

    assert holds(CHECKS[change_id], depot) == bool(change.get("harmless"))
    # Exactly one function was edited, and it is the one the key blames.
    assert [n for n in after if after[n]["hash"] != before[n]["hash"]] == [change["cause"]]
    assert set(change["symptoms"]) <= after.keys()
    # depot's own tests still pass, so running them does not reveal the bug.
    p = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                       cwd=depot, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout


@pytest.mark.skipif(not (changes.BENCHMARKS / "_repos" / "click").exists(),
                    reason="click is not cloned")
@pytest.mark.parametrize("change_id", sorted(CLICK))
def test_click_edit_breaks_what_it_says(tmp_path, change_id):
    change, repo = CLICK[change_id], tmp_path / "click"
    changes.copy_repo("click", repo)
    check = "import sys; sys.path.insert(0, 'src'); import click\n" + CLICK_CHECKS[change_id]
    assert holds(check, repo)
    before = build.build(repo)["nodes"]
    changes.apply(change, repo)
    after = build.build(repo)["nodes"]
    assert holds(check, repo) == bool(change.get("harmless"))
    assert [n for n in after if after[n]["hash"] != before[n]["hash"]] == [change["cause"]]
    assert set(change["symptoms"]) <= after.keys()


def finding(node, text):
    return f"## Issues\n**[BUG] {node['file']} line {node['start'] + 1}**\n{text}\n"


def test_grader():
    nodes = build.build(changes.HERE / "depot")["nodes"]
    change = CHANGES["find-returns-none"]
    breaks, edited = nodes["orders.py::place_order"], nodes["customers.py::find_customer"]
    other = nodes["reports.py::headline"]

    def found(text):
        return changes.grade(text, change, nodes)[0]
    assert found(finding(breaks, "customer can be None here"))
    assert found(finding(edited, "returns None, which place_order does not expect"))
    assert not found(finding(edited, "returns None"))              # no word on what breaks
    assert not found(finding(breaks, "lines is never validated"))  # right place, other bug
    assert not found(finding(other, "None"))
    assert changes.grade(finding(other, "None"), change, nodes)[1] == ["[BUG] reports.py line "
                                                                       f"{other['start'] + 1}"]
