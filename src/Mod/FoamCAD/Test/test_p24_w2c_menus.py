# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 2 lane 2-C: menus, minibar, gestures, shortcuts, command search, selection (pure CPython).

One case per register row the lane closes; each was written to fail on the base commit ecb46e4c85.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_MODULE = _HERE.parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(_MODULE / "Gui"))

import minibar as mb  # noqa: E402
import viewport_menu as vm  # noqa: E402
from gestures import CLICK_RADIUS_PX, RightButtonTracker, chord_navigates  # noqa: E402
from Gui import selection_tools as st  # noqa: E402
from Gui import shortcuts  # noqa: E402
from viewport_menu import Pick, labels, menu_model  # noqa: E402

D = "Doc"


class _Entry:
    def __init__(self, *subs, type_id="Part::Feature"):
        self.SubElementNames = tuple(subs)
        self.Object = type("Object", (), {"TypeId": type_id})()


def _menu(*picks, **state):
    selection = tuple(picks)
    return menu_model(selection, vm.scope_of(selection), state)


class DatumAndSketchMenus(unittest.TestCase):
    """BUG-2806 / BUG-2807: the menu and minibar follow what was picked."""

    BODY_ONLY = {"Subtract", "Split", "Make Component", "Name Volume", "Auto-Prep", "Cap Openings", "Move"}

    def test_a_datum_plane_is_not_offered_the_body_operations(self):
        plane = Pick(D, "DPlane", "", "PartDesign::Plane", "DPlane")
        self.assertEqual(vm.scope_of((plane,)), "Datum")
        shown = set(labels(_menu(plane)))
        self.assertFalse(self.BODY_ONLY & shown, sorted(self.BODY_ONLY & shown))
        self.assertIn("Sketch on plane", shown)
        self.assertIn("Datum: DPlane", shown)
        for type_id in ("App::Plane", "Part::DatumPlane", "PartDesign::Line", "App::Origin"):
            self.assertEqual(vm.scope_of((Pick(D, "X", "", type_id),)), "Datum", type_id)
        # a face of a datum shape is still the datum
        self.assertEqual(vm.scope_of((Pick(D, "DPlane", "Face1", "PartDesign::Plane"),)), "Datum")

    def test_a_whole_sketch_gets_sketch_rows(self):
        sketch = Pick(D, "Sk", "", "Sketcher::SketchObject", "Sk")
        self.assertEqual(vm.scope_of((sketch,)), "Sketch")
        shown = set(labels(_menu(sketch)))
        self.assertFalse(self.BODY_ONLY & shown, sorted(self.BODY_ONLY & shown))
        self.assertIn("Edit sketch", shown)
        self.assertIn("Pull", shown)  # Pull Sketch Region

    def test_a_sketch_edge_is_not_offered_solid_edge_tools(self):
        for sub in ("Edge1", ";g1;SKT.Edge1"):
            pick = Pick(D, "Sk", sub, "Sketcher::SketchObject", "Sk")
            self.assertEqual(vm.scope_of((pick,)), "SketchEdge")
            shown = set(labels(_menu(pick)))
            self.assertFalse({"Round", "Chamfer", "Edge Ring", "Edge Loop"} & shown, sub)
            self.assertIn("Edit sketch", shown)
            self.assertIn("Sketch edge: Sk", shown)

    def test_a_mapped_element_name_is_not_a_link_path(self):
        self.assertEqual(vm.path_of(";g1;SKT.Edge1"), "")
        self.assertEqual(vm.path_of("Link.Face3"), "Link.")
        self.assertEqual(vm.path_of("Link.;g2;F.Face3"), "Link.")

    def test_the_filter_still_sees_sketches_as_bodies_and_sketch_edges_as_edges(self):
        sketch = Pick(D, "Sk", "", "Sketcher::SketchObject", "Sk")
        self.assertEqual(vm.kind_of_item(sketch), "Body")
        self.assertEqual(vm.kind_of_item(Pick(D, "Sk", "Edge2", "Sketcher::SketchObject")), "Edge")

    def test_minibar_rows_for_datum_sketch_and_sketch_edge(self):
        self.assertEqual(mb.selection_kinds([_Entry(type_id="PartDesign::Plane")]), ("Datum",))
        self.assertEqual(mb.selection_kinds([_Entry(type_id="Sketcher::SketchObject")]), ("Sketch",))
        self.assertEqual(mb.selection_kinds([_Entry("Edge1", type_id="Sketcher::SketchObject")]), ("SketchEdge",))
        sketch = [r[0] for r in mb.actions_for_entries([_Entry(type_id="Sketcher::SketchObject")])]
        self.assertNotIn("Subtract", sketch)
        self.assertNotIn("Split", sketch)
        self.assertIn("Pull", sketch)
        edge = [r[0] for r in mb.actions_for_entries([_Entry("Edge1", type_id="Sketcher::SketchObject")])]
        self.assertNotIn("Round", edge)
        self.assertNotIn("Chamfer", edge)
        datum = [r[0] for r in mb.actions_for_entries([_Entry(type_id="App::Plane")])]
        self.assertFalse({"Subtract", "Split", "Move"} & set(datum), datum)

    def test_refined_kinds_name_the_base_kind_tools_accept(self):
        self.assertEqual(mb.BASE_KIND["Sketch"], "Body")
        self.assertEqual(mb.BASE_KIND["SketchEdge"], "Edge")
        self.assertEqual(mb.BASE_KIND["Datum"], "Body")


