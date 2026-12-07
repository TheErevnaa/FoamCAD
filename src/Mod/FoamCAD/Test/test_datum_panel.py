# SPDX-License-Identifier: LGPL-2.1-or-later
"""Datum panel (create + Move/Rotate Datum): reference picks, field rules and params.

Pure functions in Gui.commands; runs without FoamCAD (stubbed like the other
Gui tests).
"""

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui.commands import (  # noqa: E402
        datum_create_params, datum_edit_params, datum_field_visibility, datum_hinge_choices,
        datum_pick_refs, datum_picked, pick_edit_datum, DATUM_PICKED,
    )
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class Q:
    def __init__(self, value):
        self.value = value


def base(**over):
    values = dict(kind="Plane", reference="World", mode="Auto", plane="XY", axis="Z",
                  offset=Q(0.0), angle=Q(0.0), rotation=Q(0.0), flip=False, parameter=0.0,
                  position_x=Q(0.0), position_y=Q(0.0), position_z=Q(0.0), body=False,
                  size=Q(100.0))
    values.update(over)
    return values


class PickRefs(unittest.TestCase):
    def test_origin_plane_whole_object_is_a_reference(self):
        # D2: the XY plane has no sub-element and used to be dropped.
        self.assertEqual(datum_pick_refs([("XY_Plane", "App::Plane", ("",), False)]), ["XY_Plane"])

    def test_pick_order_and_mixed_kinds(self):
        entries = [("Box", "Part::Box", ("Edge3", "Face1"), False),
                   ("DatumPlane", "Part::DatumPlane", (), False),
                   ("Box", "Part::Box", ("Vertex2",), False)]
        self.assertEqual(datum_pick_refs(entries),
                         ["Box.Edge3", "Box.Face1", "DatumPlane", "Box.Vertex2"])

    def test_body_and_part_are_not_references(self):
        entries = [("Body", "PartDesign::Body", ("",), False), ("Box", "Part::Box", ("",), False)]
        self.assertEqual(datum_pick_refs(entries), [])

    def test_is_datum_flag_counts_legacy_plane(self):
        self.assertEqual(datum_pick_refs([("DatumPlane", "Part::Plane", ("Face1",), True)]),
                         ["DatumPlane"])

    def test_picked_references_attach_in_pick_order(self):
        values, refs = datum_picked({"reference": DATUM_PICKED, "references": ("A", "B.Edge1")})
        self.assertEqual((refs, "references" in values), ({DATUM_PICKED: ["A", "B.Edge1"]}, False))
        self.assertEqual(datum_picked({"reference": "World", "references": ("A",)})[1], {})
        with self.assertRaisesRegex(ValueError, "pick the faces"):
            datum_picked({"reference": DATUM_PICKED, "references": ()})


