"""From a finding to its likely cause, and to what else it touches.

Two different questions, answered in different directions:

Cause.  Bad arguments come from callers and bad return values come from callees,
        so the search goes both ways along the edges. It looks for code that
        changed since the last review, nearest first. Working code that broke
        was broken by some change.
Impact. Only callers can be hurt by a function's results, so this goes up only.

This is a rule, not a model. It cannot argue for a wrong answer, but it knows
nothing about what the code does: it ranks suspects by distance. It is blind to
functions that share a global or a cache without calling each other.
"""

from collections import deque

from graph.build import is_test

CAUSE_DEPTH = 3


def walk(start, neighbours, depth):
    """Breadth first: [(node, [start, ..., node])], nearest first."""
    out, queue, seen = [], deque([[start]]), {start}
    while queue:
        path = queue.popleft()
        out.append((path[-1], path))
        if len(path) <= depth:
            for n in sorted(neighbours.get(path[-1], ())):
                if n not in seen:
                    seen.add(n)
                    queue.append([*path, n])
    return out


def links(graph, up=True, down=False, possible=True):
    out = {}
    for caller, callee in graph["edges"] + (graph["possible"] if possible else []):
        if is_test(caller.split("::")[0]):
            continue
        if up:
            out.setdefault(callee, set()).add(caller)
        if down:
            out.setdefault(caller, set()).add(callee)
    return out


def suspects(graph, node, changed):
    """[(changed function, path from node to it)], nearest first."""
    both = links(graph, up=True, down=True)
    return [(n, path) for n, path in walk(node, both, CAUSE_DEPTH) if n in changed]


def impact(graph, node):
    """[(function, path)] for everything that calls node, directly or not."""
    up = links(graph, possible=False)
    return walk(node, up, len(graph["nodes"]))[1:]


def picture(graph, node, cause):
    """The finding's neighbourhood as a Mermaid diagram, which GitHub draws."""
    around = {node, cause}
    edges = [e for e in graph["edges"] if around & set(e) and not is_test(e[0].split("::")[0])]
    maybe = [e for e in graph["possible"] if set(e) == around]
    names = sorted(around | {n for e in edges + maybe for n in e})
    ids = {n: f"n{i}" for i, n in enumerate(names)}
    label = {n: n.replace('"', "'").replace("<", "").replace(">", "") for n in names}
    lines = ["```mermaid", "flowchart TD"]
    lines += [f'  {ids[n]}["{label[n]}"]' for n in names]
    lines += [f"  {ids[a]} --> {ids[b]}" for a, b in edges]
    lines += [f"  {ids[a]} -.->|maybe| {ids[b]}" for a, b in maybe]
    lines += [f"  style {ids[cause]} stroke-width:4px", "```"]
    return "\n".join(lines)
