"""Does the function graph earn its place? Four ways to review an edit, compared.

    python evals/compare.py --scopes            # no model: what each version looks at
    python evals/compare.py --runs 1            # reviews every edit with every version
    python evals/compare.py --set click ...     # the same on a real library, 580 functions

full    the whole repo, as main.py does without --incremental
edited  only the functions whose code changed
text    those, plus every function that mentions a changed function's name
graph   those, plus the callers the graph knows of or cannot rule out

Reviews need Docker, the sandbox image and DEEPSEEK_API_KEY, and spend API
credit: 10 edits x 4 versions x runs. Every review is kept in evals/results/.
"""

import argparse
import json
import os
import re
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import changes  # noqa: E402
import incremental  # noqa: E402
from graph import build, rerun, trace  # noqa: E402

VERSIONS = ("full", "edited", "text", "graph")


def searchable(changed):
    """The names to search for. A constructor is called by its class's name."""
    names = set()
    for node in changed:
        parts = node.split("::")[1].split(".")
        names.add(parts[-2] if parts[-1] == "__init__" and len(parts) > 1 else parts[-1])
    return names - {"<module>"}


def mentions(repo, graph, names, calls_only=False):
    """Functions whose source contains one of these names as a whole word."""
    word = re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")\b"
                      + (r"\s*\(" if calls_only else ""))
    sources = {}
    out = []
    for node, info in graph["nodes"].items():
        if info["file"] not in sources:
            sources[info["file"]] = (Path(repo) / info["file"]).read_text(
                encoding="utf-8", errors="replace").splitlines()
        code = sources[info["file"]][info["start"] - 1:info["end"]]
        if info["name"] != "<module>" and word.search("\n".join(code)):
            out.append(node)
    return out


def scope(version, repo, before, graph, calls_only=False):
    """{function: [why]} that this version reviews, or None for everything."""
    now, saved = rerun.records(graph), rerun.records(before)
    changed = rerun.edited(now, saved)
    if version == "full":
        return None
    if version == "edited":
        return {n: ["edited"] for n in changed}
    if version == "text":
        names = searchable(changed)
        found = [n for n in (mentions(repo, graph, names, calls_only) if names else [])
                 if not build.is_test(n.split("::")[0])]
        return {n: ["edited"] if n in changed else ["mentions an edited function"]
                for n in dict.fromkeys(changed + found)}
    return rerun.stale(now, saved)


def unedited(which):
    with tempfile.TemporaryDirectory() as tmp:
        changes.copy_repo(which, Path(tmp) / which)
        return build.build(Path(tmp) / which)


def show_scopes(which):
    before = unedited(which)
    size = len([n for n in before["nodes"] if not build.is_test(n.split("::")[0])])
    print(f"{which} has {size} functions and files, not counting tests.")
    print("Functions each version looks at, and whether one that breaks is among them:\n")
    print(f"{'edit':<25}" + "".join(f"{v:>14}" for v in VERSIONS[1:]))
    totals = {v: [0, 0] for v in VERSIONS[1:]}
    for change in changes.load(which):
        row = f"{change['id']:<25}"
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / which
            changes.copy_repo(which, repo)
            changes.apply(change, repo)
            graph = build.build(repo)
            for version in VERSIONS[1:]:
                asked = scope(version, repo, before, graph)
                seen = bool(set(change["symptoms"]) & asked.keys())
                totals[version][0] += len(asked)
                totals[version][1] += seen and not change.get("harmless")
                mark = "" if change.get("harmless") else " yes" if seen else "  no"
                row += f"{str(len(asked)) + mark:>14}"
        print(row)
    print(f"{'all':<25}" + "".join(f"{f'{n}, {hit} of 8':>14}" for n, hit in totals.values()))


def show_traces(which):
    """Trace each symptom back while both harmless edits are in the repo as decoys."""
    before = rerun.records(unedited(which))
    harmless = [c for c in changes.load(which) if c.get("harmless")]
    print("\nTracing from the function that breaks, with the harmless edits also applied:\n")
    right = total = 0
    for change in changes.load(which):
        if change.get("harmless"):
            continue
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / which
            changes.copy_repo(which, repo)
            changes.apply(change, repo)
            for decoy in harmless:
                if decoy["cause"] != change["cause"]:
                    changes.apply(decoy, repo)
            graph = build.build(repo)
            edited = set(rerun.edited(rerun.records(graph), before))
        for symptom in change["symptoms"]:
            found = [n for n, _ in trace.suspects(graph, symptom, edited)]
            place = found.index(change["cause"]) + 1 if change["cause"] in found else None
            total += 1
            right += place == 1
            print(f"{change['id']:<25}{symptom:<52}real cause ranked "
                  f"{place or 'nowhere'} of {len(edited)} changes")
    print(f"\nReal cause ranked first: {right} of {total}")


