import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone

from dotenv import load_dotenv

# Load .env BEFORE importing anything that might touch os.environ at import
# time. Today agent.py builds the OpenAI client lazily inside get_client(), so
# the import order below does not strictly matter -- but this is the process
# entrypoint for every path into the agent (CLI and benchmarks/adapter.py,
# which spawns this file as a subprocess), so it is the one place a key can be
# loaded exactly once.
#
# Explicit path, not bare load_dotenv(): the default search walks up from the
# caller's directory, and this process gets run with the benchmark repo as cwd.
# Anchoring to this file's own directory keeps that from mattering.
#
# override=False is deliberate. A real environment variable -- CI secret,
# container -e flag, worker process env -- wins over the developer .env file.
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"),
            override=False)

import incremental  # noqa: E402
from agent import run_agent  # noqa: E402  (must follow load_dotenv)
from report import save_report  # noqa: E402

# Reviews land here by default, one file per run. Gitignored.
DEFAULT_OUTPUT_DIR = "reviews"


def default_output_path():
    """A fresh path per invocation.

    UTC timestamp for human ordering, short uuid so that two runs starting in
    the same second -- which the benchmark harness will do -- cannot collide.
    """
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return os.path.join(DEFAULT_OUTPUT_DIR, f"review_{stamp}_{uuid.uuid4().hex[:8]}.md")


def main():
    parser = argparse.ArgumentParser(description="AI Code Review Agent")
    parser.add_argument("--repo", required=True, help="Path to the repository to review")
    parser.add_argument("--output", default=None,
                        help="Output file path for the review "
                             "(default: reviews/review_<utc-timestamp>_<id>.md)")
    parser.add_argument("--stats-json", action="store_true",
                        help="Print one JSON stats object to stdout as the last "
                             "line of output. Off by default; normal usage is unchanged.")
    parser.add_argument("--incremental", action="store_true",
                        help="Review only functions that changed since the last "
                             "--incremental run, and the functions that call them. "
                             "The first run reviews everything.")
    parser.add_argument("--reset", action="store_true",
                        help="With --incremental: forget saved results and review "
                             "everything again")
    args = parser.parse_args()
    if args.reset and not args.incremental:
        parser.error("--reset only makes sense with --incremental")

    output_path = args.output or default_output_path()

    t0 = time.perf_counter()
    print(f'Starting review of {args.repo}...')

    if args.incremental:
        result, stats = incremental.review(args.repo, reset=args.reset)
    else:
        result, stats = run_agent(args.repo)
    save_report(result, output_path, stats["error"])

    if args.stats_json:
        stats["repo"] = args.repo
        stats["output_path"] = output_path
        stats["wall_s"] = round(time.perf_counter() - t0, 3)
        # Last thing printed, nothing after it. The benchmark adapter reads the
        # final top-level JSON object on stdout.
        sys.stdout.flush()
        print(json.dumps(stats))

    if stats["error"]:
        # Without this, a run that produced nothing exits 0 and looks fine.
        sys.stdout.flush()
        sys.exit(f"Review failed: {stats['error']}")


if __name__ == '__main__':
    main()
