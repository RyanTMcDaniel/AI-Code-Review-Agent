"""Turn Python source into functions (nodes) and calls (edges).

Runs as its own process, like search_worker.py: the source may be hostile, and
a parser stuck or crashed on it can only be contained by killing the process.
It parses and never imports or runs the code. Stdlib only, for `python -I`.

stdin:  {"files": [[path_in_repo, real_path], ...]}
stdout: {"nodes": {id: {file, name, start, end, hash}},
         "edges": [[caller, callee], ...],
         "unresolved": [[caller, called_name, line], ...],
         "external": count, "skipped": [[path_in_repo, why], ...]}

A node id is "orders.py::place_order" or "stock.py::Stock.take". Each file also
has "orders.py::<module>" for the code outside its functions. A function defined
inside another one counts as part of the outer one.

An edge is only drawn when the target is known. A call that might point into
the repo, but could not be pinned to one function, goes in "unresolved".
"""

import ast
import builtins
import hashlib
import json
import posixpath
import sys

FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
MODULE = "<module>"
EXTERNAL = object()    # points outside the repo, or at a class with no __init__ of its own
UNRESOLVED = object()  # might point into the repo, but at what is unknown


def digest(nodes):
    """Hash of the code itself. Comments, blank lines and layout do not count."""
    return hashlib.sha256("\n".join(ast.dump(n) for n in nodes).encode()).hexdigest()[:16]


class File:
    """One parsed file: what it defines and what it imports."""

    def __init__(self, path, source):
        self.path = path
        self.functions = {}  # "place_order" or "Stock.take" -> ast node
        self.classes = {}    # "Stock" -> ast node
        self.imports = {}    # local name -> (level, module, name or None)
        self.loose = []      # statements outside every function
        self.line_count = source.count("\n") + 1
        self._collect(ast.parse(source).body, "")

    def _collect(self, body, prefix):
        for node in body:
            if isinstance(node, FUNCTION):
                # The last definition wins, as it does when Python runs the file.
                self.functions[prefix + node.name] = node
            elif isinstance(node, ast.ClassDef):
                self.classes[prefix + node.name] = node
                self.loose += node.bases + node.decorator_list
                self._collect(node.body, prefix + node.name + ".")
            elif isinstance(node, (ast.If, ast.Try, ast.With)):
                # Definitions under `if TYPE_CHECKING:` or `try:` still count.
                for part in ("body", "orelse", "finalbody"):
                    self._collect(getattr(node, part, []), prefix)
                for handler in getattr(node, "handlers", []):
                    self._collect(handler.body, prefix)
                self.loose += [n for n in (getattr(node, "test", None),) if n]
                self.loose += [i.context_expr for i in getattr(node, "items", [])]
            else:
                self.loose.append(node)
                self.imports.update(imports_in([node]))


def imports_in(nodes):
    found = {}
    for top in nodes:
        for node in ast.walk(top):
            if isinstance(node, ast.Import):
                for a in node.names:
                    # `import a.b` binds a. `import a.b as x` binds a.b.
                    found[a.asname or a.name.split(".")[0]] = (
                        0, a.name if a.asname else a.name.split(".")[0], None)
            elif isinstance(node, ast.ImportFrom):
                for a in node.names:
                    found[a.asname or a.name] = (node.level, node.module or "", a.name)
    return found


