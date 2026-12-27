import json
import os
import re
import time

from openai import OpenAI

from tools import TOOLS, close_sandbox, dispatch_tool, set_repo_root
from prompts import SYSTEM_PROMPT

# CLAUDE.md rule 2 -- provider and model string live in exactly ONE place each.
# These do not change between the baseline and any re-measurement. If they do,
# the delta measures a provider release, not this project's work.
PROVIDER = "deepseek"
MODEL = "deepseek-v4-flash"
BASE_URL = "https://api.deepseek.com"

# deepseek-v4-flash thinks by default, and its reasoning tokens spend the same
# max_tokens budget as the visible answer. At 4096 the final turn could run out
# while still reasoning and return empty content (finish_reason="length").
MAX_TOKENS = 32768
MAX_ITERATIONS = 20

# How hard the model thinks before it answers. "default" sends nothing, which
# DeepSeek documents as thinking on, at effort "high".
# https://api-docs.deepseek.com/guides/thinking_mode
EFFORTS = {
    "default": {},
    "low": {"reasoning_effort": "low"},
    "off": {"extra_body": {"thinking": {"type": "disabled"}}},
}

# The output format demanded by SYSTEM_PROMPT: **[CATEGORY] file.py line N**
FINDING_RE = re.compile(
    r"^\s*\*\*\[(BUG|PERFORMANCE|SECURITY|STYLE|MAINTAINABILITY)\]",
    re.MULTILINE,
)

_client = None


def get_client():
    """Build the client lazily.

    OpenAI() raises when no key is present, and doing that at import time means
    even `main.py --help` explodes. Deferring it keeps the CLI usable and puts
    the failure at the point where a call is actually attempted.
    """
    global _client
    if _client is None:
        _client = OpenAI(
            api_key=os.environ["DEEPSEEK_API_KEY"],
            base_url=BASE_URL,
        )
    return _client


def count_findings(text):
    """Count issue headers in the review body.

    This counts what the model actually emitted in the required format. If the
    model drifts off-format the count is 0 -- that is a real observation about
    the run, not a number to be guessed at.
    """
    if not text:
        return 0
    return len(FINDING_RE.findall(text))


def new_stats():
    return {
        "schema": "phase0-stats/2",
        "provider": PROVIDER,
        "model": MODEL,
        "base_url": BASE_URL,
        "max_tokens": MAX_TOKENS,
        "max_iterations": MAX_ITERATIONS,
        "usage": {
            # OpenAI-wire names, normalised to the harness's vocabulary.
            #   prompt_tokens          -> input_tokens
            #   completion_tokens      -> output_tokens
            # DeepSeek splits the prompt into cache hit / miss; both are kept
            # because hit rate drives the cost math and one without the other
            # is not interpretable.
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "cache_hit_tokens": 0,
            "cache_miss_tokens": 0,
        },
        "llm_calls": 0,
        "tool_calls": 0,
        "tool_calls_by_name": {},
        "tool_arg_parse_errors": 0,
        "iterations": 0,
        "finish_reason": None,
        "max_iterations_hit": False,
        "findings_count": 0,
        "agent_wall_s": 0.0,
        "effort": "default",
        # One entry per API call, and the time spent in tools between them.
        # Together they say where a review's wall time went.
        "calls": [],
        "tool_s": 0.0,
    }


# usage field on the wire -> key in stats["usage"]
_USAGE_MAP = {
    "prompt_tokens": "input_tokens",
    "completion_tokens": "output_tokens",
    "total_tokens": "total_tokens",
    "prompt_cache_hit_tokens": "cache_hit_tokens",
    "prompt_cache_miss_tokens": "cache_miss_tokens",
}


def _accumulate_usage(stats, response):
    """Add one API response's usage onto the running totals.

    Every read is defensive: the cache fields are DeepSeek extensions and are
    absent on a generic OpenAI-compatible endpoint, and any field can come back
    None. Missing stays 0 rather than becoming a guess.
    """
    usage = getattr(response, "usage", None)
    if usage is None:
        return
    for wire_name, key in _USAGE_MAP.items():
        stats["usage"][key] += getattr(usage, wire_name, 0) or 0


def _call(client, stats, **request):
    """One API call, timed. The time includes any retries the SDK makes."""
    t0 = time.perf_counter()
    response = client.chat.completions.create(
        model=MODEL, max_tokens=MAX_TOKENS, tools=TOOLS,
        **EFFORTS[stats["effort"]], **request)
    seconds = round(time.perf_counter() - t0, 3)
    stats["llm_calls"] += 1
    _accumulate_usage(stats, response)
    usage = getattr(response, "usage", None)
    details = getattr(usage, "completion_tokens_details", None)
    stats["calls"].append({
        "seconds": seconds,
        "input_tokens": getattr(usage, "prompt_tokens", None),
        "output_tokens": getattr(usage, "completion_tokens", None),
        # None means the API did not say, which is not the same as 0.
        "reasoning_tokens": getattr(details, "reasoning_tokens", None),
        "served_model": getattr(response, "model", None),
    })
    return response


