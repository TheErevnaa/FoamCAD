# SPDX-License-Identifier: LGPL-2.1-or-later
"""Every matrix row that declares a GUI must actually have one.

The Capability Assurance Matrix is the product's public statement of what
exists. 118 V1 rows declare `gui=required`, and for a long time 63 of them had
no command anywhere in `Gui/` -- a promise of a GUI that was not there. Nothing
noticed, because nothing was looking: the matrix was checked against the
runtime registry and against the Plan copy, but never against the GUI it
describes.

That is the same shape as every other finding this programme has had to
correct. Not a broken feature -- an unchecked claim. 3.10 forbids presenting
uncertified capability as certified, and a `gui=required` row with no command
is the same failure wearing the opposite mask: certified capability presented
as reachable when it is not.

WHY THIS IS A STATIC CHECK
--------------------------
It reads the source with `ast` instead of asking a live FoamCAD which commands
registered. That is deliberate:

  * it runs headlessly, so it guards every check run rather than only the ones
    someone remembers to do with a display;
  * it cannot be satisfied by a command that registers and does nothing; and
  * asking the running application "what did you register?" answers a question
    about this machine's session, while the matrix makes a claim about the
    product.

The live half is still covered -- `gui_workflows_check.py` and
`fc1_gui_landing_check.py` exercise real Qt -- so this deliberately does the
half they cannot: exhaustive coverage against the authoritative list.

Run:  foamcadcmd Test/gui_coverage_check.py
"""

from __future__ import annotations

import ast
import csv
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
#: A detail line, not a marker: the release runner counts `[FAIL]`, so using it
#: for an explanatory line makes the runner report more failures than the check
#: recorded.
DETAIL = "     ->"

_failures: list[str] = []

#: V1 gui=required rows whose capability the GUI delivers through a different operation, by design: {row: (the
#: operation the GUI binds, why)}. gui=required stays right for them -- it is also what lets a user's script or
#: console invoke the row (`CapabilityRegistry.is_permitted`). Mirrors `test_param_gui._NO_COMMAND_YET`.
_GUI_BY_ANOTHER_OP: dict[str, tuple[str, str]] = {
    # PLAN-028 PS-1 (PS-1/NOTES.md "coordinator rule: no model rebuild on the GUI thread per tick"): a slider drag
    # previews on the worker lane and commits one PARAM.REGENERATE on release, Esc drops the preview; the
    # coalesced edit bracket is for scripts and MCP (param_slider), which have no preview lane.
    "PARAM.EDIT.BEGIN": ("PARAM.REGENERATE", "Parameters panel slider: preview lane, one regenerate on release"),
    "PARAM.EDIT.COMMIT": ("PARAM.REGENERATE", "Parameters panel slider: release commits one regenerate"),
    "PARAM.EDIT.CANCEL": ("PARAM.REGENERATE", "Parameters panel slider: Esc drops the preview, nothing written"),
}


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def _section(label: str, fn) -> None:
    """An aborting section fails itself, not the sections after it."""
    print("")
    print(label)
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


def declared_operations() -> dict[str, dict]:
    path = _HERE / "Resources" / "capability-assurance-matrix.csv"
    with path.open(encoding="utf-8", newline="") as handle:
        return {row["operation_id"]: row for row in csv.DictReader(handle)}


#: Call names that reach a facade command from the GUI. `invoke` is the
#: mutation path and `ask` the read path; both are real user-reachable surfaces.
#: `_run` / `_run_async` / `_execute` are the assembly commands' own wrappers over the facade.
_DISPATCHERS = {"invoke", "call", "ask", "preview", "_invoke_and_refresh", "_run", "_run_async", "_execute",
                "_op", "_row_op"}  # panel_pairs' wrappers: every pair button goes through them to `invoke`

#: FAMILY.OPERATION[.QUALIFIER] in the matrix's own spelling.
_OPERATION_ID = re.compile(r"[A-Z][A-Z0-9]*(?:\.[A-Z0-9_]+)+")


