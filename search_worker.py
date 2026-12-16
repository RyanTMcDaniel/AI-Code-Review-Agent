"""Regex search for tools.search_pattern, run as a separate process.

The pattern comes from the model, which may be steered by a hostile repo.
Python's re has no timeout and backtracking patterns like (a+)+$ can run for
hours, and a thread stuck inside re cannot be killed. A process can: the
parent waits a bounded time, then kills this one.

stdin:  {"pattern": str, "files": [[display_path, real_path], ...]}
stdout: [{"file": display_path, "line": n, "content": str}, ...]

The parent has already confined every real_path to the reviewed repo and
checked it is a regular file. This script only reads and matches. Stdlib
only, so it runs under `python -I`.
"""

import json
import re
import sys


def main():
    job = json.load(sys.stdin)
    rx = re.compile(job["pattern"])
    results = []
    for display, real in job["files"]:
        try:
            with open(real, "r") as f:
                lines = f.readlines()
        except (UnicodeDecodeError, OSError):
            continue
        for i, line in enumerate(lines, start=1):
            if rx.search(line):
                results.append({"file": display, "line": i, "content": line.strip()})
    json.dump(results, sys.stdout)


if __name__ == "__main__":
    main()