class Resolver:
    """Answers one question: which function in this repo does this call run?"""

    def __init__(self, files):
        self.files = files  # path -> File
        self.folders = {p[:i] for p in files for i, c in enumerate(p) if c == "/"}
        self.packages = {posixpath.dirname(p) for p in files if p.endswith("__init__.py")}
        self.method_names = {name.rsplit(".", 1)[1] for f in files.values()
                             for name in f.functions if "." in name}

    # --- finding things by name -------------------------------------------

    def module(self, importer, level, dotted):
        """The path of an imported module, or None if it is not in the repo.

        The path ends in .py, unless the module is a folder with no __init__.py.
        """
        folder = posixpath.dirname(importer)
        if level:
            for _ in range(level - 1):
                folder = posixpath.dirname(folder)
            roots = [folder]
        else:
            # Python looks in the folders on sys.path. Those are guessed as the
            # folders above the importing file that are not packages, the repo
            # root, and src/.
            roots = []
            while folder:
                if folder not in self.packages:
                    roots.append(folder)
                folder = posixpath.dirname(folder)
            roots += ["", "src"]
        for root in roots:
            base = posixpath.join(root, *dotted.split(".")) if dotted else root
            for path in (base + ".py", posixpath.join(base, "__init__.py")):
                if path in self.files:
                    return path
            if dotted and base in self.folders:
                return base
        return None

    def lookup(self, path, name, extra=None, seen=()):
        """What a name means at the top level of a file.

        ("function", path, name), ("class", path, name), ("module", path),
        EXTERNAL or UNRESOLVED. `extra` holds imports made inside a function.
        """
        if path not in self.files:  # a folder with no __init__.py
            inside = posixpath.join(path, name)
            for found in (inside + ".py", posixpath.join(inside, "__init__.py"), inside):
                if found in self.files or found in self.folders:
                    return ("module", found)
            return UNRESOLVED
        f = self.files[path]
        if name in (extra or {}):
            level, module, item = extra[name]
        elif name in f.functions:
            return ("function", path, name)
        elif name in f.classes:
            return ("class", path, name)
        elif name in f.imports:
            level, module, item = f.imports[name]
        else:
            return EXTERNAL if hasattr(builtins, name) else UNRESOLVED

        target = self.module(path, level, module)
        if item is None:
            return ("module", target) if target else EXTERNAL
        # `from package import module` names a file, not something in __init__.
        submodule = self.module(path, level, f"{module}.{item}" if module else item)
        if target and (target, item) not in seen:
            # Follows re-exports: __init__.py importing it from somewhere else.
            found = self.lookup(target, item, seen=(*seen, (target, item)))
            if found is not UNRESOLVED:
                return found
        if submodule:
            return ("module", submodule)
        return UNRESOLVED if target or level else EXTERNAL

    def method(self, path, class_name, name, seen=()):
        """A method on a class or on the classes it inherits from."""
        if (path, class_name) in seen:
            return UNRESOLVED
        f = self.files[path]
        if f"{class_name}.{name}" in f.functions:
            return ("function", path, f"{class_name}.{name}")
        return self.inherited(path, class_name, name, (*seen, (path, class_name)))

    def inherited(self, path, class_name, name, seen=()):
        outside = False
        for base in self.files[path].classes[class_name].bases:
            found = self.expression(path, base)
            if isinstance(found, tuple) and found[0] == "class":
                result = self.method(found[1], found[2], name, seen)
                if isinstance(result, tuple):
                    return result
                outside = outside or result is EXTERNAL
            else:
                outside = outside or found is EXTERNAL
        # Not in any base we can read. If one base is a library class, the
        # method is most likely there.
        return EXTERNAL if outside else UNRESOLVED

    def expression(self, path, node, extra=None):
        """What a dotted name such as `orders`, `Stock` or `pkg.orders` means."""
        if isinstance(node, ast.Name):
            return self.lookup(path, node.id, extra)
        if isinstance(node, ast.Attribute):
            owner = self.expression(path, node.value, extra)
            return self.member(owner, node.attr)
        return UNRESOLVED

    def member(self, owner, name):
        if owner is EXTERNAL or owner is UNRESOLVED:
            return owner
        if owner[0] == "module":
            found = self.lookup(owner[1], name)
            if found is UNRESOLVED and owner[1].endswith("__init__.py"):
                path = self.module(owner[1], 1, name)
                return ("module", path) if path else UNRESOLVED
            return found
        if owner[0] == "class":
            return self.method(owner[1], owner[2], name)
        return UNRESOLVED

    # --- resolving one call -----------------------------------------------

    def call(self, scope, node):
        """The id of the function this call runs, or EXTERNAL, or UNRESOLVED."""
        func = node.func
        if isinstance(func, ast.Name):
            # Rule 1: a plain name. A local variable hides anything global.
            if func.id in scope.local_names:
                found = scope.inner(func.id)
            else:
                found = self.lookup(scope.path, func.id, scope.imports)
        elif isinstance(func, ast.Attribute):
            found = self.attribute_call(scope, func)
        else:
            found = UNRESOLVED  # handlers[key](), make()()
        return self.runnable(found)

    def attribute_call(self, scope, func):
        owner, name = func.value, func.attr
        found = UNRESOLVED
        if isinstance(owner, ast.Name) and scope.class_name and owner.id == scope.self_name:
            # Rule 2: self.method(), on this class or one it inherits from.
            found = self.method(scope.path, scope.class_name, name)
        elif (isinstance(owner, ast.Call) and isinstance(owner.func, ast.Name)
              and owner.func.id == "super" and scope.class_name):
            # Rule 3: super().method(), on the classes it inherits from only.
            return self.inherited(scope.path, scope.class_name, name)
        elif isinstance(owner, ast.Name) and owner.id in scope.local_names:
            # Rule 4: a local variable whose class the code states outright.
            stated = scope.stated_class(owner.id)
            if stated is not None:
                kind = self.expression(scope.path, stated, scope.imports)
                if isinstance(kind, tuple) and kind[0] == "class":
                    found = self.member(kind, name)
        elif isinstance(owner, (ast.Constant, ast.JoinedStr, ast.List, ast.Dict)):
            found = EXTERNAL  # ", ".join() and the like: a built-in type
        else:
            # Rule 5: module.function() or Class.method().
            found = self.expression(scope.path, func, scope.imports)
        if found is UNRESOLVED and name not in self.method_names:
            # Nothing in the repo has a method of this name, so whatever the
            # object is, the call cannot land here.
            return EXTERNAL
        return found

    def runnable(self, found):
        if not isinstance(found, tuple):
            return found
        if found[0] == "class":
            found = self.method(found[1], found[2], "__init__")
            if not isinstance(found, tuple):
                return EXTERNAL
        if found[0] == "module":
            return UNRESOLVED
        return f"{found[1]}::{found[2]}"