class CreateParams(unittest.TestCase):
    def test_attached_offset_sends_reference_only(self):
        p = datum_create_params(base(reference="XY_Plane", mode="Offset", offset=Q(5.0)),
                                {"XY_Plane": ["XY_Plane"]})
        self.assertEqual(p["reference"], "XY_Plane")
        self.assertEqual(p["mode"], "offset")
        self.assertEqual(p["offset"].value, 5.0)
        for hidden in ("plane", "position", "angle", "rotation", "flip", "parameter"):
            self.assertNotIn(hidden, p)

    def test_auto_mode_is_omitted_and_multi_reference_is_a_list(self):
        p = datum_create_params(base(reference="A + B"), {"A + B": ["A", "B"]})
        self.assertEqual(p["reference"], ["A", "B"])
        self.assertNotIn("mode", p)

    def test_angle_only_in_angle_mode_and_only_when_nonzero(self):
        refs = {"A + B.Edge1": ["A", "B.Edge1"]}
        v = base(reference="A + B.Edge1", mode="Angle", angle=Q(30.0))
        self.assertEqual(datum_create_params(v, refs)["angle"].value, 30.0)
        self.assertNotIn("angle", datum_create_params(dict(v, angle=Q(0.0)), refs))
        self.assertNotIn("angle", datum_create_params(dict(v, mode="Offset"), refs))

    def test_rotation_carries_its_axis_flip_and_parameter(self):
        refs = {"E": ["E"]}
        p = datum_create_params(base(reference="E", mode="Normal to curve", rotation=Q(10.0),
                                     axis="X", flip=True, parameter=0.5), refs)
        self.assertEqual((p["axis"], p["rotation"].value, p["flip"], p["parameter"]),
                         ("X", 10.0, True, 0.5))
        p = datum_create_params(base(reference="E", mode="Offset", parameter=0.5), refs)
        self.assertNotIn("parameter", p)
        self.assertNotIn("axis", p)

    def test_world_plane_sends_position_not_offset(self):
        p = datum_create_params(base(position_z=Q(7.0)))
        self.assertEqual([x.value for x in p["position"]], [0.0, 0.0, 7.0])
        self.assertEqual(p["plane"], "XY")
        self.assertNotIn("offset", p)
        self.assertNotIn("reference", p)
        self.assertNotIn("mode", p)

    def test_world_axis_keeps_direction_and_drops_size(self):
        p = datum_create_params(base(kind="Axis", axis="X"))
        self.assertEqual(p["axis"], "X")
        self.assertNotIn("size", p)
        self.assertNotIn("flip", p)

    def test_body_sends_the_body_name_not_true(self):
        # BUG-322: a bare True made the facade create a second Body.
        self.assertEqual(datum_create_params(base(body=True), None, "Body")["body"], "Body")
        self.assertNotIn("body", datum_create_params(base(body=False), None, "Body"))

    def test_visibility_rules(self):
        v = datum_field_visibility("Plane", False, "Normal to curve")
        self.assertTrue(v["parameter"] and v["rotation"] and not v["angle"] and not v["plane"])
        v = datum_field_visibility("Plane", False, "Three points")
        self.assertFalse(v["rotation"])
        v = datum_field_visibility("Plane", True, "Auto")
        self.assertTrue(v["plane"] and v["position_x"] and v["offset"] and not v["mode"])  # BUG-3440
        v = datum_field_visibility("Point", False, "Auto")
        self.assertFalse(v["mode"] or v["flip"] or v["size"] or v["axis"])


class EditParams(unittest.TestCase):
    def test_choices_and_default(self):
        choices, mapping, default = datum_hinge_choices(["Box.Edge2"], ["Y_Axis"])
        self.assertEqual(choices, ("Datum X axis", "Datum Y axis", "Box.Edge2", "Y_Axis",
                                   "World X", "World Y", "World Z"))
        self.assertEqual((mapping["Datum Y axis"], mapping["World Z"], default), ("Y", "World Z", "Box.Edge2"))
        self.assertEqual(datum_hinge_choices([], [])[2], "Datum X axis")
        self.assertEqual(datum_hinge_choices([], [], line_datum=True)[2], "Datum Z axis")

    def test_only_nonzero_edits_and_hinge_with_angle(self):
        _, hinges, _ = datum_hinge_choices([], [])
        p = datum_edit_params("P", dict(distance=Q(15.0), angle=Q(0.0), hinge="Datum Y axis", flip=False), hinges)
        self.assertEqual(set(p), {"target", "distance"})
        p = datum_edit_params("P", dict(distance=Q(0.0), angle=Q(30.0), hinge="Datum Y axis", flip=True), hinges)
        self.assertEqual((p["hinge"], p["angle"].value, p["flip"]), ("Y", 30.0, True))
        self.assertNotIn("distance", p)

    def test_selection_rule(self):
        datum = object()
        edge_owner = object()
        is_datum = lambda o: o is datum
        self.assertIs(pick_edit_datum([(datum, ("",))], is_datum), datum)
        self.assertIs(pick_edit_datum([(datum, ()), (edge_owner, ("Edge1",))], is_datum), datum)
        self.assertIsNone(pick_edit_datum([(datum, ()), (edge_owner, ())], is_datum))
        self.assertIsNone(pick_edit_datum([(edge_owner, ())], is_datum))
        self.assertIsNone(pick_edit_datum([], is_datum))


if __name__ == '__main__':
    unittest.main()
