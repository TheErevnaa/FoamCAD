# SPDX-License-Identifier: LGPL-2.1-or-later
"""B1: Boundary Boss, Rib, Thread, Scale, Split Line, Dome and Wrap.

Plain CPython: no FoamCAD or Qt. The panel-to-parameter mapping, the registration of each operation (declared
parameters, handler, matrix row, ribbon button, command, stock icon) and the refusals the panel raises. The
geometry is `b1_*_check.py` (FoamCADCmd), the live panels `b1_features_gui_check.py`.
"""

from __future__ import annotations

import csv
import re
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Test.test_gui_publish import _stub_foamcad  # noqa: E402

_stub_foamcad()

from Gui import icon_map, ribbon_spec  # noqa: E402
from Gui import solid_feature_params as sp  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402
from foamcad.facade.params import DECLARED  # noqa: E402

REPO = MODULE.parents[2]
OPS = {
    "CAD.RIB": ("FoamCAD_Rib", "rib"),
    "CAD.SCALE": ("FoamCAD_Scale", "scalebody"),
    "CAD.THREAD": ("FoamCAD_Thread", "threadfeat"),
    "CAD.DOME": ("FoamCAD_Dome", "dome"),
    "CAD.SPLIT_LINE": ("FoamCAD_SplitLine", "splitline"),
    "CAD.WRAP": ("FoamCAD_Wrap", "wrapsketch"),
    "CAD.BOUNDARY.BOSS": ("FoamCAD_BoundaryBoss", "boundaryboss"),
}


def mm(value):
    return Quantity(value, "mm")


def deg(value):
    return Quantity(value, "deg")


class Registration(unittest.TestCase):
    def test_every_operation_declares_its_parameters(self):
        for op in OPS:
            with self.subTest(op=op):
                self.assertIn(op, DECLARED)
                self.assertTrue(DECLARED[op])

    def test_every_operation_has_a_handler(self):
        from foamcad.cad.handlers import _all_handlers

        handlers = _all_handlers()
        for op in OPS:
            with self.subTest(op=op):
                self.assertIn(op, handlers)

    def test_every_operation_has_a_matrix_row(self):
        with open(MODULE / "Resources" / "capability-assurance-matrix.csv", newline="", encoding="utf-8") as handle:
            rows = {row["operation_id"] for row in csv.DictReader(handle)}
        self.assertLessEqual(set(OPS), rows)

    def test_the_design_tab_carries_one_features_group_with_all_seven(self):
        group = [g for g in ribbon_spec.TAB_BY_LABEL["Design"].groups if g.label == "Features"]
        self.assertEqual(len(group), 1)
        found = {b.action: b.facade for b in group[0].buttons}
        self.assertEqual(found, {command: op for op, (command, _) in OPS.items()})

    def test_every_command_is_defined_with_its_operation_and_a_stock_icon(self):
        source = (MODULE / "Gui" / "commands_solid_features.py").read_text(encoding="utf-8")
        registered = dict(re.findall(r'"(FoamCAD_\w+)": (\w+),', source))
        for op, (command, icon) in OPS.items():
            with self.subTest(op=op):
                self.assertIn(command, registered)
                self.assertIn('operation_id = "%s"' % op, source)
                self.assertIn('icon_key = "%s"' % icon, source)
                self.assertIn(icon, icon_map.ICON_MAP)
                self.assertTrue((REPO / icon_map.ICON_MAP[icon]).is_file(), icon_map.ICON_MAP[icon])

    def test_the_icons_are_distinct(self):
        files = [icon_map.ICON_MAP[icon] for _, icon in OPS.values()]
        self.assertEqual(len(set(files)), len(files))

    def test_the_operations_preview(self):
        from foamcad.facade.preview import GEOMETRY_COMMANDS

        self.assertLessEqual(set(OPS), GEOMETRY_COMMANDS)

    def test_the_ribbon_routes_list_every_button(self):
        text = (MODULE / "Test" / "mcp_coverage" / "ribbon_routes.csv").read_text(encoding="utf-8")
        for op, (command, _) in OPS.items():
            with self.subTest(op=op):
                self.assertRegex(text, r"%s,wired,%s," % (command, re.escape(op)))


