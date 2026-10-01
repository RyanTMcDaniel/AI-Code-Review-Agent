"""Per-call cost of the sandbox, and how fast the kill path fires.

Appends one row per trial to benchmarks/sandbox_overhead.csv:
  host_noop      python3 -c pass on the host (the floor)
  sandbox_noop   the same inside a fresh sandbox container (cold, no pool)
  kill_path      SIGTERM-ignoring busy loop with a 2 s timeout: seconds from
                 call start until run() returns with the container destroyed
"""
import csv
import datetime
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sandbox import runner  # noqa: E402

CSV = ROOT / "benchmarks" / "sandbox_overhead.csv"
N = int(sys.argv[1]) if len(sys.argv) > 1 else 20
LOOP = ROOT / "tests" / "adversarial" / "infinite_loop"


def main():
    sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                         text=True, cwd=ROOT).stdout.strip()
    rows = []
    with tempfile.TemporaryDirectory() as empty:
        for i in range(N):
            t = time.perf_counter()
            subprocess.run([sys.executable, "-c", "pass"], check=True)
            rows.append(("host_noop", i, time.perf_counter() - t, ""))
        for i in range(N):
            t = time.perf_counter()
            r = runner.run(["python3", "-c", "pass"], empty)
            rows.append(("sandbox_noop", i, time.perf_counter() - t, r.exit_code))
    for i in range(5):
        t = time.perf_counter()
        r = runner.run(["python3", "/repo/attack.py"], str(LOOP),
                       limits=runner.Limits(timeout_s=2))
        gone = not runner.container_exists(r.container)
        rows.append(("kill_path", i, time.perf_counter() - t,
                     f"timed_out={r.timed_out} destroyed={gone}"))
    new = not CSV.exists()
    ts = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    with CSV.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["timestamp_utc", "kind", "trial", "seconds", "detail", "agent_sha"])
        for kind, i, s, d in rows:
            w.writerow([ts, kind, i, round(s, 4), d, sha])
    import statistics as st
    for kind in ("host_noop", "sandbox_noop", "kill_path"):
        xs = sorted(s for k, _, s, _ in rows if k == kind)
        p95 = xs[min(len(xs) - 1, int(round(0.95 * (len(xs) - 1))))]
        print(f"{kind:13s} n={len(xs):2d} median={st.median(xs):.3f}s p95~={p95:.3f}s max={xs[-1]:.3f}s")


if __name__ == "__main__":
    main()
