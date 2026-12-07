# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3815: after a constraint was clicked in the Constraints list, every ribbon constraint/dimension tool said
"Wrong selection" until the selection was cleared. The stock tools read only geometry picks, so the ribbon now drops
the list-picked constraints before it runs one of them."""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_GUI = Path(__file__).resolve().parents[1] / "Gui"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({_name: types.ModuleType(_name) for _name in ("FoamApp", "FoamGui")})
with _STUBS:
    from Gui import sketch_tools  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class ConstraintListPicks(unittest.TestCase):
    st = sketch_tools

    def test_which_tools(self):
        for action in ("Sketcher_Dimension", "Sketcher_ConstrainHorizontal", "Sketcher_ConstrainDistance",
                       "Sketcher_ConstrainCoincidentUnified", "Sketcher_ConstrainLock"):
            self.assertTrue(self.st.takes_geometry_picks(action), action)
        for action in ("Sketcher_ToggleDrivingConstraint", "Sketcher_ToggleActiveConstraint", "Std_Delete",
                       "Sketcher_CreateLine", "Sketcher_Trimming"):
            self.assertFalse(self.st.takes_geometry_picks(action), action)

    def test_only_constraint_elements_are_listed(self):
        sel = types.SimpleNamespace(DocumentName="D", ObjectName="Sketch",
                                    SubElementNames=("Edge1", "Constraint3", "Vertex2", "Constraint10"))
        other = types.SimpleNamespace(DocumentName="D", ObjectName="Body", SubElementNames=())
        self.assertEqual(self.st.constraint_picks([sel, other]),
                         [("D", "Sketch", "Constraint3"), ("D", "Sketch", "Constraint10")])

    def test_drop_removes_list_picks_before_a_constraint_tool(self):
        sel = types.SimpleNamespace(DocumentName="D", ObjectName="Sketch", SubElementNames=("Constraint3", "Edge1"))
        selection = mock.Mock()
        selection.getSelectionEx.return_value = [sel]
        with mock.patch.object(self.st, "FoamGui", types.SimpleNamespace(Selection=selection)):
            self.assertEqual(self.st.drop_constraint_picks("Sketcher_ConstrainVertical"), 1)
            selection.removeSelection.assert_called_once_with("D", "Sketch", "Constraint3")
            selection.reset_mock()
            self.assertEqual(self.st.drop_constraint_picks("Sketcher_ToggleDrivingConstraint"), 0)
            selection.removeSelection.assert_not_called()

    def test_ribbon_drops_before_running(self):
        text = (_GUI / "ribbon.py").read_text(encoding="utf-8")
        body = text.split("def _run(action: str):", 1)[1].split("\ndef ", 1)[0]
        self.assertLess(body.index("drop_constraint_picks(action)"), body.index("return run_command(action)"))


if __name__ == "__main__":
    unittest.main()