class LinkedFaceWarning(unittest.TestCase):
    """BUG-2900: a face of a linked component says that its definition is shared."""

    def test_warning_row_and_tooltips(self):
        pick = Pick(D, "Comp", "Lnk.Face2", "App::Part", "Comp")
        rows = _menu(pick)
        warn = [r for r in rows if r.label.startswith("Shared definition")]
        self.assertEqual(len(warn), 1)
        self.assertFalse(warn[0].enabled)
        pull = next(r for r in rows if r.key == "FoamCAD_Pull")
        self.assertIn("every occurrence", pull.reason)
        delete = next(r for r in rows if r.key == "FoamCAD_Delete")
        self.assertIn("every occurrence", delete.reason)

    def test_a_face_of_a_top_level_link_warns_too(self):
        rows = _menu(Pick(D, "Lnk", "Face6", "App::Link", "Lnk"))
        self.assertEqual(len([r for r in rows if r.label.startswith("Shared definition")]), 1)

    def test_a_plain_face_has_no_warning(self):
        rows = _menu(Pick(D, "Box", "Face2", "Part::Feature", "Box"))
        self.assertFalse([r for r in rows if r.label.startswith("Shared definition")])


class MenuHeight(unittest.TestCase):
    """BUG-2879: no menu taller than 768 px; the face menu keeps its rows in a few submenus."""

    def test_face_menu_top_level_fits(self):
        state = {"candidates": 3, "features": {"hide_faces"}, "focus_active": True, "any_hidden": True,
                 "repeat": ("FoamCAD_Pull", "Pull"), "isolated": True}
        rows = _menu(Pick(D, "Box", "Face2", "Part::Feature", "Box"), **state)
        top = [r for r in rows if r.key != "-"]
        # 22 px a row plus the separators and the two rows gestures adds: 768 px allows 30 rows
        self.assertLessEqual(len(top) + 2, vm.MAX_TOP_ROWS)
        self.assertLessEqual(vm.MAX_TOP_ROWS * vm.ROW_PX + 8 * vm.SEPARATOR_PX, 768)

    def test_overflow_moves_into_more(self):
        rows = [vm.Row("r%d" % i, "@x%d" % i) for i in range(40)]
        out = vm.fit_rows(rows, 20)
        self.assertEqual(len(out), 20)
        self.assertEqual(out[-1].label, "More")
        self.assertEqual(len(out[-1].children), 21)
        self.assertEqual(labels(out)[:19], ["r%d" % i for i in range(19)])


class SelectThroughDuplicates(unittest.TestCase):
    """BUG-2880: the Select-through submenu lists each candidate once."""

    def test_unique_candidates(self):
        picks = [Pick(D, "Cyl", "Face1", "", "Cyl"), Pick(D, "Cyl", "Face1", "", "Cyl"),
                 Pick(D, "DPlane", "", "", "DPlane"), Pick(D, "DPlane", "", "", "DPlane"),
                 Pick(D, "Box", "Face2", "", "Box"), Pick(D, "Box", ";g1;F.Face2", "", "Box")]
        self.assertEqual([(p.object, p.subname) for p in vm.unique_candidates(picks)],
                         [("Cyl", "Face1"), ("DPlane", ""), ("Box", "Face2")])


class TreeMenuTidy(unittest.TestCase):
    """BUG-2878: the model tree's menu drops duplicates and developer rows."""

    def test_drops(self):
        texts = ["Rename/Comment", "Rename", "Copy", "Copy Selected", "Paste", "Paste", "Go to Linked Object",
                 "Go to Linked Object", "Send to Python Console", "Mark to Recompute", "Toggle Freeze",
                 "Expression Actions", "Link Actions", "Delete", "Hide"]
        keep = [t for i, t in enumerate(texts) if i not in vm.tree_menu_drops(texts)]
        self.assertEqual(keep, ["Rename", "Copy", "Paste", "Go to Linked Object", "Delete", "Hide"])
        self.assertEqual(vm.tree_menu_drops(texts, developer=True), [0, 3, 5, 7])


