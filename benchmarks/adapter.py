"""
THIS IS THE ONLY FILE YOU EDIT.

The harness knows how to measure a subprocess. It does not know how to invoke
YOUR agent, because I have never seen your agent. Two functions, fill them in,
done.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from typing import Any


# Absolute path to the agent's repo root. The harness runs the command with
# this as cwd so relative imports don't explode.
# Derived from this file's location (benchmarks/ lives at the repo root) rather
# than hardcoded, so a clone anywhere still works.
AGENT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MAIN = os.path.join(AGENT_ROOT, "main.py")

# Per-run review files land here. Gitignored; one file per run so repeated or
# concurrent runs cannot clobber each other.
REVIEW_DIR = os.path.join(AGENT_ROOT, "reviews")


def build_command(repo_path: str) -> list[str]:
    """Return the argv list that runs ONE review over the repo at repo_path.

    argv list, never a shell string (CLAUDE.md rule 5).

    sys.executable is the interpreter running the harness, so the agent
    subprocess inherits the same venv -- no PATH roulette over which `python`
    has the openai SDK installed.

    --output gets a fresh uuid path on every call, so N repeats produce N
    review files instead of overwriting one.

    Determinism note: provider and model are pinned in agent.py (PROVIDER,
    MODEL) and echoed back in the stats blob, so drift shows up in the CSV
    rather than silently. Sampling temperature is left at the API default --
    the agent does not currently set one, and changing it would make this
    baseline measure something the shipped agent does not do.
    """
    os.makedirs(REVIEW_DIR, exist_ok=True)
    out = os.path.join(REVIEW_DIR, f"bench_{uuid.uuid4().hex[:12]}.md")
    return [
        sys.executable,
        MAIN,
        "--repo", repo_path,
        "--output", out,
        "--stats-json",
    ]


def parse_stats(stdout: str, stderr: str) -> dict[str, Any]:
    """Pull token counts and tool-call counts out of the agent's output.

    main.py --stats-json prints exactly one JSON object as the last thing on
    stdout; agent.py accumulates usage across every API call in the loop and
    normalises DeepSeek's OpenAI-wire field names. Shape of that blob:

        {"provider", "model", "base_url",
         "usage": {"input_tokens", "output_tokens", "total_tokens",
                   "cache_hit_tokens", "cache_miss_tokens"},
         "llm_calls", "tool_calls", "tool_calls_by_name",
         "tool_arg_parse_errors", "findings_count", "iterations",
         "finish_reason", "wall_s", "agent_wall_s", ...}

    cache_hit_tokens is the one that maps onto the harness's cached_tokens
    column -- it is the portion of the prompt served from DeepSeek's cache, the
    direct analogue of Anthropic's cache_read_input_tokens.

    cache_miss_tokens is returned too, but harness.py's COLUMNS has no slot for
    it, so it is dropped on the way into the CSV. It is still recoverable from
    _raw/<run_id>.stdout.txt, and adding one column to COLUMNS would surface it.
    Not doing that here: harness.py is off limits.

    Missing keys -> None -> blank cell, rather than a fabricated zero.
    """
    blob = _last_json_object(stdout)
    if not blob:
        return {}
    usage = blob.get("usage") or {}
    return {
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cached_tokens": usage.get("cache_hit_tokens"),
        "cache_miss_tokens": usage.get("cache_miss_tokens"),
        "tool_calls": blob.get("tool_calls"),
        "llm_calls": blob.get("llm_calls"),
        "findings": blob.get("findings_count"),
        "model": blob.get("model"),
        "provider": blob.get("provider"),
    }


# --------------------------------------------------------------------------
# helpers, you probably don't need to touch these
# --------------------------------------------------------------------------

def _len_or_none(x: Any) -> int | None:
    try:
        return len(x)
    except TypeError:
        return None


def _last_json_object(text: str) -> dict[str, Any] | None:
    """Find the last top-level {...} in text and parse it.

    Agents love printing prose before their JSON. This tolerates that.
    """
    depth = 0
    start = None
    candidates = []
    for i, ch in enumerate(text):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and start is not None:
                    candidates.append(text[start : i + 1])
    for raw in reversed(candidates):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return None
