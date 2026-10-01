# AI Code Review Agent

An LLM code-review agent whose execution tools run the reviewed repo's code
inside a hardened, throwaway container. The reviewed code cannot reach the
network, write outside a 64 MB tmpfs, escalate privileges, or read the API key.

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
pytest tests/unit            # no Docker needed
pytest tests/adversarial     # containment suite, needs Docker + the image
```

## Layout

- `agent.py`, `tools.py`, `prompts.py`, `main.py`: the agent loop and its tools
- `sandbox/runner.py`: container spawn, isolation flags, kill path
- `sandbox/pool.py`: warm pool of pre-started, single-use containers
- `docker/`: sandbox Dockerfile (plus the naive/slim variants used for size comparison)
- `tests/adversarial/`: one malicious fixture per control, with assertions
- `benchmarks/`: harness and measured CSVs. See `RESULTS.md` for every number.
