# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AE rows, with plain stand-ins (runs without FoamCAD).

- BUG-3737/3971 (R739): leaving a sketch with no edit added "FoamCAD: Sketch Regions" and "Sketch recompute".
- BUG-3587 (R717): the Line tool's "length can't be 0" refusal never reached FoamCAD's status bar or notices.
- BUG-3654 (R718): the Perspective split button showed no camera mode under the ribbon.
- BUG-4089: F5 in the main window did nothing and said nothing.
"""

from __future__ import annotations

import math
import re
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_APP.Console = SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                               PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_APP.addDocumentObserver = lambda *_: None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from foamcad.facade import dispatch  # noqa: E402
    from Gui import commands_display as display  # noqa: E402
    from Gui import ribbon, statusbar  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_SKETCHER_GUI = Path(__file__).resolve().parents[2] / "Sketcher" / "Gui"


class _P(SimpleNamespace):
    def __sub__(self, other):
        return _P(x=self.x - other.x, y=self.y - other.y, z=self.z - other.z)

    @property
    def Length(self):  # noqa: N802 - FoamApp.Vector spelling
        return (self.x ** 2 + self.y ** 2 + self.z ** 2) ** 0.5


class _Shape(SimpleNamespace):
    def isNull(self):  # noqa: N802 - Part API
        return False


def _region(width):
    corners = [(x, y, 0) for x in (0, width) for y in (0, 10)]
    box = SimpleNamespace(XMin=0, YMin=0, ZMin=0, XMax=width, YMax=10, ZMax=0, DiagonalLength=(width ** 2 + 100) ** 0.5)
    return _Shape(Faces=[1], Edges=[1] * 4, Volume=0.0, Area=10.0 * width, BoundBox=box, Placement=(0, 0),
                  Vertexes=[SimpleNamespace(Point=_P(x=x, y=y, z=z)) for x, y, z in corners])


class RegionSyncNoChange3737(unittest.TestCase):
    def test_unchanged_regions_are_no_change(self):
        text = dispatch.region_sync_no_change("Sketch", [], [("Sketch Region", _region(20), _region(20))])
        self.assertIn("No change", text)
        self.assertIn("CAD.SKETCH.REGION.SYNC", text)

    def test_a_changed_or_new_region_commits(self):
        self.assertEqual(dispatch.region_sync_no_change("Sketch", [], [("R", _region(20), _region(25))]), "")
        self.assertEqual(dispatch.region_sync_no_change("Sketch", ["R2"], [("R", _region(20), _region(20))]), "")
        self.assertEqual(dispatch.region_sync_no_change("Sketch", [], [("R", None, _region(20))]), "")

    def test_the_noop_rule_asks_it_for_region_syncs(self):
        source = Path(dispatch.__file__).read_text(encoding="utf-8")
        self.assertIn('command_id == "CAD.SKETCH.REGION.SYNC"', source)
        self.assertIn("return region_sync_no_change(", source)

    def test_leave_edit_opens_sketch_recompute_only_for_uncommitted_changes(self):
        """The stock unsetEdit always opened "Sketch recompute", so the visibility restore was an undo step; after an
        edit it was a second step, and one Ctrl+Z left the body at the edited size (BUG-3817/3613, PLAN-027 AK)."""
        cpp = (_SKETCHER_GUI / "ViewProviderSketch.cpp").read_text(encoding="utf-8")
        self.assertNotIn('App::AutoTransaction trans("Sketch recompute");', cpp)
        guard = re.search(r"if \(sketchDoc->hasPendingTransaction\(\)\) \{\s*trans\.emplace\(\"Sketch recompute\"\);", cpp)
        self.assertIsNotNone(guard)
        self.assertNotIn("editStartUndoId", cpp)


class ZeroLengthRefusal3587(unittest.TestCase):
    def test_refusal_text_reads_as_a_notice(self):
        self.assertEqual(statusbar.refusal_notice("The length of a line can't be 0."),
                         "[FoamCAD] Sketch tool: The length of a line can't be 0.\n")
        self.assertEqual(statusbar.refusal_notice(None), "")
        self.assertEqual(statusbar.refusal_notice("  "), "")

    def test_status_bar_watches_the_property_the_line_tool_sets(self):
        self.assertEqual(statusbar.REFUSAL_PROPERTY, "foamcadRefusal")
        source = Path(statusbar.__file__).read_text(encoding="utf-8")
        self.assertRegex(source, r"def install_statusbar[\s\S]*_watch_refusals\(window\)")
        header = (_SKETCHER_GUI / "DrawSketchHandlerLine.h").read_text(encoding="utf-8")
        lambda_body = header[header.index("auto tellZeroLength"):]
        lambda_body = lambda_body[:lambda_body.index("};")]
        self.assertRegex(lambda_body, r'setProperty\(\s*"foamcadRefusal"')


class CameraButton3654(unittest.TestCase):
    def test_camera_buttons_follow_the_view(self):
        self.assertIs(ribbon.camera_checked("Std_PerspectiveCamera", "Perspective"), True)
        self.assertIs(ribbon.camera_checked("Std_PerspectiveCamera", "Orthographic"), False)
        self.assertIs(ribbon.camera_checked("Std_OrthographicCamera", "Orthographic"), True)
        self.assertIsNone(ribbon.camera_checked("Std_PerspectiveCamera", ""))
        self.assertIsNone(ribbon.camera_checked("Std_ViewFitAll", "Perspective"))

    def test_command_state_reads_the_camera_not_a_dead_action(self):
        with patch.object(ribbon, "_camera_type", lambda: "Perspective"):
            self.assertIs(ribbon._command_checked("Std_PerspectiveCamera"), True)
            self.assertIs(ribbon._command_checked("Std_OrthographicCamera"), False)

    def test_a_checked_toggle_looks_checked(self):
        source = Path(ribbon.__file__).read_text(encoding="utf-8")
        self.assertIn("QToolButton:checked", source)


class RoundLabelSpots4086(unittest.TestCase):
    """BUG-4086: diameter labels sat on the height's spot or the view centre, so the leader ran across the part."""

    def test_labels_sit_outside_on_the_ray_through_each_circle(self):
        from foamcad.drawing import model_ext as X  # noqa: PLC0415

        spots = X.round_label_spots([(30.0, 30.0), (-30.0, -30.0)], 80.0, 7.0)
        for (x, y), (cu, cv) in zip(spots, [(30.0, 30.0), (-30.0, -30.0)]):
            self.assertAlmostEqual(math.hypot(x, y), 80.0)
            self.assertGreater(x * cu + y * cv, 0.0)

    def test_rays_keep_off_the_axes_where_the_overall_sizes_sit(self):
        from foamcad.drawing import model_ext as X  # noqa: PLC0415

        for x, y in X.round_label_spots([(40.0, 0.0), (0.0, 40.0), (0.0, 0.0), (0.0, 0.0)], 80.0, 7.0):
            angle = math.degrees(math.atan2(y, x)) % 90.0
            self.assertGreaterEqual(angle, 20.0 - 1e-9)
            self.assertLessEqual(angle, 70.0 + 1e-9)

    def test_labels_on_one_ray_step_apart(self):
        from foamcad.drawing import model_ext as X  # noqa: PLC0415

        a, b, c = X.round_label_spots([(0.0, 0.0), (10.0, 10.0), (20.0, 21.0)], 80.0, 7.0)
        self.assertAlmostEqual(math.hypot(*b) - math.hypot(*a), 7.0)
        self.assertAlmostEqual(math.hypot(*c) - math.hypot(*a), 14.0)

    def test_auto_dimension_looks_for_the_view_a_circle_faces(self):
        from foamcad.drawing import dims_ext  # noqa: PLC0415

        source = Path(dims_ext.__file__).read_text(encoding="utf-8")
        self.assertIn("_sibling_views(view)", source)
        self.assertIn("X.round_label_spots(", source)
        self.assertNotIn('"%s: no round hole faces %s, so no hole diameter was added"', source)


class RecomputeKey4089(unittest.TestCase):
    def test_f5_runs_or_says_why_not(self):
        self.assertEqual(display.recompute_key(True, True), "")
        self.assertIn("nothing to recompute", display.recompute_key(True, False))
        self.assertIn("open a document", display.recompute_key(False, False))

    def test_f5_is_claimed_from_the_stock_refresh(self):
        claimed = []
        with patch.object(display, "_claim_shortcut", lambda *a: claimed.append(a)):
            display.claim_recompute_shortcut()
        self.assertEqual(claimed[0][:4], ("Std_Refresh", "F5", "Recompute", "FoamCADRecomputeShortcut"))
        source = Path(display.__file__).read_text(encoding="utf-8")
        self.assertRegex(source, r"def install_tree_menu[\s\S]*claim_recompute_shortcut\(\)")

    def test_touched_objects_count_without_must_execute(self):
        doc = SimpleNamespace(Objects=[SimpleNamespace(State=["Touched"])])
        self.assertTrue(display._must_execute(doc))
        doc = SimpleNamespace(Objects=[SimpleNamespace(State=[])])
        self.assertFalse(display._must_execute(doc))


if __name__ == "__main__":
    unittest.main()