def gui_operation_ids() -> dict[str, list[str]]:
    """Every operation a Gui module actually reaches, by operation.

    Two ways to reach one, and BOTH count. A command class binds it as
    `operation_id`; a panel control passes it to `invoke`/`ask` directly. An
    earlier version of this check counted only the first and reported four
    operations as missing a GUI that the Named Regions panel has offered all
    along -- `SEM.VOLUME.CLASSIFY` and `SEM.REVIEW.RESOLVE` among them.

    That would have been the worse kind of false positive: it does not merely
    waste attention, it argues for adding four redundant toolbar buttons to
    satisfy a check that was measuring the wrong thing. The matrix says the
    capability must be reachable in the GUI, not that it must be a button.

    Parsed rather than grepped, so a mention in a comment or a docstring --
    which reaches no user -- is not mistaken for a control.
    """
    found: dict[str, list[str]] = {}
    trees = []
    for path in sorted((_HERE / "Gui").rglob("*.py")):
        try:
            trees.append((path, ast.parse(path.read_text(encoding="utf-8", errors="replace"))))
        except SyntaxError:
            continue
    # Module-level `OP_X = "FAMILY.OP"` constants, so `invoke(panel.OP_X)` / `invoke(OP_X)` count too.
    constants: dict[str, str] = {}
    for _path, tree in trees:
        for node in tree.body:
            if (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name) and node.targets[0].id.startswith("OP_")
                    and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
                    and _OPERATION_ID.fullmatch(node.value.value)):
                constants[node.targets[0].id] = node.value.value
    # ...and `NAME = "FAMILY.OP"` of a module used as `alias.NAME` (`from . import foammesh_model as model`): the name
    # is looked up in that module only, because a plain name such as DELETE can mean something else elsewhere.
    by_module = {path.stem: {node.targets[0].id: node.value.value for node in tree.body
                             if isinstance(node, ast.Assign) and len(node.targets) == 1
                             and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Constant)
                             and isinstance(node.value.value, str) and _OPERATION_ID.fullmatch(node.value.value)}
                 for path, tree in trees}
    for path, tree in trees:
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, ast.AnnAssign):
                targets = [node.target]
            else:
                continue
            names = {t.id for t in targets if isinstance(t, ast.Name)}
            if "operation_id" not in names:
                continue
            value = node.value
            if isinstance(value, ast.Constant) and isinstance(value.value, str) and value.value:
                found.setdefault(value.value, []).append(path.name)

        # BUG-2439: an operation handed to a dispatcher through a local name (a dict lookup, a conditional, a
        # helper's return) counts when every step is an operation-id string constant in that function.
        for value, _call in _local_dispatches(tree):
            found.setdefault(value, []).append(path.name)

        aliases = {name.asname or name.name: name.name for node in ast.walk(tree)
                   if isinstance(node, ast.ImportFrom) and node.level and not node.module for name in node.names}
        # ...and the operations panels dispatch directly.
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            name = getattr(func, "id", None) or getattr(func, "attr", None)
            if name not in _DISPATCHERS:
                continue
            # ANY string argument, not just the first. `_invoke_and_refresh`
            # takes the dock first and the operation second, so a
            # first-argument rule missed exactly the panel dispatches this was
            # widened to catch. Restricted to operation-id shape so an
            # ordinary string parameter cannot be mistaken for a capability.
            for arg in node.args:
                if isinstance(arg, ast.Name) and arg.id in constants:
                    found.setdefault(constants[arg.id], []).append(path.name)
                elif isinstance(arg, ast.Attribute) and arg.attr in constants:
                    found.setdefault(constants[arg.attr], []).append(path.name)
                elif isinstance(arg, ast.Attribute) and isinstance(arg.value, ast.Name):
                    operation = by_module.get(aliases.get(arg.value.id), {}).get(arg.attr)
                    if operation:
                        found.setdefault(operation, []).append(path.name)
                if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
                    continue
                if _OPERATION_ID.fullmatch(arg.value):
                    found.setdefault(arg.value, []).append(path.name)
    return found


def _op_strings(expr, assigned, functions, depth=0) -> set:
    """BUG-2439: the operation-id string constants *expr* can evaluate to, or an empty set.

    Follows constants, conditional expressions, ``and``/``or``, tuples and lists, dict values (and
    ``{...}.get(key)``), subscripts of those, a local name through its assignments in the same function
    (``assigned``), and a call of a module-level function through the names its ``return`` statements give.
    Nothing else: a string that is never handed to a dispatcher is not counted.
    """
    if depth > 8 or expr is None:
        return set()
    again = lambda e: _op_strings(e, assigned, functions, depth + 1)  # noqa: E731
    if isinstance(expr, ast.Constant):
        return {expr.value} if isinstance(expr.value, str) and _OPERATION_ID.fullmatch(expr.value) else set()
    if isinstance(expr, ast.IfExp):
        return again(expr.body) | again(expr.orelse)
    if isinstance(expr, ast.BoolOp):
        return set().union(*(again(v) for v in expr.values))
    if isinstance(expr, (ast.Tuple, ast.List)):
        return set().union(set(), *(again(e) for e in expr.elts))
    if isinstance(expr, ast.Dict):
        return set().union(set(), *(again(v) for v in expr.values))
    if isinstance(expr, ast.Subscript):
        return again(expr.value)
    if isinstance(expr, ast.Name):
        return set().union(set(), *(again(v) for v in assigned.get(expr.id, ())))
    if isinstance(expr, ast.Call):
        func = expr.func
        if isinstance(func, ast.Attribute) and func.attr == "get" and isinstance(func.value, ast.Dict):
            return again(func.value)
        if isinstance(func, ast.Name) and func.id in functions:
            inner = functions[func.id]
            inner_assigned = _assignments(inner)
            returns = [n.value for n in ast.walk(inner) if isinstance(n, ast.Return)]
            return set().union(set(), *(_op_strings(r, inner_assigned, functions, depth + 1) for r in returns))
    return set()


