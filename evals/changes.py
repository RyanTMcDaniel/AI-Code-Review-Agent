"""Edits that break something, and how to grade a review of one.

    depot   evals/depot, 31 functions, written for this
    click   the click library at the SHA pinned in benchmarks/fixtures.json

Each set has ten edits in changes_<set>.json: eight bugs and two harmless ones.
Each edit is something a person might commit: the code and its docstring agree
with each other. What breaks is almost always a function the edit did not
touch. In depot's "percent-as-fraction" the edit misuses a function it calls.
"""

import io
import json
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from findings import parse_findings  # noqa: E402

SETS = ("depot", "click")
BENCHMARKS = HERE.parent / "benchmarks"
TOLERANCE = 2


def load(name):
    return json.loads((HERE / f"changes_{name}.json").read_text())


def copy_repo(name, target):
    """An unedited copy of the repo this set of edits applies to."""
    if name == "depot":
        shutil.copytree(HERE / "depot", target,
                        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
        return
    fixtures = json.loads((BENCHMARKS / "fixtures.json").read_text())["fixtures"]
    pin = next(f for f in fixtures if f["name"] == name)
    clone = BENCHMARKS / "_repos" / name
    if not clone.exists():
        raise SystemExit(f"{name} is not cloned. Run: git clone {pin['url']} {clone}")
    archive = subprocess.run(["git", "-C", str(clone), "archive", pin["sha"]],
                             check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(target, filter="data")


def apply(change, repo):
    for name, old, new in change["replace"]:
        path = Path(repo) / name
        text = path.read_text(encoding="utf-8")
        if text.count(old) != 1:
            raise ValueError(f"{change['id']}: code found {text.count(old)} times in {name}")
        path.write_text(text.replace(old, new), encoding="utf-8")


def points_at(finding, info):
    return finding["file"] == Path(info["file"]).name and any(
        a <= info["end"] + TOLERANCE and b >= info["start"] - TOLERANCE
        for a, b in finding["spans"])


def matches(finding, change, nodes):
    """Does this finding describe the planted bug?

    It must use one of the bug's keywords and point at the function that breaks.
    Pointing at the edited function also counts, but only if the text names the
    function that breaks: "this returns None now" is a description, not a bug.
    """
    text = finding["text"].lower()
    if not any(k in text for k in change["keywords"]):
        return False
    if any(points_at(finding, nodes[s]) for s in change["symptoms"]):
        return True
    names = [s.split("::")[1].split(".")[-1].lower() for s in change["symptoms"]]
    return points_at(finding, nodes[change["cause"]]) and any(n in text for n in names)


def grade(review, change, nodes):
    """(was the planted bug found, titles of every other BUG or SECURITY finding)"""
    findings = parse_findings(review)
    hits = [f for f in findings if matches(f, change, nodes)]
    others = [f["title"] for f in findings
              if f not in hits and f["category"] in ("BUG", "SECURITY")]
    return bool(hits), others
