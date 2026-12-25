# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2D.2 static gate (helper of `test_invoke_result_use.py`; plain CPython, AST only).

In scheduled mode `invoke` returns a pending `Receipt` for every routed command, so GUI code must not read its
return value at once: what reads the result belongs in `then=`, or behind `commands.when_done(value, fn)` /
`commands.pending(value)`. This finds every call in `Gui/*.py` of `invoke`, or of a wrapper that hands its value on,
whose value is read any other way.

Resolution is per file. `invoke` is the facade entry point; a *getter* is a function that returns the name `invoke`
(`_invoke()(...)` is then an invoke call); a *wrapper* is a top-level function or method whose `return` hands on such
a call's value (found to a fixpoint across files, through `from X import name`), unless its name is generic (an
`Activated`, a panel `apply`/`run`: those values go to FoamCAD or to `options_host`, which accept a Receipt).

A call is safe when it passes `then=`; when it is a dry run (`mode=` other than EXECUTE); when its command id is a
literal that runs at once (measured instant in `Resources/instant-ops.json`, or pinned: `history.FACADE_LEVEL`,
`scheduler.CHANGESET_GAPS`); when its value is dropped (a statement), returned, compared with None, or only reaches
`when_done` / `pending` / `.add_done_callback`; or when it is assigned to a name that is only used that way or is
read only after an `if pending(name): ... return` guard.

BUG-2421 (the RCPT audit's blind spots) widened it:

* a *callable parameter*: a function parameter that some call binds to `invoke`, a wrapper, a lambda calling one
  (its command id is carried over) or `partial(...)` of one; its calls inside the function are facade calls;
* `value is not None` is a read (success test on a pending Receipt); `value is None` stays safe (no document);
* a `then=` call whose value is still read is flagged (it was skipped);
* a curried call, `run(invoke)(values)`, is a facade call with command `<curried>`;
* `Test/*_gui_check.py` and `Test/*_evidence.py` are scanned too, with `resolve`, `_settled` and `finished`
  counting as settling;
* a site that is safe only because its command is measured instant (`instant-ops.json`) is reported with
  `"instant": True` rather than skipped, so the caller of `scan` can hold that dependence to a list.
"""
from __future__ import annotations

import ast
import json
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUI = ROOT / "Gui"

GENERIC = {"Activated", "apply", "run", "commit", "activate", "_activate", "remove", "call", "place", "edit_apply",
           "preview", "check", "done", "accept", "execute", "__call__", "_dispatch", "proceed", "invoke", "_panel",
           "_trigger_current_action", "_trigger_menu_action", "_ribbon_run", "invoke_then"}
SETTLING = {"resolve", "_settled", "finished"}  # Test helpers that settle a Receipt (job_wait, commit_model_live_check)
SAFE_CALLS = {"when_done", "pending", "is_receipt", "add_done_callback", "receipt_result",
              "refusal"} | SETTLING  # refusal (commands_assembly): the words of receipt_result
#: A Receipt's own attributes (foamcad/sched/tasks.py): reading them never needs the result.
RECEIPT_OWN = {"add_done_callback", "done", "state", "task_id", "cancel", "wait", "outcome", "detail", "elapsed"}
FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
TEST = ROOT / "Test"


def default_paths() -> list:
    return sorted(GUI.glob("*.py")) + sorted(TEST.glob("*_gui_check.py")) + sorted(TEST.glob("*_evidence.py"))


def instant_ops() -> set:
    """Commands measured instant (`Resources/instant-ops.json`): settled today, routed if re-measured slower."""
    data = json.loads((ROOT / "Resources" / "instant-ops.json").read_text(encoding="utf-8"))
    return {k for k, v in data["ops"].items() if v.get("instant")}


def pinned_ops() -> set:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from foamcad.facade import history  # noqa: PLC0415
    from foamcad.sched import scheduler  # noqa: PLC0415
    return set(history.FACADE_LEVEL) | set(scheduler.CHANGESET_GAPS)


def quick_ops() -> set:
    return instant_ops() | pinned_ops()


def _name(func):
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None


def command_id(call, parents=None):
    """The literal command id; `self.operation_id` resolves to the enclosing class's `operation_id = "..."`."""
    if call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
        return call.args[0].value
    for kw in call.keywords:
        if kw.arg in ("command_id", "operation_id") and isinstance(kw.value, ast.Constant):
            return kw.value.value
    first = call.args[0] if call.args else None
    if parents is not None and isinstance(first, ast.Attribute) and first.attr == "operation_id" \
            and isinstance(first.value, ast.Name) and first.value.id == "self":
        node = parents.get(call)
        while node is not None and not isinstance(node, ast.ClassDef):
            node = parents.get(node)
        for stmt in getattr(node, "body", ()):
            if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant) and any(
                    isinstance(t, ast.Name) and t.id == "operation_id" for t in stmt.targets):
                return stmt.value.value
    return "<computed>"


