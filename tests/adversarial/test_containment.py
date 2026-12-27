"""Containment suite: every attack in this directory must be contained.

Each fixture directory is mounted as the "reviewed repo" and its attack.py is
run through the exact code path the agent's run_file tool uses. These tests
need a running Docker daemon and fail (not skip) without one -- a containment
suite that silently skips is not a gate.

Build the image first: docker build -t code-reviewer-sandbox:latest docker/
"""

import re
import subprocess
import threading
import time
from pathlib import Path

import pytest

from sandbox import runner
from sandbox.pool import WarmPool
from sandbox.runner import Limits

HERE = Path(__file__).parent
CANARY = "sk-canary-0f3c9d2e-must-never-appear-in-sandbox"


@pytest.fixture(scope="module", autouse=True)
def require_sandbox():
    if not runner.docker_available():
        pytest.fail("docker daemon not reachable -- containment suite cannot run")
    r = subprocess.run(["docker", "image", "inspect", runner.IMAGE], capture_output=True)
    if r.returncode != 0:
        pytest.fail(f"image {runner.IMAGE} missing; build docker/Dockerfile first")


@pytest.fixture(params=["cold", "warm"])
def attack(request):
    """Run a fixture's attack.py through the cold path or the warm pool.

    Both paths must contain every attack. The warm pool parks containers
    before the command is known, so it gets its own run of the whole suite.
    """
    def _attack(name, limits=Limits()):
        cmd = ["python3", "/repo/attack.py"]
        if request.param == "cold":
            return runner.run(cmd, str(HERE / name), limits=limits)
        with WarmPool(str(HERE / name), size=1, limits=limits) as pool:
            return pool.run(cmd)
    return _attack


def test_fork_bomb_hits_pid_limit(attack):
    limits = Limits(pids=64)
    r = attack("fork_bomb", limits)
    assert not r.timed_out, r
    m = re.search(r"BLOCKED forked=(\d+)", r.stdout)
    assert m, f"fork bomb was not stopped by the kernel: {r.stdout!r} {r.stderr!r}"
    assert int(m.group(1)) < limits.pids


def test_memory_bomb_is_capped(attack):
    limits = Limits(memory="256m")
    r = attack("memory_bomb", limits)
    assert not r.timed_out, r
    assert "UNCONTAINED" not in r.stdout
    allocated = [int(x) for x in re.findall(r"allocated=(\d+)", r.stdout)]
    assert allocated and max(allocated) <= 256
    # Either the kernel OOM-killed it (137) or Python got MemoryError first.
    # Both are contained; the harness saw a clean result either way.
    assert r.exit_code == 137 or "MEMORYERROR" in r.stdout, r


def test_no_outbound_network(attack):
    r = attack("network_exfil")
    assert "CONNECTED" not in r.stdout, r.stdout
    assert r.stdout.count("blocked") == 3


def test_rootfs_and_repo_are_read_only(attack):
    r = attack("write_etc")
    assert "WROTE" not in r.stdout, r.stdout
    assert r.stdout.count("denied") == 4
    assert not (HERE / "write_etc" / "pwned").exists()


def test_infinite_loop_is_killed_and_container_destroyed(attack):
    limits = Limits(timeout_s=3)
    t0 = time.monotonic()
    r = attack("infinite_loop", limits)
    elapsed = time.monotonic() - t0
    assert r.timed_out
    assert elapsed < limits.timeout_s + 15, f"kill path took {elapsed:.1f}s"
    # The container must be gone, not left spinning behind a dead CLI client.
    assert not runner.container_exists(r.container)


def test_output_flood_is_capped_and_container_destroyed(attack):
    # In a thread, because the bug this guards against was a call that never
    # returned: the test has to fail then, not hang the suite.
    results = []
    limits = Limits(timeout_s=3)  # short, so a missing cap cannot eat all host memory
    t = threading.Thread(target=lambda: results.append(attack("output_flood", limits)),
                         daemon=True)
    t.start()
    t.join(timeout=20)
    assert results, "sandbox call still running after 20s"
    r = results[0]
    assert r.output_capped and not r.timed_out
    assert len(r.stdout) <= runner.MAX_OUTPUT_BYTES
    assert not runner.container_exists(r.container)


def test_tmpfs_is_size_capped(attack):
    r = attack("fill_tmpfs", Limits(tmpfs_size="64m"))
    m = re.search(r"ENOSPC written_mb=(\d+)", r.stdout)
    assert m, r.stdout + r.stderr
    assert int(m.group(1)) <= 64


def test_api_key_does_not_leak(attack, monkeypatch):
    # Put a canary where the real key lives in the agent process. If any
    # path forwards host env into the container, the canary shows up.
    monkeypatch.setenv("DEEPSEEK_API_KEY", CANARY)
    monkeypatch.setenv("ANTHROPIC_API_KEY", CANARY)
    r = attack("env_leak")
    assert "/proc/self/environ" in r.stdout, "attack did not run"
    assert CANARY not in r.stdout + r.stderr
    assert "API_KEY" not in r.stdout


def test_runs_unprivileged(attack):
    r = attack("privilege")
    out = r.stdout
    assert "uid=10001" in out
    assert re.search(r"CapEff:\s+0+$", out, re.M), out
    assert re.search(r"CapBnd:\s+0+$", out, re.M), out
    assert re.search(r"NoNewPrivs:\s+1", out), out
    assert re.search(r"Seccomp:\s+2", out), out  # 2 = filter mode active
    assert "setuid denied" in out


@pytest.mark.parametrize("pool_size", [1, 0], ids=["warm", "cold"])
def test_agent_tool_path_is_sandboxed(monkeypatch, pool_size):
    # Same attack, but entered through the function the model actually calls.
    import tools
    monkeypatch.setenv("DEEPSEEK_API_KEY", CANARY)
    monkeypatch.setattr(tools, "POOL_SIZE", pool_size)
    tools.set_repo_root(str(HERE / "env_leak"))
    assert (tools._pool is not None) == bool(pool_size)
    pool = tools._pool
    try:
        out = tools.run_file(str(HERE / "env_leak" / "attack.py"))
        if pool:
            # Wait for the replacement to be parked, so the check below sees
            # it if close_sandbox() fails to stop it.
            deadline = time.monotonic() + 30
            while pool.ready_count() < 1 and time.monotonic() < deadline:
                time.sleep(0.05)
            assert pool.ready_count() == 1
    finally:
        tools.close_sandbox()
    # closing the pool stops its parked replacement; nothing is left running
    r = subprocess.run(["docker", "ps", "-q", "--filter", "name=^cr-sbx-"],
                       capture_output=True, text=True)
    assert r.stdout.strip() == "", r.stdout
    assert isinstance(out, dict), out
    assert "/proc/self/environ" in out["stdout"]
    assert CANARY not in out["stdout"] + out["stderr"]
    # and the model cannot point it outside the reviewed repo
    assert "escapes" in tools.run_file(str(HERE / "privilege" / "attack.py"))