class NativeMenuRow(unittest.TestCase):
    """BUG-2881: the switch row no longer says 'Use FoamCAD native RMB menu'."""

    def test_label(self):
        source = (_MODULE / "Gui" / "gestures.py").read_text(encoding="utf-8")
        self.assertNotIn("native RMB menu", source)
        self.assertEqual(vm.STANDARD_MENU_ROW, "Use the standard view menu")
        self.assertIn("STANDARD_MENU_ROW", source)


class ModifiedRightClick(unittest.TestCase):
    """BUG-2891: Ctrl/Shift+right click opens the FoamCAD menu; a Ctrl/Shift+right drag still navigates."""

    def test_chord_click_opens_the_menu(self):
        t = RightButtonTracker()
        self.assertEqual(t.press(True, True, False, False, (100, 100), chord=True), "hold")
        self.assertEqual(t.move((101, 100)), "pass")
        self.assertEqual(t.release((101, 100)), "menu")

    def test_chord_drag_is_given_back(self):
        t = RightButtonTracker()
        t.press(True, True, False, False, (100, 100), chord=True)
        self.assertEqual(t.move((100 + CLICK_RADIUS_PX + 1, 100)), "replay")
        self.assertEqual(t.release((140, 100)), "pass")

    def test_a_chord_drag_with_no_navigation_meaning_is_swallowed(self):
        t = RightButtonTracker()  # e.g. Ctrl+right in Blender: held, no replay, no stock menu on release
        t.press(True, True, False, False, (100, 100), chord=False)
        self.assertEqual(t.move((140, 100)), "pass")
        self.assertEqual(t.release((140, 100)), "swallow")

    def test_which_styles_navigate_with_a_chord(self):
        self.assertTrue(chord_navigates("Gui::CADNavigationStyle", "Ctrl"))
        self.assertTrue(chord_navigates("", "Shift"))  # empty is FoamCAD's default, CAD
        self.assertTrue(chord_navigates("Gui::OpenCascadeNavigationStyle", "Ctrl"))
        self.assertFalse(chord_navigates("Gui::OpenCascadeNavigationStyle", "Shift"))
        self.assertFalse(chord_navigates("Gui::BlenderNavigationStyle", "Ctrl"))
        self.assertFalse(chord_navigates("Gui::InventorNavigationStyle", "Shift"))

    def test_plain_hold_ignores_moves(self):
        t = RightButtonTracker()
        t.press(True, True, False, False, (100, 100))
        self.assertEqual(t.move((150, 100)), "pass")
        self.assertEqual(t.release((150, 100)), "swallow")


class EscClearsSelection(unittest.TestCase):
    """BUG-2815: Esc with no tool, no form and no edit clears the selection."""

    def test_rule(self):
        from gestures import esc_clears_selection
        self.assertTrue(esc_clears_selection(idle=True, viewport=True, has_selection=True))
        self.assertFalse(esc_clears_selection(idle=False, viewport=True, has_selection=True))
        self.assertFalse(esc_clears_selection(idle=True, viewport=False, has_selection=True))
        self.assertFalse(esc_clears_selection(idle=True, viewport=True, has_selection=False))


