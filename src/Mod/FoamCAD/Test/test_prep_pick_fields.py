# SPDX-License-Identifier: LGPL-2.1-or-later
"""A6-04 (PLAN-021 3E): Prepare tools take their geometry from view picks, not typed references.

Share Topology's bodies, Define Baffle's faces, Rotating/Porous "Axis from face" and Refinement Volume's
flow reference were text boxes: a user read a name in the tree and typed it. They are now pick fields
(options_host 2C.1), filled by clicking in the view. These tests hold the pure half under plain CPython
(FoamApp/FoamGui stubbed): each form declares a pick field of the right kinds, and the picks become the
parameters the operation already takes.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_param_gui import _STUBS  # noqa: E402  BUG-2453: its FoamApp / FoamGui stand-ins, while this runs

with _STUBS:
    from Gui import commands  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _activated(class_name) -> str:
    tree = ast.parse(Path(commands.__file__).read_text(encoding="utf-8"))
    owner = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name)
    method = next(node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == "Activated")
    return ast.unparse(method)


class FieldsArePicks(unittest.TestCase):
    def test_each_reference_field_is_a_pick_field(self):
        for owner, needle in (
            ("ShareTopology", "OptionField('bodies', 'Bodies', 'pick'"),
            ("BaffleDefine", "OptionField('faces', 'Faces', 'pick'"),
            ("RotatingRegion", "OptionField('axis_from', 'Axis from face', 'pick'"),
            ("RefinementVolume", "OptionField('flow_ref', 'Flow reference', 'pick'"),
        ):
            with self.subTest(owner=owner):
                self.assertIn(needle, _activated(owner))

    def test_share_topology_opens_on_one_body(self):
        self.assertNotIn("user_error", _activated("ShareTopology"))


class _V:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _Geom:
    def __init__(self, type_id, **attrs):
        self.TypeId = type_id
        self.__dict__.update(attrs)


class _Element:
    def __init__(self, surface=None, curve=None, orientation="Forward"):
        if surface is not None:
            self.Surface = surface
        if curve is not None:
            self.Curve = curve
        self.Orientation = orientation


class CutsFromPicks(unittest.TestCase):
    """A6-04: Symmetry Cut takes its plane from a picked planar face; Periodic Sector its axis from a pick."""

    @classmethod
    def setUpClass(cls):
        from Gui import commands_cfd_cuts
        from foamcad.facade import Quantity

        cls.cuts, cls.Quantity = commands_cfd_cuts, Quantity

    def test_the_forms_declare_the_pick_fields(self):
        tree = ast.parse(Path(self.cuts.__file__).read_text(encoding="utf-8"))
        source = {node.name: ast.unparse(node) for node in tree.body if isinstance(node, ast.ClassDef)}
        self.assertIn("OptionField('plane_from', 'Plane from face', 'pick'", source["SymmetryCut"])
        self.assertIn("OptionField('axis_from', 'Axis from pick', 'pick'", source["PeriodicSector"])

    def test_a_planar_face_gives_a_custom_plane(self):
        face = _Element(_Geom("Part::GeomPlane", Axis=_V(0, 0, 2), Position=_V(1, 1, 5)))
        values = {"plane": "XZ", "offset": self.Quantity(0, "mm"), "keep": "positive", "verify_symmetry": True}
        params = self.cuts.symmetry_params(values, "Fluid", face)
        self.assertEqual(params["plane"], "Custom")
        self.assertEqual(params["normal"], [0.0, 0.0, 1.0])
        self.assertAlmostEqual(params["offset"].value, 5.0)

    def test_a_reversed_face_flips_the_normal(self):
        face = _Element(_Geom("Part::GeomPlane", Axis=_V(0, 0, 1), Position=_V(0, 0, 5)), orientation="Reversed")
        normal, offset = self.cuts.plane_of(face)
        self.assertEqual(normal, (0.0, 0.0, -1.0))
        self.assertAlmostEqual(offset, -5.0)

    def test_a_curved_face_is_refused_for_the_plane(self):
        with self.assertRaisesRegex(ValueError, "planar face"):
            self.cuts.plane_of(_Element(_Geom("Part::GeomCylinder", Axis=_V(0, 0, 1), Center=_V(0, 0, 0))))

    def test_a_cylinder_or_circle_or_line_gives_the_axis_and_its_point(self):
        values = {"axis": "Z", "angle": self.Quantity(90, "deg"), "start": self.Quantity(0, "deg"),
                  "base_x": self.Quantity(0, "mm"), "base_y": self.Quantity(0, "mm"),
                  "base_z": self.Quantity(0, "mm"), "verify_periodicity": True}
        bore = _Element(_Geom("Part::GeomCylinder", Axis=_V(1, 0, 0), Center=_V(0, 3, 4)))
        params = self.cuts.periodic_params(values, "Fluid", bore)
        self.assertEqual(params["axis"], [1.0, 0.0, 0.0])
        self.assertEqual([q.value for q in params["base"]], [0.0, 3.0, 4.0])
        rim = _Element(curve=_Geom("Part::GeomCircle", Axis=_V(0, 0, 1), Center=_V(2, 2, 0)))
        self.assertEqual(self.cuts.axis_of(rim), ((0.0, 0.0, 1.0), (2.0, 2.0, 0.0)))
        line = _Element(curve=_Geom("Part::GeomLine", Direction=_V(0, 2, 0), Location=_V(1, 0, 0)))
        self.assertEqual(self.cuts.axis_of(line), ((0.0, 1.0, 0.0), (1.0, 0.0, 0.0)))

    def test_a_plane_is_refused_for_the_axis(self):
        with self.assertRaisesRegex(ValueError, "cylindrical face"):
            self.cuts.axis_of(_Element(_Geom("Part::GeomPlane", Axis=_V(0, 0, 1), Position=_V(0, 0, 0))))

    def test_without_a_pick_the_typed_values_are_sent(self):
        values = {"plane": "XZ", "offset": self.Quantity(2, "mm"), "keep": "positive", "verify_symmetry": True}
        self.assertEqual(self.cuts.symmetry_params(values, "Fluid")["plane"], "XZ")


class RoleSlots(unittest.TestCase):
    """A6-05: tools whose picks play different roles open with one pick field per role, in any order."""

    def test_cht_and_overset_have_role_slots_and_open_on_any_selection(self):
        for owner, roles in (("ChtSplit", ("fluid", "solid")), ("OversetRegion", ("background", "around"))):
            source = _activated(owner)
            with self.subTest(owner=owner):
                for role in roles:
                    self.assertRegex(source, r"OptionField\('%s', '[^']+', 'pick'" % role)
                self.assertNotIn("user_error", source)
                self.assertNotIn("self._selected()", source)

    def test_split_region_faces_are_a_pick_field(self):
        tree = ast.parse((Path(commands.__file__).parent / "commands_regions.py").read_text(encoding="utf-8"))
        owner = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SplitRegion")
        source = ast.unparse(owner)
        self.assertIn("OptionField('members', 'Faces to move out', 'pick'", source)
        self.assertNotIn("select the faces to move out first", source)

    def test_role_and_body_fields_are_whole_body_picks(self):
        # 2B Slot.whole: a face pick lists its body, so no field reduces a face by hand.
        for owner, names in (("ChtSplit", ("fluid", "solid")), ("OversetRegion", ("background", "around")),
                             ("ShareTopology", ("bodies",))):
            source = _activated(owner)
            for name in names:
                with self.subTest(owner=owner, field=name):
                    self.assertRegex(source, r"OptionField\('%s', (?:(?!OptionField\().)*?kinds=\('Body',\)" % name)

    def test_a_role_pick_names_its_body(self):
        self.assertEqual(commands.role_body(" Fluid ", "fluid"), "Fluid")
        self.assertEqual(commands.role_body("Solid", "solid"), "Solid")
        with self.assertRaisesRegex(ValueError, "pick the solid"):
            commands.role_body("", "solid")


class PicksBecomeParameters(unittest.TestCase):
    def test_share_bodies_are_object_names_once_each(self):
        self.assertEqual(commands.share_bodies(("Box", "Cyl", "Box", "Pipe")), ["Box", "Cyl", "Pipe"])
        self.assertEqual(commands.share_bodies(()), [])

    def test_baffle_faces_are_numbers_on_the_surface(self):
        self.assertEqual(commands.baffle_face_numbers("Sheet", ("Sheet.Face3", "Sheet.Face1")), [3, 1])
        self.assertEqual(commands.baffle_face_numbers("Sheet", ()), [])

    def test_a_face_of_another_object_is_refused(self):
        with self.assertRaisesRegex(ValueError, "Box.Face2 is not a face of Sheet"):
            commands.baffle_face_numbers("Sheet", ("Sheet.Face1", "Box.Face2"))


class CommitOnClickToolsHavePanels(unittest.TestCase):
    """A6-19: Cap Openings and Remove Fillets (faces picked) open a panel; the size filters preview."""

    def test_cap_openings_count_line(self):
        self.assertIn("nothing to cap", commands.openings_text([]))
        self.assertIn("could not be counted", commands.openings_text(None))
        loops = [{"closed": True, "planar": True}, {"closed": True, "planar": False}]
        self.assertEqual(commands.openings_text(loops), "2 openings to cap (1 not closed and planar).")
        self.assertEqual(commands.openings_text(loops[:1]), "1 opening to cap.")

    def test_cap_openings_params_drop_zero_sizes(self):
        self.assertEqual(commands.cap_opening_params(
            {"name": "Capped", "policy": "declared_tolerance", "tolerance": 0.0, "max_deviation": 0.0}, "Body"),
            {"target": "Body", "policy": "declared_tolerance", "name": "Capped"})
        params = commands.cap_opening_params({"name": " ", "policy": "unbounded", "tolerance": 0.05}, "Body")
        self.assertEqual(params, {"target": "Body", "policy": "unbounded", "tolerance": 0.05})

    def test_no_immediate_commit(self):
        # PLAN-024 3-G: the picked-faces defeature panels open through _show_picked_defeature (same host).
        self.assertIn("show_options(", _activated("PrepCapOpening"))
        self.assertIn("preview=", _activated("PrepCapOpening"))
        for owner in ("PrepDefeatureFillet", "PrepDefeatureHole"):
            self.assertIn("_show_picked_defeature(", _activated(owner), owner)
        tree = ast.parse(Path(commands.__file__).read_text(encoding="utf-8"))
        for helper in ("_show_size_filter_dock", "_show_picked_defeature"):
            dock = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == helper)
            self.assertIn("show_options(", ast.unparse(dock), helper)
            self.assertIn("preview=", ast.unparse(dock), helper)


if __name__ == "__main__":
    unittest.main()