class Scope:
    """The names one function (or a file's loose code) can see for itself."""

    def __init__(self, path, name="", node=None):
        self.path = path
        self.imports = imports_in([node]) if node else {}
        self.class_name = name.rpartition(".")[0]
        self.self_name = None
        self.local_names = set()
        self.classes = {}      # variable -> every class expression given to it
        self.inner_names = set()
        if node is None:
            return
        args = node.args
        every = args.posonlyargs + args.args + args.kwonlyargs + [
            a for a in (args.vararg, args.kwarg) if a]
        static = any(isinstance(d, ast.Name) and d.id == "staticmethod"
                     for d in node.decorator_list)
        if self.class_name and every and not static:
            self.self_name = every[0].arg
        for a in every:
            self.local_names.add(a.arg)
            self.classes.setdefault(a.arg, []).append(
                a.annotation if a not in (args.vararg, args.kwarg) else None)
        shared = set()
        for n in ast.walk(node):
            if isinstance(n, ast.Global):
                shared.update(n.names)
            elif isinstance(n, FUNCTION + (ast.ClassDef,)) and n is not node:
                self.inner_names.add(n.name)
            elif isinstance(n, ast.arg):
                self.local_names.add(n.arg)
                if n not in every:
                    self.classes.setdefault(n.arg, []).append(None)
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                self.local_names.add(n.id)
                self.classes.setdefault(n.id, [])
            elif isinstance(n, ast.ExceptHandler) and n.name:
                self.local_names.add(n.name)
        # `warehouse = Stock(...)` states a class. Any other binding of the same
        # name (a loop, a second assignment) means the class is not certain.
        stores = {}
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                stores[n.id] = stores.get(n.id, 0) + 1
        for n in ast.walk(node):
            if (isinstance(n, ast.Assign) and len(n.targets) == 1
                    and isinstance(n.targets[0], ast.Name)
                    and isinstance(n.value, ast.Call)):
                self.classes[n.targets[0].id].append(n.value.func)
                stores[n.targets[0].id] -= 1
        for name, others in stores.items():
            self.classes[name] += [None] * others
        self.local_names |= self.inner_names
        self.local_names -= shared

    def inner(self, name):
        """A call to a local name: to an inner function, or to who knows what."""
        return EXTERNAL if name in self.inner_names else UNRESOLVED

    def stated_class(self, name):
        """The class expression, if exactly one is given for this variable."""
        given = self.classes.get(name, [])
        if len(given) != 1 or given[0] is None:
            return None
        if isinstance(given[0], ast.Constant) and isinstance(given[0].value, str):
            try:
                return ast.parse(given[0].value, mode="eval").body  # "Stock" in quotes
            except SyntaxError:
                return None
        return given[0]


def build(files):
    resolver = Resolver(files)
    nodes, edges, unresolved, external = {}, set(), [], 0
    for path, f in sorted(files.items()):
        parts = [(name, Scope(path, name, node), [node]) for name, node in f.functions.items()]
        parts.append((MODULE, Scope(path), f.loose))
        for name, scope, code in parts:
            caller = f"{path}::{name}"
            start, end = 1, f.line_count
            if name != MODULE:
                node = code[0]
                start = min([node.lineno] + [d.lineno for d in node.decorator_list])
                end = node.end_lineno
            nodes[caller] = {"file": path, "name": name, "start": start, "end": end,
                             "hash": digest(code)}
            for top in code:
                for call in (n for n in ast.walk(top) if isinstance(n, ast.Call)):
                    target = resolver.call(scope, call)
                    if target is EXTERNAL:
                        external += 1
                    elif target is UNRESOLVED:
                        func = call.func
                        called = getattr(func, "attr", None) or getattr(func, "id", None) or "?"
                        unresolved.append([caller, called, call.lineno])
                    elif target != caller:
                        edges.add((caller, target))
    return {"nodes": nodes, "edges": sorted(edges), "unresolved": sorted(unresolved),
            "external": external}


def main():
    files, skipped = {}, []
    for path, real in json.load(sys.stdin)["files"]:
        try:
            with open(real, encoding="utf-8") as f:
                files[path] = File(path, f.read())
        except (OSError, SyntaxError, ValueError, RecursionError, MemoryError) as e:
            skipped.append([path, type(e).__name__])
    json.dump({**build(files), "skipped": skipped}, sys.stdout)


if __name__ == "__main__":
    main()
