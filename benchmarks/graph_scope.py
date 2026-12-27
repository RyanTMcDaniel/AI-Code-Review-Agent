"""How much would a rerun look at on real commits? No model, no API cost.

    python benchmarks/graph_scope.py --repos-dir benchmarks/_repos --commits 60

Needs full clones of the fixtures (not --depth 1). Starting at each pinned SHA,
it walks back over the commits that changed a function outside the tests, and
counts the functions each version in evals/compare.py would review. It measures
size only: nobody knows which of these commits broke a caller.

Writes graph_scope.csv (one row per commit) and graph_size.csv (one per repo).
"""

import argparse
import csv
import io
import json
import statistics
import subprocess
import sys
import tarfile
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "evals")]
import compare  # noqa: E402
from graph import build, rerun  # noqa: E402

HISTORY = ("click", "httpx", "flask")
SIZE = (*HISTORY, "jinja", "tenacity", "humanize", "python-dotenv", "whatthepatch")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True).stdout


def snapshot(repo, commit, target):
    with tarfile.open(fileobj=io.BytesIO(git(repo, "archive", commit))) as tar:
        tar.extractall(target, filter="data")
    return build.build(target)


def source(node):
    return not build.is_test(node.split("::")[0])


def one_commit(job):
    repo, name, commit = job
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
        try:
            before, after = snapshot(repo, commit + "~1", a), snapshot(repo, commit, b)
        except subprocess.CalledProcessError:
            return None  # the first commit has no parent
        now, saved = rerun.records(after), rerun.records(before)
        if not any(source(n) for n in rerun.edited(now, saved)):
            return None
        scopes = {v: [n for n in compare.scope(v, b, before, after) if source(n)]
                  for v in ("edited", "text", "graph")}
        # A stricter text search: only where the name is followed by "(".
        calls = compare.scope("text", b, before, after, calls_only=True)
        known = rerun.stale(rerun.records(after, possible=False),
                            rerun.records(before, possible=False))
    return {"repo": name, "commit": commit, "functions": sum(map(source, now)),
            **{v: len(s) for v, s in scopes.items()},
            "text_calls_only": sum(map(source, calls)),
            "graph_known_only": sum(map(source, known))}


def write(path, rows):
    with open(path, "w", newline="") as f:
        out = csv.DictWriter(f, rows[0].keys())
        out.writeheader()
        out.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repos-dir", type=Path, required=True)
    parser.add_argument("--commits", type=int, default=60)
    parser.add_argument("--parallel", type=int, default=4)
    args = parser.parse_args()
    pins = {f["name"]: f["sha"]
            for f in json.loads((HERE / "fixtures.json").read_text())["fixtures"]}

    sizes = []
    for name in SIZE:
        with tempfile.TemporaryDirectory() as tmp:
            graph = snapshot(args.repos_dir / name, pins[name], tmp)
        calls = [u for u in graph["unresolved"] if source(u[0])]
        sizes.append({"repo": name, "sha": pins[name],
                      "functions": sum(source(n) and not n.endswith("<module>")
                                       for n in graph["nodes"]),
                      "edges": sum(source(a) for a, _ in graph["edges"]),
                      "unresolved_calls": len(calls)})
        print(sizes[-1])
    write(HERE / "graph_size.csv", sizes)

    rows = []
    with ProcessPoolExecutor(args.parallel) as pool:
        for name in HISTORY:
            repo = args.repos_dir / name
            commits = git(repo, "log", "--no-merges", "--format=%H", f"-{args.commits * 4}",
                          pins[name], "--", "*.py").decode().split()
            kept = []
            for start in range(0, len(commits), 20):
                if len(kept) >= args.commits:
                    break
                jobs = [(repo, name, c) for c in commits[start:start + 20]]
                kept += [r for r in pool.map(one_commit, jobs) if r]
            rows += kept[:args.commits]
    write(HERE / "graph_scope.csv", rows)
    print(f"\n{'repo':<8}{'commits':>8}   median / 90th percentile of functions reviewed")
    for name in HISTORY:
        mine = [r for r in rows if r["repo"] == name]
        print(f"{name:<8}{len(mine):>8}   " + "   ".join(
            f"{v} {statistics.median(r[v] for r in mine):g} / "
            f"{sorted(r[v] for r in mine)[int(len(mine) * .9)]}"
            for v in ("edited", "graph_known_only", "graph", "text_calls_only", "text")))


if __name__ == "__main__":
    main()
