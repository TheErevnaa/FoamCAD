# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2653 (pavilion rows of the b8 block sweep): the GUI-thread causes stay removed.

CurvatureMap and SurfaceQuality are covered in `test_curvature_map` (OffGuiThreadTests, MapRequestTests),
CurveAnalysis in `test_curves` and `test_query_gui` (BUG-2577). This file holds the static checks for the other
rows, each of which failed on the b8 source (5546922):

* RepairFixAll 114.3 s (BUG-2623): a DRY_RUN of PREP.FIX ran on the GUI thread before the routed commit;
* OrientFix hang (BUG-2625): a DRY_RUN, a modal QMessageBox and the commit, all on the GUI thread;
* EnclosureSphere 60.7 s (BUG-2624): the new enclosure's display mesh was built on the GUI thread.
"""

from __future__ import annotations

import ast
import json
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _layout import source_dir  # noqa: E402


def _class(tree, name):
    return next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == name)


def _function(node, name):
    return next(n for n in ast.walk(node) if isinstance(n, ast.FunctionDef) and n.name == name)


def _calls(node, name):
    return [c for c in ast.walk(node) if isinstance(c, ast.Call)
            and (getattr(c.func, "attr", None) == name or getattr(c.func, "id", None) == name)]


def _strings(node):
    return {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def _code_names(node):
    return {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)} | {
        n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


class PavilionRowTests(unittest.TestCase):
    root = MODULE

    def tree(self, relative):
        return ast.parse((self.root / relative).read_text(encoding="utf-8"))

    def instant(self, operation):
        ops = json.loads((self.root / "Resources" / "instant-ops.json").read_text(encoding="utf-8"))["ops"]
        return ops[operation]["instant"]

    def test_fix_all_sends_one_routed_run_without_a_dry_run(self):  # BUG-2623
        tool = _class(self.tree("Gui/commands_repair.py"), "RepairFixAll")
        apply = _function(tool, "apply")
        self.assertNotIn("DRY_RUN", _code_names(apply) | _strings(apply))
        self.assertEqual(_calls(apply, "analyze") + _calls(apply, "prep_fix"), [])
        sent = _calls(apply, "invoke")
        self.assertEqual(len(sent), 1, "one invoke: the routed commit")
        refuse = [k for k in sent[0].keywords if k.arg == "refuse_unchanged"]
        self.assertTrue(refuse and refuse[0].value.value is True, "a no-op is refused by the operation itself")
        self.assertIs(self.instant("PREP.FIX"), False)

    def test_fix_all_operation_refuses_an_unchanged_body(self):  # BUG-2623: the param the tool sends exists
        spec = (self.root / "foamcad" / "facade" / "param_spec.py").read_text(encoding="utf-8")
        auto = (self.root / "foamcad" / "prep" / "auto.py").read_text(encoding="utf-8")
        self.assertIn("'refuse_unchanged'", spec)
        self.assertIn("refuse_unchanged", auto)

    def test_orient_fix_is_a_tool_with_a_background_preview_and_no_modal(self):  # BUG-2625
        tool = _class(self.tree("Gui/commands_document.py"), "OrientFix")
        activated = _function(tool, "Activated")
        self.assertNotIn("QMessageBox", _code_names(activated))
        self.assertNotIn("DRY_RUN", _code_names(activated))
        shown = _calls(activated, "show_options")
        self.assertEqual(len(shown), 1)
        self.assertIn("preview", {k.arg for k in shown[0].keywords})
        self.assertIs(self.instant("PREP.ORIENT_FIX"), False)

    def test_enclosure_display_mesh_is_built_off_the_gui_thread(self):  # BUG-2624
        part = source_dir() / "Mod" / "Part"
        viewer = (part / "Gui" / "ViewProviderExt.cpp").read_text(encoding="utf-8", errors="replace")
        self.assertIn('"BackgroundMeshNodes"', viewer)
        self.assertTrue((part / "App" / "DisplayMesh.h").is_file())
        self.assertTrue((part / "App" / "DisplayMesh.cpp").is_file())


if __name__ == "__main__":
    unittest.main()