class Mapping(unittest.TestCase):
    def test_rib(self):
        values = {"thickness": mm(3), "direction": "parallel", "side": "both", "draft": deg(0), "extend": True, "flip": False,
                  "name": "Rib"}
        self.assertEqual(sp.rib_params(values, "Plate", "Sketch"),
                         {"base": "Plate", "profile": "Sketch", "thickness": mm(3), "direction": "parallel", "side": "both",
                          "name": "Rib"})
        values.update(draft=deg(2), extend=False, flip=True, name="")
        params = sp.rib_params(values, "Plate", "Sketch")
        self.assertEqual((params["draft"], params["extend"], params["flip"], "name" in params), (deg(2), False, True, False))
        with self.assertRaisesRegex(ValueError, "Thickness must be greater than zero"):
            sp.rib_params(dict(values, thickness=mm(0)), "Plate", "Sketch")

    def test_scale_uniform_and_per_axis(self):
        values = {"factor": 2.0, "factors": "", "about": "Origin", "copy": False, "name": ""}
        self.assertEqual(sp.scale_params(values, ["A"]), {"target": ["A"], "factor": 2.0, "about": "origin"})  # D18
        axis = sp.scale_params(dict(values, factors="1, 2, 3", about="Centroid", copy=True), ["A", "B"])
        self.assertEqual(axis, {"target": ["A", "B"], "factors": [1.0, 2.0, 3.0], "about": "centre_of_mass", "copy": True})

    def test_scale_refusals_name_the_field(self):
        values = {"factors": "1, 2", "factor": 1.0}
        with self.assertRaisesRegex(ValueError, "Factors: give 3 numbers"):
            sp.scale_params(values, ["A"])
        with self.assertRaisesRegex(ValueError, "Factors: write numbers"):
            sp.scale_params(dict(values, factors="a, b, c"), ["A"])
        with self.assertRaisesRegex(ValueError, "greater than zero"):
            sp.scale_params(dict(values, factors="1, -1, 1"), ["A"])
        with self.assertRaisesRegex(ValueError, "greater than zero"):
            sp.scale_params({"factors": "", "factor": 0.0}, ["A"])
        with self.assertRaisesRegex(ValueError, "select the body"):
            sp.scale_params({"factors": "", "factor": 2.0}, [])

    def test_thread_blank_means_the_handler_default(self):
        values = {"size": "", "length": mm(0), "pitch": mm(0), "hand": "right", "from_end": "start", "cosmetic": False,
                  "name": ""}
        self.assertEqual(sp.thread_params(values, "Rod.Face1"), {"face": "Rod.Face1", "hand": "right", "from_end": "start"})
        values.update(size="M8x1.25", length=mm(12), pitch=mm(1), hand="left", cosmetic=True)
        params = sp.thread_params(values, "Rod.Face1")
        self.assertEqual((params["size"], params["length"], params["pitch"], params["hand"], params["cosmetic"]),
                         ("M8x1.25", mm(12), mm(1), "left", True))

    def test_dome(self):
        values = {"height": mm(5), "reverse": True, "elliptical": False, "continuous": False, "name": "Cap"}
        self.assertEqual(sp.dome_params(values, "Box.Face6"),
                         {"face": "Box.Face6", "height": mm(5), "reverse": True, "name": "Cap"})
        with self.assertRaisesRegex(ValueError, "Height must be greater than zero"):
            sp.dome_params(dict(values, height=mm(0)), "Box.Face6")

    def test_split_line_modes(self):
        base = {"plane": "XY", "offset": mm(0), "direction": "", "through": False, "name": ""}
        project = sp.split_params(dict(base, mode="project", through=True, direction="-z"), "Part", "Sk")
        self.assertEqual(project, {"target": "Part", "mode": "project", "tool": "Sk", "through": True, "direction": "-Z"})
        cut = sp.split_params(dict(base, mode="intersect", plane="XZ", offset=mm(4), direction="z"), "Part")
        self.assertEqual(cut, {"target": "Part", "mode": "intersect", "plane": "XZ", "offset": mm(4)})
        face = sp.split_params(dict(base, mode="intersect", plane="Picked face or body"), "Part", "Tool.Face1")
        self.assertEqual(face["tool"], "Tool.Face1")
        sil = sp.split_params(dict(base, mode="silhouette", direction="1, 0, 0"), "Part", faces=["Part.Face2"])
        self.assertEqual((sil["direction"], sil["faces"]), ([1.0, 0.0, 0.0], ["Part.Face2"]))

    def test_split_line_refusals(self):
        base = {"plane": "Picked face or body", "offset": mm(0), "direction": "", "through": False}
        with self.assertRaisesRegex(ValueError, "sketch or curve to project"):
            sp.split_params(dict(base, mode="project"), "Part")
        with self.assertRaisesRegex(ValueError, "pick a face or body"):
            sp.split_params(dict(base, mode="intersect"), "Part")
        with self.assertRaisesRegex(ValueError, "Direction: give 3 numbers"):
            sp.split_params(dict(base, mode="silhouette", direction="1, 0"), "Part")

    def test_wrap_scribe_has_no_depth(self):
        values = {"mode": "scribe", "depth": mm(0), "angle": deg(0), "name": ""}
        self.assertEqual(sp.wrap_params(values, "Can.Face1", "Logo"), {"face": "Can.Face1", "sketch": "Logo", "mode": "scribe"})
        raised = sp.wrap_params(dict(values, mode="emboss", depth=mm(1), angle=deg(30)), "Can.Face1", "Logo")
        self.assertEqual((raised["depth"], raised["angle"]), (mm(1), deg(30)))
        with self.assertRaisesRegex(ValueError, "Depth must be greater than zero"):
            sp.wrap_params(dict(values, mode="deboss"), "Can.Face1", "Logo")

    def test_boundary_boss_modes(self):
        values = {"mode": "sections", "result": "base", "ruled": True, "target": "", "guides": "G1, G2",
                  "guide_tolerance": mm(0.02), "name": "Boss"}
        params = sp.boundary_params(values, ["S1", "S2"])
        self.assertEqual(params, {"mode": "sections", "result": "base", "sections": ["S1", "S2"], "ruled": True,
                                  "guides": ["G1", "G2"], "guide_tolerance": mm(0.02), "name": "Boss"})
        loops = sp.boundary_params(dict(values, mode="boundaries", result="cut", target="Block"), ["L1", "L2", "L3"])
        self.assertEqual((loops["boundaries"], loops["target"], "sections" in loops), (["L1", "L2", "L3"], "Block", False))

    def test_boundary_boss_refusals(self):
        values = {"mode": "sections", "result": "boss", "target": "", "guides": "", "ruled": False}
        with self.assertRaisesRegex(ValueError, "two or more closed section"):
            sp.boundary_params(values, ["S1"])
        with self.assertRaisesRegex(ValueError, "name the solid to fuse into"):
            sp.boundary_params(values, ["S1", "S2"])
        with self.assertRaisesRegex(ValueError, "name the solid to cut into"):
            sp.boundary_params(dict(values, result="cut"), ["S1", "S2"])
        with self.assertRaisesRegex(ValueError, "boundary loops"):
            sp.boundary_params(dict(values, mode="boundaries", result="base"), [])


if __name__ == "__main__":
    unittest.main()
