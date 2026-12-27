# The function graph

Functions are nodes and calls are edges. A rerun reviews the functions that
changed and the ones that call them.

## Which function does a call run? (`parse.py`)

The parser reads the code and never runs it. For each call it tries, in order:

| Rule | Code | Points to |
|---|---|---|
| 1. A plain name | `total(lines)` | A function in this file, or the one imported under that name, renamed or re-exported included. If a local variable has that name, unknown. |
| 2. `self.method()` | `self.take()` | The method on this class, or on the classes it inherits from |
| 3. `super().method()` | `super().take()` | The method on the classes it inherits from |
| 4. A variable whose class is stated | `x: Stock` or `x = Stock()`, then `x.take()` | `Stock.take`, but only if `x` is set exactly once |
| 5. A module or class | `pricing.total()`, `Stock.take(x)` | That function |

Every call ends up as one of three things:

- **Edge**: the target is known.
- **External**: it cannot land in this repo, such as `len(x)`, or `x.strip()` when no class here has a `strip`.
- **Unresolved**: it might land in this repo, but not provably on one function. `warehouse.take()` with no type is the usual case.

An unresolved call is never drawn as an edge. It is still used: when `Stock.take`
changes, every unresolved `.take()` call is a *possible* caller and gets rechecked.
The cost of being wrong there is one extra function to read.

## When is a saved result out of date? (`rerun.py`)

Each function is saved with the hash of its own code and the hash of every
function it calls. If either differs, it is reviewed again. So an edit reaches
its callers although their own code is the same.

- The hash ignores comments and layout, but not docstrings.
- Another model, prompt, parser or Python version discards everything saved.
- Only functions the model lists as checked are saved. The rest stay due.
- A failed or cut-off review saves nothing.
- Results are stored outside the reviewed repo, in `~/.cache/ai-code-reviewer`.
  Otherwise a hostile repo could ship a file saying all its code is clean.

## Where does a bug come from? (`trace.py`)

- **Cause**: search both up and down the edges for code that changed, nearest first. Bad arguments come from callers, bad return values from callees.
- **Impact**: go up only, through callers and their callers.

This ranks suspects by distance. It does not understand the code.

## Known limits

- One call away only. If `f` calls `g` calls `h`, an edit to `h` rechecks `g` and not `f`. The `oldest-first` edit in `evals/changes_depot.json` is missed for this reason.
- No edges for shared state. Two functions that use the same global or cache are not connected, and changing a constant does not recheck the functions that use it.
- Calls made by building a name at run time, such as `getattr(self, "visit_" + kind)()`, are invisible.
- `self.method()` points at the class it is written in. A subclass may override it.
- "Checked" is the model's own word.
