# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 lane C1: the Sketcher ports, read as source.

Each test pins one upstream port (row id in the name) so a later edit that drops
it fails here; the live behaviour is checked by `p29_c1_sketcher_check.py`
(FoamCADCmd) and the GUI checks named in the lane notes.

Runs without FoamCAD.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

_SRC = Path(__file__).resolve().parents[3]
_SKETCHER = _SRC / "Mod" / "Sketcher"


def _read(*parts: str) -> str:
    return _SRC.joinpath(*parts).read_text(encoding="utf-8")


def _sk(*parts: str) -> str:
    return _SKETCHER.joinpath(*parts).read_text(encoding="utf-8")


def _body(text: str, signature: str) -> str:
    """The brace-balanced body that follows `signature`."""
    start = text.index("{", text.index(signature))
    depth = 0
    for i in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[start:i + 1]
    raise AssertionError("unbalanced body: " + signature)


class TestP29_097_Precision(unittest.TestCase):
    """07c7628a88: constraint values were written into the command with %f (six decimals)."""

    _VALUE_CALL = re.compile(r"(?:addConstraint|setDatum)\([^\n]*%f")

    def test_constraint_commands_keep_full_precision(self):
        for name in ("CommandConstraints.cpp", "EditDatumDialog.cpp"):
            text = _sk("Gui", name)
            self.assertEqual(self._VALUE_CALL.findall(text), [], name)
            self.assertIn("%.17g", text, name)

    def test_measure_length_and_area_are_double(self):
        text = _read("Mod", "Part", "App", "MeasureClient.cpp")
        self.assertIn("static double getLength(TopoDS_Shape& wire)", text)
        self.assertIn("static double getFaceArea(TopoDS_Shape& face)", text)

    def test_angle_of_a_perpendicular_pair_is_exactly_right(self):
        text = _sk("Gui", "CommandConstraints.cpp")
        self.assertIn("ActAngle = std::numbers::pi / 2;", text)


class TestP29_Rendering(unittest.TestCase):
    """e0f01d52ef / 0c1e5e39c5 / 5025b22ed8: labels, grid and constraint icons over a support face."""

    def test_datum_label_keeps_local_z(self):
        self.assertIn("sketch-local Z carried by their", _read("Gui", "SoDatumLabel.cpp"))

    def test_grid_is_lifted_above_the_support(self):
        self.assertIn("GRID_Z_OFFSET", _read("Mod", "Part", "Gui", "ViewProviderGridExtension.cpp"))

    def test_constraint_icons_render_in_an_annotation(self):
        self.assertIn("constrAnnotation->addChild(editModeScenegraphNodes.constrGroup);",
                      _sk("Gui", "EditModeConstraintCoinManager.cpp"))


class TestP29_110_ToolbarState(unittest.TestCase):
    def test_hidden_toolbars_are_not_saved_as_shown(self):
        self.assertIn("return !action->isVisible();", _read("Gui", "ToolBarManager.cpp"))


class TestP29_140_046_External(unittest.TestCase):
    def test_external_construction_flips_defining(self):
        self.assertIn("egf->setFlag(ExternalGeometryExtension::Defining, !on);", _sk("App", "SketchObject.cpp"))

    def test_carbon_copy_allows_unaligned_and_has_its_test(self):
        self.assertIn("setAllowUnaligned", _sk("App", "SketchObject.pyi"))
        self.assertTrue((_SKETCHER / "SketcherTests" / "TestSketchCarbonCopyReverseMapping.py").exists())


class TestP29_161_Crashes(unittest.TestCase):
    def test_redraw_and_context_menu(self):
        self.assertEqual(_sk("Gui", "EditModeGeometryCoinManager.cpp").count("setNum(0)"), 3)
        vps = _sk("Gui", "ViewProviderSketch.cpp")
        self.assertIn("void ViewProviderSketch::generateContextMenu(const Gui::View3DInventorViewer* viewer)", vps)
        self.assertIn("QMenu contextMenu(viewer->getGLWidget());", vps)

    def test_external_inconsistency_throws_instead_of_asserting(self):
        self.assertEqual(_sk("App", "SketchObject.cpp")
                         .count('throw Base::RuntimeError("Inconsistency with external geometries")'), 2)

    def test_copy_remaps_each_geometry_once(self):
        self.assertIn("std::unordered_map<int, int> copiedGeoIds;", _sk("Gui", "CommandSketcherTools.cpp"))


