# RESULTS

Every number here traces to a row in `benchmarks/*.csv`. Anything not
measured says so.

Environment for all entries below: macOS host (arm64), Docker Desktop 29.5.3,
containers run in Docker Desktop's Linux VM (kernel 6.12.76-linuxkit). Agent
model pinned in `agent.py`: `deepseek` / `deepseek-v4-flash`.

---

## Phase 0: Baseline (NOT YET MEASURED)

**Date:** 2026-10-01
**Status:** blocked. The harness ran all 12 fixtures × 3 repeats and every run
failed with `401 Authentication Fails` from the DeepSeek API: the key in
`.env` is invalid. No usable rows, so no `baseline.csv` is committed. The
failed output is kept locally in `benchmarks/_raw/` (gitignored).

**To finish it:** the baseline has to measure the agent *before* the sandbox,
which means commit `8413903` (the last commit where run_file/run_tests executed
on the host). With a valid key:

```bash
git worktree add ../acr-baseline 8413903
cd ../acr-baseline && cp ../AI_Code_Reviewer/.env . && ln -s ../AI_Code_Reviewer/benchmarks/_repos benchmarks/_repos
python benchmarks/harness.py run --repeats 3 --sleep 2
```

Then copy `baseline.csv` back and commit it. The harness records `agent_sha` per
row, so you can verify which code it measured.

---

## Phase 1: Containerize

**Date:** 2026-10-01 · **Measured at:** `33f3942` · **Data:** `benchmarks/image_size.csv`

**Methodology:** `benchmarks/image_size.py` builds three Dockerfiles, each
installing only `pytest==8.4.2`, and records `docker image inspect .Size`
(uncompressed content size reported by the local daemon).

| Variant | Dockerfile | Size |
|---|---|---|
| naive | `python:3.12`, single stage | 409.5 MB |
| slim-single | `python:3.12-slim`, single stage | 52.9 MB |
| multistage | `python:3.12-slim`, build stage → runtime stage | 47.6 MB |

**What this shows:** going from 409.5 MB to 47.6 MB is almost entirely the
base-image choice (409.5 → 52.9). The multi-stage build itself saved
**5.3 MB** (52.9 → 47.6), because a pure-Python dependency leaves little
build residue to discard. Multi-stage would matter more with compiled deps.

**Caveats:** sizes are from one daemon on arm64. Docker Desktop's
"disk usage" column reports larger numbers (it includes unpacked layers);
compare only within this CSV.

---

## Phase 2: Isolation + adversarial suite

**Date:** 2026-10-01 · **Code at:** `7bc469e` · **Overhead measured at:** `9a5c654`
· **Data:** `benchmarks/sandbox_overhead.csv`, `tests/adversarial/`

### Design

The agent loop (which holds the API key) stays on the trusted side. Only the
reviewed repo's code (`run_file`, `run_tests`) runs in the sandbox: one fresh
`--rm` container per call, never reused. Controls in `sandbox/runner.py`:
`--network=none`, `--read-only` rootfs, read-only repo bind mount, 64 MB
`noexec` tmpfs at `/tmp`, uid 10001, `--cap-drop=ALL`, `no-new-privileges`,
`--memory` = `--memory-swap` (no swap), `--cpus`, `--pids-limit`, Docker's
default seccomp profile, `--init`, and a wall-clock timeout that `docker kill`s
the container by name.

### Containment suite: 8 attacks, 8 contained

`pytest tests/adversarial` — all pass:

| Attack | Control it proves |
|---|---|
| fork bomb | `--pids-limit`: fork() returns EAGAIN below the limit |
| memory bomb | `--memory` with no swap: OOM-killed or MemoryError at or below the cap |
| outbound TCP by IP + HTTP by name | `--network=none` |
| write to `/etc`, `/usr/local/lib`, `/`, `/repo` | read-only rootfs + read-only repo mount |
| SIGTERM-ignoring infinite loop | timeout → `docker kill`; container verified gone |
| fill `/tmp` | tmpfs size cap → ENOSPC at or below 64 MB |
| read env, `/proc/self/environ`, every `/proc/*/environ` | API key (canary) never enters the container |
| privilege check + `setuid(0)` | uid 10001, CapEff/CapBnd = 0, NoNewPrivs=1, seccomp filter active |

Plus one test that runs the env-leak attack through `tools.run_file`, the
function the model actually calls, and checks that paths outside the repo are
refused.

**Verified that the tests can fail:** I removed one control at a time and
re-ran its test (`--network=none`, read-only rootfs + mount, `--pids-limit`,
`--cap-drop=ALL`, forwarding the key with `-e`, the kill call). Each removal
made its test fail. The memory and tmpfs caps were **not** mutation-tested.

### Overhead (cold, no pool)

`benchmarks/sandbox_overhead.py`, n=20 per kind:

| Kind | Median | Max |
|---|---|---|
| `python3 -c pass` on host | 0.013 s | 0.014 s |
| same in a fresh sandbox container | 0.177 s | 0.189 s |
| kill path (2 s timeout → container destroyed), n=5 | 2.135 s | 2.140 s |

So each sandboxed tool call adds about 0.16 s of container startup. That's
small next to an LLM round trip, but it's the number a warm pool (Phase 3)
would need to beat. With n=20 the tail estimate is shaky, so this table only
reports median and max, not p95.

### Caveats (say these out loud)

1. **Seccomp is Docker's default, not tightened.** The roadmap's "then
   tighten" step has not been done.
2. **Measured on Docker Desktop**, whose containers run in a Linux VM. On a real
   Linux host the controls are the same kernel features, but the overhead
   numbers would differ.
3. **Reviewed repos' dependencies are not installed in the sandbox.** Tests
   that import third-party packages fail with ImportError, which the agent
   sees as test output. That was also true on the host (the agent venv lacked
   them), but it limits what `run_tests` can tell the model.
4. **The whole reviewed repo is mounted.** If a reviewed repo contains its own
   `.env`, code in the sandbox can read *that* file. It cannot read this
   project's key, which is what the suite proves.
5. Fixture code is trusted only as far as its own test suite: a
   `test_*.py` in the reviewed repo runs with exactly the same limits as
   the attacks above.
