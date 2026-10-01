"""Unit tests for sandbox/runner.py that need no Docker daemon."""

import os

import pytest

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