class TestP29_166_Merge(unittest.TestCase):
    def test_merge_imports_externals_and_remaps(self):
        text = _sk("Gui", "Command.cpp")
        self.assertIn("std::map<int, int> importExternalGeometry(", text)
        self.assertIn("auto remapGeoId =", text)
        # BUG-2772 stays fixed: the bases advance by count, a sketch without constraints adds nothing to shift
        self.assertIn("baseConstraints = afterConstraints;", text)
        self.assertIn("if (addedConstraints > 0) {", text)


class TestP29_167_Offset(unittest.TestCase):
    def test_construction_line_is_coincident_with_the_start(self):
        text = _sk("Gui", "DrawSketchHandlerOffset.h")
        self.assertIn("conList2.append(Sketcher.Constraint('Coincident',", text)
        self.assertIn('<< curve[j] << ",1))\\n";', text)


class TestP29_157_TrimConic(unittest.TestCase):
    def test_trim_reattaches_internal_alignment_of_a_conic(self):
        text = _sk("App", "SketchObject.cpp")
        self.assertIn("newCon->Second = newIds.front();", text)
        self.assertIn("if (siblingGeoId >= 0) {", text)
        body = _body(text, "int SketchObject::trim(int GeoId, const Base::Vector3d& point)")
        self.assertEqual(body.count("delGeometry(GeoId, DeleteOption::IncludeInternalGeometry);"), 2)


class TestP29_158_FilletHint(unittest.TestCase):
    def test_a_curve_vertex_explains_itself(self):
        text = _sk("Gui", "DrawSketchHandlerFillet.h")
        self.assertIn("bool isPointFilletPossible(int vertexId) const", text)
        self.assertIn('tr("Fillet/chamfer not possible")', text)


class TestP29_153_PointPointLine(unittest.TestCase):
    def test_solver_and_python_take_point_point_line(self):
        self.assertIn("int addConstraintPerpendicular(Point& l1p1, Point& l1p2, Line& l2",
                      _sk("App", "planegcs", "GCS.h"))
        self.assertIn("int Sketch::addPerpendicularConstraint(int geoId1, PointPos pos1, int geoId2, PointPos pos2, "
                      "int geoId3)", _sk("App", "Sketch.cpp"))
        self.assertIn("constraint->Third = intArg5;", _sk("App", "ConstraintPyImp.cpp"))



class TestBug4031_ChamferWithoutTrim(unittest.TestCase):
    """BUG-4031: a chamfer without trim wrote Coincident constraints with PointPos none."""

    def test_untrimmed_chamfer_ties_line_ends_to_arc_ends(self):
        text = _sk("App", "SketchObject.cpp")
        chamfer = text[text.index("if (chamfer) {", text.index("int SketchObject::fillet(int GeoId1")):]
        untrimmed = _body(chamfer, "else")
        self.assertIn("coinc1->FirstPos = PointPos::start;", untrimmed)
        self.assertIn("coinc2->FirstPos = PointPos::end;", untrimmed)
        head = chamfer[:chamfer.index("if (trim)")]
        self.assertNotIn("FirstPos = filletPosId", head)

    def test_sketcher_app_test_exists(self):
        self.assertIn("def testChamferWithoutTrim(self):", _sk("SketcherTests", "TestSketchFillet.py"))


class TestBug4034_MergeCopiesExpressions(unittest.TestCase):
    """BUG-4034: addCopyOfConstraints counted after setValues, so its expression-copy loop never ran."""

    def test_loop_starts_at_the_count_before_the_copies(self):
        body = _body(_sk("App", "SketchObject.cpp"), "int SketchObject::addCopyOfConstraints(const SketchObject& orig)")
        count = body.index("const std::size_t valssize = vals.size();")
        self.assertLess(count, body.index("this->Constraints.setValues(std::move(newVals));"))
        self.assertIn("for (std::size_t i = valssize, j = 0; i < uvals.size(); i++, j++)", body)
        self.assertNotIn("uvalssize", body)

    def test_gui_check_is_installed(self):
        self.assertIn("Test/bug4034_merge_expressions_p29_gui_check.py", _read("Mod", "FoamCAD", "CMakeLists.txt"))

if __name__ == "__main__":
    unittest.main()
