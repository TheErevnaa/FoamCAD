# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamMesh hand-off lane A: the frozen data model (F2, F3, F4, F15, F21) and its persistence.

Table 4.4 defaults (`patch_type_for`, `relation_kind`, `region_type_for`), the new region and pair
fields, and the round trip: new fields survive encode/decode, an unset field is not written, and a
document written before them decodes with the defaults. Plain CPython.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.revision.persistence import from_json, to_json  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.semantic import foammesh_defaults as fd  # noqa: E402
from foamcad.semantic import pair_checks  # noqa: E402
from foamcad.semantic.ids import new_interface_id, new_surface_region_id, new_volume_region_id  # noqa: E402
from foamcad.semantic.names import NameTriple  # noqa: E402
from foamcad.semantic.region import InterfacePair, PublishIntent, SemanticRegion, SemanticRole  # noqa: E402


def _region(sem_id, name, role, intent=PublishIntent.PUBLISH_AS_SURFACE, **kw):
    return SemanticRegion(sem_id=sem_id, names=NameTriple.from_display(name), role=role, intent=intent, **kw)


def _surface(name, role, **kw):
    return _region(new_surface_region_id(), name, role, **kw)


class PatchTypeDefaults(unittest.TestCase):
    def test_role_defaults_follow_table_4_4(self):
        expected = {SemanticRole.WALL: "wall", SemanticRole.INLET: "patch", SemanticRole.OUTLET: "patch",
                    SemanticRole.SYMMETRY: "symmetryPlane", SemanticRole.FARFIELD: "patch",
                    SemanticRole.UNCLASSIFIED: "patch", SemanticRole.BAFFLE: "wall"}
        for role, patch in expected.items():
            with self.subTest(role=role):
                self.assertEqual(fd.patch_type_for(_surface("S", role)), patch)

    def test_override_wins_and_wedge_empty_are_overrides(self):
        region = _surface("Front", SemanticRole.SYMMETRY, mesh_patch_type="wedge")
        self.assertEqual(fd.patch_type_for(region), "wedge")
        self.assertEqual(fd.boundary_category_for(region), "wedge")
        region.mesh_patch_type = "empty"
        self.assertEqual(fd.patch_type_for(region), "empty")
        self.assertNotIn("wedge", [r.value for r in SemanticRole])  # Q4: not a role

    def test_pair_typed_surfaces_have_no_patch_type(self):
        self.assertIsNone(fd.patch_type_for(_surface("P", SemanticRole.PERIODIC_SIDE)))
        table = RegionTable()
        a, b = _surface("A", SemanticRole.WALL), _surface("B", SemanticRole.WALL)
        pair = _region(new_interface_id(), "AB", SemanticRole.INTERFACE_SIDE, PublishIntent.PUBLISH_AS_INTERFACE)
        pair.pair = InterfacePair(side_a=a.sem_id, side_b=b.sem_id, kind="mapped")
        for region in (a, b, pair):
            table.add_region(region)
        self.assertEqual(fd.patch_type_for(a), "wall")
        self.assertIsNone(fd.patch_type_for(a, table))

    def test_non_surface_has_no_patch_type(self):
        volume = _region(new_volume_region_id(), "Fluid", SemanticRole.FLUID_VOLUME, PublishIntent.FLUID_VOLUME)
        self.assertIsNone(fd.patch_type_for(volume))


class Kinds(unittest.TestCase):
    def test_relation_kinds(self):
        self.assertEqual(fd.relation_kind("cyclic"), "periodic")
        self.assertEqual(fd.relation_kind("cyclicNonConformal"), "periodic")
        self.assertEqual(fd.relation_kind("slidingInterface"), "slidingInterface")
        self.assertEqual(fd.relation_kind("mapped"), "regionInterfaceNonConformal")
        self.assertEqual(fd.relation_kind("regionInterface"), "regionInterfaceConformal")

    def test_legacy_kinds_still_read(self):
        self.assertEqual(fd.relation_kind("periodic"), "periodic")
        self.assertEqual(fd.relation_kind("interface"), "regionInterfaceConformal")
        self.assertEqual(fd.relation_kind("coupled"), "regionInterfaceNonConformal")

    def test_unknown_kind_refused(self):
        with self.assertRaises(ValueError):
            fd.relation_kind("glued")

    def test_region_type(self):
        solid = _region(new_volume_region_id(), "Plate", SemanticRole.SOLID_VOLUME, PublishIntent.FLUID_VOLUME)
        fluid = _region(new_volume_region_id(), "Air", SemanticRole.ROTATING_VOLUME, PublishIntent.FLUID_VOLUME)
        self.assertEqual(fd.region_type_for(solid), "solid")
        self.assertEqual(fd.region_type_for(fluid), "fluid")
        self.assertIsNone(fd.region_type_for(_surface("S", SemanticRole.WALL)))