def _assignments(function) -> dict:
    """``name -> [value expressions]`` for the plain ``name = value`` assignments inside *function*."""
    assigned: dict = {}
    for node in ast.walk(function):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assigned.setdefault(target.id, []).append(node.value)
    return assigned


def _local_dispatches(tree) -> list:
    """BUG-2439: ``(operation, call)`` for every dispatcher call whose operation argument is a local name
    (or a subscript of one) that `_op_strings` resolves in the enclosing function."""
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    out = []
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        assigned = None
        for node in ast.walk(function):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name not in _DISPATCHERS:
                continue
            for arg in node.args:
                if not (isinstance(arg, ast.Name) or (isinstance(arg, ast.Subscript)
                                                      and isinstance(arg.value, ast.Name))):
                    continue
                if assigned is None:
                    assigned = _assignments(function)
                for value in sorted(_op_strings(arg, assigned, functions)):
                    out.append((value, node))
    return out


def certify_gui_coverage() -> None:
    rows = declared_operations()
    exposed = gui_operation_ids()

    required = sorted(
        op for op, row in rows.items()
        if row["release_class"] == "V1" and row["gui"] == "required"
    )
    print(f"{INFO} {len(rows)} matrix rows; {len(required)} V1 rows declare gui=required")
    print(f"{INFO} {len(exposed)} operations are bound to a Gui command class")

    missing = [op for op in required if op not in exposed and op not in _GUI_BY_ANOTHER_OP]
    for op in missing:
        print(f"{DETAIL} {op} declares gui=required and has no command")
    check(
        not missing,
        f"every V1 gui=required row has a command ({len(required) - len(missing)}"
        f"/{len(required)})",
    )
    # The exemption is only as good as its two facts: the row has no command of its own (else it is stale), and the
    # operation the GUI uses instead is bound.
    stale = sorted(op for op in _GUI_BY_ANOTHER_OP if op in exposed or op not in required)
    unbound = sorted({via for via, _why in _GUI_BY_ANOTHER_OP.values() if via not in exposed})
    for op, (via, why) in _GUI_BY_ANOTHER_OP.items():
        print(f"{INFO} {op}: the GUI reaches it through {via} ({why})")
    check(not stale and not unbound,
          f"every row the GUI reaches through another operation has no command of its own and that operation is "
          f"bound (stale {stale}, unbound {unbound})")


def certify_no_phantom_commands() -> None:
    """A command for an operation the matrix does not declare is also a defect.

    The inverse of the gap above, and the more dangerous direction: a button
    that invokes something the matrix never committed to is capability the
    product has not evidenced, offered to a user as though it had (3.10).
    """
    rows = declared_operations()
    exposed = gui_operation_ids()

    unknown = sorted(op for op in exposed if op not in rows)
    for op in unknown:
        print(f"{DETAIL} {op} is bound in {exposed[op]} but is not a matrix row")
    check(not unknown, f"every Gui command names a real matrix row ({len(unknown)} unknown)")

    # A command for a row the matrix says has no GUI is a quieter version of
    # the same mistake, so it is named rather than tolerated.
    contradicted = sorted(
        op for op in exposed
        if op in rows and rows[op]["gui"] not in ("required", "optional")
    )
    for op in contradicted:
        print(f"{DETAIL} {op} is bound in {exposed[op]} but the matrix says gui={rows[op]['gui']}")
    check(
        not contradicted,
        f"no command contradicts its row's gui column ({len(contradicted)} contradicted)",
    )


