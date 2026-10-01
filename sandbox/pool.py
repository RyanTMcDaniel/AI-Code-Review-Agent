"""A pool of pre-started, single-use sandbox containers.

Mental model
------------
A cold sandbox call pays for everything at once: the daemon creates the
container (rootfs snapshot, namespaces, cgroup, mounts), starts tini, starts
the command, and tears it all down. A warm pool moves the first part off the
critical path: containers are started *before* anyone needs them and parked,
blocked on a read from stdin. A call takes a parked container, writes the
command to its stdin, and the parked process exec()s into that command.

What it is NOT: container reuse. CLAUDE.md rule 7 still holds. Each parked
container runs exactly one command, then exits and is removed (--rm), and a
replacement is started in the background. Parking is safe because nothing
untrusted has run in a parked container yet: it holds only our launcher.

Parked containers carry exactly the same flags as cold ones (built by
runner.docker_argv), so they are under the same limits while they wait. They
also clean themselves up: if this process dies, the stdin pipe closes, the
launcher reads EOF and exits, and --rm removes the container.

What the pool cannot save: anything that happens after the command is known.
A `python3 ...` command still boots a fresh interpreter after exec, and the
reviewed repo is bind-mounted at container start, so a pool serves one repo.
"""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import uuid

from sandbox.runner import (
    IMAGE, REPO_MOUNT, Limits, Result, SandboxUnavailable, _client_env,
    _force_kill, _txt, docker_argv, docker_available,
)

READY = b"CR-SBX-READY\n"

# Runs as the parked process. Signals readiness, waits for one JSON job on
# stdin, then replaces itself with the job's command. EOF without a job means
# the pool is gone, so it exits.
LAUNCHER = (
    "import json,os,sys\n"
    f"sys.stdout.buffer.write({READY!r}); sys.stdout.flush()\n"
    "line = sys.stdin.readline()\n"
    "if not line: sys.exit(0)\n"
    "job = json.loads(line)\n"
    "os.chdir(job['cwd'])\n"
    "os.execvp(job['argv'][0], job['argv'])\n"
)


class _Parked:
    def __init__(self, name: str, proc: subprocess.Popen):
        self.name = name
        self.proc = proc


class WarmPool:
    """Keeps `size` containers parked for one repo and one set of limits.

    Limits are fixed when a container starts, so they are fixed per pool.
    The timeout is not a container flag, so run() can still override it.
    """

    def __init__(self, repo_root: str, size: int, limits: Limits = Limits(),
                 image: str = IMAGE):
        if size < 1:
            raise ValueError("pool size must be >= 1")
        if not docker_available():
            raise SandboxUnavailable("docker daemon not reachable; refusing to "
                                     "run untrusted code on the host")
        self.repo_root = repo_root
        self.size = size
        self.limits = limits
        self.image = image
        self._ready: queue.Queue[_Parked | Exception] = queue.Queue()
        self._lock = threading.Lock()
        self._closed = False
        self._warmers: list[threading.Thread] = []
        for _ in range(size):
            self._spawn()

    # -- public ------------------------------------------------------------

    def run(self, cmd: list[str], workdir: str = REPO_MOUNT,
            timeout_s: float | None = None) -> Result:
        """Run cmd in a parked container, blocking until one is ready."""
        if self._closed:
            raise RuntimeError("pool is closed")
        item = self._ready.get()
        self._spawn()  # replace it right away; it will never be reused
        if isinstance(item, Exception):
            raise SandboxUnavailable(f"warm container failed to start: {item}")
        timeout = self.limits.timeout_s if timeout_s is None else timeout_s
        job = json.dumps({"argv": cmd, "cwd": workdir}).encode() + b"\n"
        p = item.proc
        try:
            out, err = p.communicate(input=job, timeout=timeout)
            return Result(_txt(out), _txt(err), p.returncode, False, item.name)
        except subprocess.TimeoutExpired:
            # As in runner.run: killing the CLI client does not kill the
            # container, so kill it by name.
            _force_kill(item.name)
            out, err = p.communicate()
            return Result(_txt(out), _txt(err), None, True, item.name)

    def ready_count(self) -> int:
        """Containers parked right now (approximate; for benchmarks)."""
        return self._ready.qsize()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            warmers = list(self._warmers)
        for t in warmers:
            t.join()
        while True:
            try:
                item = self._ready.get_nowait()
            except queue.Empty:
                break
            if isinstance(item, _Parked):
                _retire(item)

    def __enter__(self) -> "WarmPool":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- internals ---------------------------------------------------------

    def _spawn(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._warmers = [t for t in self._warmers if t.is_alive()]
            t = threading.Thread(target=self._warm_one, daemon=True)
            self._warmers.append(t)
            t.start()

    def _warm_one(self) -> None:
        name = f"cr-sbx-{uuid.uuid4().hex[:12]}"
        argv = docker_argv(name, self.repo_root, ["python3", "-I", "-c", LAUNCHER],
                           REPO_MOUNT, self.limits, self.image, interactive=True)
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, bufsize=0, env=_client_env())
        except OSError as e:
            self._ready.put(e)
            return
        # Unbuffered pipe, so this reads exactly the ready line and nothing
        # the command writes later.
        line = proc.stdout.readline()
        parked = _Parked(name, proc)
        if line != READY:
            err = proc.stderr.read().decode(errors="replace").strip()
            _retire(parked)
            self._ready.put(RuntimeError(err or f"unexpected output {line!r}"))
            return
        with self._lock:
            if self._closed:
                _retire(parked)
                return
            self._ready.put(parked)


def _retire(parked: _Parked) -> None:
    """Stop a parked container that never ran a job."""
    try:
        parked.proc.stdin.close()  # launcher reads EOF and exits 0
        parked.proc.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        _force_kill(parked.name)
        parked.proc.wait()
