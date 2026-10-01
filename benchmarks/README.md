# Phase 0 — Baseline

The point of this directory: produce a committed `baseline.csv` measuring the
pre-container agent, so that later latency/memory claims have a *before*.

## Setup

```bash
pip install psutil
cp benchmarks/gitignore.snippet .gitignore   # or paste it in
# edit benchmarks/adapter.py  -> AGENT_ROOT, build_command, parse_stats
# edit benchmarks/fixtures.json -> replace every REPLACE_ME with a real SHA
python benchmarks/harness.py prepare
python benchmarks/harness.py run --repeats 3 --sleep 2
python benchmarks/harness.py summarize
```

`run` appends. Kill it halfway and the completed rows survive. Raw stdout for
every run lands in `_raw/<run_id>.stdout.txt` so a weird row can be traced back
to actual output instead of vibes.

## What gets measured

| Column | How |
|---|---|
| `wall_s` | `time.perf_counter()` around the subprocess |
| `cpu_user_s` / `cpu_sys_s` | delta of `resource.getrusage(RUSAGE_CHILDREN)` |
| `peak_rss_mb` | 25 ms polling of the process tree via `psutil` |
| `input/output_tokens`, `tool_calls` | parsed from the agent's own JSON output |
| `file_count`, `loc` | `git ls-files` on the fixture, for the size axis |

## Known limitations — say these out loud in an interview

1. **Peak RSS is an overestimate.** Summing RSS across a process tree
   double-counts shared pages. USS would be exact but costs ~10x to sample.
   A consistent overestimate is fine for before/after; the absolute number is not.
2. **Sampling misses sub-25ms spikes.** That's what sampling is.
3. **`ru_maxrss` is deliberately unused.** It's a running max across all reaped
   children, so a per-run delta of it is nonsense. Also it's KB on Linux and
   bytes on macOS. This is why the sampler exists.
4. **Wall-clock is dominated by API latency**, not by your code. Expect
   coefficient of variation of 0.1–0.3 across repeats from network and provider
   load alone. `summarize` flags any repo with cv > 0.25 — do not quote a
   number from a flagged repo.
5. **n=3 gives you a shaky p95.** It's a legitimate median. Say "median," not
   "p95," unless you ran ≥20.

## Comparability rules (the part people skip and then fabricate numbers)

The baseline is only worth anything if the "after" run is comparable. So:

- **Pin the model string.** If you baseline on one model and re-measure on a
  newer one in six weeks, your "40% faster" is the provider's work, not yours.
- **Pin the fixture SHAs.** A repo that gained 200 files isn't a fair rerun.
- **Same machine.** `baseline_meta.jsonl` records host, CPU count, RAM, and the
  agent's git SHA per session. Check it before comparing sessions.
- **Note if the agent repo was dirty.** The `agent_dirty` column tells you the
  measured code was never committed, i.e. unreproducible.
- **Warm up.** Discard the first run per repo if your agent has any cache; the
  harness records `repeat_index` so you can filter `repeat_index > 0` later.

## Cost

12 repos × 3 repeats × however many tokens your agent burns per review. Do the
arithmetic before launching, not after reading the bill. `--only` and
`--repeats 1` exist for exactly this. Run one repo first, look at
`total_tokens`, then multiply.

## Deliverable

`baseline.csv` and `baseline_meta.jsonl` committed. `_repos/` and `_raw/` are
not committed — they're gitignored. Then copy the `summarize` table into
`RESULTS.md` with the date and the methodology caveats above.

# Sandbox micro-benchmarks (Phases 2–3)

These need Docker and the sandbox image, but no API key. None of them calls
the model.

```bash
python benchmarks/sandbox_overhead.py      # cold per-call cost + kill path
python benchmarks/pool_latency.py 200      # cold vs warm pool, p50/p95/p99
python benchmarks/plot_pool.py             # table + pool_latency.png for the latest run
```

`pool_latency.py` measures one sandboxed `python3 -c pass` call: the time an
agent tool call waits for its sandbox, not the time the command spends doing
real work. Percentiles are nearest-rank. At n=200, p99 is the second-largest
sample, so treat it as a rough tail, not a precise one.
