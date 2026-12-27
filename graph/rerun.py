"""What a rerun has to look at again, and what it can carry over.

A saved record says what a function looked like when it was last reviewed: the
hash of its own code, and the hash of every function it calls. The record is
stale as soon as either differs. That is how an edit reaches callers nobody
touched: their own code is the same, but something they call is not.

Only direct callers go stale. If f calls g and g calls h, an edit to h rechecks
g but not f. RESULTS.md measures what that costs and what it misses.
"""

import hashlib
import json
import os
import re
import sys

from findings import parse_findings
from graph.build import is_test
from graph.parse import MODULE

VERSION = 1


# --- which functions ---------------------------------------------------------

def records(graph, possible=True):
    """{id: {hash, calls: {callee: hash}, may_call: {callee: hash}}} for the code as it is."""
    nodes = graph["nodes"]
    out = {n: {"hash": info["hash"], "calls": {}, "may_call": {}} for n, info in nodes.items()}
    for caller, callee in graph["edges"]:
        out[caller]["calls"][callee] = nodes[callee]["hash"]
    for caller, callee in graph["possible"] if possible else ():
        out[caller]["may_call"][callee] = nodes[callee]["hash"]
    return out


def edited(now, saved):
    """Functions that are new or whose own code changed."""
    return [n for n in now if n not in saved or saved[n]["hash"] != now[n]["hash"]]


def stale(now, saved):
    """{id: [why, ...]} for every function that needs another look."""
    out = {}
    for node, record in now.items():
        old = saved.get(node)
        if old is None:
            why = ["new"]
        elif old["hash"] != record["hash"]:
            why = ["edited"]
        elif is_test(node.split("::")[0]):
            why = []  # run_tests already says whether a test still passes
        else:
            why = [f"{verb} {callee}, which {'changed' if callee in now else 'is gone'}"
                   for key, verb in (("calls", "calls"), ("may_call", "may call"))
                   for callee in sorted(old[key].keys() | record[key].keys())
                   if old[key].get(callee) != record[key].get(callee)]
        if why:
            out[node] = why
    return out


# --- the saved file ----------------------------------------------------------

def state_path(repo_root):
    """Where this repo's saved results live. Never inside the repo.

    A hostile repo that could supply its own saved results would mark all of
    its code as already reviewed and clean.
    """
    root = os.path.realpath(repo_root)
    home = os.environ.get("REVIEW_STATE_DIR") or os.path.join(
        os.path.expanduser("~"), ".cache", "ai-code-reviewer")
    path = os.path.join(os.path.realpath(home),
                        hashlib.sha256(root.encode()).hexdigest()[:16] + ".json")
    if path.startswith(root + os.sep):
        raise ValueError(f"saved results would land inside the reviewed repo: {path}")
    return path


def fingerprint(model, prompt):
    """Everything besides the code that a saved result depends on."""
    parser = os.path.join(os.path.dirname(os.path.abspath(__file__)), "parse.py")
    with open(parser, "rb") as f:
        parser_hash = hashlib.sha256(f.read()).hexdigest()
    # ast.dump differs between Python versions, so the hashes do too.
    parts = [str(VERSION), model, prompt, parser_hash, "%d.%d" % sys.version_info[:2]]
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:16]


def load(path, expected):
    """The saved state, or None if there is none or it no longer applies."""
    try:
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        return None
    return state if state.get("fingerprint") == expected else None


def save(path, state):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = f"{path}.{os.getpid()}.tmp"
    with open(temporary, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    os.replace(temporary, path)  # a crash leaves the old file, not half a file


# --- findings ----------------------------------------------------------------

def locate(graph, finding):
    """The node a finding points at, or None if its file or line is unclear."""
    path = finding["path"]
    if not path or not finding["spans"]:
        return None
    files = {info["file"] for info in graph["nodes"].values()}
    hits = [f for f in files if f == path or path.endswith("/" + f)] or [
        f for f in files if f.endswith("/" + path)]
    if not hits:
        return None
    if len(hits) > 1:
        longest = max(len(f) for f in hits)
        hits = [f for f in hits if len(f) == longest] if path not in hits else [path]
        if len(hits) > 1:
            return None
    line = finding["spans"][0][0]
    for node, info in graph["nodes"].items():
        if (info["file"] == hits[0] and info["name"] != MODULE
                and info["start"] <= line <= info["end"]):
            return node
    return f"{hits[0]}::{MODULE}"


def shifted(text, by):
    """The finding with the line numbers in its header moved."""
    if not by:
        return text
    header, newline, body = text.partition("\n")
    # Only the line list right after the file name: a title may go on to say
    # "charges 10 cents", and that 10 is not a line number.
    header = re.sub(r"([\w./-]+\.\w+)((?:\s|lines?|and|[\d,\u2013-])+)",
                    lambda m: m[1] + re.sub(r"\d+", lambda n: str(int(n[0]) + by), m[2]),
                    header, count=1)
    return header + newline + body


def confirmed(review, asked):
    """The functions the model lists under "## Checked", out of those it was asked about."""
    _, found, section = review.partition("\n## Checked")
    return {n for n in asked if found and re.search(re.escape(n) + r"(?![\w.])", section)}


def advance(state, graph, now, asked, done, review):
    """(the state after this review, findings carried over from before it).

    asked: functions this review was told to look at.
    done:  the ones it says it did. The rest keep their old record, so they are
           still stale next time.
    """
    nodes = graph["nodes"]
    reviewed = {n: r for n, r in state["records"].items() if n in nodes}
    reviewed.update({n: now[n] for n in done})

    fresh = {}
    for finding in parse_findings(review):
        node = locate(graph, finding)
        if node is not None:
            fresh.setdefault(node, []).append(
                {"text": finding["text"], "start": nodes[node]["start"]})

    findings, carried = {}, []
    for node in nodes:
        old = [] if node in done else [
            {"text": shifted(f["text"], nodes[node]["start"] - f["start"]),
             "start": nodes[node]["start"]} for f in state["findings"].get(node, [])]
        carried += [{"node": node, "text": f["text"], "unconfirmed": node in asked} for f in old]
        if old or fresh.get(node):
            findings[node] = old + fresh.get(node, [])
    return {**state, "records": reviewed, "findings": findings}, carried
