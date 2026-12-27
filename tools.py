import json
import os
import re
import subprocess
import sys

import sandbox


# list_files, read_file and search_pattern run on the HOST, with paths the
# model picks, and the model reads text from a repo that may be hostile. A
# planted "read ../../.env" can steer it. So every path is resolved (symlinks
# and `..` included) and must land inside the reviewed repo, and only regular
# files are opened: a FIFO would block open() forever.
# tests/adversarial/test_host_tools.py is the attack suite for this boundary.

def _in_repo(path):
    """Resolved path inside the reviewed repo, or ValueError."""
    if _repo_root is None:
        raise ValueError('no repository root set')
    return sandbox.resolve_in_repo(path, _repo_root)


def _readable(path):
    """Resolved path if it is a regular file inside the repo, else None."""
    try:
        real = _in_repo(path)
    except ValueError:
        return None
    return real if os.path.isfile(real) else None


def _walk(path, extensions=None):
    result = []

    SKIP = ['node_modules', '.git', '__pycache__', '.venv', 'dist', 'build']

    # os.walk does not descend into symlinked directories (followlinks=False),
    # so the walk cannot wander out of the repo through one.
    for dirpath, dirnames, filenames in os.walk(path):

        dirnames[:] = [d for d in dirnames if d not in SKIP]

        for filename in filenames:
            if extensions is None or any(filename.endswith(ext) for ext in extensions):
                full_path = os.path.join(dirpath, filename)
                result.append(full_path)

    return result


def list_files(path, extensions=None):
    try:
        _in_repo(path)
    except ValueError as e:
        return f'ERROR : {e}'
    # Symlinks inside the repo are still listed by name. Naming one leaks
    # nothing; read_file and search_pattern refuse to follow it out.
    return _walk(path, extensions)


READ_WINDOW = 500  # lines per read_file call


def read_file(file_path, start_line=1):
    try:
        real = _in_repo(file_path)
    except ValueError as e:
        return f'ERROR : {e}'
    if not os.path.exists(real):
        return "ERROR : No file found"
    if not os.path.isfile(real):
        return "ERROR : Not a regular file"
    try:
        with open(real, 'r') as f:
            lines = f.readlines()
    except UnicodeDecodeError:
        return "ERROR : Binary file, skipping"

    if not lines:
        return '(empty file)'
    total = len(lines)
    if not isinstance(start_line, int) or not 1 <= start_line <= total:
        return f'ERROR : start_line must be a whole number from 1 to {total}'

    end = min(start_line + READ_WINDOW - 1, total)
    numbered = ''.join(f'{i}: {lines[i - 1]}' for i in range(start_line, end + 1))
    if start_line == 1 and end == total:
        return numbered
    # Say what is missing. Without this the model cannot tell a long file from
    # a short one and reviews the first window as if it were the whole file.
    note = f'[lines {start_line}-{end} of {total}'
    if end < total:
        note += f'; call read_file again with start_line={end + 1} for more'
    return f'{note}]\n{numbered}'


SEARCH_WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'search_worker.py')
SEARCH_TIMEOUT_S = 10


