"""Review evals/shopkit several times, keep every review, then grade them.

    python evals/run.py --runs 3

Needs Docker, the sandbox image and DEEPSEEK_API_KEY, and spends API credit.
Reviews and per-run stats go to evals/results/<utc-timestamp>/ so the grading
can be checked or redone later without paying again.
"""

import argparse
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import grade  # noqa: E402
import sandbox  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Run and grade the planted-bug eval")
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    if not sandbox.docker_available():
        sys.exit("Docker is not running. Start it first, or run_file and run_tests will fail.")

    out = HERE / "results" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out.mkdir(parents=True)
    reviews = []
    for i in range(1, args.runs + 1):
        review = out / f"review_{i}.md"
        print(f"run {i} of {args.runs}...", flush=True)
        p = subprocess.run([sys.executable, str(HERE.parent / "main.py"),
                            "--repo", str(grade.REPO), "--output", str(review), "--stats-json"],
                           stdout=subprocess.PIPE, text=True)
        if p.returncode != 0:
            sys.exit(f"run {i} failed, stopping before spending more")
        (out / f"stats_{i}.json").write_text(p.stdout.strip().splitlines()[-1] + "\n")
        reviews.append(str(review))
    grade.main(reviews)


if __name__ == "__main__":
    main()
