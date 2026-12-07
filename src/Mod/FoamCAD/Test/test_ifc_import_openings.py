# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1000: PUB.IFC_IMPORT reads IfcOpeningElement / IfcRelVoidsElement as distinct opening records.

Plain CPython with ifcopenshell (skipped without it). The fixture is built with ifcopenshell
directly: a 4 m x 0.2 m x 3 m wall with a 1 m x 2 m door opening filled by an IfcDoor, and a
second window-sized opening left empty. The native import path is Test/e1000_openings_check.py.
"""

from __future__ import annotations

import sys
import unittest

import numpy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:  # pragma: no cover - environment dependent
    import ifcopenshell
    import ifcopenshell.api
    import ifcopenshell.guid
except Exception:  # noqa: BLE001
    ifcopenshell = None


def build_fixture():
    f = ifcopenshell.api.run("project.create_file", version="IFC4")
    api = ifcopenshell.api
    project = api.run("root.create_entity", f, ifc_class="IfcProject", name="P")
    api.run("unit.assign_unit", f)
    ctx = api.run("context.add_context", f, context_type="Model")
    body = api.run("context.add_context", f, context_type="Model", context_identifier="Body",
                   target_view="MODEL_VIEW", parent=ctx)
    site = api.run("root.create_entity", f, ifc_class="IfcSite", name="S")
    building = api.run("root.create_entity", f, ifc_class="IfcBuilding", name="B")
    storey = api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name="L0")
    api.run("aggregate.assign_object", f, products=[site], relating_object=project)
    api.run("aggregate.assign_object", f, products=[building], relating_object=site)
    api.run("aggregate.assign_object", f, products=[storey], relating_object=building)
    wall = api.run("root.create_entity", f, ifc_class="IfcWall", name="Wall A")
    api.run("spatial.assign_container", f, products=[wall], relating_structure=storey)
    api.run("geometry.assign_representation", f, product=wall, representation=api.run(
        "geometry.add_wall_representation", f, context=body, length=4.0, height=3.0, thickness=0.2))
    door = api.run("root.create_entity", f, ifc_class="IfcDoor", name="Door 1")
    api.run("spatial.assign_container", f, products=[door], relating_structure=storey)
    for name, x, w, h, z in (("Door opening", 1.0, 1.0, 2.0, 0.0), ("Window opening", 2.8, 0.8, 0.6, 1.2)):
        opening = api.run("root.create_entity", f, ifc_class="IfcOpeningElement", name=name)
        opening.ObjectPlacement = api.run("geometry.edit_object_placement", f, product=opening,
                                          matrix=_translate(x, -0.1, z), is_si=True) or opening.ObjectPlacement
        rep = api.run("geometry.add_wall_representation", f, context=body, length=w, height=h, thickness=0.4)
        api.run("geometry.assign_representation", f, product=opening, representation=rep)
        api.run("feature.add_feature", f, feature=opening, element=wall)
        if name == "Door opening":
            api.run("feature.add_filling", f, opening=opening, element=door)
    return f, wall, door


def _map(e, n, h, deg=0.0, scale=1.0):
    import math

    a, b = math.cos(math.radians(deg)) * scale, math.sin(math.radians(deg)) * scale
    m = numpy.eye(4)
    m[:2, :2] = [[a, -b], [b, a]]
    m[2, 2] = scale
    m[:3, 3] = (e, n, h)
    return m


def _translate(x, y, z):
    m = numpy.eye(4)
    m[:3, 3] = (x, y, z)
    return m


@unittest.skipIf(ifcopenshell is None, "ifcopenshell is not installed")
class TestOpeningRecords(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from foamcad.publish import ifc_import as I

        import ifcopenshell.util.unit as unit_util

        cls.I = I
        cls.model, cls.wall, cls.door = build_fixture()
        cls.unit_mm = float(unit_util.calculate_unit_scale(cls.model)) * 1000.0
        cls.records = I.read_openings(cls.model, cls.unit_mm, numpy.eye(4))

    def test_structure_is_keyed_by_host_guid(self):
        self.assertEqual(list(self.records), [self.wall.GlobalId])
        self.assertEqual([r["name"] for r in self.records[self.wall.GlobalId]], ["Door opening", "Window opening"])

    def test_each_record_is_a_distinct_opening_element(self):
        for rec in self.records[self.wall.GlobalId]:
            el = self.model.by_guid(rec["guid"])
            self.assertTrue(el.is_a("IfcOpeningElement"))
            self.assertTrue(el.VoidsElements)

    def test_fill_is_recorded(self):
        door, window = self.records[self.wall.GlobalId]
        fill_rel = self.door.FillsVoids[0].GlobalId
        self.assertEqual(door["fills"], [{"guid": self.door.GlobalId, "class": "IfcDoor", "name": "Door 1",
                                          "rel": fill_rel}])
        self.assertEqual(window["fills"], [])

    def test_relationship_ids_are_kept(self):
        # BUG-1000: each record keeps its IfcRelVoidsElement's own id, so a re-export writes it back
        voids = {r.RelatedOpeningElement.GlobalId: r.GlobalId for r in self.wall.HasOpenings}
        for record in self.records[self.wall.GlobalId]:
            self.assertEqual(record["rel"], voids[record["guid"]])

    def test_size_in_mm(self):
        door, window = self.records[self.wall.GlobalId]
        self.assertEqual([round(v) for v in sorted(door["size_mm"])], [400, 1000, 2000])
        self.assertEqual([round(v) for v in sorted(window["size_mm"])], [400, 600, 800])

    def test_origin_is_world_mm(self):
        door, window = self.records[self.wall.GlobalId]
        self.assertEqual([round(v) for v in door["origin_mm"]], [1000, -100, 0])
        self.assertEqual([round(v) for v in window["origin_mm"]], [2800, -100, 1200])

    def test_map_shift_applies_to_origin(self):
        shifted = self.I.read_openings(self.model, self.unit_mm, _map(5000.0, 0.0, 0.0))
        a = self.records[self.wall.GlobalId][0]["origin_mm"]
        b = shifted[self.wall.GlobalId][0]["origin_mm"]
        self.assertAlmostEqual(b[0] - a[0], 5000.0, places=3)

    def test_map_rotation_and_scale_apply_to_openings(self):
        rotated = self.I.read_openings(self.model, self.unit_mm, _map(0, 0, 0, deg=90.0))
        door = rotated[self.wall.GlobalId][0]
        self.assertEqual([round(v) for v in door["size_mm"]], [400, 1000, 2000])  # x and y swap
        self.assertEqual([round(v) for v in door["origin_mm"]], [-300, 1000, 0])
        scaled = self.I.read_openings(self.model, self.unit_mm, _map(0, 0, 0, scale=2.0))
        self.assertEqual([round(v) for v in scaled[self.wall.GlobalId][0]["size_mm"]], [2000, 800, 4000])

    def test_file_without_openings_gives_nothing(self):
        import ifcopenshell.api

        f = ifcopenshell.api.run("project.create_file", version="IFC4")
        self.assertEqual(self.I.read_openings(f, 1000.0, numpy.eye(4)), {})

    def test_property_names_match_the_exporter(self):
        from foamcad.publish import ifc_export as X

        self.assertEqual((self.I.PROP_OPENING_OF, self.I.PROP_FILLS), (X.PROP_OPENING_OF, X.PROP_FILLS))

    def test_losses_no_longer_claim_openings_unread(self):
        text = " ".join(self.I.IMPORT_LOSSES)
        self.assertNotIn("not modelled", text)
        self.assertNotIn("curved surfaces come back faceted", text)
        self.assertEqual(self.I.SKIPPED_CLASSES, ("IfcOpeningElement",))


@unittest.skipIf(ifcopenshell is None, "ifcopenshell is not installed")
class TestMapConversion(unittest.TestCase):
    def conversion(self, **op):
        import ifcopenshell.api

        f, _w, _d = build_fixture()
        ifcopenshell.api.run("georeference.add_georeferencing", f)
        ifcopenshell.api.run("georeference.edit_georeferencing", f, projected_crs={"Name": "EPSG:7856"},
                             coordinate_operation=op)
        from foamcad.publish import ifc_import as I

        return I.map_conversion(f)[0]

    def test_no_conversion_is_identity(self):
        from foamcad.publish import ifc_import as I

        f, _w, _d = build_fixture()
        self.assertTrue(numpy.allclose(I.map_conversion(f)[0], numpy.eye(4)))

    def test_translation_rotation_scale(self):
        m = self.conversion(Eastings=500.0, Northings=200.0, OrthogonalHeight=10.0,
                            XAxisAbscissa=0.0, XAxisOrdinate=1.0, Scale=2.0)
        point = m @ numpy.array([1000.0, 0.0, 100.0, 1.0])  # mm; the map axis turned 90 deg, scaled by two
        self.assertTrue(numpy.allclose(point[:3], [500000.0, 202000.0, 10200.0]))

    def test_unit_axis_defaults(self):
        m = self.conversion(Eastings=1.0, Northings=2.0, OrthogonalHeight=3.0)
        self.assertTrue(numpy.allclose(m[:3, :3], numpy.eye(3)))
        self.assertTrue(numpy.allclose(m[:3, 3], [1000.0, 2000.0, 3000.0]))


@unittest.skipIf(ifcopenshell is None, "ifcopenshell is not installed")
class TestRelations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import ifcopenshell.api
        from foamcad.publish import ifc_import as I

        cls.I = I
        cls.model, cls.wall, cls.door = build_fixture()
        f, api = cls.model, ifcopenshell.api
        cls.other = api.run("root.create_entity", f, ifc_class="IfcWall", name="Wall B")
        api.run("geometry.connect_path", f, relating_element=cls.wall, related_element=cls.other,
                relating_connection="ATEND", related_connection="ATSTART")
        cls.part = api.run("root.create_entity", f, ifc_class="IfcBuildingElementPart", name="Layer")
        api.run("aggregate.assign_object", f, products=[cls.part], relating_object=cls.wall)
        cls.system = api.run("system.add_system", f, ifc_class="IfcSystem")
        cls.system.Name = "HVAC"
        api.run("system.assign_system", f, products=[cls.wall], system=cls.system)
        cls.plaster = api.run("root.create_entity", f, ifc_class="IfcCovering", name="Plaster")
        cls.covers = f.createIfcRelCoversBldgElements(ifcopenshell.guid.new(), None, None, None, cls.other,
                                                      [cls.plaster])

    def test_aggregates_and_part_of(self):
        rel = self.I.read_relations(self.wall)
        self.assertEqual([r["name"] for r in rel["aggregates"]], ["Layer"])
        self.assertEqual([r["name"] for r in self.I.read_relations(self.part)["part_of"]], ["Wall A"])

    def test_path_connection_keeps_end_types(self):
        rel = self.I.read_relations(self.wall)["connects"]
        self.assertEqual([(r["name"], r["direction"], r["own_end"], r["other_end"]) for r in rel],
                         [("Wall B", "to", "ATEND", "ATSTART")])
        back = self.I.read_relations(self.other)["connects"][0]
        self.assertEqual((back["direction"], back["own_end"], back["other_end"]), ("from", "ATSTART", "ATEND"))

    def test_system_membership(self):
        self.assertEqual([(r["class"], r["name"]) for r in self.I.read_relations(self.wall)["groups"]],
                         [("IfcSystem", "HVAC")])

    def test_records_keep_relationship_ids(self):
        # BUG-1000: every record carries the GlobalId of the relationship it came from
        rel = self.I.read_relations(self.wall)
        self.assertEqual(rel["aggregates"][0]["rel"], self.wall.IsDecomposedBy[0].GlobalId)
        self.assertEqual(self.I.read_relations(self.part)["part_of"][0]["rel"], self.wall.IsDecomposedBy[0].GlobalId)
        self.assertEqual(rel["connects"][0]["rel"], self.wall.ConnectedTo[0].GlobalId)
        self.assertEqual(rel["groups"][0]["rel"], self.wall.HasAssignments[0].GlobalId)

    def test_coverings_both_ends(self):
        # BUG-1000: IfcRelCoversBldgElements has one RelatingBuildingElement (reading a plural attribute that does
        # not exist failed the whole import of any file with a covering)
        self.assertEqual([(r["name"], r["rel"]) for r in self.I.read_relations(self.other)["covers"]],
                         [("Plaster", self.covers.GlobalId)])
        self.assertEqual([(r["name"], r["rel"]) for r in self.I.read_relations(self.plaster)["covered_by"]],
                         [("Wall B", self.covers.GlobalId)])

    def test_empty_keys_are_left_out(self):
        self.assertEqual(self.I.read_relations(self.door), {})


if __name__ == "__main__":
    unittest.main()
