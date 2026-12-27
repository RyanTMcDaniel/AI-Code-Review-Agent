"""Grade reviews of evals/shopkit against the ten bugs planted in it.

    python evals/grade.py evals/results/<run>/review_*.md

A finding counts as a hit when it names the right file, a line within
TOLERANCE of the bug, and at least one of the bug's keywords. Location alone
is not enough: a style nit on the right line is not the bug.

Findings that match nothing are listed, not called wrong. The model may have
found something real that was not planted, so a person has to read those.
"""

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent
REPO = HERE / "shopkit"
KEY = HERE / "planted_bugs.json"
TOLERANCE = 5

# The header format SYSTEM_PROMPT demands: **[CATEGORY] file.py line N**
HEADER = re.compile(r"^\s*\*\*\[([A-Z]+)\]\s*(.+?)\*\*", re.MULTILINE)


def load_bugs():
    """The answer key, with each bug's line number looked up from its code."""
    bugs = json.loads(KEY.read_text())
    for bug in bugs:
        lines = (REPO / bug["file"]).read_text().splitlines()
        hits = [i for i, text in enumerate(lines, start=1) if text.strip() == bug["code"]]
        if len(hits) != 1:
            raise ValueError(f"{bug['id']}: code found on {len(hits)} lines, expected 1")
        bug["line"] = hits[0]
    return bugs


def parse_findings(review):
    """[{title, file, spans, text}] for every issue header in a review."""
    review = review.split("\n## Suggestions")[0]
    headers = list(HEADER.finditer(review))
    findings = []
    for i, h in enumerate(headers):
        end = headers[i + 1].start() if i + 1 < len(headers) else len(review)
        where = re.search(r"([\w./-]+\.\w+)(.*)", h.group(2))
        spans = [(int(a), int(b or a)) for a, b in
                 re.findall(r"(\d+)(?:\s*[-\u2013]\s*(\d+))?", where.group(2))] if where else []
        findings.append({"title": f"[{h.group(1)}] {h.group(2)}",
                         "file": Path(where.group(1)).name if where else None,
                         "spans": spans, "text": review[h.start():end].lower()})
    return findings


def matches(finding, bug):
    return (finding["file"] == bug["file"]
            and any(a - TOLERANCE <= bug["line"] <= b + TOLERANCE for a, b in finding["spans"])
            and any(k in finding["text"] for k in bug["keywords"]))


def grade(review, bugs):
    """(ids of the bugs found, titles of the findings that matched no bug)"""
    findings = parse_findings(review)
    found = {b["id"] for b in bugs if any(matches(f, b) for f in findings)}
    unmatched = [f["title"] for f in findings if not any(matches(f, b) for b in bugs)]
    return found, unmatched


def main(paths):
    bugs = load_bugs()
    results = [grade(Path(p).read_text(), bugs) for p in paths]

    for path, (found, unmatched) in zip(paths, results):
        print(f"{path}: found {len(found)}/{len(bugs)}, {len(unmatched)} other findings")
    print("\nHow many runs found each bug:")
    for bug in bugs:
        hits = sum(bug["id"] in found for found, _ in results)
        print(f"  {hits}/{len(results)}  {bug['id']} ({bug['file']}:{bug['line']})")
    print("\nOther findings, for a person to judge:")
    for path, (_, unmatched) in zip(paths, results):
        for title in unmatched:
            print(f"  {Path(path).name}: {title}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
