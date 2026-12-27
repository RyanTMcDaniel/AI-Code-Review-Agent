"""Unit tests for tools.py that need no Docker daemon."""

import json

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


@pytest.fixture
def read(tmp_path, monkeypatch):
    """Write n lines to a file in a repo, then read_file it."""
    monkeypatch.setattr(tools, "_repo_root", str(tmp_path))

    def _read(n, **args):
        f = tmp_path / "big.py"
        f.write_text("".join(f"x{i}\n" for i in range(1, n + 1)))
        return tools.dispatch_tool("read_file", {"file_path": str(f), **args})
    return _read


def test_read_file_reaches_every_line(read):
    first = read(1200)
    assert first.startswith("[lines 1-500 of 1200; call read_file again with start_line=501")
    assert "\n500: x500\n" in first and "501: x501" not in first
    second = read(1200, start_line=501)
    assert "\n501: x501\n" in second and "\n1000: x1000\n" in second
    last = read(1200, start_line=1001)
    assert last.startswith("[lines 1001-1200 of 1200]\n") and last.endswith("1200: x1200\n")


@pytest.mark.parametrize("n", [1, 499, 500])
def test_read_file_returns_a_short_file_whole(read, n):
    out = read(n)
    assert out.startswith("1: x1\n") and out.endswith(f"{n}: x{n}\n")


@pytest.mark.parametrize("start", [0, -5, 11, "abc", None])
def test_read_file_rejects_a_bad_start(read, start):
    assert "from 1 to 10" in read(10, start_line=start)


def test_read_file_empty(read):
    assert read(0) == "(empty file)"


@pytest.fixture
def search(tmp_path, monkeypatch):
    """Write text to a file in a repo, then search it."""
    monkeypatch.setattr(tools, "_repo_root", str(tmp_path))

    def _search(text, pattern):
        (tmp_path / "big.txt").write_text(text)
        return tools.dispatch_tool("search_pattern", {"pattern": pattern, "path": str(tmp_path)})
    return _search


def test_broad_search_is_capped_and_says_so(search):
    out = search("match me\n" * 200_000, "match")
    assert len(json.dumps(out)) < tools.MODEL_OUTPUT_CHARS + 300
    assert [m["line"] for m in out[:3]] == [1, 2, 3]
    assert f"first {len(out) - 1} of 200000 matches" in out[-1]["note"]


def test_narrow_search_is_complete(search):
    out = search("a\nneedle\nb\n  needle\n", "needle")
    assert [(m["line"], m["content"]) for m in out] == [(2, "needle"), (4, "needle")]


def test_long_line_is_cut_around_the_match(search):
    [match] = search("x" * 1_000_000 + "needle" + "y" * 1_000_000, "needle")
    assert "needle" in match["content"] and len(match["content"]) < 400
