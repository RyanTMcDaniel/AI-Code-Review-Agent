"""Cold vs warm-pool latency for one sandboxed call, across pool sizes.

Usage: python benchmarks/pool_latency.py [n_per_config]

Each call runs `python3 -c pass` in the sandbox (the same no-op as
sandbox_overhead.py). Latency is wall time from the call to its Result: the
time the agent would wait on a tool call.

Configs are the cross product of:
  mode/pool_size  cold (no pool), or a WarmPool of 1, 2, 4, 8
  clients         1 or 4 threads issuing calls concurrently
  gap_s           pause between one client's calls: 0 (back-to-back, the
                  pool is drained as fast as possible) or 0.5 (a pause, so
                  replenishment can catch up; agent tool calls are spaced by
                  LLM round trips of seconds, so this is the friendlier case)

A warm config starts timing only once the pool is full, so pool creation is
not counted. Appends one row per call to benchmarks/pool_latency.csv.
"""
import csv
import datetime
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sandbox import runner  # noqa: E402
from sandbox.pool import WarmPool  # noqa: E402

CSV = ROOT / "benchmarks" / "pool_latency.csv"
N = int(sys.argv[1]) if len(sys.argv) > 1 else 200
CMD = ["python3", "-c", "pass"]
POOL_SIZES = [0, 1, 2, 4, 8]  # 0 = cold
CLIENTS = [1, 4]
GAPS = [0.0, 0.5]


def run_config(repo, pool_size, clients, gap):
    pool = WarmPool(repo, pool_size) if pool_size else None
    if pool:
        deadline = time.monotonic() + 60
        while pool.ready_count() < pool_size:
            if time.monotonic() > deadline:
                raise RuntimeError("pool never filled")
            time.sleep(0.05)
    call = pool.run if pool else (lambda cmd: runner.run(cmd, repo))
    per_client = [N // clients + (1 if i < N % clients else 0) for i in range(clients)]
    rows, lock = [], threading.Lock()

    def client(c):
        for _ in range(per_client[c]):
            t = time.perf_counter()
            r = call(CMD)
            dt = time.perf_counter() - t
            with lock:
                rows.append((c, dt, r.exit_code))
            if gap:
                time.sleep(gap)

    threads = [threading.Thread(target=client, args=(c,)) for c in range(clients)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if pool:
        pool.close()
    return rows


def pct(xs, q):
    """Nearest-rank percentile."""
    xs = sorted(xs)
    k = max(0, min(len(xs) - 1, -(-q * len(xs) // 100) - 1))
    return xs[int(k)]


def main():
    sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                         text=True, cwd=ROOT).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"],
                                capture_output=True, text=True, cwd=ROOT).stdout.strip())
    ts = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    new = not CSV.exists()
    with tempfile.TemporaryDirectory() as empty, CSV.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["timestamp_utc", "mode", "pool_size", "clients", "gap_s",
                        "trial", "client", "seconds", "exit_code", "agent_sha",
                        "agent_dirty"])
        for clients in CLIENTS:
            for gap in GAPS:
                for size in POOL_SIZES:
                    mode = "warm" if size else "cold"
                    rows = run_config(empty, size, clients, gap)
                    for i, (c, s, rc) in enumerate(rows):
                        w.writerow([ts, mode, size, clients, gap, i, c, round(s, 4),
                                    rc, sha, dirty])
                    f.flush()
                    xs = [s for _, s, _ in rows]
                    bad = sum(1 for _, _, rc in rows if rc != 0)
                    print(f"{mode} size={size} clients={clients} gap={gap}: "
                          f"n={len(xs)} p50={pct(xs, 50):.3f} p95={pct(xs, 95):.3f} "
                          f"p99={pct(xs, 99):.3f} nonzero_exit={bad}", flush=True)


if __name__ == "__main__":
    main()
