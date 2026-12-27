"""Each API call is timed, and the effort setting reaches the API. No network."""

from types import SimpleNamespace as NS

import pytest

import agent


def response(content=None, tool=None):
    calls = tool and [NS(id="1", function=NS(name=tool, arguments="{}"))]
    return NS(model="served-name",
              choices=[NS(finish_reason="stop", message=NS(content=content, tool_calls=calls))],
              usage=NS(prompt_tokens=10, completion_tokens=5, total_tokens=15,
                       completion_tokens_details=NS(reasoning_tokens=3)))


@pytest.fixture
def sent(monkeypatch):
    """Requests the agent sent. The model calls one tool, then answers."""
    requests, answers = [], [response(tool="list_files"), response("## Issues")]

    def create(**request):
        requests.append(request)
        return answers[len(requests) - 1]
    monkeypatch.setattr(agent, "get_client",
                        lambda: NS(chat=NS(completions=NS(create=create))))
    monkeypatch.setattr(agent, "dispatch_tool", lambda name, args: "a.py")
    return requests


def test_default_sends_no_thinking_setting(sent, tmp_path):
    agent.run_agent(str(tmp_path))
    assert all("reasoning_effort" not in r and "extra_body" not in r for r in sent)


def test_effort_is_sent_on_every_call(sent, tmp_path):
    agent.run_agent(str(tmp_path), effort="low")
    assert [r["reasoning_effort"] for r in sent] == ["low", "low"]


def test_off_disables_thinking(sent, tmp_path):
    agent.run_agent(str(tmp_path), effort="off")
    assert all(r["extra_body"] == {"thinking": {"type": "disabled"}} for r in sent)


def test_each_call_is_recorded(sent, tmp_path):
    _, stats = agent.run_agent(str(tmp_path))
    assert stats["llm_calls"] == len(stats["calls"]) == 2
    assert stats["calls"][0]["reasoning_tokens"] == 3
    assert stats["calls"][0]["served_model"] == "served-name"
    assert sum(c["seconds"] for c in stats["calls"]) + stats["tool_s"] <= stats["agent_wall_s"] + 0.01