class SectorCount(unittest.TestCase):
    def test_whole_and_not_whole(self):
        rot = lambda a: {"type": "rotational", "rotationCentre": [0, 0, 0], "rotationAxis": [0, 0, 1],  # noqa: E731
                         "rotationAngleDegrees": a}
        self.assertEqual(pair_checks.sector_count(rot(30.0)), 12)
        self.assertEqual(pair_checks.sector_count(rot(-45.0)), 8)
        self.assertIsNone(pair_checks.sector_count(rot(25.0)))
        self.assertIsNone(pair_checks.sector_count({"type": "translational", "separationVector": [1, 0, 0]}))


class Persistence(unittest.TestCase):
    def _table(self):
        table = RegionTable()
        a = _surface("Left", SemanticRole.PERIODIC_SIDE)
        b = _surface("Right", SemanticRole.PERIODIC_SIDE)
        sym = _surface("Mid", SemanticRole.SYMMETRY, mesh_patch_type="wedge")
        rotor = _region(new_volume_region_id(), "Rotor", SemanticRole.ROTATING_VOLUME, PublishIntent.FLUID_VOLUME,
                        region_type="fluid", inside_point=(1.0, 2.0, 3.0), origin=(0.0, 0.0, 0.0),
                        axis=(0.0, 0.0, 1.0), cad={"rotor_bodies": ["Prop"], "axis_source": "Hub.Face3"})
        pair = _region(new_interface_id(), "Cyc", SemanticRole.PERIODIC_SIDE, PublishIntent.PUBLISH_AS_INTERFACE)
        pair.pair = InterfacePair(
            side_a=a.sem_id, side_b=b.sem_id, kind="cyclic", match_tolerance=0.01, zone=rotor.sem_id,
            transform={"type": "rotational", "rotationCentre": [0.0, 0.0, 0.0], "rotationAxis": [0.0, 0.0, 1.0],
                       "rotationAngleDegrees": 30.0},
            check={"status": "passed", "revision": "rev_x", "method": "faceByFace", "reason": None},
            sector_count=12)
        for region in (a, b, sym, rotor, pair):
            table.add_region(region)
        return table, a, sym, rotor, pair

    def test_round_trip_keeps_every_new_field(self):
        table, a, sym, rotor, pair = self._table()
        back = from_json(to_json(table))
        self.assertEqual(back.get_region(sym.sem_id).mesh_patch_type, "wedge")
        r = back.get_region(rotor.sem_id)
        self.assertEqual((r.region_type, r.inside_point, r.origin, r.axis, r.cad),
                         ("fluid", (1.0, 2.0, 3.0), (0.0, 0.0, 0.0), (0.0, 0.0, 1.0),
                          {"rotor_bodies": ["Prop"], "axis_source": "Hub.Face3"}))
        p = back.get_region(pair.sem_id).pair
        self.assertEqual(p, pair.pair)
        self.assertEqual((p.transform, p.match_tolerance, p.check, p.zone, p.sector_count),
                         (pair.pair.transform, 0.01, pair.pair.check, rotor.sem_id, 12))
        self.assertEqual(to_json(back), to_json(table))

    def test_unset_fields_are_not_written(self):
        table = RegionTable()
        a, b = _surface("A", SemanticRole.WALL), _surface("B", SemanticRole.WALL)
        pair = _region(new_interface_id(), "AB", SemanticRole.INTERFACE_SIDE, PublishIntent.PUBLISH_AS_INTERFACE)
        pair.pair = InterfacePair(side_a=a.sem_id, side_b=b.sem_id)
        for region in (a, b, pair):
            table.add_region(region)
        text = to_json(table)
        for key in ("mesh_patch_type", "region_type", "inside_point", "origin", "axis", "\"cad\"", "transform",
                    "match_tolerance", "\"check\"", "\"zone\"", "sector_count"):
            self.assertNotIn(key, text)

    def test_old_document_decodes_with_defaults(self):
        table, a, sym, rotor, pair = self._table()
        payload = json.loads(to_json(table))
        regions = payload["regions"]
        for entry in regions.values() if isinstance(regions, dict) else regions:
            for key in ("mesh_patch_type", "region_type", "inside_point", "origin", "axis", "cad"):
                entry.pop(key, None)
            if entry.get("pair"):
                entry["pair"] = {k: entry["pair"][k] for k in ("side_a", "side_b", "parent_a", "parent_b")}
                entry["pair"]["kind"] = "periodic"
        back = from_json(json.dumps(payload))
        self.assertIsNone(back.get_region(sym.sem_id).mesh_patch_type)
        self.assertEqual(fd.patch_type_for(back.get_region(sym.sem_id)), "symmetryPlane")
        r = back.get_region(rotor.sem_id)
        self.assertEqual((r.region_type, r.inside_point, r.origin, r.axis, r.cad), (None, None, None, None, None))
        self.assertEqual(fd.region_type_for(r), "fluid")
        p = back.get_region(pair.sem_id).pair
        self.assertEqual((p.kind, p.transform, p.match_tolerance, p.check, p.zone, p.sector_count),
                         ("periodic", None, None, None, None, None))
        self.assertEqual(fd.relation_kind(p.kind), "periodic")


if __name__ == "__main__":
    unittest.main()
