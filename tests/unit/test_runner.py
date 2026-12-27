"""Unit tests for sandbox/runner.py that need no Docker daemon."""

import os
import subprocess
import sys

import pytest

from sandbox import runner
from sandbox.runner import Limits, _client_env, docker_argv, to_container_path


def test_argv_carries_every_control():
    argv = docker_argv("n", "/r", ["python3", "x.py"], "/repo", Limits())
    joined = " ".join(argv)
    for flag in ["--rm", "--network=none", "--read-only", "--cap-drop=ALL",
                 "--security-opt=no-new-privileges", "--pids-limit",
                 "--memory", "--memory-swap", "--cpus", "--user 10001:10001"]:
        assert flag in joined, flag
    assert "readonly" in joined
    # nothing that would forward host environment
    assert not any(a in ("-e", "--env", "--env-file") for a in argv)
    assert argv[-2:] == ["python3", "x.py"]


def test_path_translation(tmp_path):
    (tmp_path / "pkg").mkdir()
    f = tmp_path / "pkg" / "a.py"
    f.write_text("")
    assert to_container_path(str(f), str(tmp_path)) == "/repo/pkg/a.py"
    assert to_container_path(str(tmp_path), str(tmp_path)) == "/repo"


@pytest.mark.parametrize("escape", ["../outside.py", "/etc/passwd"])
def test_path_escape_rejected(tmp_path, escape):
    with pytest.raises(ValueError):
        to_container_path(os.path.join(tmp_path, escape), str(tmp_path))


def test_symlink_escape_rejected(tmp_path):
    (tmp_path / "link.py").symlink_to("/etc/passwd")
    with pytest.raises(ValueError):
        to_container_path(str(tmp_path / "link.py"), str(tmp_path))


def test_client_env_strips_keys(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret")
    assert "DEEPSEEK_API_KEY" not in _client_env()


def test_interactive_argv_keeps_every_control():
    base = docker_argv("n", "/r", ["python3"], "/repo", Limits())
    inter = docker_argv("n", "/r", ["python3"], "/repo", Limits(), interactive=True)
    assert inter[:3] == ["docker", "run", "-i"]
    assert inter[3:] == base[2:]


@pytest.fixture
def collect(monkeypatch):
    """runner.collect on a plain local process, recording container kills."""
    kills = []
    monkeypatch.setattr(runner, "_force_kill", kills.append)

    def _collect(code, timeout_s):
        p = subprocess.Popen([sys.executable, "-u", "-c", code], bufsize=0,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return runner.collect(p, "box", timeout_s), kills
    return _collect


def test_collect_returns_both_streams_and_exit_code(collect):
    r, kills = collect("import sys; print('o'); print('e', file=sys.stderr); sys.exit(3)", 20)
    assert (r.stdout, r.stderr, r.exit_code) == ("o\n", "e\n", 3)
    assert not r.timed_out and not r.output_capped and kills == []


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_collect_caps_a_flood_on_either_stream(collect, stream):
    r, kills = collect(f"import sys\nwhile True: sys.{stream}.write('x' * 1000)", 20)
    assert r.output_capped and not r.timed_out and r.exit_code is None
    assert len(getattr(r, stream)) == runner.MAX_OUTPUT_BYTES
    assert kills == ["box"]


def test_collect_keeps_output_from_before_a_timeout(collect):
    r, kills = collect("import time; print('started'); time.sleep(60)", 2)
    assert r.timed_out and r.exit_code is None
    assert r.stdout == "started\n"
    assert kills == ["box"]
