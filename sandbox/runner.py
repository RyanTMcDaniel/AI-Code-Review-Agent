"""Run one untrusted command inside a fresh, locked-down container.

Mental model
------------
A container is not a VM. It is an ordinary Linux process that the kernel has
been told to lie to:

  * namespaces decide what the process can SEE -- its own PID table (so it
    cannot signal host processes), its own network stack (with
    --network=none, only a loopback interface), its own mount table.
  * cgroups decide how much it can USE -- memory, CPU time, number of PIDs.
    Hitting a cgroup limit is enforced by the kernel, not by asking nicely.
  * capabilities + seccomp + no-new-privileges decide what it can DO even
    as "root": which privileged operations and which syscalls are allowed.

Every flag in docker_argv() below maps to exactly one of those, and each one
has an adversarial fixture in tests/adversarial/ proving it holds.

Where the secret lives
----------------------
The agent loop (which holds DEEPSEEK_API_KEY) runs on the trusted side. Only
the reviewed repo's code runs in here. `docker run` does not forward the
caller's environment unless asked with -e/--env-file, and this module never
asks -- so there is nothing for /proc/self/environ to leak.

Lifecycle
---------
One container per call, `--rm`, uniquely named. Never reused (CLAUDE.md
rule 7): a container that ran hostile code may have left processes, files
in tmpfs, or poisoned caches behind.

The kill path is the subtle part. Killing the `docker` CLI client does NOT
kill the container -- the container is a child of the Docker daemon, not of
us. So on timeout we `docker kill` it by name, which is why every container
gets a name we generated.

The order matters too: client first, container second. If the container is
printing nonstop and nobody is reading, the client's output pipe is full, and
`docker kill` blocks behind it. Killing the client frees the pipe. collect()
is the one place that does this, for cold and warm containers alike.

Limits cap what a container can USE. MAX_OUTPUT_BYTES caps what it can SEND
BACK, because its output is stored in this process, outside every cgroup.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import uuid
from dataclasses import dataclass

IMAGE = os.environ.get("SANDBOX_IMAGE", "code-reviewer-sandbox:latest")

# Inside the container the reviewed repo is always mounted here, read-only.
REPO_MOUNT = "/repo"

# Per stream (stdout and stderr each). A command that goes over is killed.
MAX_OUTPUT_BYTES = 1_000_000


@dataclass(frozen=True)
class Limits:
    memory: str = "512m"
    cpus: str = "1"
    pids: int = 128
    tmpfs_size: str = "64m"
    timeout_s: float = 30.0


@dataclass
class Result:
    stdout: str
    stderr: str
    exit_code: int | None
    timed_out: bool
    container: str
    output_capped: bool = False

    @property
    def oom_or_killed(self) -> bool:
        # 137 = 128 + SIGKILL. The kernel OOM killer and `docker kill` both
        # deliver SIGKILL; timed_out tells the two apart.
        return self.exit_code == 137


class SandboxUnavailable(RuntimeError):
    pass


def docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    r = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                       capture_output=True, text=True)
    return r.returncode == 0


def docker_argv(name: str, repo_root: str, cmd: list[str], workdir: str,
                limits: Limits, image: str = IMAGE,
                interactive: bool = False) -> list[str]:
    """The full `docker run` argv. Pure function, so it is unit-testable.

    interactive keeps stdin open (-i); the warm pool (sandbox/pool.py) uses
    it to hand a parked container its command. Every control is identical.
    """
    return [
        "docker", "run",
        *(["-i"] if interactive else []),
        "--rm",
        "--name", name,
        # network namespace with nothing but loopback
        "--network=none",
        # rootfs read-only; the only writable place is a size-capped tmpfs
        "--read-only",
        "--tmpfs", f"/tmp:rw,noexec,nosuid,nodev,size={limits.tmpfs_size}",
        # non-root uid baked into the image, asserted again here
        "--user", "10001:10001",
        # drop every capability; block setuid binaries from regaining any
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        # cgroup limits. memory-swap == memory means "no swap", so the
        # memory cap is the real cap.
        "--memory", limits.memory,
        "--memory-swap", limits.memory,
        "--cpus", limits.cpus,
        "--pids-limit", str(limits.pids),
        # Docker's default seccomp profile applies implicitly; it blocks
        # ~44 syscalls (mount, kexec, bpf, ...). Not tightened yet -- see
        # RESULTS.md caveats.
        # repo mounted read-only so hostile code cannot rewrite what the
        # reviewer reads afterwards
        "--mount", f"type=bind,source={repo_root},target={REPO_MOUNT},readonly",
        "--workdir", workdir,
        # tini as PID 1: reaps zombies and forwards signals
        "--init",
        image,
        *cmd,
    ]


def resolve_in_repo(host_path: str, repo_root: str) -> str:
    """Resolve host_path and require the result to stay inside repo_root.

    realpath follows every symlink and collapses `..` first, so a link inside
    the repo pointing out of it is judged by where it lands, not by its name.
    Returns the resolved path; raises ValueError if it escapes.
    """
    root = os.path.realpath(repo_root)
    p = os.path.realpath(host_path)
    if p != root and not p.startswith(root + os.sep):
        raise ValueError(f"path escapes the reviewed repo: {host_path}")
    return p


def to_container_path(host_path: str, repo_root: str) -> str:
    """Translate a host path under repo_root into its /repo path.

    Rejects anything outside the repo. Before this existed, a prompt-injected
    model could ask run_file to execute any .py file on the host.
    """
    root = os.path.realpath(repo_root)
    p = resolve_in_repo(host_path, root)
    rel = os.path.relpath(p, root)
    return REPO_MOUNT if rel == "." else f"{REPO_MOUNT}/{rel}"


def run(cmd: list[str], repo_root: str, workdir: str = REPO_MOUNT,
        limits: Limits = Limits(), image: str = IMAGE) -> Result:
    if not docker_available():
        raise SandboxUnavailable("docker daemon not reachable; refusing to run "
                                 "untrusted code on the host")
    name = f"cr-sbx-{uuid.uuid4().hex[:12]}"
    argv = docker_argv(name, os.path.realpath(repo_root), cmd, workdir, limits, image)
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, bufsize=0, env=_client_env())
    return collect(p, name, limits.timeout_s)


def collect(p: subprocess.Popen, name: str, timeout_s: float) -> Result:
    """Wait for a `docker run` client, bounded in both time and output.

    One thread per stream keeps the pipes drained while this thread waits on
    the clock. A stream that passes MAX_OUTPUT_BYTES kills the client, which
    ends the wait early. exit_code is None whenever we did the killing.
    """
    capped = threading.Event()
    buffers = (bytearray(), bytearray())

    def drain(stream, buf):
        while chunk := stream.read(65536):
            room = MAX_OUTPUT_BYTES - len(buf)
            buf += chunk[:room]
            if len(chunk) > room:
                capped.set()
                p.kill()
                return

    readers = [threading.Thread(target=drain, args=pair, daemon=True)
               for pair in zip((p.stdout, p.stderr), buffers)]
    for t in readers:
        t.start()

    timed_out = False
    try:
        p.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        p.kill()  # client first, see the module docstring
        p.wait()
    for t in readers:
        t.join()
    p.stdout.close()
    p.stderr.close()

    killed = timed_out or capped.is_set()
    if killed:
        _force_kill(name)
    out, err = (b.decode(errors="replace") for b in buffers)
    return Result(out, err, None if killed else p.returncode, timed_out, name,
                  output_capped=capped.is_set())


def container_exists(name: str) -> bool:
    r = subprocess.run(["docker", "ps", "-aq", "--filter", f"name=^{name}$"],
                       capture_output=True, text=True)
    return bool(r.stdout.strip())


def _force_kill(name: str) -> None:
    subprocess.run(["docker", "kill", name], capture_output=True)
    # --rm removes it once dead; rm -f covers the window where it hasn't yet.
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def _client_env() -> dict[str, str]:
    """Environment for the `docker` CLI process itself.

    The CLI does not forward its env into the container, but stripping the
    key here too means a future `-e FOO` typo cannot pick it up either.
    """
    return {k: v for k, v in os.environ.items()
            if not k.endswith("_API_KEY")}
