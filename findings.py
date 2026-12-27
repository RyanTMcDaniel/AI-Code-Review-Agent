"""Read the findings out of a review.

The one parser for the header format SYSTEM_PROMPT demands:
**[CATEGORY] file.py line N**. The graders and the function graph both use it.
"""

import re
from pathlib import Path

HEADER = re.compile(r"^\s*\*\*\[([A-Z]+)\]\s*(.+?)\*\*", re.MULTILINE)


def parse_findings(review):
    """[{category, title, path, file, spans, text}] for every issue header in a review."""
    review = re.split(r"^## (?:Suggestions|Checked)", review, flags=re.MULTILINE)[0]
    headers = list(HEADER.finditer(review))
    findings = []
    for i, h in enumerate(headers):
        end = headers[i + 1].start() if i + 1 < len(headers) else len(review)
        where = re.search(r"([\w./-]+\.\w+)(.*)", h.group(2))
        spans = [(int(a), int(b or a)) for a, b in
                 re.findall(r"(\d+)(?:\s*[-\u2013]\s*(\d+))?", where.group(2))] if where else []
        findings.append({"category": h.group(1),
                         "title": f"[{h.group(1)}] {h.group(2)}",
                         "path": where.group(1) if where else None,
                         "file": Path(where.group(1)).name if where else None,
                         "spans": spans, "text": review[h.start():end].strip()})
    return findings
