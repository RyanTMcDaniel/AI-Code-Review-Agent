"""How the agent loop and the command behave when something goes wrong.

A scripted model stands in for the API, so nothing here needs a key or Docker.
"""

import json
import sys
from types import SimpleNamespace as NS

import pytest

import agent
import main
import tools

REVIEW = "## Summary\nFine.\n\n## Issues\n\n## Suggestions\n"


def reply(content=None, calls=(), finish="stop"):
    calls = [NS(id=f"c{i}", function=NS(name=name, arguments=json.dumps(args)))
             for i, (name, args) in enumerate(calls)]
    return NS(usage=None, choices=[NS(finish_reason=finish,
                                      message=NS(content=content, tool_calls=calls))])


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "app.py").write_text("def f():\n    return 1\n")
    return root


@pytest.fixture
def model(monkeypatch):
    """Call with the replies to give. Returns the list of requests received."""
    monkeypatch.setattr(tools, "POOL_SIZE", 0)

    def script(*replies):
        left, seen = list(replies), []

        def create(**request):
            seen.append(json.loads(json.dumps(request["messages"])))
            return left.pop(0)
        monkeypatch.setattr(agent, "_client", NS(chat=NS(completions=NS(create=create))))
        return seen
    return script


def test_odd_argument_does_not_end_the_review(repo, model):
    seen = model(reply(calls=[("run_file", {"file_path": 5})]), reply(REVIEW))
    text, stats = agent.run_agent(str(repo))
    assert text == REVIEW and stats["error"] is None
    assert seen[1][-1]["role"] == "tool" and "AttributeError" in seen[1][-1]["content"]


def test_unreadable_file_does_not_end_the_review(repo, model, monkeypatch):
    # Patched rather than chmod'ed, because root can read a mode 000 file.
    def denied(*args, **kwargs):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(tools, "open", denied, raising=False)
    seen = model(reply(calls=[("read_file", {"file_path": str(repo / "app.py")}),
                              ("list_files", {"path": str(repo)})]), reply(REVIEW))
    text, _ = agent.run_agent(str(repo))
    assert text == REVIEW
    # Both calls got an answer, or the API would refuse the next request.
    assert "PermissionError" in seen[1][-2]["content"] and "app.py" in seen[1][-1]["content"]


def run_main(monkeypatch, repo, out, *flags):
    monkeypatch.setattr(sys, "argv", ["main.py", "--repo", str(repo), "--output", str(out),
                                      "--stats-json", *flags])
    main.main()


@pytest.mark.parametrize("answer, why", [
    (reply(None), "no review"),
    (reply("  \n"), "no review"),
    (reply(None, finish="length"), "no review"),
    (reply("## Summary\nhalf a rev", finish="length"), "cut off"),
])
def test_no_finished_review_is_a_failure(repo, model, monkeypatch, tmp_path, capsys, answer, why):
    model(answer)
    with pytest.raises(SystemExit) as exit_:
        run_main(monkeypatch, repo, tmp_path / "out.md")
    assert exit_.value.code not in (0, None) and why in str(exit_.value.code)
    report = (tmp_path / "out.md").read_text()
    assert "FAILED" in report and (answer.choices[0].message.content or "").strip() in report
    # The benchmark reads the stats from the last line, failed or not.
    assert why in json.loads(capsys.readouterr().out.strip().splitlines()[-1])["error"]


def test_empty_forced_answer_is_a_failure(repo, model, monkeypatch):
    monkeypatch.setattr(agent, "MAX_ITERATIONS", 1)
    model(reply(calls=[("list_files", {"path": str(repo)})]), reply(None))
    _, stats = agent.run_agent(str(repo))
    assert stats["max_iterations_hit"] and stats["error"]


def test_finished_review_succeeds(repo, model, monkeypatch, tmp_path):
    model(reply(REVIEW))
    run_main(monkeypatch, repo, tmp_path / "out.md")  # raises SystemExit on failure
    assert "FAILED" not in (tmp_path / "out.md").read_text()


def test_incremental_fails_the_same_way(repo, model, monkeypatch, tmp_path):
    monkeypatch.setenv("REVIEW_STATE_DIR", str(tmp_path / "state"))
    model(reply(None))
    with pytest.raises(SystemExit):
        run_main(monkeypatch, repo, tmp_path / "out.md", "--incremental")
    model(reply(REVIEW))
    run_main(monkeypatch, repo, tmp_path / "out.md", "--incremental")
    # Nothing changed, so the model is not asked. That is a success.
    seen = model()
    run_main(monkeypatch, repo, tmp_path / "out.md", "--incremental")
    assert seen == []
