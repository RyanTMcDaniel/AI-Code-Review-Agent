"""Review only what changed since last time, and what the change can reach.

    python main.py --repo /path/to/repo --incremental

1. Map the repo into functions and calls (graph/build.py).
2. Compare with the saved results of the last run (graph/rerun.py).
3. Send the agent the functions that are stale, and only those.
4. Carry over earlier findings on everything else, labelled as carried over.
5. For each new finding, say which change probably caused it and what else
   depends on that code (graph/trace.py).
"""

import agent
from findings import parse_findings
from graph import build, rerun, trace
from prompts import SYSTEM_PROMPT

BUG_KINDS = {"BUG", "SECURITY"}


def request_for(repo_path, graph, asked):
    """The message that limits a review to the functions in `asked`."""
    callers, callees = {}, {}
    for a, b in graph["edges"]:
        callers.setdefault(b, []).append(a)
        callees.setdefault(a, []).append(b)
    lines = [
        f"Please review part of the repository at {repo_path}.",
        "",
        "Review only the functions listed here. Each is listed because it changed, or because "
        "something it calls changed. Read other code when you need it to judge these, above all "
        "the callers and callees named below: check that both sides of every call still agree "
        "on arguments, return values, units and errors.",
        "",
    ]
    for node, why in asked.items():
        info = graph["nodes"][node]
        lines.append(f"- {node} (lines {info['start']}-{info['end']}): {'; '.join(why)}")
        if callers.get(node):
            lines.append(f"    called by: {', '.join(callers[node])}")
        if callees.get(node):
            lines.append(f"    calls: {', '.join(callees[node])}")
    lines += [
        "",
        'After "## Suggestions", add a last section named "## Checked". In it, list the full '
        "name of every function above that you read and judged, one per line, exactly as "
        "written above. Leave out any you did not get to.",
    ]
    return "\n".join(lines)


def usable(text, stats):
    """A finished review in the required format. Nothing else may be saved as "all clean"."""
    return "## Issues" in (text or "") and stats["finish_reason"] in (None, "stop")


def tracing(graph, review, changed):
    """The "where it comes from" section for the bugs in this review."""
    parts = []
    for finding in parse_findings(review):
        node = rerun.locate(graph, finding)
        if node is None or finding["category"] not in BUG_KINDS:
            continue
        found = trace.suspects(graph, node, changed)
        if not found:
            continue
        cause, path = found[0]
        parts.append(f"**{finding['title']}**")
        if cause == node:
            parts.append(f"- Likely cause: the change to `{cause}` itself")
        else:
            parts.append(f"- Likely cause: the change to `{cause}` (path: "
                         + " - ".join(f"`{n}`" for n in path) + ")")
        if len(found) > 1:
            parts.append("- Other changes nearby: " + ", ".join(f"`{n}`" for n, _ in found[1:4]))
        hurt = [n for n, _ in trace.impact(graph, cause)]
        parts.append("- Depends on it: " + (", ".join(f"`{n}`" for n in hurt[:10]) or
                                            "no caller found") +
                     (f", and {len(hurt) - 10} more" if len(hurt) > 10 else ""))
        parts += ["", trace.picture(graph, node, cause), ""]
    return parts


def report(graph, review, asked, done, carried, changed, first):
    body = (review or "").partition("\n## Checked")[0].rstrip()
    out = [body, ""]
    if not first:
        traced = tracing(graph, review or "", changed)
        if traced:
            out += ["## Where the new bugs come from", "",
                    "Ranked by distance in the call graph, not by understanding the code.", "",
                    *traced]
    if carried:
        out += ["## Carried over from an earlier run", "",
                "Not checked again this time. The code these point at has not changed.", ""]
        for item in carried:
            out.append(item["text"])
            if item["unconfirmed"]:
                out.append("_The code around this did change, but this run did not get to it._")
            out.append("")
    unresolved, edges = len(graph["unresolved"]), len(graph["edges"])
    out += ["## What this run covered", ""]
    if first:
        out.append(f"- First run: the whole repo, {len(graph['nodes'])} functions and files. "
                   "The model chose what to read, so not every function is certain to be covered.")
    else:
        out.append(f"- Reviewed {len(done)} of {len(graph['nodes'])} functions and files.")
        out += [f"  - `{n}`: {'; '.join(asked[n])}" for n in sorted(done)]
        missed = sorted(asked.keys() - done)
        if missed:
            out.append("- Asked for but not confirmed, so due again next run: "
                       + ", ".join(f"`{n}`" for n in missed))
    out.append(f"- The call graph has {edges} edges. {unresolved} more calls could point into "
               "the repo, but not to one certain function.")
    if graph["skipped"]:
        out.append("- Files the graph could not read: "
                   + ", ".join(f"`{p}` ({why})" for p, why in graph["skipped"]))
    return "\n".join(out) + "\n"


def review(repo_path, reset=False, run_agent=None):
    """One incremental review. Returns (report, stats), like agent.run_agent."""
    run_agent = run_agent or agent.run_agent
    graph = build.build(repo_path)
    now = rerun.records(graph)
    path = rerun.state_path(repo_path)
    fingerprint = rerun.fingerprint(agent.MODEL, SYSTEM_PROMPT)
    state = None if reset else rerun.load(path, fingerprint)
    first = state is None
    if first:
        state = {"fingerprint": fingerprint, "records": {}, "findings": {}}
        asked, changed = dict.fromkeys(now, ["first run"]), []
        text, stats = run_agent(repo_path)
    else:
        asked = rerun.stale(now, state["records"])
        changed = set(rerun.edited(now, state["records"]))
        if asked:
            text, stats = run_agent(repo_path, request_for(repo_path, graph, asked))
        else:
            text = ("## Summary\nNothing changed since the last run, so nothing was sent to the "
                    "model.\n\n## Issues\nNo new ones.")
            stats = agent.new_stats()

    if usable(text, stats):
        done = set(asked) if first else rerun.confirmed(text, asked)
        state, carried = rerun.advance(state, graph, now, asked, done, text)
        rerun.save(path, state)
    else:
        # A cut-off or failed review says nothing about the code. Save nothing.
        done = set()
        _, carried = rerun.advance(state, graph, now, asked, done, "")

    stats["incremental"] = {"first_run": first, "functions": len(now), "asked": len(asked),
                            "confirmed": len(done), "carried_findings": len(carried),
                            "edges": len(graph["edges"]), "unresolved": len(graph["unresolved"])}
    return report(graph, text, asked, done, carried, changed, first), stats
