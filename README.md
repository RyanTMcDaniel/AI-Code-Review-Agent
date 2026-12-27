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

If the model returns nothing, or its answer is cut off, the command exits with
code 1 and the report says at the top that it is not a finished review.

### Review only what changed

```bash
python main.py --repo /path/to/repo --incremental
```

The first run reviews everything and saves the result. Later runs map the repo
into a graph (functions are nodes, calls are edges) and review only functions
that changed and the functions that call them. Earlier findings on other code
are carried over and labelled. Each new bug comes with the change that probably
caused it and the functions that depend on it. `--reset` reviews everything
again, which is worth doing now and then: a bug missed once stays missed until
its code changes. Python only. [How it works](graph/README.md).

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

`evals/compare.py` asks a harder question: ten edits to `evals/depot`, most of
which break a function they do not touch. It compares a full review, the edited
functions alone, a text search for callers, and the graph.

```bash
python evals/compare.py --scopes    # which functions each one looks at, free
python evals/compare.py --runs 1    # the reviews themselves, spends API credit
python evals/compare.py --set click --runs 1    # ten edits to click, 580 functions
```

## Layout

- `agent.py`, `tools.py`, `prompts.py`, `main.py`: the agent loop and its tools
- `sandbox/runner.py`: container spawn, isolation flags, kill path
- `sandbox/pool.py`: warm pool of pre-started, single-use containers
- `incremental.py`, `graph/`: the function graph and reviews of only what changed
- `docker/`: sandbox Dockerfile (plus the naive/slim variants used for size comparison)
- `search_worker.py`: regex matching for `search_pattern`, run as a killable child process
- `tests/adversarial/`: one malicious fixture per control, with assertions;
  `test_host_tools.py` attacks the host-side tools the way a hijacked model would
- `evals/`: planted-bug eval (`shopkit`, `run.py`, `grade.py`) and the edit
  comparison (`depot`, `changes_*.json`, `compare.py`)
- `benchmarks/`: harness and measured CSVs. See `RESULTS.md` for every number.
