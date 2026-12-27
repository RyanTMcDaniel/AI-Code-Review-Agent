# AI Code Review Agent

An LLM code-review agent whose execution tools run the reviewed repo's code
inside a hardened, throwaway container. The reviewed code cannot reach the
network, write outside a 64 MB tmpfs, escalate privileges, or read the API key.

The tools that read the repo (`list_files`, `read_file`, `search_pattern`) run
on the host. They are confined to the reviewed repo, symlinks included, so a
prompt-injected model cannot use them to read files outside it. Model-supplied
regexes run in a child process that is killed after 10 s.

A sandboxed command is killed when it passes its time limit or prints more
than 1 MB to either output stream.

## Run

```bash
pip install -r requirements.txt
docker build -t code-reviewer-sandbox:latest docker/
echo 'DEEPSEEK_API_KEY=...' > .env
python main.py --repo /path/to/repo
```

`run_file` and `run_tests` refuse to execute anything if Docker is not
available. They never fall back to the host.

Each review keeps one sandbox container pre-started (a warm pool, see
`sandbox/pool.py`). Every container still runs a single command and is
destroyed. Set `SANDBOX_POOL_SIZE=0` to start every call cold.

## Test

```bash
pytest tests/unit                               # no Docker needed
pytest tests/adversarial/test_host_tools.py     # host-tool escape attacks, no Docker needed
pytest tests/adversarial                        # everything adversarial, needs Docker + the image
```

## Does it find real bugs?

`evals/shopkit` is a small package with ten bugs planted in it, and
`evals/planted_bugs.json` is the answer key. This reviews it three times and
grades the reviews (needs Docker and an API key, and spends API credit):

```bash
python evals/run.py --runs 3
```

## Layout

- `agent.py`, `tools.py`, `prompts.py`, `main.py`: the agent loop and its tools
- `sandbox/runner.py`: container spawn, isolation flags, kill path
- `sandbox/pool.py`: warm pool of pre-started, single-use containers
- `docker/`: sandbox Dockerfile (plus the naive/slim variants used for size comparison)
- `search_worker.py`: regex matching for `search_pattern`, run as a killable child process
- `tests/adversarial/`: one malicious fixture per control, with assertions;
  `test_host_tools.py` attacks the host-side tools the way a hijacked model would
- `evals/`: planted-bug eval: the target package, answer key, runner and grader
- `benchmarks/`: harness and measured CSVs. See `RESULTS.md` for every number.
