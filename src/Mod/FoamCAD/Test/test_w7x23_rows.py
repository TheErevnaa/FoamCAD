# SPDX-License-Identifier: LGPL-2.1-or-later
"""W7-X23 rows (plain CPython, FoamCAD faked): tree toggles as facade steps (BUG-2950/2951/2956), support bundle
version (BUG-3004), grid axes at the plane origin (BUG-3184), the Gui observer only while needed (BUG-3053),
view_select filter (BUG-3253), the layout panel follows Undo/Redo (BUG-2976) and the test-harness scans
(BUG-3303/3304/3306/3307)."""

from __future__ import annotations

import re
import sys
import types
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})
for _name in ("FoamApp", "FoamGui"):
    if _name not in sys.modules:
        _STUBS.stubs[_name] = types.ModuleType(_name)

with _STUBS:
    from Gui import commands_display as display  # noqa: E402
    from Gui import commands_support as support  # noqa: E402
    from Gui import draft_grid, face_hide  # noqa: E402
    from Gui import panel_layout  # noqa: E402
    from foamcad.agent import view_tools  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

TEST_DIR = Path(__file__).resolve().parent


def _obj(name, visible=True, selectable=True):
    return types.SimpleNamespace(Name=name, Visibility=visible, ViewObject=types.SimpleNamespace(Selectable=selectable))


class ToggleSteps(unittest.TestCase):
    """BUG-2950/2951: each object flips to the opposite of its own state, as at most two facade steps."""

    def test_visibility_mixed_selection(self):
        steps = display.visibility_steps([_obj("A", True), _obj("B", False), _obj("C", True)])
        self.assertEqual(steps, [("CAD.VISIBILITY.SET", {"objects": ["A", "C"], "visible": False}),
                                 ("CAD.VISIBILITY.SET", {"objects": ["B"], "visible": True})])

    def test_visibility_one_kind(self):
        self.assertEqual(display.visibility_steps([_obj("A", False)]),
                         [("CAD.VISIBILITY.SET", {"objects": ["A"], "visible": True})])
        self.assertEqual(display.visibility_steps([]), [])

    def test_selectability_reads_the_view_object(self):
        steps = display.selectability_steps([_obj("A", selectable=True), _obj("B", selectable=False),
                                             types.SimpleNamespace(Name="NoView", ViewObject=None)])
        self.assertEqual(steps, [
            ("CAD.DISPLAY.SET", {"objects": ["A"], "properties": {"Selectable": False}}),
            ("CAD.DISPLAY.SET", {"objects": ["B"], "properties": {"Selectable": True}})])

    def test_commands_registered_and_run_through_the_facade(self):
        self.assertIn("FoamCAD_ToggleVisibility", display.COMMANDS)
        self.assertIn("FoamCAD_ToggleSelectability", display.COMMANDS)
        self.assertEqual(display.ToggleVisibility.operation_id, "CAD.VISIBILITY.SET")
        self.assertEqual(display.ToggleSelectability.operation_id, "CAD.DISPLAY.SET")

    def test_tree_menu_swaps_the_stock_toggles_and_drops_freeze(self):
        """BUG-2950/2951/2956: the tree menu offers the undoable toggles and no stock freeze."""
        menu = ["Std_ToggleFreeze", "Separator", "Std_Placement", "Std_ToggleVisibility", "Std_ShowSelection",
                "Std_HideSelection", "Std_ToggleSelectability", "Separator"]
        rules = display._TreeMenu().modifyContextMenu("Tree")
        for rule in rules:
            if "insert" in rule and rule.get("menuItem") in menu:
                menu.insert(menu.index(rule["menuItem"]), rule["insert"])
        for rule in rules:
            if "remove" in rule and rule["remove"] in menu:
                menu.remove(rule["remove"])
        self.assertNotIn("Std_ToggleVisibility", menu)
        self.assertNotIn("Std_ToggleSelectability", menu)
        self.assertNotIn("Std_ToggleFreeze", menu)
        self.assertLess(menu.index("FoamCAD_ToggleVisibility"), menu.index("Std_Placement") + 2)
        self.assertIn("FoamCAD_ToggleSelectability", menu)


class SupportVersion(unittest.TestCase):
    def test_version_reads_with_dots(self):  # BUG-3004
        self.assertEqual(support.version_text(("1", "0", "0", "41234 (Git)")), "1.0.0")
        self.assertEqual(support.version_text(["1", "1", "1"]), "1.1.1")


class GridAxes(unittest.TestCase):
    """BUG-3184: the coloured axes go through the working-plane origin, not the grid centre."""

    def test_axes_through_origin(self):
        bound = draft_grid.grid_bound(100, 10, 1.0)
        self.assertEqual(bound, 50.0)
        pts = draft_grid.axis_points(bound, 20.0, -5.0)
        self.assertEqual(pts[0], [-50.0, 5.0, 0.0])
        self.assertEqual(pts[1], [50.0, 5.0, 0.0])
        self.assertEqual(pts[2], [-20.0, -50.0, 0.0])
        self.assertEqual(pts[3], [-20.0, 50.0, 0.0])

    def test_axis_off_the_grid_collapses(self):
        pts = draft_grid.axis_points(50.0, 80.0, 0.0)
        self.assertEqual(pts[2], pts[3])  # the v axis lies outside the grid: not drawn
        self.assertNotEqual(pts[0], pts[1])

    def test_centred_grid_unchanged(self):
        self.assertEqual(draft_grid.axis_points(10.0, 0.0, 0.0),
                         [[-10.0, 0.0, 0.0], [10.0, 0.0, 0.0], [0.0, -10.0, 0.0], [0.0, 10.0, 0.0]])
        self.assertEqual(draft_grid.grid_bound(100, 0, 1.0), 0.0)


