# CLAUDE.md — Sandboxed Code Review Execution Platform

Read this fully before touching anything. It is the contract for this repo.

## What this project is becoming

It is currently an LLM prompt call wearing a CLI costume. There is a `--safe`
flag that "disables execution on untrusted repos," which is a euphemism for
"never solved the isolation problem."

The target: **a service that reviews arbitrary untrusted repositories inside
hardened per-job containers.** Containerization is load-bearing here — the
thing does not work without it. That is the whole point.

Target architecture, end state:

```
client → FastAPI (job submit) → Postgres job queue (SKIP LOCKED)
                                       ↓
                              N workers → warm container pool
                                       ↓
                          per-job container: no network, read-only rootfs,
                          non-root, dropped caps, memory/CPU/PID limits,
                          seccomp profile, hard timeout + forced kill
                                       ↓
                              results out as stdout JSON
```

## Phase roadmap

Work strictly in order. Do not start a phase before the previous one's
deliverable exists as a committed file.

| Phase | Goal | Deliverable |
|---|---|---|
| **0** | Baseline the current agent | `benchmarks/baseline.csv` + `RESULTS.md` entry |
| **1** | Containerize one review (badly) | Dockerfile, multi-stage, `.dockerignore`; image size before/after |
| **2** | Isolation + adversarial suite | `tests/adversarial/` fixtures, each with a containment assertion |
| **3** | Warm container pool | p50/p95/p99 cold vs warm at multiple pool sizes, plotted |
| **3b** | Function graph: rerun reviews only what changed and its callers | `graph/`, `evals/compare.py`, `RESULTS.md` entry |
| **4** | Postgres job queue + workers | at-least-once semantics, lease expiry, dead-letter, failure-injection tests |
| **5** | Compose + CI + deploy | `docker compose up` on a clean box; CI gates on the containment suite |

Phase 2 detail — implement one control at a time, test after each:
`--network=none`, read-only rootfs + tmpfs scratch, non-root user, dropped
capabilities, `--memory` / `--cpus` / `--pids-limit`, wall-clock timeout with
forced kill, seccomp (Docker default first, then tighten).

Adversarial fixtures and what each proves: fork bomb → PID limit; unbounded
allocation → memory cap + graceful OOM; outbound curl → network isolation;
write to `/etc` → read-only rootfs; infinite loop → timeout/kill path; fill
tmpfs → disk limit; read `/proc/self/environ` → **the API key does not leak
into the container**. That last one is the difference between a sandbox and
sandbox-flavored theater.

## Hard rules

1. **No invented numbers. Ever.** Every performance claim traces to a row in
   `benchmarks/*.csv`. If a number is not measured, it does not get written
   down, not in `RESULTS.md`, not in a commit message, not anywhere.
2. **Pin the model string.** Baseline and re-measurement must use the same
   model. Otherwise the "improvement" is a provider release, not this work.
3. **Pin fixture SHAs.** An unpinned fixture set is not a baseline.
4. **`RESULTS.md` is mandatory** and updated at the end of every phase:
   the measurement, the methodology, the caveats, the date, the commit SHA.
5. **Never `shell=True`.** argv lists only. This codebase will handle
   adversarial repo and file names.
6. **Secrets never enter the image or the job container.** The reviewed code
   must not be able to read the API key from env, filesystem, or `/proc`.
   Assume every reviewed repo is hostile, because eventually one is.
7. **Destroy-and-replace containers, never reuse.** A recycled container is
   not a clean container.
8. **No deletion without an inventory and explicit human sign-off.** See below.

## Repo layout (target)

```
benchmarks/     harness.py, adapter.py, fixtures.json, baseline.csv, README.md
reviewer/       the agent itself
graph/          function graph, stale-function check, cause and impact trace
sandbox/        container spawn, resource limits, kill path, warm pool
api/            FastAPI job submission
worker/         queue consumer
tests/
  adversarial/  malicious fixture repos + containment assertions
  unit/
docker/         Dockerfile(s), seccomp profiles, compose files
RESULTS.md      every measurement, with methodology
CLAUDE.md       this file
```

## Cleanup policy

The repo contains an older iteration of this project. It needs pruning, but:

- **Inventory first.** Produce a table of every file: path, size, last commit
  date, whether anything imports or references it, and a keep/cut/unsure call
  with a one-line reason.
- **Never delete on your own judgment.** Propose. Wait for approval.
- **Work on a branch**, never on `main`/`master`.
- **`git rm`, not `rm`** — history is the undo button, keep it usable.
- Anything `unsure` stays. The cost of keeping a dead file is zero. The cost
  of deleting a live one is an evening.
- Never touch: `.git/`, `.env`, anything gitignored, or any file containing
  credentials.

## Working style for this repo

- Small commits, one concept each. This repo is going on a resume; the history
  is part of the artifact.
- When a phase's measurement is disappointing, **write down the disappointing
  number**. "Warm pool saved 40ms, not the 400ms I expected, because Python
  interpreter boot dominates" is a better interview answer than a fabricated
  win, and it is the kind of thing that gets noticed.
- Explain the *mental model*, not the syntax, when introducing something new
  (layers, namespaces, cgroups, lease expiry). The point of this project is
  that its author can talk about it under questioning.
