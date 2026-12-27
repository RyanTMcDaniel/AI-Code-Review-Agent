"""The function graph: one test per resolver rule, then reruns and tracing.

No model and no Docker. The agent is replaced by a function that returns a
canned review, so these test what is asked of it and what is done with the answer.
"""

import json
import os

import pytest

import agent
import incremental
from graph import build, rerun, trace


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("REVIEW_STATE_DIR", str(tmp_path / "state"))
    root = tmp_path / "repo"
    root.mkdir()

    def write(**files):
        for name, text in files.items():
            path = root / (name + ".py")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return str(root)
    write.root = root
    return write


def edges(path):
    return {tuple(e) for e in build.build(path)["edges"]}


# --- the resolver, rule by rule ----------------------------------------------

STOCK = "class Stock:\n    def take(self): pass\n"


@pytest.mark.parametrize("caller, target", [
    # Rule 1: a plain name
    ("def f(): g()\ndef g(): pass\n", "a.py::g"),
    ("from b import h\ndef f(): h()\n", "b.py::h"),
    ("from b import h as renamed\ndef f(): renamed()\n", "b.py::h"),
    ("def f():\n    from b import h\n    h()\n", "b.py::h"),
    # Rule 2: self.method(), own and inherited
    ("class A:\n    def f(self): self.g()\n    def g(self): pass\n", "a.py::A.g"),
    ("from s import Stock\nclass A(Stock):\n    def f(self): self.take()\n", "s.py::Stock.take"),
    # Rule 3: super()
    ("from s import Stock\nclass A(Stock):\n    def take(self): super().take()\n",
     "s.py::Stock.take"),
    # Rule 4: a variable whose class the code states
    ("from s import Stock\ndef f(x: Stock): x.take()\n", "s.py::Stock.take"),
    ("from s import Stock\ndef f(x: 'Stock'): x.take()\n", "s.py::Stock.take"),
    ("from s import Stock\ndef f():\n    x = Stock()\n    x.take()\n", "s.py::Stock.take"),
    # Rule 5: module.function() and Class.method()
    ("import b\ndef f(): b.h()\n", "b.py::h"),
    ("import pkg.deep\ndef f(): pkg.deep.d()\n", "pkg/deep.py::d"),
    ("import plain.deep\ndef f(): plain.deep.d()\n", "plain/deep.py::d"),  # no __init__.py
    ("from plain import deep\ndef f(): deep.d()\n", "plain/deep.py::d"),
    ("from pkg import deep\ndef f(): deep.d()\n", "pkg/deep.py::d"),
    ("from pkg import d\ndef f(): d()\n", "pkg/deep.py::d"),  # re-exported by __init__
    ("from s import Stock\ndef f(x): Stock.take(x)\n", "s.py::Stock.take"),
])
def test_resolves(repo, caller, target):
    path = repo(a=caller, b="def h(): pass\n", s=STOCK, **{"pkg/__init__": "from .deep import d\n",
                "pkg/deep": "def d(): pass\n", "plain/deep": "def d(): pass\n"})
    assert target in {callee for a, callee in edges(path) if a.startswith("a.py")}


@pytest.mark.parametrize("caller", [
    "def f(x): x.take()\n",                                        # x could be anything
    "from s import Stock\ndef f(x: Stock):\n    x = 1\n    x.take()\n",  # class no longer certain
    "from s import Stock\ndef f():\n    for x in y: x.take()\n",
    "def take(): pass\ndef f(take): take()\n",                     # argument hides the function
])
def test_does_not_guess(repo, caller):
    graph = build.build(repo(a=caller, s=STOCK))
    assert graph["edges"] == []
    assert [u[1] for u in graph["unresolved"]] == ["take"]


def test_an_unresolved_call_is_a_possible_caller_not_an_edge(repo):
    graph = build.build(repo(a="def f(x): x.take()\n", s=STOCK))
    assert graph["possible"] == [["a.py::f", "s.py::Stock.take"]]


def test_calls_that_cannot_land_in_the_repo_are_external(repo):
    graph = build.build(repo(a="import os\ndef f(x): os.getcwd(); len(x); x.strip(); ','.join(x)\n"))
    assert (graph["edges"], graph["unresolved"], graph["external"]) == ([], [], 4)


