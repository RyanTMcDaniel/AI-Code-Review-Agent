#!/usr/bin/env python3
"""
Phase 0 baseline harness.

Measures your CURRENT, un-containerized agent so that every "reduced X by Y%"
claim you make in six weeks has a file behind it.

Usage:
    python benchmarks/harness.py prepare              # clone fixtures at pinned SHAs
    python benchmarks/harness.py run --repeats 3      # measure, append to baseline.csv
    python benchmarks/harness.py run --only click,flask --repeats 1
    python benchmarks/harness.py summarize            # median/p95 table

Everything appends. Crash on repo 9 of 12 and you keep the first 8.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import resource
import shutil
import socket
import statistics
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

try:
    import psutil
except ImportError:
    sys.exit("pip install psutil")

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
FIXTURES_JSON = HERE / "fixtures.json"
REPOS_DIR = HERE / "_repos"
CSV_PATH = HERE / "baseline.csv"
META_PATH = HERE / "baseline_meta.jsonl"
RAW_DIR = HERE / "_raw"

SAMPLE_INTERVAL_S = 0.025  # 25ms RSS sampling

COLUMNS = [
    "run_id", "session_id", "timestamp_utc",
    "repo", "size_bucket", "repo_sha", "file_count", "python_files", "loc",
    "repeat_index", "status", "exit_code",
    "wall_s", "cpu_user_s", "cpu_sys_s", "peak_rss_mb", "mean_rss_mb", "samples",
    "input_tokens", "output_tokens", "cached_tokens", "total_tokens",
    "tool_calls", "llm_calls", "findings", "model",
    "agent_sha", "agent_dirty", "host", "python_version", "error",
]


# --------------------------------------------------------------------------
# fixtures
# --------------------------------------------------------------------------

def load_fixtures() -> list[dict]:
    data = json.loads(FIXTURES_JSON.read_text())
    fx = data["fixtures"]
    bad = [f["name"] for f in fx if f.get("sha", "").upper().startswith("REPLACE")]
    if bad:
        print(f"[warn] unpinned fixtures (will use default branch HEAD): {', '.join(bad)}")
        print("[warn] pin them before you trust this as a baseline. `git ls-remote <url> HEAD`")
    return fx


def prepare(fixtures: list[dict]) -> None:
    REPOS_DIR.mkdir(parents=True, exist_ok=True)
    for f in fixtures:
        dest = REPOS_DIR / f["name"]
        sha = f.get("sha", "")
        pinned = sha and not sha.upper().startswith("REPLACE")
        if dest.exists():
            print(f"[skip] {f['name']} already cloned")
            continue
        print(f"[clone] {f['name']} <- {f['url']}")
        try:
            if pinned:
                subprocess.run(["git", "clone", "--quiet", f["url"], str(dest)], check=True)
                subprocess.run(["git", "-C", str(dest), "checkout", "--quiet", sha], check=True)
            else:
                subprocess.run(
                    ["git", "clone", "--quiet", "--depth", "1", f["url"], str(dest)],
                    check=True,
                )
                head = git_sha(dest)
                print(f"        HEAD is {head} -- paste this into fixtures.json")
        except subprocess.CalledProcessError as e:
            print(f"[fail] {f['name']}: {e}")
            shutil.rmtree(dest, ignore_errors=True)
            continue
        print(f"        {describe_repo(dest)}")


def git_sha(path: Path) -> str:
    try:
        out = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        )
        return out.stdout.strip()
    except Exception:
        return ""


def git_dirty(path: Path) -> bool:
    try:
        out = subprocess.run(
            ["git", "-C", str(path), "status", "--porcelain"],
            capture_output=True, text=True, check=True,
        )
        return bool(out.stdout.strip())
    except Exception:
        return False


def describe_repo(path: Path) -> dict:
    """File count / python file count / rough LOC. Tracked files only."""
    try:
        out = subprocess.run(
            ["git", "-C", str(path), "ls-files"],
            capture_output=True, text=True, check=True,
        )
        files = [f for f in out.stdout.splitlines() if f]
    except Exception:
        files = [str(p) for p in path.rglob("*") if p.is_file()]
    py = [f for f in files if f.endswith(".py")]
    loc = 0
    for rel in py:
        fp = path / rel
        try:
            with fp.open("rb") as fh:
                loc += sum(1 for _ in fh)
        except OSError:
            pass
    return {"file_count": len(files), "python_files": len(py), "loc": loc}


# --------------------------------------------------------------------------
# measurement
# --------------------------------------------------------------------------

class RSSSampler(threading.Thread):
    """Polls RSS of the process tree.

    Honest caveat: summing RSS across a tree double-counts shared pages, so
    this is an OVERESTIMATE. USS would be exact but is ~10x slower to collect.
    Consistent overestimate is fine for a before/after; just don't quote the
    absolute number as gospel. Also: a spike shorter than the sample interval
    is invisible. That is what sampling means.
    """

    def __init__(self, pid: int, interval: float = SAMPLE_INTERVAL_S):
        super().__init__(daemon=True)
        self.pid = pid
        self.interval = interval
        self.peak = 0
        self.total = 0
        self.samples = 0
        self._halt = threading.Event()

    def run(self) -> None:
        try:
            proc = psutil.Process(self.pid)
        except psutil.Error:
            return
        while not self._halt.is_set():
            try:
                rss = proc.memory_info().rss
                for child in proc.children(recursive=True):
                    try:
                        rss += child.memory_info().rss
                    except psutil.Error:
                        pass
            except psutil.Error:
                break
            self.peak = max(self.peak, rss)
            self.total += rss
            self.samples += 1
            self._halt.wait(self.interval)

    def stop(self) -> None:
        self._halt.set()


def run_once(cmd: list[str], cwd: str, timeout_s: int) -> dict:
    """Run the agent once, return timing + memory + captured output."""
    # ru_utime/ru_stime are CUMULATIVE across all reaped children, so a delta
    # around this call is valid CPU time for this run.
    # ru_maxrss is a running MAX, not a sum -- a delta of it is meaningless.
    # That trap has eaten better engineers than you. Hence the sampler.
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    t0 = time.perf_counter()

    proc = subprocess.Popen(
        cmd, cwd=cwd,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True,
    )
    sampler = RSSSampler(proc.pid)
    sampler.start()

    status, err = "ok", ""
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        status, err = "timeout", f"exceeded {timeout_s}s"
        kill_tree(proc.pid)
        stdout, stderr = proc.communicate()
    finally:
        sampler.stop()
        sampler.join(timeout=1.0)

    wall = time.perf_counter() - t0
    after = resource.getrusage(resource.RUSAGE_CHILDREN)

    if status == "ok" and proc.returncode != 0:
        status = "error"
        err = (stderr or "")[-500:]

    return {
        "status": status,
        "exit_code": proc.returncode,
        "wall_s": round(wall, 3),
        "cpu_user_s": round(after.ru_utime - before.ru_utime, 3),
        "cpu_sys_s": round(after.ru_stime - before.ru_stime, 3),
        "peak_rss_mb": round(sampler.peak / 1_048_576, 1),
        "mean_rss_mb": round((sampler.total / sampler.samples) / 1_048_576, 1) if sampler.samples else "",
        "samples": sampler.samples,
        "stdout": stdout or "",
        "stderr": stderr or "",
        "error": err,
    }


def kill_tree(pid: int) -> None:
    try:
        parent = psutil.Process(pid)
    except psutil.Error:
        return
    procs = parent.children(recursive=True) + [parent]
    for p in procs:
        try:
            p.terminate()
        except psutil.Error:
            pass
    _, alive = psutil.wait_procs(procs, timeout=3)
    for p in alive:
        try:
            p.kill()
        except psutil.Error:
            pass


# --------------------------------------------------------------------------
# driver
# --------------------------------------------------------------------------

def run(args) -> None:
    import adapter  # imported late so a broken adapter doesn't break `prepare`

    fixtures = load_fixtures()
    if args.only:
        wanted = {n.strip() for n in args.only.split(",")}
        fixtures = [f for f in fixtures if f["name"] in wanted]
        if not fixtures:
            sys.exit(f"no fixtures matched {sorted(wanted)}")

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    session_id = uuid.uuid4().hex[:8]
    agent_root = Path(adapter.AGENT_ROOT).expanduser()
    if not agent_root.exists():
        sys.exit(f"AGENT_ROOT does not exist: {agent_root} -- edit adapter.py")

    meta = {
        "session_id": session_id,
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "host": socket.gethostname(),
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
        "total_ram_gb": round(psutil.virtual_memory().total / 1_073_741_824, 1),
        "python_version": platform.python_version(),
        "agent_root": str(agent_root),
        "agent_sha": git_sha(agent_root),
        "agent_dirty": git_dirty(agent_root),
        "repeats": args.repeats,
        "timeout_s": args.timeout,
        "note": args.note or "",
    }
    META_PATH.parent.mkdir(parents=True, exist_ok=True)
    with META_PATH.open("a") as fh:
        fh.write(json.dumps(meta) + "\n")
    print(f"[session] {session_id}  agent@{meta['agent_sha'][:8]}"
          f"{' (DIRTY)' if meta['agent_dirty'] else ''}")

    new_file = not CSV_PATH.exists()
    with CSV_PATH.open("a", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS, extrasaction="ignore")
        if new_file:
            writer.writeheader()

        for fx in fixtures:
            repo_path = REPOS_DIR / fx["name"]
            if not repo_path.exists():
                print(f"[skip] {fx['name']} not cloned -- run `prepare` first")
                continue
            shape = describe_repo(repo_path)
            for i in range(args.repeats):
                run_id = uuid.uuid4().hex[:12]
                cmd = adapter.build_command(str(repo_path))
                print(f"  [{fx['name']} {i+1}/{args.repeats}] {' '.join(cmd)}")
                r = run_once(cmd, cwd=str(agent_root), timeout_s=args.timeout)

                (RAW_DIR / f"{run_id}.stdout.txt").write_text(r["stdout"])
                if r["stderr"]:
                    (RAW_DIR / f"{run_id}.stderr.txt").write_text(r["stderr"])

                stats = {}
                if r["status"] == "ok":
                    try:
                        stats = adapter.parse_stats(r["stdout"], r["stderr"]) or {}
                    except Exception as e:  # noqa: BLE001
                        stats = {}
                        r["error"] = f"parse_stats failed: {e}"

                it, ot = stats.get("input_tokens"), stats.get("output_tokens")
                row = {
                    "run_id": run_id,
                    "session_id": session_id,
                    "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "repo": fx["name"],
                    "size_bucket": fx.get("size_bucket", ""),
                    "repo_sha": git_sha(repo_path),
                    "repeat_index": i,
                    "total_tokens": (it + ot) if isinstance(it, int) and isinstance(ot, int) else "",
                    "agent_sha": meta["agent_sha"],
                    "agent_dirty": meta["agent_dirty"],
                    "host": meta["host"],
                    "python_version": meta["python_version"],
                    **shape,
                    **{k: v for k, v in r.items() if k in COLUMNS},
                    **{k: v for k, v in stats.items() if k in COLUMNS and v is not None},
                }
                writer.writerow(row)
                fh.flush()
                print(f"        {r['status']}  {r['wall_s']}s  "
                      f"{r['peak_rss_mb']}MB  tok={row['total_tokens'] or '?'}")
                if args.sleep:
                    time.sleep(args.sleep)

    print(f"\n[done] appended to {CSV_PATH}")


def summarize(args) -> None:
    if not CSV_PATH.exists():
        sys.exit("no baseline.csv yet")
    rows = list(csv.DictReader(CSV_PATH.open()))
    ok = [r for r in rows if r["status"] == "ok"]
    if not ok:
        sys.exit(f"{len(rows)} rows, none successful. Fix the agent before benchmarking it.")

    by_repo: dict[str, list[dict]] = {}
    for r in ok:
        by_repo.setdefault(r["repo"], []).append(r)

    def pctl(vals: list[float], p: float) -> float:
        if not vals:
            return 0.0
        s = sorted(vals)
        k = (len(s) - 1) * p
        lo, hi = int(k), min(int(k) + 1, len(s) - 1)
        return s[lo] + (s[hi] - s[lo]) * (k - lo)

    print(f"\n{len(rows)} rows, {len(ok)} ok, {len(rows)-len(ok)} failed/timeout\n")
    hdr = f"{'repo':<18}{'n':>3}{'files':>7}{'med s':>9}{'p95 s':>9}{'cv':>7}{'peakMB':>9}{'tokens':>9}"
    print(hdr)
    print("-" * len(hdr))
    for name, rs in sorted(by_repo.items(), key=lambda kv: int(kv[1][0]["file_count"] or 0)):
        walls = [float(r["wall_s"]) for r in rs]
        peaks = [float(r["peak_rss_mb"]) for r in rs if r["peak_rss_mb"]]
        toks = [int(r["total_tokens"]) for r in rs if r["total_tokens"]]
        med = statistics.median(walls)
        cv = (statistics.stdev(walls) / med) if len(walls) > 1 and med else 0.0
        print(f"{name:<18}{len(rs):>3}{rs[0]['file_count']:>7}{med:>9.1f}"
              f"{pctl(walls,0.95):>9.1f}{cv:>7.2f}"
              f"{(max(peaks) if peaks else 0):>9.1f}"
              f"{(int(statistics.median(toks)) if toks else 0):>9}")

    all_walls = [float(r["wall_s"]) for r in ok]
    all_toks = [int(r["total_tokens"]) for r in ok if r["total_tokens"]]
    print("-" * len(hdr))
    print(f"overall: median {statistics.median(all_walls):.1f}s  "
          f"p95 {pctl(all_walls,0.95):.1f}s  "
          f"max peak RSS {max(float(r['peak_rss_mb'] or 0) for r in ok):.1f}MB  "
          f"total tokens {sum(all_toks):,}")
    high_var = [n for n, rs in by_repo.items()
                if len(rs) > 2 and statistics.median([float(r["wall_s"]) for r in rs])
                and statistics.stdev([float(r["wall_s"]) for r in rs])
                / statistics.median([float(r["wall_s"]) for r in rs]) > 0.25]
    if high_var:
        print(f"\n[warn] cv > 0.25 on: {', '.join(high_var)} -- run more repeats "
              f"before quoting a number from these")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("prepare", help="clone fixture repos at pinned SHAs")

    r = sub.add_parser("run", help="measure the agent over the fixture set")
    r.add_argument("--repeats", type=int, default=3,
                   help="runs per repo. 1 is not a measurement, it is an anecdote.")
    r.add_argument("--only", type=str, default="", help="comma-separated fixture names")
    r.add_argument("--timeout", type=int, default=900, help="per-run kill timeout (s)")
    r.add_argument("--sleep", type=float, default=0.0, help="pause between runs (rate limits)")
    r.add_argument("--note", type=str, default="", help="free text into the meta log")

    sub.add_parser("summarize", help="median/p95 table from baseline.csv")

    args = ap.parse_args()
    sys.path.insert(0, str(HERE))
    if args.cmd == "prepare":
        prepare(load_fixtures())
    elif args.cmd == "run":
        run(args)
    else:
        summarize(args)


if __name__ == "__main__":
    main()
