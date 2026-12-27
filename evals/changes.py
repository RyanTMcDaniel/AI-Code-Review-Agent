"""The ten edits in changes.json: apply one to a copy of depot, and grade a review of it.

Each edit is something a person might commit: the code and its docstring agree
with each other. In seven of the eight bugs, what breaks is a function the edit
did not touch. In "percent-as-fraction" the edit misuses a function it calls.
"""

import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from findings import parse_findings  # noqa: E402

DEPOT = HERE / "depot"
CHANGES = json.loads((HERE / "changes.json").read_text())
TOLERANCE = 2


def copy_depot(target):
    shutil.copytree(DEPOT, target, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))


def apply(change, repo):
    for name, old, new in change["replace"]:
        path = Path(repo) / name
        text = path.read_text()
        if text.count(old) != 1:
            raise ValueError(f"{change['id']}: code found {text.count(old)} times in {name}")
        path.write_text(text.replace(old, new))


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