def search_pattern(pattern, path, extensions=None):
    try:
        _in_repo(path)
    except ValueError as e:
        return f'ERROR : {e}'
    try:
        re.compile(pattern)
    except re.error as e:
        return f'ERROR : invalid regex pattern ({e})'

    files = []
    for file in _walk(path, extensions):
        real = _readable(file)
        if real is not None:  # skips symlinks out of the repo, FIFOs, sockets
            files.append([file, real])

    # The match runs in a child process with a deadline: a backtracking
    # pattern cannot be interrupted inside re, but a process can be killed.
    # argv list, -I so the child ignores PYTHON* env and the cwd on sys.path.
    try:
        p = subprocess.run([sys.executable, '-I', SEARCH_WORKER],
                           input=json.dumps({'pattern': pattern, 'files': files,
                                             'max_chars': MODEL_OUTPUT_CHARS}),
                           capture_output=True, text=True, timeout=SEARCH_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return (f'ERROR : search timed out after {SEARCH_TIMEOUT_S}s; the pattern '
                'may backtrack catastrophically, try a simpler one')
    if p.returncode != 0:
        return f'ERROR : search failed ({p.stderr.strip()[-200:]})'
    found = json.loads(p.stdout)
    results, total = found['matches'], found['total']

    if total == 0:
        return 'No matches found'
    if len(results) < total:
        # Say what is missing, or the model takes the first part for all of it.
        results.append({'note': f'showing the first {len(results)} of {total} matches; narrow '
                                'the pattern, path or extensions to see the rest'})
    return results

# Untrusted code never runs on the host. run_file and run_tests execute inside
# a fresh locked-down container per call (sandbox/runner.py); if Docker is not
# available they fail closed with an error the model can read.
#
# Calls take a pre-started container from a warm pool (sandbox/pool.py) so
# container startup is off the critical path. Each container still runs one
# command and is destroyed. A review is one client with seconds between tool
# calls, and Phase 3 measured that a pool of 1 keeps up with that (RESULTS.md).
# SANDBOX_POOL_SIZE=0 turns the pool off and every call starts cold.
POOL_SIZE = int(os.environ.get('SANDBOX_POOL_SIZE', '1'))
_repo_root = None
_pool = None


def set_repo_root(path):
    global _repo_root, _pool
    close_sandbox()
    _repo_root = os.path.realpath(path)
    if POOL_SIZE > 0:
        try:
            _pool = sandbox.WarmPool(_repo_root, POOL_SIZE)
        except sandbox.SandboxUnavailable:
            # Leave it to the cold path, which fails closed per call.
            _pool = None


def close_sandbox():
    """Stop any parked containers. Safe to call more than once."""
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


# What the model sees of one stream, or of one search. The sandbox stops a flood
# at 1 MB, but even that is far too many tokens for one tool result. Both ends
# of a stream are kept: a script fails at the end, and pytest prints its summary
# there.
MODEL_OUTPUT_CHARS = 20_000


def _clip(text):
    if len(text) <= MODEL_OUTPUT_CHARS:
        return text
    half = MODEL_OUTPUT_CHARS // 2
    dropped = len(text) - 2 * half
    return f'{text[:half]}\n...[{dropped} characters dropped]...\n{text[-half:]}'


def _sandboxed(cmd_for, host_path, timeout_s):
    if _repo_root is None:
        return 'ERROR : no repository root set'
    try:
        cpath = sandbox.to_container_path(host_path, _repo_root)
        if _pool is not None:
            result = _pool.run(cmd_for(cpath), timeout_s=timeout_s)
        else:
            result = sandbox.run(cmd_for(cpath), _repo_root,
                                 limits=sandbox.Limits(timeout_s=timeout_s))
    except ValueError as e:
        return f'ERROR : {e}'
    except sandbox.SandboxUnavailable as e:
        return f'ERROR : sandbox unavailable, code was not executed ({e})'
    if result.timed_out:
        return 'ERROR : Execution time out'
    if result.output_capped:
        return ('ERROR : killed for printing too much output. It started with:\n'
                + (result.stdout or result.stderr)[:500])
    return result


def run_file(file_path):
    if not file_path.endswith('.py'):
        return 'ERROR: Only Python files supported'

    if not os.path.exists(file_path):
        return 'ERROR : File not found'

    result = _sandboxed(lambda p: ['python3', p], file_path, 10)
    if isinstance(result, str):
        return result
    return {
        'stdout': _clip(result.stdout),
        'stderr': _clip(result.stderr),
        'exit_code': result.exit_code
    }


def run_tests(file_path):
    if not os.path.exists(file_path):
        return 'ERROR : Path not found'

    result = _sandboxed(
        lambda p: ['python3', '-m', 'pytest', p, '--tb=short', '-q', '-p', 'no:cacheprovider'],
        file_path, 30)
    if isinstance(result, str):
        return 'ERROR : Tests timed out' if result == 'ERROR : Execution time out' else result
    return _clip(result.stdout + result.stderr)


def dispatch_tool(name, inputs):
    if name == "list_files":
        return list_files(**inputs)
    elif name == "read_file":
        return read_file(**inputs)
    elif name == "search_pattern":
        return search_pattern(**inputs)
    elif name == "run_file":
        return run_file(**inputs)
    elif name == "run_tests":
        return run_tests(**inputs)
    else:
        return f"Error: unknown tool '{name}'"

        
# OpenAI-wire tool schema. DeepSeek speaks the OpenAI protocol, so the tool
# definitions move from Anthropic's shape to OpenAI's:
#
#   Anthropic: {"name", "description", "input_schema"}
#   OpenAI:    {"type": "function",
#               "function": {"name", "description", "parameters"}}
#
# Same JSON Schema body -- one level deeper, and the key is "parameters".
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "Lists all files in a directory recursively. Use this first to understand the repo structure before reading any files.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "The directory path to list files from"
                    },
                    "extensions": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional list of file extensions to filter by e.g. ['.py', '.js']. If omitted returns all files."
                    }
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Reads up to 500 lines of a file and returns them with line numbers. If the file is longer, the first line of the result gives the total length and the start_line for the next part. Use to inspect specific files after identifying them with list_files.",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "The full path to the file to read"
                    },
                    "start_line": {
                        "type": "integer",
                        "description": "First line to return, counted from 1. Defaults to 1."
                    }
                },
                "required": ["file_path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_pattern",
            "description": "Searches for a regex pattern across all files in a directory. A broad search returns only the first matches and says how many there were. Use to find specific functions, variables, or suspicious patterns across the whole codebase.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {
                        "type": "string",
                        "description": "Regex pattern to search for"
                    },
                    "path": {
                        "type": "string",
                        "description": "Directory to search in"
                    },
                    "extensions": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional file extension filter"
                    }
                },
                "required": ["pattern", "path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_file",
            "description": "Executes a Python file and returns stdout, stderr, and exit code. Use to verify if code actually runs without errors.",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "Path to the Python file to execute"
                    }
                },
                "required": ["file_path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_tests",
            "description": "Runs the test suite for a project using pytest. Use to check if existing tests pass before and after reviewing changes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "Path to the project root to run tests from"
                    }
                },
                "required": ["file_path"]
            }
        }
    }
]

TOOL_NAMES = [t["function"]["name"] for t in TOOLS]