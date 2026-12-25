# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A5-33 / A5-22: BIM forms take picks and view clicks (plain CPython, no Qt)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui import bim_panel, bim_points  # noqa: E402


class TestBimPickFields(unittest.TestCase):
    def test_reference_fields_are_pick_fields(self):
        kinds = {(tool, f["name"]): (f["kind"], f.get("limit"))
                 for tool, row in bim_panel.TOOLS.items() for f in row["fields"]}
        self.assertEqual(kinds[("Window", "wall")], ("pick", 1))
        self.assertEqual(kinds[("Door", "wall")], ("pick", 1))
        self.assertEqual(kinds[("Roof", "base")], ("pick", 1))
        for tool, name in (("Space", "boundaries"), ("SectionPlane", "objects"), ("Project", "members"),
                           ("Site", "members"), ("Building", "members")):
            self.assertEqual(kinds[(tool, name)], ("pick", 0), (tool, name))

    def test_forms_offer_level_base_and_class(self):  # PLAN-021 A5-34
        names = {tool: [f["name"] for f in row["fields"]] for tool, row in bim_panel.TOOLS.items()}
        for tool in ("Wall", "Column", "Beam", "Slab", "Space", "Roof", "Stairs", "Grid"):
            self.assertIn("level", names[tool], tool)
        for tool in ("Wall", "Column", "Beam", "Slab", "Window", "Door", "Space", "Roof", "Stairs"):
            self.assertIn("ifc_type", names[tool], tool)
        self.assertIn("base", names["Wall"])
        self.assertIn("base", names["Slab"])
        # BUG-2755: every form the facade gives an IFC class has the field; Column and Space take a base too
        for tool in ("Project", "Site", "Building", "Level"):
            self.assertIn("ifc_type", names[tool], tool)
        for tool in ("Grid", "SectionPlane"):  # BUG-4799, BUG-4996: they have no IFC class
            self.assertNotIn("ifc_type", names[tool], tool)
        for tool in ("Column", "Space"):
            self.assertIn("base", names[tool], tool)
            self.assertEqual(next(f["kind"] for f in bim_panel.TOOLS[tool]["fields"] if f["name"] == "base"), "pick")
        column = {f["name"]: f["default"] for f in bim_panel.TOOLS["Column"]["fields"]}
        self.assertNotIn("base", bim_panel.bim_params("Column", column, ["Selected"]))  # never from the selection
        self.assertEqual(bim_panel.bim_params("Column", dict(column, base="Profile.Edge2"))["base"], "Profile")
        self.assertEqual(bim_panel.bim_params("Space", {"boundaries": (), "base": "Box.Face6", "label": ""})["base"],
                         "Box")
        self.assertEqual(bim_panel.bim_params("Site", {"members": (), "ifc_type": " Site ", "label": ""})["ifc_type"],
                         "Site")
        self.assertIn("building", names["Level"])
        self.assertTrue({"size_x", "size_y"} <= set(names["SectionPlane"]))
        wall = {f["name"]: f["default"] for f in bim_panel.TOOLS["Wall"]["fields"]}
        wall.update(end_x=1000.0)
        out = bim_panel.bim_params("Wall", wall, ["SomethingSelected"])
        self.assertNotIn("level", out)          # "(none)" sends nothing
        self.assertNotIn("ifc_type", out)       # blank keeps the kind's own class
        self.assertNotIn("base", out)           # an optional base never comes from the selection
        out = bim_panel.bim_params("Wall", dict(wall, level="Level001", ifc_type=" Curtain Wall ",
                                                base="Sketch.Edge1"))
        self.assertEqual((out["level"], out["ifc_type"], out["base"]), ("Level001", "Curtain Wall", "Sketch"))
        self.assertNotIn("start", out)          # a wall on a base follows it, not the two points
        section = {f["name"]: f["default"] for f in bim_panel.TOOLS["SectionPlane"]["fields"]}
        self.assertNotIn("size_x", bim_panel.bim_params("SectionPlane", section))
        self.assertEqual(bim_panel.bim_params("SectionPlane", dict(section, size_x=500.0))["size_x"], 500.0)
        self.assertEqual(bim_panel.fill_choices(bim_panel.TOOLS["Wall"]["fields"], {"levels": ["L1", "L2"]},
                                                last_level="L1")["level"], (("(none)", "L1", "L2"), "L1"))

    def test_ref_object_names_the_picked_object(self):
        self.assertEqual(bim_panel.ref_object("Wall001"), "Wall001")
        self.assertEqual(bim_panel.ref_object("Wall001.Face3"), "Wall001")
        self.assertEqual(bim_panel.ref_object("Building.Level.Wall002.Edge12"), "Wall002")
        self.assertEqual(bim_panel.ref_object("Sketch."), "Sketch")
        self.assertEqual(bim_panel.ref_object(""), "")

    def test_params_from_picks(self):
        door = bim_panel.bim_params("Door", {"wall": "Wall001.Face2", "offset": 500.0, "width": 900.0,
                                             "height": 2100.0, "label": ""})
        self.assertEqual(door["wall"], "Wall001")
        space = bim_panel.bim_params("Space", {"boundaries": ("Wall1.Face1", "Wall2", "Wall1.Face4", "Slab"),
                                               "label": ""})
        self.assertEqual(space["boundaries"], ["Wall1", "Wall2", "Slab"])
        roof = bim_panel.bim_params("Roof", {"base": "Sketch.Edge1", "slope": 30.0, "run": 1.0, "thickness": 1.0,
                                             "overhang": 0.0, "label": ""})
        self.assertEqual(roof["base"], "Sketch")
        with self.assertRaises(ValueError):
            bim_panel.bim_params("Window", {"wall": "", "offset": 0.0, "width": 1.0, "height": 1.0,
                                            "sill": 0.0, "label": ""})
        # an empty pick still falls back to the selection the tool opened on
        self.assertEqual(bim_panel.bim_params("Door", {"wall": "", "offset": 0.0, "width": 1.0, "height": 1.0,
                                                       "label": ""}, ["Wall9"])["wall"], "Wall9")

    def test_geometry_tools_preview(self):
        from foamcad.facade.preview import GEOMETRY_COMMANDS
        for tool, row in bim_panel.TOOLS.items():
            if row.get("preview"):
                self.assertIn(row["op"], GEOMETRY_COMMANDS, tool)
        self.assertTrue(bim_panel.TOOLS["Wall"]["preview"])