def _parse_tool_arguments(raw):
    """OpenAI hands back tool arguments as a JSON *string*, not a dict.

    Models do sometimes emit invalid JSON here. Returning (None, error) instead
    of raising keeps the loop alive: the error text goes back to the model as
    the tool result, which gives it a chance to retry with valid arguments.
    """
    if raw is None or not str(raw).strip():
        return {}, None
    try:
        args = json.loads(raw)
    except json.JSONDecodeError as e:
        return None, f"invalid JSON in tool arguments: {e}"
    if not isinstance(args, dict):
        return None, f"tool arguments must be a JSON object, got {type(args).__name__}"
    return args, None


def run_agent(repo_path, request=None, effort="default"):
    """Run one review. Returns (review_text, stats).

    request replaces the default "review this repository" message. incremental.py
    uses it to limit a review to some functions. effort is a key of EFFORTS.
    """
    try:
        return _review(repo_path, request, effort)
    finally:
        close_sandbox()  # stop the review's parked sandbox containers


def _review(repo_path, request, effort):
    stats = new_stats()
    stats["effort"] = effort
    t0 = time.perf_counter()
    set_repo_root(repo_path)
    client = get_client()

    # OpenAI carries the system prompt as the first message; Anthropic passed it
    # as a separate `system=` kwarg.
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": request
         or f"Please review the code in this repository: {repo_path}"},
    ]

    iteration = 0

    def finish(text):
        stats["findings_count"] = count_findings(text)
        stats["tool_s"] = round(stats["tool_s"], 3)
        stats["agent_wall_s"] = round(time.perf_counter() - t0, 3)
        return text, stats

    while iteration < MAX_ITERATIONS:
        iteration += 1
        stats["iterations"] = iteration

        response = _call(client, stats, messages=messages)

        choice = response.choices[0]
        message = choice.message
        stats["finish_reason"] = choice.finish_reason

        tool_calls = message.tool_calls or []

        # Rebuild the assistant turn explicitly rather than dumping the SDK
        # model: response objects carry provider-specific extras (reasoning
        # traces, refusal fields) that the API rejects on the way back in.
        assistant_msg = {"role": "assistant", "content": message.content or ""}
        if tool_calls:
            assistant_msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in tool_calls
            ]
        messages.append(assistant_msg)

        if not tool_calls:
            return finish(message.content or "ERROR : model returned no content")

        # One message per tool result, role="tool", tool_call_id matching the
        # call it answers. Anthropic used a single user turn holding a list of
        # tool_result blocks; this is the part that silently half-works if the
        # ids drift. EVERY tool_call must get a reply, including ones whose
        # arguments failed to parse, or the next request is rejected.
        for tc in tool_calls:
            name = tc.function.name
            args, arg_error = _parse_tool_arguments(tc.function.arguments)

            # Counted whether or not the arguments parsed: the model made the
            # call and paid the tokens for it. tool_arg_parse_errors is the
            # subset that never reached a tool function.
            stats["tool_calls"] += 1
            stats["tool_calls_by_name"][name] = (
                stats["tool_calls_by_name"].get(name, 0) + 1
            )

            if arg_error is not None:
                stats["tool_arg_parse_errors"] += 1
                result = f"ERROR : {arg_error}. Received: {tc.function.arguments!r}"
            else:
                tool_t0 = time.perf_counter()
                try:
                    result = dispatch_tool(name, args)
                except TypeError as e:
                    # wrong/missing keys for the tool's signature
                    result = f"ERROR : bad arguments for tool '{name}': {e}"
                stats["tool_s"] += time.perf_counter() - tool_t0

            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": json.dumps(result),
            })

    # Out of exploration budget. Throwing away everything gathered so far was
    # the old behaviour; instead make one last call with tools disabled so the
    # model must write the review from what it already has.
    stats["max_iterations_hit"] = True
    messages.append({
        "role": "user",
        "content": "Your exploration budget is used up. Do not call any more tools. "
                   "Write the final review now, in the required format, based only "
                   "on what you have already seen.",
    })
    response = _call(client, stats, messages=messages, tool_choice="none")
    choice = response.choices[0]
    stats["finish_reason"] = choice.finish_reason
    return finish(choice.message.content or 'ERROR : Max iterations reached')