def test_absolute_import_inside_a_package_is_not_a_sibling_file(repo):
    """`import types` in a package means the standard library, not pkg/types.py."""
    path = repo(**{"pkg/__init__": "", "pkg/types": "def new_class(): pass\n",
                   "pkg/a": "import types\ndef f(): types.new_class()\n"})
    assert edges(path) == set()


def test_comments_and_layout_do_not_change_the_hash(repo):
    before = build.build(repo(a="def f(x):\n    return x + 1\n"))["nodes"]["a.py::f"]["hash"]
    after = build.build(repo(a="# note\n\ndef f( x ):\n    # why\n    return (x + 1)\n"))
    assert after["nodes"]["a.py::f"]["hash"] == before


# --- hostile repos -----------------------------------------------------------

def test_broken_and_hostile_files_are_reported_not_fatal(repo, tmp_path):
    path = repo(a="def f(): pass\n", bad="def (:\n", deep="x = " + "(" * 5000 + ")" * 5000)
    (repo.root / "null.py").write_bytes(b"x = 1\0")
    (tmp_path / "secret.py").write_text("def secret(): pass\n")
    (repo.root / "link.py").symlink_to(tmp_path / "secret.py")
    os.mkfifo(repo.root / "pipe.py")
    graph = build.build(path)
    assert "a.py::f" in graph["nodes"] and "link.py::secret" not in graph["nodes"]
    assert {p for p, _ in graph["skipped"]} == {"bad.py", "deep.py", "null.py", "link.py", "pipe.py"}


def test_reviewed_code_is_never_run(repo, tmp_path):
    build.build(repo(a=f"open({str(tmp_path / 'ran')!r}, 'w')\n", json="raise SystemExit(1)\n"))
    assert not (tmp_path / "ran").exists()


def test_saved_results_cannot_live_in_the_repo(repo, monkeypatch):
    path = repo(a="")
    monkeypatch.setenv("REVIEW_STATE_DIR", os.path.join(path, ".cache"))
    with pytest.raises(ValueError):
        rerun.state_path(path)


# --- reruns ------------------------------------------------------------------

BEFORE = {"low": "def g():\n    return 1\n",
          "mid": "import low\ndef f():\n    return low.g()\ndef other():\n    return 2\n",
          "high": "import mid\ndef e():\n    return mid.f()\n"}


def stale_after(repo, **edit):
    before = rerun.records(build.build(repo(**BEFORE)))
    return rerun.stale(rerun.records(build.build(repo(**edit))), before)


def test_nothing_changed_means_nothing_stale(repo):
    assert stale_after(repo) == {}


def test_edit_reaches_the_direct_caller_and_stops_there(repo):
    assert stale_after(repo, low="def g():\n    return None\n") == {
        "low.py::g": ["edited"], "mid.py::f": ["calls low.py::g, which changed"]}


def test_deleting_a_function_makes_its_caller_stale(repo):
    stale = stale_after(repo, low="")
    assert stale["mid.py::f"] == ["calls low.py::g, which is gone"]


def test_tests_are_not_rechecked_when_what_they_call_changes(repo):
    repo(**{"tests/test_low": "import low\ndef test_g(): low.g()\n"})
    assert "tests/test_low.py::test_g" not in stale_after(repo, low="def g(): pass\n")


class FakeAgent:
    """Returns a canned review and remembers what it was asked."""

    def __init__(self, *findings, checked=()):
        self.text = ("## Summary\nx\n\n## Issues\n" + "\n\n".join(findings)
                     + "\n\n## Suggestions\nnone\n\n## Checked\n"
                     + "\n".join(f"- {c}" for c in checked))
        self.request = None

    def __call__(self, repo_path, request=None):
        self.request = request
        return self.text, {**agent.new_stats(), "finish_reason": "stop"}


def run(path, fake, **kw):
    return incremental.review(path, run_agent=fake, **kw)