def _then(call):
    return any(kw.arg == "then" and not (isinstance(kw.value, ast.Constant) and kw.value.value is None)
               for kw in call.keywords)


def _dry(call):
    return any(kw.arg == "mode" and not (isinstance(kw.value, ast.Attribute) and kw.value.attr == "EXECUTE")
               for kw in call.keywords)


def _then_or_dry(call):
    return _then(call) or _dry(call)


def _parents(tree):
    out = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            out[child] = node
    return out


def _scope(parents, node):
    """(innermost enclosing def or lambda, whether that def is itself nested in a function)."""
    p = parents.get(node)
    while p is not None and not isinstance(p, FUNCS):
        p = parents.get(p)
    if p is None:
        return None, False
    q = parents.get(p)
    while q is not None and not isinstance(q, FUNCS):
        q = parents.get(q)
    return p, q is not None


class File:
    def __init__(self, path):
        self.path = path
        with warnings.catch_warnings():  # an invalid escape in a scanned check is not this gate's finding
            warnings.simplefilter("ignore", SyntaxWarning)
            self.tree = ast.parse(path.read_text(encoding="utf-8"))
        nodes, stack, self.parents = [self.tree], [self.tree], {}  # one walk: hundreds of files (BUG-2421: Test/)
        while stack:
            node = stack.pop()
            for child in ast.iter_child_nodes(node):
                self.parents[child] = node
                nodes.append(child)
                stack.append(child)
        self.call_nodes = [n for n in nodes if isinstance(n, ast.Call)]
        self.func_defs = [n for n in nodes if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        self.imports = {}                 # local name -> (module basename, name)
        self.getters, self.defined = set(), set()
        for node in nodes:
            if isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    self.imports[alias.asname or alias.name] = (node.module.split(".")[-1], alias.name)
            elif isinstance(node, ast.FunctionDef):
                self.defined.add(node.name)
            elif isinstance(node, ast.Return) and isinstance(node.value, ast.Name) and node.value.id == "invoke":
                p = self.parents.get(node)  # every enclosing def returns the name `invoke` (as before)
                while p is not None:
                    if isinstance(p, ast.FunctionDef):
                        self.getters.add(p.name)
                    p = self.parents.get(p)

    def _ref(self, func, wrappers, bound):
        """The name through which the callee expression `func` reaches the facade, or None."""
        if isinstance(func, ast.Call):
            return "invoke" if not func.args and _name(func.func) in self.getters else None
        name = _name(func)
        if name is None or name in self.getters:
            return None
        mine = wrappers.get(self.path.stem, set())
        if name == "invoke":
            return name
        if isinstance(func, ast.Name) and name in mine:
            return name
        if isinstance(func, ast.Name) and name in self.imports and name not in self.defined:
            module, real = self.imports[name]
            if real in wrappers.get(module, set()):
                return name
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "self" \
                and name in mine:
            return name
        if isinstance(func, ast.Name) and bound and self.bound_command(func, name, bound) is not None:
            return name
        return None

    def via(self, node, wrappers, bound=None):
        """The name through which the call `node` reaches the facade, or None (`<curried>`: `run(invoke)(...)`)."""
        func = node.func
        if isinstance(func, ast.Call) and not (not func.args and _name(func.func) in self.getters):
            inner = [*func.args, *(k.value for k in func.keywords)]
            return "<curried>" if any(self.callable_ref(a, wrappers, bound) for a in inner) else None
        return self._ref(func, wrappers, bound)

    def callable_ref(self, node, wrappers, bound=None):
        """When `node` is a facade callable (invoke, a wrapper, a lambda calling one, partial of one, a bound
        parameter): the command it runs (`<computed>` when not a literal); else None."""
        if isinstance(node, ast.Lambda):
            body = node.body
            if isinstance(body, ast.Call) and not _dry(body) and self.via(body, wrappers, bound):
                return command_id(body, self.parents)
            return None
        if isinstance(node, ast.Call) and _name(node.func) == "partial" and node.args:
            return self.callable_ref(node.args[0], wrappers, bound)
        if isinstance(node, ast.Call) and not (not node.args and _name(node.func) in self.getters):
            return None
        name = self._ref(node, wrappers, bound)
        if name is None:
            return None
        if isinstance(node, ast.Name) and bound:
            return self.bound_command(node, name, bound) or "<computed>"
        return "<computed>"

    def bound_command(self, node, name, bound):
        """The command bound to parameter `name` of the innermost enclosing def that has it, or None."""
        p = self.parents.get(node)
        while p is not None:
            if isinstance(p, FUNCS) and name in _params(p):
                return bound.get(p, {}).get(name)
            p = self.parents.get(p)
        return None

    def command(self, call, via, bound):
        if via == "<curried>":
            return via
        if bound and isinstance(call.func, ast.Name) and via == call.func.id:
            bound_cmd = self.bound_command(call, via, bound)
            if bound_cmd is not None:
                return bound_cmd
        return command_id(call, self.parents)

    def calls(self, wrappers, bound=None):
        """Every call of the facade or of a wrapper in this file: (call node, wrapper name)."""
        for node in self.call_nodes:
            if isinstance(node, ast.Call):
                via = self.via(node, wrappers, bound)
                if via is not None:
                    yield node, via


def _params(func):
    a = func.args
    return [x.arg for x in a.posonlyargs + a.args + a.kwonlyargs]


def _bind(files, wrappers):
    """Callable parameters: {def node: {parameter: command}} for every parameter some call binds to a facade
    callable (same file, `self.method`, or `from X import name`), to a fixpoint (a bound parameter passed on)."""
    defs: dict = {}
    for f in files:
        for d in f.func_defs:
            defs.setdefault((f.path.stem, d.name), []).append(d)
    bound: dict = {}
    while True:
        grown = False
        for f in files:
            for call in f.call_nodes:
                func, name = call.func, _name(call.func)
                if isinstance(func, ast.Name) and name in f.defined:
                    key = (f.path.stem, name)
                elif isinstance(func, ast.Name) and name in f.imports:
                    key = f.imports[name]
                elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "self":
                    key = (f.path.stem, name)
                else:
                    continue
                for d in defs.get(key, ()):
                    names = [x.arg for x in d.args.posonlyargs + d.args.args]
                    if names and names[0] in ("self", "cls") and isinstance(func, ast.Attribute):
                        names = names[1:]
                    positional = []
                    for arg in call.args:
                        if isinstance(arg, ast.Starred):
                            break
                        positional.append(arg)
                    pairs = list(zip(names, positional)) + [(k.arg, k.value) for k in call.keywords if k.arg]
                    for param, arg in pairs:
                        if param not in _params(d) or bound.get(d, {}).get(param) == "<computed>":
                            continue
                        cmd = f.callable_ref(arg, wrappers, bound)
                        if cmd is None:
                            continue
                        known = bound.setdefault(d, {}).get(param)
                        if known != cmd:  # bound from several sites with different commands: <computed>
                            bound[d][param] = cmd if known is None else "<computed>"
                            grown = True
        if not grown:
            return bound


def _guarded(scope, name, line):
    """An `if pending(name): ... return` (or `is_receipt(name)`, options_host) above `line` in `scope`."""
    for node in ast.walk(scope):
        if isinstance(node, ast.If) and node.lineno < line and isinstance(node.test, ast.Call) \
                and _name(node.test.func) in ("pending", "is_receipt") and node.test.args \
                and isinstance(node.test.args[0], ast.Name) and node.test.args[0].id == name \
                and node.body and isinstance(node.body[-1], ast.Return):
            return True
    return False


def _safe_use(parents, node):
    parent = parents.get(node)
    if isinstance(parent, ast.Return):
        return True
    if isinstance(parent, ast.Call) and node in parent.args and _name(parent.func) in SAFE_CALLS:
        return True
    if isinstance(parent, ast.Attribute) and parent.attr in RECEIPT_OWN:
        return True
    if isinstance(parent, ast.Call) and _name(parent.func) == "hasattr" and parent.args[:1] == [node] \
            and len(parent.args) == 2 and isinstance(parent.args[1], ast.Constant) \
            and parent.args[1].value == "add_done_callback":
        return True
    # `is None` asks for a document; `is not None` as a success test is true for a pending Receipt (BUG-2421),
    # unless it only guards an `if` whose body hands the name to when_done / pending / ... (no document: skip).
    if isinstance(parent, ast.Compare) and len(parent.ops) == 1 and isinstance(parent.ops[0], (ast.Is, ast.IsNot)) \
            and isinstance(parent.comparators[0], ast.Constant) and parent.comparators[0].value is None:
        if isinstance(parent.ops[0], ast.Is):
            return True
        guard = parents.get(parent)
        if isinstance(guard, ast.If) and guard.test is parent and isinstance(node, ast.Name):
            body = ast.Module(body=guard.body, type_ignores=[])
            inner = _parents(body)
            return all(_safe_use(inner, n) for n in ast.walk(body)
                       if isinstance(n, ast.Name) and n.id == node.id and isinstance(n.ctx, ast.Load))
    return False


def _name_safe(scope, name, line):
    parents = _parents(scope)
    for node in ast.walk(scope):
        if isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load) and node.lineno > line:
            if not _safe_use(parents, node) and not _guarded(scope, name, node.lineno):
                return False
    return True


