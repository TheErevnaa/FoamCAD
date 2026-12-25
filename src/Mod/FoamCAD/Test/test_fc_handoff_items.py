# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamMesh hand-over items FC-1, FC-2, FC-4, FC-5, FC-7 (N:\\FoamMesh\\plans\\HANDOVER_2026-12-08_foamcad-side.md).

Plain CPython. The written sections themselves are checked on a runtime by
Plan/artifacts/fc-handoff-items-20261209/fc_items_check.py.
"""

from __future__ import annotations

import math
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.publish import foammesh_measure as fm  # noqa: E402
from foamcad.revision.persistence import carry_to_head  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    NameTriple,
    PublishIntent,
    RegionTable,
    SemanticRegion,
    SemanticRole,
    TopologicalEntityRef,
    new_revision_id,
    new_surface_region_id,
)


class BladeCount(unittest.TestCase):
    """FC-4: a rotor with no blades reports 0, a bladed one still counts its blades."""

    def test_faces_on_the_axis_are_no_blades(self):
        ends = [((150.0, 150.0, 0.0), 11309.7), ((150.0, 150.0, 100.0), 11309.7)]
        self.assertEqual(fm.blade_count(ends, [150, 150, 0], [0, 0, 1], tolerance=0.01), 0)

    def test_no_wall_faces_are_no_blades(self):
        self.assertEqual(fm.blade_count([], [0, 0, 0], [0, 0, 1], tolerance=0.01), 0)

    def test_five_blades_still_counted(self):
        blades = [((math.cos(2 * math.pi * k / 5) * 50, math.sin(2 * math.pi * k / 5) * 50, 0.0), 10.0)
                  for k in range(5)]
        hub = [((0.0, 0.0, 0.0), 300.0)]
        self.assertEqual(fm.blade_count(blades + hub, [0, 0, 0], [0, 0, 1], tolerance=0.5), 5)

    def test_one_off_axis_face_is_one(self):
        self.assertEqual(fm.blade_count([((40.0, 0.0, 0.0), 10.0)], [0, 0, 0], [0, 0, 1], tolerance=0.5), 1)


class CarryToHead(unittest.TestCase):
    """FC-5: names stored without their history come back on a fresh graph's head."""

    def setUp(self):
        self.table = RegionTable()
        self.inlet = SemanticRegion(sem_id=new_surface_region_id(), names=NameTriple.from_display("inlet"),
                                    role=SemanticRole.INLET, intent=PublishIntent.PUBLISH_AS_SURFACE)
        self.table.add_region(self.inlet)
        self.old = new_revision_id()
        time.sleep(0.002)  # ULIDs order by millisecond
        self.new = new_revision_id()
        self.table.membership(self.inlet.sem_id, self.old).add(TopologicalEntityRef("Duct", "Face1", "d"))
        latest = self.table.membership(self.inlet.sem_id, self.new)
        latest.add(TopologicalEntityRef("Duct", "Face1", "d"))
        latest.add(TopologicalEntityRef("Duct", "Face2", "d"))

    def test_newest_revision_is_carried(self):
        head = new_revision_id()
        self.assertEqual(carry_to_head(self.table, head), 1)
        members = {r.subelement for r in self.table.membership(self.inlet.sem_id, head).members}
        self.assertEqual(members, {"Face1", "Face2"})
        self.assertEqual([r.sem_id for r in self.table.regions_for_revision(head)], [self.inlet.sem_id])

    def test_a_head_with_rows_is_left_alone(self):
        self.assertEqual(carry_to_head(self.table, self.new), 0)

    def test_an_empty_table_carries_nothing(self):
        self.assertEqual(carry_to_head(RegionTable(), new_revision_id()), 0)


class _Shape:
    def __init__(self, kind):
        self.ShapeType = kind


class _Obj:
    def __init__(self, name, kind):
        self.Name, self.Shape = name, _Shape(kind)

    def isDerivedFrom(self, type_id):
        return type_id == "Part::Feature"


class LoneNamedFaces(unittest.TestCase):
    """FC-1: a named stand-alone sheet is picked out to be written as a one-face shell."""

    def test_named_sheet_is_picked_out(self):
        from foamcad.publish.handlers import _lone_named_faces

        faces = [(_Obj("Duct", "Solid"), [], ["inlet", ""]), (_Obj("FanDisk", "Face"), [], ["fan"]),
                 (_Obj("Plain", "Face"), [], [""])]
        self.assertEqual(_lone_named_faces(faces), {("", "FanDisk")})


class _Placement:
    def __init__(self, z):
        self.z = z

    def isSame(self, other, tolerance):
        return abs(self.z - other.z) <= tolerance


class _Body:
    def __init__(self, name, face_z):
        faces = [type("F", (), {"Placement": _Placement(z)})() for z in face_z]
        self.Name, self.Shape = name, type("S", (), {"Faces": faces, "Placement": _Placement(0.0)})()

    def isDerivedFrom(self, type_id):
        return type_id == "Part::Feature"


class LocatedNamedFaces(unittest.TestCase):
    """BUG-4652: a named body whose top cap is its bottom cap moved is written with the move baked in."""

    def test_moved_cap_of_a_named_body(self):
        from foamcad.publish.handlers import _located_named_faces

        sector = _Body("Sector", [0.0, 0.0, 20.0])
        self.assertEqual(_located_named_faces([(sector, [], ["rim", "", "rim"])]), {("", "Sector")})

    def test_unnamed_or_unmoved_bodies_are_left_alone(self):
        from foamcad.publish.handlers import _located_named_faces

        moved = _Body("Sector", [0.0, 20.0])
        box = _Body("Box", [0.0, 0.0])
        self.assertEqual(_located_named_faces([(moved, [], ["", ""]), (box, [], ["x", "x"])]), set())


class SourceWiring(unittest.TestCase):
    """FC-2, FC-5, FC-7: the fixes sit where the runtime check expects them."""

    def read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_refinement_level_is_kept_on_the_box(self):
        text = self.read("foamcad/cfd/handlers.py")
        body = text[text.index("def refinement_volume("):]
        body = body[:body.index("\ndef ", 1)]
        self.assertIn('"App::PropertyInteger", "RefinementLevel"', body)

    def test_pair_regions_fall_back_to_the_side_body(self):
        text = self.read("foamcad/publish/foammesh_handoff.py")
        self.assertIn("else model.body_of(side_a)", text)
        self.assertIn("else model.body_of(side_b)", text)

    def test_session_carries_names_without_history(self):
        text = self.read("Gui/commands.py")
        body = text[text.index("def _build_steps("):]
        self.assertIn("if restored_graph is None:\n        carry_to_head(regions, graph.head)", body)

    def test_blocked_publish_does_not_save(self):
        text = self.read("Gui/foammesh_handover.py")
        body = text[text.index("def _validate("):]
        body = body[:body.index("\ndef ", 1)]
        self.assertLess(body.index('decision == "block"'), body.index("_save_then("))
        publish = text[text.index("def publish_to_foammesh("):text.index("def _save_then(")]
        self.assertNotIn("_save_then(", publish)


if __name__ == "__main__":
    unittest.main()
