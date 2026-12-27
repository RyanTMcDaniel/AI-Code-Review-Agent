"""Regex search for tools.search_pattern, run as a separate process.

The pattern comes from the model, which may be steered by a hostile repo.
Python's re has no timeout and backtracking patterns like (a+)+$ can run for
hours, and a thread stuck inside re cannot be killed. A process can: the
parent waits a bounded time, then kills this one.

stdin:  {"pattern": str, "files": [[display_path, real_path], ...], "max_chars": int}
stdout: {"matches": [{"file": display_path, "line": n, "content": str}, ...], "total": int}

Matches past max_chars are counted but not kept, so neither the model nor the
parent process has to hold them.

The parent has already confined every real_path to the reviewed repo and
checked it is a regular file. This script only reads and matches. Stdlib
only, so it runs under `python -I`.
"""

import json
import re
import sys


LINE_CHARS = 300  # of one matching line; minified files have lines of megabytes


def shown(line, match):
    """The line, or the part around the match if the line is very long."""
    line = line.rstrip("\n")
    if len(line) <= LINE_CHARS:
        return line.strip()
    start = max(0, match.start() - LINE_CHARS // 3)
    return f"...{line[start:start + LINE_CHARS]}..."


def main():
    job = json.load(sys.stdin)
    rx = re.compile(job["pattern"])
    results, total, room = [], 0, job["max_chars"]
    for display, real in job["files"]:
        try:
            with open(real, "r") as f:
                lines = f.readlines()
        except (UnicodeDecodeError, OSError):
            continue
        for i, line in enumerate(lines, start=1):
            match = rx.search(line)
            if not match:
                continue
            total += 1
            if room > 0:
                entry = {"file": display, "line": i, "content": shown(line, match)}
                room -= len(json.dumps(entry)) + 2  # ", " between entries
                if room >= 0:
                    results.append(entry)
    json.dump({"matches": results, "total": total}, sys.stdout)


if __name__ == "__main__":
    main()