class FaceHideObserver(unittest.TestCase):
    """BUG-3053: the Gui document observer is connected only while it has work."""

    def test_wanted(self):
        self.assertFalse(face_hide.gui_observer_wanted({}, {}))
        self.assertTrue(face_hide.gui_observer_wanted({("D", "O", 1): object()}, {}))
        self.assertTrue(face_hide.gui_observer_wanted({}, {"overlay": print}))

    def test_install_does_not_connect_at_once(self):
        source = (MODULE / "Gui" / "face_hide.py").read_text(encoding="utf-8")
        install = source[source.index("def install("):]
        install = install[:install.index("\ndef ", 1)]
        self.assertNotIn("addDocumentObserver(view.gui_observer)", install)
        self.assertIn("_request_sync()", install)


class ViewSelectFilter(unittest.TestCase):
    """BUG-3253: view_select can set the status bar's selection filter."""

    def test_filter_alone_and_with_select(self):
        self.assertEqual(view_tools.validate("view_select", {"filter": "Face"}), {"filter": "Face"})
        view_tools.validate("view_select", {"filter": "Face+Edge", "select": "none"})
        view_tools.validate("view_select", {"select": "all"})

    def test_refusals(self):
        for args in ({}, {"filter": "Solid"}, {"filter": "Face+"}, {"filter": 3}):
            with self.assertRaises(Exception, msg=args):
                view_tools.validate("view_select", args)

    def test_schema_offers_filter(self):
        row = next(r for r in view_tools.TOOLS if r[0] == "view_select")
        self.assertIn("filter", row[2])
        self.assertEqual(tuple(row[3]), ())


class LayoutFollower(unittest.TestCase):
    """BUG-2976: Undo/Redo and document switches re-read the layout tables."""

    def test_undo_redo_poke_the_timer(self):
        starts = []
        follower = panel_layout._LayoutFollower(types.SimpleNamespace(start=lambda: starts.append(1)))
        follower.slotUndoDocument(object())
        follower.slotRedoDocument(object())
        follower.slotActivateDocument(object())
        self.assertEqual(len(starts), 3)

    def test_dead_timer_unfollows(self):
        removed = []

        def dead():
            raise RuntimeError("wrapped C/C++ object has been deleted")

        follower = panel_layout._LayoutFollower(types.SimpleNamespace(start=dead))
        app = sys.modules["FoamApp"]
        old = getattr(app, "removeDocumentObserver", None)
        app.removeDocumentObserver = removed.append
        panel_layout._DOC_FOLLOWER[0] = follower
        try:
            follower.slotUndoDocument(object())
        finally:
            if old is None:
                del app.removeDocumentObserver
            else:
                app.removeDocumentObserver = old
        self.assertEqual(removed, [follower])
        self.assertIsNone(panel_layout._DOC_FOLLOWER[0])


class DraftEscapeReentry(unittest.TestCase):
    """BUG-3119: an end queued by Esc that fires while the tool's own finish spins the event loop does not finish
    the tool a second time (its ghosts were finalized twice; the error notification covered the ribbon)."""

    def test_end_from_inside_the_tools_own_finish_is_dropped(self):
        from unittest import mock
        from test_draft_helpers_install import _drafting_module, patch_modules
        module, panels = _drafting_module()
        calls = []
        control = mock.Mock()
        control.activeDialog.return_value = False
        todo = types.SimpleNamespace(ToDo=types.SimpleNamespace(itinerary=[]))

        class Move:
            doc = None

            def finish(self):
                calls.append("finish")
                if len(calls) == 1:  # stock end_callbacks -> end_all_events -> Esc's end_if_same
                    module.end_draft_tool(self)

        cmd = Move()
        app = types.SimpleNamespace(activeDraftCommand=cmd, listDocuments=dict, Console=mock.Mock())
        gui = types.SimpleNamespace(Control=control, draftToolBar=None)
        with patch_modules({"FoamApp": app, "FoamGui": gui, "draftutils": types.SimpleNamespace(todo=todo),
                            "draftutils.todo": todo, "Gui.drafting_panels": panels}),                 mock.patch.object(module, "owns_dialog", return_value=False):
            module.end_draft_tool(cmd)
            self.assertEqual(calls, ["finish"], "finished once")
            self.assertIsNone(app.activeDraftCommand)
            app.activeDraftCommand = cmd
            calls.clear()
            cmd.finish()  # Esc reaching Draft first: the stock finish, with the queued end inside it
            self.assertEqual(calls, ["finish"], "finished once")


class HarnessScans(unittest.TestCase):
    """BUG-3303/3306/3307: checks write their output under a run folder, never "." or the Plan tree by default;
    BUG-3304: a unit test that makes a QApplication runs offscreen."""

    def _sources(self, pattern):
        for path in sorted(TEST_DIR.glob(pattern)):
            yield path, path.read_text(encoding="utf-8", errors="replace")

    def test_no_current_directory_output_default(self):
        bad = []
        rx = re.compile(r"environ\.get\(\s*['\"](\w+)['\"]\s*,\s*['\"]\.['\"]\s*\)")
        for path, text in self._sources("*.py"):
            if path.name.startswith("test_"):
                continue
            bad += [f"{path.name}: {m.group(1)}" for m in rx.finditer(text) if m.group(1) not in ("TEMP", "TMP")]
        self.assertEqual(bad, [])

    def test_qapplication_tests_run_offscreen(self):
        bad = [path.name for path, text in self._sources("test_*.py")
               if re.search(r"^[^#\n]*QApplication\(", text, re.M) and "offscreen" not in text]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
