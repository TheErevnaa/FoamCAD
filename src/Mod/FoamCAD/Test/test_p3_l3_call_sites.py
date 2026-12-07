# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P3-L3: the cfd, publish and drawing GUI call sites hand their follow-up to `invoke(..., then=)`.

Static checks over the Gui sources (no Qt, no FoamCAD runtime):

* every call that consumed the result of a CFD / PUB / SEM-find / DRAWING operation now passes `then=`;
* the publish write operations go through `invoke_background`, which asks for the BACKGROUND class;
* `Gui/commands_drawing.py` no longer pumps the Qt event loop.

The runtime half (inline and scheduled runs give the same journal and geometry) is `p3_l3_routing_check.py`.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
_GUI = _MODULE / "Gui"
sys.path.insert(0, str(_MODULE))

#: (file, operation id or constant name) -> the call must carry `then=`.
CONVERTED = (
    ("commands_cfd_solver.py", "self.operation_id"),
    ("commands_volume.py", "CFD.EXTRACT_PREPARED"),
    ("commands_volume.py", "self.operation_id"),
    ("commands_publish.py", "PUB.VALIDATE_PACKAGE"),
    # A6-24: the ribbon's Exact / Tessellation / Manifest run panel_publish's generator ("operation_id").
    ("commands_publish_cfd.py", "OP"),
    ("commands_publish_ifc.py", "PUB.IFC_CLASSIFY"),
    ("commands_publish_ifc.py", "OP"),
    ("commands_bim.py", "IMPORT_OP"),
    ("commands_bim.py", "CLASSIFY_OP"),
    ("panel_publish.py", "SEM.FIND_UNASSIGNED"),
    ("panel_publish.py", "PUB.VALIDATE_PACKAGE"),
    ("panel_publish.py", "PUB.PUBLISH_PACKAGE"),
    ("panel_publish.py", "operation_id"),
    ("drawing_panels_ext.py", "OPS[key]"),
    ("interface_report_panel.py", "CFD.INTERFACE_REPORT"),
    ("volume_extract_panel.py", "CFD.DETECT_OPENINGS"),
    ("volume_extract_panel.py", "CFD.EXTRACT_PREPARED"),
)

#: The publish write operations: whole-document reads that may run long, so BACKGROUND priority.
BACKGROUND_SITES = (
    ("commands_publish_cfd.py", "OP"),
    ("commands_publish_ifc.py", "OP"),
    ("commands_cfd_solver.py", "self.operation_id"),
    ("panel_publish.py", "PUB.PUBLISH_PACKAGE"),
    ("panel_publish.py", "operation_id"),
)

_CALLEES = {"invoke", "_invoke", "invoke_background", "call"}


def _calls(filename):
    tree = ast.parse((_GUI / filename).read_bytes().decode("utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
        if name == "call" and len(node.args) >= 3:  # family_async.call(invoke, op, then, **params)
            yield name, ast.unparse(node.args[1]).strip("'\""), {"then"} | {k.arg for k in node.keywords}
        elif name in _CALLEES and name != "call":
            yield name, ast.unparse(node.args[0]).strip("'\""), {k.arg for k in node.keywords}


class CallSites(unittest.TestCase):
    def test_converted_sites_pass_then(self):
        for filename, op in CONVERTED:
            matches = [kw for _name, first, kw in _calls(filename) if first == op]
            self.assertTrue(matches, "%s: no call for %s" % (filename, op))
            self.assertTrue(any("then" in kw for kw in matches),
                            "%s: the %s call does not pass then=" % (filename, op))

    def test_publish_writes_use_the_background_class(self):
        for filename, op in BACKGROUND_SITES:
            names = {name for name, first, kw in _calls(filename) if first == op and "then" in kw}
            self.assertTrue(names & {"invoke_background"} or any(
                name == "invoke_background" for name, first, _kw in _calls(filename) if first == op),
                "%s: %s does not go through invoke_background" % (filename, op))

    def test_no_event_loop_pump_in_drawing_commands(self):
        text = (_GUI / "commands_drawing.py").read_bytes().decode("utf-8")
        for word in ("processEvents", "set_event_pump", "_pump", "QEventLoop"):
            self.assertNotIn(word, text)

    def test_invoke_background_requests_the_class_only_when_invoke_takes_it(self):
        tree = ast.parse((_GUI / "commands_publish.py").read_bytes().decode("utf-8"))
        source = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "invoke_background")
        code = compile(ast.Module(body=[source], type_ignores=[]), "commands_publish.py", "exec")

        def build(fake):
            from Gui.family_async import call  # noqa: PLC0415

            scope = {"invoke": fake, "call": call}
            exec(code, scope)  # noqa: S102 - the function under test, compiled from the repo source
            return scope["invoke_background"]

        seen = {}

        def without_priority(command_id, *, then=None, **params):
            seen["plain"] = (command_id, then, params)

        def with_priority(command_id, *, then=None, priority=None, **params):
            seen["priority"] = (command_id, then, priority, params)

        done = object()
        build(without_priority)("PUB.GENERATE_EXACT", then=done, output_dir="x")
        self.assertEqual(seen["plain"], ("PUB.GENERATE_EXACT", done, {"output_dir": "x"}))
        from foamcad.sched import Priority  # noqa: PLC0415

        build(with_priority)("PUB.GENERATE_EXACT", then=done, output_dir="x")
        self.assertEqual(seen["priority"], ("PUB.GENERATE_EXACT", done, Priority.BACKGROUND, {"output_dir": "x"}))


    def test_invoke_hands_a_dry_run_result_to_then(self):
        # identity, interface report and volume extract pass `then=` with a DRY_RUN; the early dry-run return
        # used to skip it, so their panels stayed empty.
        tree = ast.parse((_GUI / "commands.py").read_bytes().decode("utf-8"))
        invoke = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "invoke")
        dry = [n for n in ast.walk(invoke) if isinstance(n, ast.If) and any(isinstance(b, ast.Return) for b in n.body)
               and "ExecutionMode.EXECUTE" in ast.unparse(n.test) and "is not" in ast.unparse(n.test)]
        self.assertEqual(len(dry), 1)
        calls = [c for c in ast.walk(dry[0]) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)]
        self.assertIn("then", [c.func.id for c in calls])

if __name__ == "__main__":
    unittest.main()