def certify_uncertified_are_disclosed() -> None:
    """Anything reachable but uncertified must disclose it in the GUI.

    `_FoamCADCommand.GetResources` appends `capability.disclosure()` to the
    tooltip when a row is not certified, and `IsActive` consults the registry.
    A family module that defines its own base class instead of inheriting that
    one would silently lose both -- so the inheritance is asserted rather than
    assumed.
    """
    base_names = {"_FoamCADCommand", "_SelectionCommand"}

    # The closure is PACKAGE-WIDE, not per file. `_FaceCommand` is declared in
    # commands.py and imported by commands_direct.py, so a per-file rule
    # reported its subclasses as missing a disclosure they plainly inherit --
    # the third false positive this check produced while being written, and
    # every one of them argued for changing correct code. A check that cries
    # wolf is worse than no check: it spends the attention it exists to direct.
    trees: dict[str, ast.Module] = {}
    for path in sorted((_HERE / "Gui").rglob("*.py")):
        try:
            trees[path.name] = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue

    all_classes = [
        (name, node) for name, tree in trees.items()
        for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
    ]

    known = set(base_names)
    while True:
        grown = {
            node.name for _, node in all_classes
            if any(
                (isinstance(b, ast.Name) and b.id in known)
                or (isinstance(b, ast.Attribute) and b.attr in known)
                for b in node.bases
            )
        }
        if grown <= known:
            break
        known |= grown

    offenders: list[str] = []
    for filename, node in all_classes:
        binds_operation = any(
            "operation_id" in {t.id for t in getattr(s, "targets", []) if isinstance(t, ast.Name)}
            for s in node.body if isinstance(s, ast.Assign)
        )
        if not binds_operation:
            continue
        inherits = any(
            (isinstance(b, ast.Name) and b.id in known)
            or (isinstance(b, ast.Attribute) and b.attr in known)
            for b in node.bases
        )
        if not inherits:
            offenders.append(f"{filename}::{node.name}")

    for offender in offenders:
        print(f"{DETAIL} {offender} binds an operation without the disclosing base")
    check(
        not offenders,
        f"every command inherits the registry-aware base ({len(offenders)} do not)",
    )


def certify_stock_icons() -> None:
    """Every command inherits a Pixmap backed by an existing stock SVG."""
    from Gui.icon_map import ICON_MAP, missing_source_icons  # noqa: PLC0415

    missing = missing_source_icons()
    for key, path in sorted(missing.items()):
        print(f"{DETAIL} icon key {key!r} does not resolve: {path}")
    check(not missing, f"all mapped stock SVGs exist ({len(ICON_MAP)} keys)")

    command_source = (_HERE / "Gui" / "commands.py").read_text(encoding="utf-8")
    base_tree = ast.parse(command_source)
    base = next(
        node for node in base_tree.body
        if isinstance(node, ast.ClassDef) and node.name == "_FoamCADCommand"
    )
    get_resources = next(
        node for node in base.body
        if isinstance(node, ast.FunctionDef) and node.name == "GetResources"
    )
    returns_pixmap = any(
        isinstance(node, ast.Constant) and node.value == "Pixmap"
        for node in ast.walk(get_resources)
    )
    check(returns_pixmap, "the shared command resource contract always returns Pixmap")


def certify_the_check_can_see_its_inputs() -> None:
    """Refuse to pass vacuously.

    Every assertion below is of the form "nothing is wrong", and each one is
    trivially satisfied by finding nothing at all. A wrong root, a renamed
    directory or a moved matrix would turn this whole file into a check that
    reports success while inspecting an empty set -- which is precisely the
    class of false assurance it was written to prevent, and it very nearly
    shipped that way: an early run passed section [3] with "0 do not" purely
    because it was globbing a directory that did not exist.
    """
    rows = declared_operations()
    check(len(rows) > 100, f"the capability matrix loaded ({len(rows)} rows)")

    modules = sorted((_HERE / "Gui").rglob("*.py"))
    check(len(modules) >= 3, f"the Gui package is where expected ({len(modules)} modules)")

    exposed = gui_operation_ids()
    check(len(exposed) > 20, f"command classes were actually parsed ({len(exposed)} operations)")


def main() -> int:
    print("=" * 72)
    print("FoamCAD GUI coverage check")
    print("=" * 72)

    _section("[0] The check can see its own inputs", certify_the_check_can_see_its_inputs)

    _section("[1] Every declared GUI capability has a command", certify_gui_coverage)
    _section("[2] Every command corresponds to a declared row", certify_no_phantom_commands)
    _section("[3] Uncertified capability discloses itself", certify_uncertified_are_disclosed)
    _section("[4] Every command has a stock icon", certify_stock_icons)

    print("\n" + "=" * 72)
    if _failures:
        print(f"GUI COVERAGE CHECK: FAILED ({len(_failures)})")
        for failure in _failures:
            print(f"  - {failure}")
        return 1
    print("GUI COVERAGE CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    return 0


# foamcadcmd runs a script as a module named after the file, not "__main__".

# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