def one(job):
    """Review one edit with one version, in a process of its own."""
    which, version, change_id, run, out = job
    from dotenv import load_dotenv
    load_dotenv(HERE.parent / ".env", override=False)
    import agent

    change = next(c for c in changes.load(which) if c["id"] == change_id)
    before = unedited(which)
    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.realpath(os.path.join(tmp, which))
        changes.copy_repo(which, repo)
        changes.apply(change, repo)
        graph = build.build(repo)
        asked = scope(version, repo, before, graph)
        # Only the graph version may tell the model who calls what.
        shown = graph if version == "graph" else {**graph, "edges": []}
        request = None if asked is None else incremental.request_for(repo, shown, asked)
        try:
            review, stats = agent.run_agent(repo, request)
        except Exception as e:
            # Some API errors cannot be pickled back to the parent, which hides them.
            raise RuntimeError(f"{type(e).__name__}: {e}") from None
    found, others = changes.grade(review, change, graph["nodes"])
    name = f"{change_id}.{version}.{run}"
    (Path(out) / f"{name}.md").write_text(review)
    row = {"set": which, "version": version, "change": change_id, "run": run,
           "harmless": bool(change.get("harmless")), "found": found, "other_bugs": len(others),
           "functions": len(asked) if asked is not None else len(graph["nodes"]),
           "usable": incremental.usable(review, stats), "seconds": stats["agent_wall_s"],
           "llm_calls": stats["llm_calls"], **stats["usage"]}
    (Path(out) / f"{name}.json").write_text(json.dumps(row) + "\n")
    return row


def summarize(rows):
    print(f"\n{'version':<9}{'bugs found':>12}{'other bug claims':>18}{'on harmless':>13}"
          f"{'input tok':>11}{'output tok':>12}{'seconds':>9}{'unusable':>10}")
    for version in VERSIONS:
        mine = [r for r in rows if r["version"] == version]
        bugs = [r for r in mine if not r["harmless"]]
        if not mine:
            continue

        def mean(key):
            return sum(r[key] for r in mine) / len(mine)
        print(f"{version:<9}{sum(r['found'] for r in bugs):>5} of {len(bugs):<4}"
              f"{sum(r['other_bugs'] for r in bugs):>18}"
              f"{sum(r['other_bugs'] for r in mine if r['harmless']):>13}"
              f"{mean('input_tokens'):>11.0f}{mean('output_tokens'):>12.0f}"
              f"{mean('seconds'):>9.1f}{sum(not r['usable'] for r in mine):>10}")
    print("\nMissed:")
    for r in rows:
        if not r["harmless"] and not r["found"]:
            print(f"  {r['version']:<8}{r['change']} (run {r['run']})")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scopes", action="store_true", help="no model, no cost")
    parser.add_argument("--set", choices=changes.SETS, default="depot")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--versions", nargs="+", choices=VERSIONS, default=VERSIONS)
    parser.add_argument("--parallel", type=int, default=3)
    parser.add_argument("--regrade", metavar="DIR", help="summarize saved results again")
    args = parser.parse_args()
    if args.scopes:
        show_scopes(args.set)
        show_traces(args.set)
        return
    if args.regrade:
        summarize([json.loads(p.read_text()) for p in sorted(Path(args.regrade).glob("*.json"))])
        return
    import sandbox
    if not sandbox.docker_available():
        sys.exit("Docker is not running. Start it first, or run_file and run_tests will fail.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = HERE / "results" / f"compare-{args.set}-{stamp}"
    out.mkdir(parents=True)
    which = args.set
    jobs = [(which, v, c["id"], run, str(out)) for run in range(1, args.runs + 1)
            for c in changes.load(which) for v in args.versions]
    rows = []
    with ProcessPoolExecutor(args.parallel) as pool:
        for row in pool.map(one, jobs):
            rows.append(row)
            print(f"{len(rows)}/{len(jobs)} {row['change']} {row['version']}: "
                  f"{'found' if row['found'] else '-'}", flush=True)
    summarize(rows)
    print(f"\nReviews are in {out}")


if __name__ == "__main__":
    main()
