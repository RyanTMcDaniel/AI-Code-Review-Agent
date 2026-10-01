"""Plot and tabulate benchmarks/pool_latency.csv.

Usage: python benchmarks/plot_pool.py [timestamp_utc]

Uses the run with the given timestamp (default: the latest). Writes
benchmarks/pool_latency.png and prints a markdown table of p50/p95/p99 per
config. Percentiles are nearest-rank, same as pool_latency.py.
"""
import csv
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pool_latency import CSV, pct  # noqa: E402

OUT = CSV.with_suffix(".png")
# One hue, light -> dark: the percentiles are ordered, not separate categories.
SHADES = {50: "#8fbbef", 95: "#2a78d6", 99: "#123f78"}
INK, MUTED, GRID = "#0b0b0b", "#52514e", "#e4e3df"


def load(ts=None):
    rows = list(csv.DictReader(CSV.open()))
    ts = ts or rows[-1]["timestamp_utc"]
    data = defaultdict(list)
    for r in rows:
        if r["timestamp_utc"] == ts:
            key = (int(r["clients"]), float(r["gap_s"]), int(r["pool_size"]))
            data[key].append(float(r["seconds"]))
    return ts, rows[-1]["agent_sha"], data


def main():
    ts, sha, data = load(sys.argv[1] if len(sys.argv) > 1 else None)
    clients = sorted({k[0] for k in data})
    gaps = sorted({k[1] for k in data})
    sizes = sorted({k[2] for k in data})
    labels = ["cold" if s == 0 else f"pool {s}" for s in sizes]

    print(f"run {ts} at {sha[:7]}\n")
    print("| clients | gap s | config | n | p50 s | p95 s | p99 s |")
    print("|---|---|---|---|---|---|---|")
    for c in clients:
        for g in gaps:
            for s, lab in zip(sizes, labels):
                xs = data[(c, g, s)]
                print(f"| {c} | {g} | {lab} | {len(xs)} | {pct(xs, 50):.3f} | "
                      f"{pct(xs, 95):.3f} | {pct(xs, 99):.3f} |")

    fig, axes = plt.subplots(len(clients), len(gaps), figsize=(10, 7),
                             sharex=True, sharey=True)
    ymax = max(pct(v, 99) for v in data.values()) * 1.1
    for i, c in enumerate(clients):
        for j, g in enumerate(gaps):
            ax = axes[i][j]
            x = range(len(sizes))
            for q, color in SHADES.items():
                ys = [pct(data[(c, g, s)], q) for s in sizes]
                ax.plot(x, ys, color=color, linewidth=2, marker="o",
                        markersize=6, label=f"p{q}")
                if i == 0 and j == len(gaps) - 1:
                    ax.annotate(f"p{q}", (x[-1], ys[-1]), xytext=(8, 0),
                                textcoords="offset points", va="center",
                                color=INK, fontsize=9)
            ax.set_title(f"{c} client{'s' if c > 1 else ''}, "
                         f"{'back-to-back' if g == 0 else f'{g} s gap'}",
                         color=INK, fontsize=10)
            ax.set_xticks(list(x), labels)
            ax.set_ylim(0, ymax)
            ax.grid(axis="y", color=GRID, linewidth=0.8)
            ax.set_axisbelow(True)
            for side in ("top", "right"):
                ax.spines[side].set_visible(False)
            for side in ("left", "bottom"):
                ax.spines[side].set_color(MUTED)
            ax.tick_params(colors=MUTED, labelsize=9)
            if j == 0:
                ax.set_ylabel("latency per call (s)", color=MUTED)
    axes[0][0].legend(frameon=False, fontsize=9, loc="upper right")
    fig.suptitle("Sandboxed `python3 -c pass`: cold vs warm pool",
                 color=INK, fontsize=12)
    n = len(next(iter(data.values())))
    fig.text(0.5, 0.005, f"n={n} calls per config · nearest-rank percentiles · "
             f"{ts} · {sha[:7]} · benchmarks/pool_latency.csv",
             ha="center", color=MUTED, fontsize=8)
    fig.tight_layout(rect=(0, 0.02, 1, 1))
    fig.savefig(OUT, dpi=150, facecolor="white")
    print(f"\nwrote {OUT.relative_to(CSV.parent.parent)}")


if __name__ == "__main__":
    main()