def scan(paths=None):
    pinned, instant = pinned_ops(), instant_ops()
    quick = pinned | instant
    files = [File(p) for p in (paths or default_paths())]
    wrappers: dict = {}
    while True:
        grown = False
        for f in files:
            for call, _name_ in f.calls(wrappers):
                if _then_or_dry(call) or command_id(call, f.parents) in quick:
                    continue
                parent = f.parents.get(call)
                scope, nested = _scope(f.parents, call)
                handed_on = isinstance(parent, ast.Return) or (
                    isinstance(parent, ast.Assign) and isinstance(scope, ast.FunctionDef)
                    and any(isinstance(t, ast.Name) and any(
                        isinstance(r, ast.Return) and isinstance(r.value, ast.Name) and r.value.id == t.id
                        for r in ast.walk(scope)) for t in parent.targets))
                if handed_on:
                    if isinstance(scope, ast.FunctionDef) and not nested and scope.name not in GENERIC \
                            and scope.name not in wrappers.setdefault(f.path.stem, set()):
                        wrappers[f.path.stem].add(scope.name)
                        grown = True
        if not grown:
            break
    bound = _bind(files, wrappers)
    found = []
    for f in files:
        for call, via in f.calls(wrappers, bound):
            command = f.command(call, via, bound)
            if _dry(call) or command in pinned:
                continue
            scope, _nested = _scope(f.parents, call)
            parent = f.parents.get(call)
            if isinstance(parent, (ast.Expr, ast.Return)) or (isinstance(scope, ast.Lambda) and parent is scope):
                continue
            if _safe_use(f.parents, call):
                continue
            use = type(parent).__name__
            if isinstance(parent, ast.Assign) and scope is not None:
                names = [t.id for t in parent.targets if isinstance(t, ast.Name)]
                if names and len(names) == len(parent.targets) and all(
                        _name_safe(scope, n, call.lineno) for n in names):
                    continue
                use = "assigned, then read"
            if _then(call):
                use = "then= and read: " + use
            found.append({"file": f.path.name, "line": call.lineno, "call": via, "command": command,
                          "function": getattr(scope, "name", "<lambda>") if scope is not None else "<module>",
                          "use": use, "instant": command in instant})
    return sorted(found, key=lambda r: (r["file"], r["line"])), {k: sorted(v) for k, v in wrappers.items() if v}


if __name__ == "__main__":
    rows, wrappers = scan()
    print("wrappers:", wrappers)
    for r in rows:
        print("%(file)s:%(line)d %(function)s %(call)s %(command)s [%(use)s]%(tag)s"
              % dict(r, tag=" instant" if r["instant"] else ""))
    print(len(rows), "sites")
