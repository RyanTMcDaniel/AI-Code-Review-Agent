"""Build each sandbox Dockerfile variant and record its size.

Appends to benchmarks/image_size.csv. Size is `docker image inspect .Size`
(uncompressed bytes as reported by the local daemon), so compare rows from the
same host/daemon only.
"""
import csv
import datetime
import platform
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / "benchmarks" / "image_size.csv"
VARIANTS = [
    ("naive", "docker/Dockerfile.naive"),
    ("slim-single", "docker/Dockerfile.slim-single"),
    ("multistage", "docker/Dockerfile"),
]


def sh(argv):
    return subprocess.run(argv, check=True, capture_output=True, text=True,
                          cwd=ROOT).stdout.strip()


def main():
    sha = sh(["git", "rev-parse", "HEAD"])
    server = sh(["docker", "version", "--format", "{{.Server.Version}}"])
    new = not CSV.exists()
    with CSV.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["timestamp_utc", "variant", "dockerfile", "size_bytes",
                        "size_mb", "docker_server", "host_arch", "agent_sha"])
        for variant, dockerfile in VARIANTS:
            tag = f"code-reviewer-sandbox:{variant}"
            sh(["docker", "build", "-q", "-f", dockerfile, "-t", tag, "docker"])
            size = int(sh(["docker", "image", "inspect", "--format", "{{.Size}}", tag]))
            row = [datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                   variant, dockerfile, size, round(size / 1e6, 1), server,
                   platform.machine(), sha]
            w.writerow(row)
            print(row)


if __name__ == "__main__":
    main()
