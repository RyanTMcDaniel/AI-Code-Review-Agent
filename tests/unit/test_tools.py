"""Unit tests for tools.py that need no Docker daemon."""

import pytest

import tools
from sandbox import Result


def test_clip_keeps_both_ends():
    text = "START" + "x" * 50_000 + "END"
    clipped = tools._clip(text)
    assert clipped.startswith("START") and clipped.endswith("END")
    assert len(clipped) < tools.MODEL_OUTPUT_CHARS + 100
    assert tools._clip("short") == "short"


@pytest.mark.parametrize("tool", ["run_file", "run_tests"])
def test_capped_run_tells_the_model_why(tmp_path, monkeypatch, tool):
    f = tmp_path / "loud.py"
    f.write_text("")
    monkeypatch.setattr(tools, "_repo_root", str(tmp_path))
    monkeypatch.setattr(tools, "_pool", None)
    monkeypatch.setattr(tools.sandbox, "run", lambda *a, **k: Result(
        "x" * 1_000_000, "", None, False, "box", output_capped=True))
    out = tools.dispatch_tool(tool, {"file_path": str(f)})
    assert "too much output" in out and len(out) < 1000
