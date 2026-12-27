"""Build the function graph of a repo.

Finds the Python files on the host, inside the repo only, then hands them to
parse.py in a child process with a deadline.
"""

import json
import os
import subprocess
import sys

import sandbox

PARSER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "parse.py")
TIMEOUT_S = 60
MAX_FILE_BYTES = 2_000_000
SKIP = {"node_modules", ".git", "__pycache__", ".venv", "venv", "dist", "build"}


class GraphError(RuntimeError):
    pass


def python_files(repo_root):
    """[[path in repo, real path]] and [[path in repo, why it was skipped]]"""
    root = os.path.realpath(repo_root)
    files, skipped = [], []
    for folder, folders, names in os.walk(root):
        folders[:] = sorted(d for d in folders if d not in SKIP)
        for name in sorted(names):
            if not name.endswith(".py"):
                continue
            full = os.path.join(folder, name)
            path = os.path.relpath(full, root).replace(os.sep, "/")
            try:
                real = sandbox.resolve_in_repo(full, root)
            except ValueError:
                skipped.append([path, "links outside the repo"])
                continue
            if not os.path.isfile(real):
                skipped.append([path, "not a regular file"])
            elif os.path.getsize(real) > MAX_FILE_BYTES:
                skipped.append([path, "too large"])
            else:
                files.append([path, real])
    return files, skipped


def build(repo_root):
    files, skipped = python_files(repo_root)
    try:
        # argv list, -I so the child ignores PYTHON* env and the cwd on sys.path.
        p = subprocess.run([sys.executable, "-I", PARSER], input=json.dumps({"files": files}),
                           capture_output=True, text=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise GraphError(f"parsing took longer than {TIMEOUT_S}s") from None
    if p.returncode != 0:
        raise GraphError(f"the parser failed: {p.stderr.strip()[-200:]}")
    graph = json.loads(p.stdout)
    graph["skipped"] += skipped
    graph["possible"] = possible_edges(graph)
    return graph


def possible_edges(graph):
    """[[caller, callee]] for every function an unresolved call could mean.

    `warehouse.take()` with an unknown warehouse is not evidence that Stock.take
    is called, so it is never drawn as an edge. It is reason enough to look at
    the caller again when Stock.take changes.
    """
    by_name = {}
    for node, info in graph["nodes"].items():
        by_name.setdefault(info["name"].rpartition(".")[2], []).append(node)
    known = {tuple(e) for e in graph["edges"]}
    pairs = {(caller, target) for caller, called, _ in graph["unresolved"]
             for target in by_name.get(called, ()) if target != caller}
    return [list(p) for p in sorted(pairs - known)]


def is_test(path):
    parts = path.split("/")
    return (parts[-1].startswith("test_") or parts[-1] == "conftest.py"
            or any(p in ("test", "tests") for p in parts[:-1]))