def test_rerun_asks_only_about_the_edit_and_its_caller(repo):
    path = repo(**BEFORE)
    run(path, FakeAgent())
    repo(low="def g():\n    return None\n")
    fake = FakeAgent(checked=["low.py::g", "mid.py::f"])
    text, stats = run(path, fake)
    listed = [line.split()[1] for line in fake.request.splitlines() if line.startswith("- ")]
    assert sorted(listed) == ["low.py::g", "mid.py::f"]
    assert stats["incremental"]["confirmed"] == 2

    fake = FakeAgent()
    run(path, fake)
    assert fake.request is None  # nothing stale any more, so no model call


def test_unchecked_functions_are_due_again(repo):
    path = repo(**BEFORE)
    run(path, FakeAgent())
    repo(low="def g():\n    return None\n")
    text, _ = run(path, FakeAgent(checked=["low.py::g"]))
    assert "not confirmed" in text
    fake = FakeAgent(checked=["mid.py::f"])
    run(path, fake)
    assert "- mid.py::f" in fake.request and "- low.py::g" not in fake.request


def test_findings_carry_over_with_their_line_moved(repo):
    path = repo(**BEFORE)
    run(path, FakeAgent("**[BUG] mid.py line 5 - returns 2**\nother is wrong"))
    repo(mid="import low\n\n\ndef f():\n    return low.g()\ndef other():\n    return 2\n")
    text, stats = run(path, FakeAgent())
    assert "**[BUG] mid.py line 7 - returns 2**" in text
    assert stats["incremental"]["carried_findings"] == 1


def test_fixing_a_function_drops_its_old_finding(repo):
    path = repo(**BEFORE)
    run(path, FakeAgent("**[BUG] mid.py line 5**\nother is wrong"))
    repo(mid=BEFORE["mid"].replace("return 2", "return 3"))
    text, _ = run(path, FakeAgent(checked=["mid.py::other"]))
    assert "other is wrong" not in text


@pytest.mark.parametrize("text, reason", [
    ("ERROR : model returned no content", "stop"),
    ("## Issues\nnone so f", "length"),
])
def test_a_failed_review_is_not_saved_as_clean(repo, text, reason):
    path = repo(**BEFORE)
    run(path, lambda *a: (text, {**agent.new_stats(), "finish_reason": reason}))
    assert not os.path.exists(rerun.state_path(path))


def test_another_model_or_prompt_starts_over(repo, monkeypatch):
    path = repo(**BEFORE)
    run(path, FakeAgent())
    monkeypatch.setattr(agent, "MODEL", "another-model")
    assert run(path, FakeAgent())[1]["incremental"]["first_run"]


def test_reset_starts_over(repo):
    path = repo(**BEFORE)
    run(path, FakeAgent())
    assert run(path, FakeAgent(), reset=True)[1]["incremental"]["first_run"]


def test_damaged_state_starts_over(repo):
    path = repo(**BEFORE)
    run(path, FakeAgent())
    with open(rerun.state_path(path), "w") as f:
        f.write("{")
    assert run(path, FakeAgent())[1]["incremental"]["first_run"]


# --- tracing -----------------------------------------------------------------

def test_cause_is_searched_both_ways_and_impact_only_up(repo):
    graph = build.build(repo(**BEFORE))
    # Symptom above the change, and symptom below it.
    assert trace.suspects(graph, "high.py::e", {"low.py::g"})[0][1] == [
        "high.py::e", "mid.py::f", "low.py::g"]
    assert trace.suspects(graph, "low.py::g", {"high.py::e"})[0][0] == "high.py::e"
    assert [n for n, _ in trace.impact(graph, "low.py::g")] == ["mid.py::f", "high.py::e"]
    assert trace.impact(graph, "high.py::e") == []


def test_report_names_the_cause_of_a_new_bug(repo):
    path = repo(**BEFORE)
    run(path, FakeAgent())
    repo(low="def g():\n    return None\n")
    text, _ = run(path, FakeAgent("**[BUG] mid.py line 3**\nreturns None", checked=["mid.py::f"]))
    assert "Likely cause: the change to `low.py::g`" in text
    assert "```mermaid" in text


def test_state_file_is_plain_json(repo):
    path = repo(**BEFORE)
    run(path, FakeAgent())
    with open(rerun.state_path(path)) as f:
        assert set(json.load(f)) == {"fingerprint", "records", "findings"}