class TestBimPoints(unittest.TestCase):
    def test_ray_meets_the_level_plane(self):
        self.assertEqual(bim_points.ray_to_plane_z((10.0, 20.0, 100.0), (0.0, 0.0, -1.0), 0.0), (10.0, 20.0, 0.0))
        x, y, z = bim_points.ray_to_plane_z((0.0, 0.0, 10.0), (1.0, 0.0, -1.0), 0.0)
        self.assertAlmostEqual(x, 10.0)
        self.assertEqual((y, z), (0.0, 0.0))
        self.assertIsNone(bim_points.ray_to_plane_z((0.0, 0.0, 10.0), (1.0, 0.0, 0.0), 0.0))

    def test_click_ray_follows_the_camera(self):  # BUG-3100: a perspective click went along the view axis
        # orthographic: every pixel's ray is parallel to the view direction, from its focal-plane point
        self.assertEqual(bim_points.click_ray("Orthographic", (0.0, 0.0, 50.0), (7.0, 8.0, 10.0), (0.0, 0.0, -1.0)),
                         ((7.0, 8.0, 10.0), (0.0, 0.0, -1.0)))
        # perspective: the ray leaves the eye through the focal-plane point, not along the view axis
        origin, direction = bim_points.click_ray("Perspective", (0.0, 0.0, 100.0), (10.0, 20.0, 50.0),
                                                 (0.0, 0.0, -1.0))
        self.assertEqual(origin, (0.0, 0.0, 100.0))
        self.assertEqual(bim_points.ray_to_plane_z(origin, direction, 0.0), (20.0, 40.0, 0.0))

    def test_next_point_and_chain(self):
        self.assertEqual(bim_points.next_point(("start", "end"), set()), "start")
        self.assertEqual(bim_points.next_point(("start", "end"), {"start"}), "end")
        self.assertIsNone(bim_points.next_point(("start", "end"), {"start", "end"}))
        values = {"start_x": 0.0, "start_y": 0.0, "start_z": 0.0, "end_x": 4000.0, "end_y": 0.0, "end_z": 0.0}
        self.assertEqual(bim_points.chain_values(("start", "end"), values),
                         {"start_x": 4000.0, "start_y": 0.0, "start_z": 0.0})
        self.assertEqual(bim_points.chain_values(("position",), {"position_x": 1.0}), {})
        self.assertEqual(bim_points.point_values("end", (1.0, 2.0, 3.0)), {"end_x": 1.0, "end_y": 2.0, "end_z": 3.0})

    def test_z_of_reads_a_quantity_length(self):  # round B live: bim_point_pick "float() ... not 'Quantity'"
        source = (MODULE / "Gui" / "bim_panel.py").read_text(encoding="utf-8")
        body = source[source.index("    def z_of(name):"):source.index("    def commit_click():")]
        self.assertIn("return float(value)", body)  # BUG-2427: in mm, whatever unit the field shows
        self.assertNotIn(".value", body)
        from foamcad.facade.envelope import Quantity
        self.assertAlmostEqual(float(Quantity(3.2, "m")), 3200.0)  # a storey height typed in m
        self.assertAlmostEqual(float(Quantity(45.0, "cm")), 450.0)

    def test_click_mode_defaults(self):
        self.assertTrue(bim_points.clicks_by_default("Wall"))
        self.assertTrue(bim_points.clicks_by_default("Column"))
        self.assertFalse(bim_points.clicks_by_default("SectionPlane"))  # its pick field takes the clicks
        self.assertFalse(bim_points.clicks_by_default("Door"))