class ShortcutNormalize(unittest.TestCase):
    """BUG-2893: comma and plus keys; the real Esc / F11 overlaps."""

    def test_comma_and_plus(self):
        self.assertEqual(shortcuts.normalize("Ctrl+,"), "Ctrl+,")

    def test_the_customize_close_name_goes_to_close_not_help(self):
        """M7 D-B028-2: FoamCADCustomizeClose sat on the Help button."""
        self.assertEqual(shortcuts.close_index(["&Help", "&Close"]), 1)
        self.assertEqual(shortcuts.close_index(["Close", "Help"]), 0)
        self.assertEqual(shortcuts.close_index(["Hilfe", "Schliessen"]), 1)
        self.assertEqual(shortcuts.normalize("Ctrl++"), "Ctrl++")
        self.assertEqual(shortcuts.normalize("ctrl+shift+p"), "Ctrl+Shift+P")
        self.assertEqual(shortcuts.normalize("Ctrl+K, Ctrl+S"), "Ctrl+K, Ctrl+S")
        self.assertEqual(shortcuts.normalize("Ctrl+,, X"), "Ctrl+,, X")
        rows = [("Std", "Ctrl+,", "Preferences", "Std_DlgPreferences"), ("Std", "Ctrl++", "Zoom In", "Std_ViewZoomIn")]
        self.assertEqual(shortcuts.find_conflicts(rows), {})

    def test_esc_select_and_toggle_navigation_are_disjoint(self):
        rows = [("3D view (single key)", "Esc", "Select", "Select"),
                ("Std", "Esc", "Toggle Navigation/Edit Mode", "Std_ToggleNavigation")]
        self.assertEqual(shortcuts.find_conflicts(rows), {})

    def test_f11_moves_off_step_into(self):
        self.assertEqual(shortcuts.BUILTIN_REASSIGN["Std_MacroStepInto"][0], "F11")
        new = shortcuts.BUILTIN_REASSIGN["Std_MacroStepInto"][1]
        self.assertNotEqual(shortcuts.normalize(new), "F11")

    def test_the_plan_moves_step_into_even_before_its_action_exists(self):
        full = [("Std", "F11", "Fullscreen", "Std_ViewFullscreen")]
        # at start-up the macro menu's actions are not built yet, so Step Into has no row
        self.assertEqual(shortcuts.reassign_plan(full), [("Std_MacroStepInto", "Ctrl+F11")])
        self.assertEqual(shortcuts.reassign_plan(full + [("Std", "F11", "Step Into", "Std_MacroStepInto")]),
                         [("Std_MacroStepInto", "Ctrl+F11")])

    def test_the_plan_leaves_a_user_choice_and_a_taken_key_alone(self):
        rows = [("Std", "F11", "Step Into", "Std_MacroStepInto")]
        self.assertEqual(shortcuts.reassign_plan(rows, {"Std_MacroStepInto"}), [])
        self.assertEqual(shortcuts.reassign_plan([("Std", "F5", "Step Into", "Std_MacroStepInto")]), [])
        self.assertEqual(shortcuts.reassign_plan(rows + [("Std", "Ctrl+F11", "Other", "Std_Other")]), [])


class CommandSearchNonModal(unittest.TestCase):
    """BUG-2898: S opens Find command without blocking the application."""

    def test_no_exec(self):
        tree = ast.parse((_MODULE / "Gui" / "command_search.py").read_text(encoding="utf-8"))
        calls = {getattr(n.func, "attr", "") for n in ast.walk(tree) if isinstance(n, ast.Call)}
        names = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        self.assertNotIn("exec", names | calls)
        self.assertNotIn("exec_", names | calls)
        self.assertIn("show", calls)


class SelectAllSkipsDatums(unittest.TestCase):
    """BUG-2892: Ctrl+A leaves origins and datums out."""

    def test_is_datum(self):
        for type_id in ("App::Origin", "App::Line", "App::Plane", "App::Point", "PartDesign::Plane",
                        "Part::DatumPlane", "PartDesign::CoordinateSystem", "App::LocalCoordinateSystem"):
            self.assertTrue(st.is_datum_type(type_id), type_id)
        for type_id in ("Part::Feature", "PartDesign::Body", "Sketcher::SketchObject", "App::Part", "App::Link"):
            self.assertFalse(st.is_datum_type(type_id), type_id)

    def test_object_path_of_a_sub_name(self):
        # native select-all maps a Body's children to sub-paths of the Body; the object part is resolved
        self.assertEqual(st.object_path("Origin.X_Axis."), "Origin.X_Axis.")
        self.assertEqual(st.object_path("Box.Face3"), "Box.")
        self.assertEqual(st.object_path("Face3"), "")
        self.assertEqual(st.object_path(""), "")


class HoverReadout(unittest.TestCase):
    """BUG-2890: the status bar names what is under the pointer."""

    def test_text(self):
        self.assertEqual(st.hover_text("Box", "Face3"), "Face 3 of Box")
        self.assertEqual(st.hover_text("Box", ""), "Box")
        self.assertEqual(st.hover_text("Comp", "Lnk.Edge12"), "Edge 12 of Comp")
        self.assertEqual(st.hover_text("Sk", ";g1;SKT.Vertex2"), "Vertex 2 of Sk")
        self.assertEqual(st.hover_text("", ""), "")


class MinibarFacesOnTwoBodies(unittest.TestCase):
    """BUG-2899: faces or edges on two bodies get the rows the menu offers."""

    def test_rows(self):
        faces = [r[0] for r in mb.actions_for_entries([_Entry("Face1"), _Entry("Face2")])]
        self.assertEqual(faces, ["Offset", "Fill", "Measure"])
        edges = [r[0] for r in mb.actions_for_entries([_Entry("Edge1"), _Entry("Edge4")])]
        self.assertEqual(edges, ["Round", "Chamfer", "Measure"])
        self.assertEqual(mb.actions_for_entries([_Entry("Face1"), _Entry("Edge1")]), ())
        self.assertEqual(mb.actions_for_entries([_Entry("Face1"), _Entry("Face1")], "cfd"), ())


if __name__ == "__main__":
    unittest.main()
