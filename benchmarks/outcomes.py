"""Classify how each benchmark run ended, from the agent's stats JSON.

The harness marks a run `ok` when the process exits 0, which says nothing
about whether a review was produced. This reads each run's stats blob from
_raw/<run_id>.stdout.txt and writes <csv>_outcomes.csv:

  completed        the model stopped calling tools and answered
  truncated        final turn hit max_tokens (finish_reason=length)
  forced_final     ran out of iterations, then answered in the forced
                   tool-free final call (agent >= a9fdbb8)
  max_iterations   ran out of iterations and returned no review

    python benchmarks/outcomes.py benchmarks/baseline.csv
"""
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from adapter import _last_json_object  # noqa: E402


def classify(blob):
    if blob is None:
        return "no_stats"
    if blob.get("max_iterations_hit"):
        # The forced final call ends with finish_reason=stop; before it
        # existed, the last recorded turn was a tool call.
        return "forced_final" if blob.get("finish_reason") == "stop" else "max_iterations"
    if blob.get("finish_reason") == "length":
        return "truncated"
    return "completed"


def main(csv_path):
    src = Path(csv_path)
    raw = src.parent / "_raw"
    out = src.with_name(src.stem + "_outcomes.csv")
    with src.open() as f, out.open("w", newline="") as g:
        w = csv.writer(g)
        w.writerow(["run_id", "repo", "repeat_index", "outcome", "finish_reason",
                    "iterations", "findings", "agent_sha"])
        for r in csv.DictReader(f):
            p = raw / f"{r['run_id']}.stdout.txt"
            blob = _last_json_object(p.read_text()) if p.exists() else None
            w.writerow([r["run_id"], r["repo"], r["repeat_index"], classify(blob),
                        (blob or {}).get("finish_reason"), (blob or {}).get("iterations"),
                        r["findings"], r["agent_sha"]])
    print(f"wrote {out}")


if __name__ == "__main__":
    main(sys.argv[1])