class TestM7BimRows(unittest.TestCase):
    def test_level_list_shows_labels_and_sends_names(self):  # D-B086-2
        shown = bim_panel.shown_names([("BuildingPart", "Level 1"), ("BuildingPart001", "Level 2")])
        self.assertEqual(shown, {"Level 1": "BuildingPart", "Level 2": "BuildingPart001"})
        twins = bim_panel.shown_names([("A", "Level"), ("B", "Level")])
        self.assertEqual(twins, {"Level (A)": "A", "Level (B)": "B"})
        bim_panel._SHOWN_NAME.clear()
        bim_panel._SHOWN_NAME.update(shown)
        try:
            column = {k: f["default"] for k, f in ((f["name"], f) for f in bim_panel.TOOLS["Column"]["fields"])}
            self.assertEqual(bim_panel.bim_params("Column", dict(column, level="Level 2"))["level"], "BuildingPart001")
        finally:
            bim_panel._SHOWN_NAME.clear()

    def test_esc_closes_unless_a_segment_is_half_clicked(self):  # D-B086-4
        self.assertFalse(bim_points.esc_stops_clicking(("start", "end"), set()))
        self.assertTrue(bim_points.esc_stops_clicking(("start", "end"), {"start"}))
        self.assertFalse(bim_points.esc_stops_clicking(("position",), set()))
        self.assertFalse(bim_points.esc_stops_clicking(("position",), {"position"}))

    def test_edit_form_uses_the_tool_words(self):  # D-B086-5
        self.assertEqual(bim_panel.edit_label("Column", "Length"), "Width")
        self.assertEqual(bim_panel.edit_label("Column", "Width"), "Depth")
        self.assertEqual(bim_panel.edit_label("Beam", "Height"), "Depth")
        self.assertEqual(bim_panel.edit_label("Slab", "Height"), "Thickness")
        self.assertEqual(bim_panel.edit_label("Wall", "Width"), "Thickness")
        self.assertEqual(bim_panel.edit_label("Wall", "Offset"), "Offset")


class TestShownNames(unittest.TestCase):  # D-B085-1 (lane r), kept on lane d's D-B086-2 map: shown text -> name
    def test_the_lists_show_labels(self):
        self.assertEqual(bim_panel.shown_names([("BuildingPart002", "House"), ("BuildingPart001", "First")]),
                         {"House": "BuildingPart002", "First": "BuildingPart001"})

    def test_a_shared_label_names_the_object(self):
        self.assertEqual(bim_panel.shown_names([("BuildingPart", "Level"), ("BuildingPart001", "Level")]),
                         {"Level (BuildingPart)": "BuildingPart", "Level (BuildingPart001)": "BuildingPart001"})


if __name__ == "__main__":
    unittest.main()
