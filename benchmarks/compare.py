"""Before/after per repo: median wall time, median tokens, reviews produced.

Only repos present in both CSVs are compared, and only rows with status=ok.

    python benchmarks/compare.py benchmarks/baseline.csv benchmarks/after_phase2.csv
"""
import csv
import statistics as st
import sys
from pathlib import Path


def load(path):
    rows = [r for r in csv.DictReader(open(path)) if r["status"] == "ok"]
    outcomes = {}
    oc = Path(path).with_name(Path(path).stem + "_outcomes.csv")
    if oc.exists():
        outcomes = {r["run_id"]: r["outcome"] for r in csv.DictReader(open(oc))}
    by = {}
    for r in rows:
        r["outcome"] = outcomes.get(r["run_id"], "?")
        by.setdefault(r["repo"], []).append(r)
    return by


def summary(rs):
    reviews = sum(1 for r in rs if r["outcome"] in ("completed", "forced_final"))
    return (len(rs), reviews, st.median(float(r["wall_s"]) for r in rs),
            st.median(int(r["total_tokens"]) for r in rs),
            st.median(int(r["findings"] or 0) for r in rs))


def main(before, after):
    b, a = load(before), load(after)
    repos = [r for r in b if r in a]
    print(f"{'repo':14s} | {'n':>2s} {'reviews':>7s} {'med s':>7s} {'med tok':>10s} {'med find':>8s}"
          f" || {'n':>2s} {'reviews':>7s} {'med s':>7s} {'med tok':>10s} {'med find':>8s}")
    tot = {"b": [], "a": []}
    for repo in repos:
        sb, sa = summary(b[repo]), summary(a[repo])
        tot["b"] += b[repo]; tot["a"] += a[repo]
        f = lambda s: f"{s[0]:>2d} {s[1]:>7d} {s[2]:>7.1f} {s[3]:>10,d} {s[4]:>8.0f}"
        print(f"{repo:14s} | {f(sb)} || {f(sa)}")
    f = lambda s: f"{s[0]:>2d} {s[1]:>7d} {s[2]:>7.1f} {s[3]:>10,.0f} {s[4]:>8.0f}"
    print(f"{'ALL':14s} | {f(summary(tot['b']))} || {f(summary(tot['a']))}")
    for k, rs in tot.items():
        print(f"{'before' if k == 'b' else 'after'}: total tokens {sum(int(r['total_tokens']) for r in rs):,}"
              f", cached share {sum(int(r['cached_tokens']) for r in rs) / sum(int(r['input_tokens']) for r in rs):.3f}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
