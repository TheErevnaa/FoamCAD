# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamMesh hand-off lane A: the facade operations (F2, F3, F4 region type, F5, F11, F12, F15).

SEM.INTERFACE.CREATE with the new fields, SEM.SURFACE.SET_PATCH_TYPE, SEM.INTERFACE.SET_KIND / SWAP /
DELETE / CHECK / FIND / FROM_REPORT and SEM.VOLUME.SET_CAD_PICKS: success, refusals (which change
nothing), and one undo step for an accepted list. Face signatures are served by `fmh_support.faces`.
Plain CPython.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fmh_support import Harness, faces, sig  # noqa: E402

from foamcad.facade import LifecycleState  # noqa: E402
from foamcad.revision.persistence import head_state, restore_head_state, to_json  # noqa: E402

BOX = {"Box.Face1": sig(100, (0, 10, 2.5), (-1, 0, 0), body="Box"),
       "Box.Face2": sig(100, (10, 10, 2.5), (1, 0, 0), body="Box"),
       "Box.Face3": sig(50, (5, 0, 2.5), (0, -1, 0), body="Box"),
       "Box.Face4": sig(50, (5, 20, 2.5), (0, 1, 0), body="Box"),
       "Box.Face5": sig(200, (5, 10, 0), (0, 0, -1), body="Box"),
       "Box.Face6": sig(200, (5, 10, 5), (0, 0, 1), body="Box")}


class _Case(unittest.TestCase):
    signatures = BOX

    def setUp(self):
        self.h = Harness()
        self._faces = faces(self.signatures)
        self._faces.__enter__()
        self.addCleanup(self._faces.__exit__, None, None, None)

    def surface(self, name, members, **kw):
        return self.h.create("SEM.SURFACE.CREATE", name, members=members, **kw)

    def pair(self, a, b, **kw):
        result = self.h.ok("SEM.INTERFACE.CREATE", name=f"{a.display_name} pair", side_a=str(a.sem_id),
                           side_b=str(b.sem_id), **kw)
        return self.h.region(self.h.payload(result, "interface_pair")["interface"]), result

    def refused(self, op, *fragments, **kw):
        before, head = to_json(self.h.regions), self.h.graph.head
        result = self.h.run(op, **kw)
        self.assertIsNot(result.status, LifecycleState.COMMITTED, result.message)
        for fragment in fragments:
            self.assertIn(fragment, result.message)
        self.assertEqual(to_json(self.h.regions), before)
        self.assertEqual(self.h.graph.head, head)
        return result


class Create(_Case):
    def test_kind_transform_tolerance_and_check_are_stored(self):
        a, b = self.surface("Left", ["Box.Face1"]), self.surface("Right", ["Box.Face2"])
        p, result = self.pair(a, b, kind="cyclic", match_tolerance=0.05,
                              transform={"type": "translational", "separationVector": [10, 0, 0]})
        self.assertEqual(p.pair.kind, "cyclic")
        self.assertEqual(p.pair.match_tolerance, 0.05)
        self.assertEqual(p.pair.transform, {"type": "translational", "separationVector": [10.0, 0.0, 0.0]})
        self.assertEqual(p.pair.check["status"], "passed")
        self.assertEqual(self.h.payload(result, "interface_pair")["check"], "passed")

    def test_legacy_kind_still_accepted(self):
        a, b = self.surface("Left", ["Box.Face1"]), self.surface("Right", ["Box.Face2"])
        p, _ = self.pair(a, b, kind="periodic")
        self.assertEqual(p.pair.kind, "periodic")
        self.assertEqual(p.pair.check["status"], "passed")

    def test_failed_check_warns_and_saves(self):
        """The pair is kept with its failed check; the existing 12.16 gate sends the revision to review."""
        a, b = self.surface("Left", ["Box.Face1"]), self.surface("Top", ["Box.Face6"])
        result = self.h.run("SEM.INTERFACE.CREATE", name="P", side_a=str(a.sem_id), side_b=str(b.sem_id),
                            kind="cyclic")
        self.assertIn(result.status, (LifecycleState.COMMITTED, LifecycleState.REQUIRES_REVIEW), result.message)
        p = self.h.region(self.h.payload(result, "interface_pair")["interface"])
        self.assertEqual(p.pair.check["status"], "failed")
        self.assertTrue(any("match check failed" in w for w in result.warnings))

    def test_unknown_kind_and_bad_transform_refused(self):
        a, b = self.surface("Left", ["Box.Face1"]), self.surface("Right", ["Box.Face2"])
        self.refused("SEM.INTERFACE.CREATE", "glued", name="P", side_a=str(a.sem_id), side_b=str(b.sem_id),
                     kind="glued")
        self.refused("SEM.INTERFACE.CREATE", "transform", name="P", side_a=str(a.sem_id), side_b=str(b.sem_id),
                     transform={"type": "spiral"})

    def test_volume_region_type(self):
        fluid = self.h.create("SEM.VOLUME.CREATE", "Air", members=["Box"])
        self.assertEqual(fluid.region_type, "fluid")
        self.h.ok("SEM.VOLUME.CLASSIFY", region=str(fluid.sem_id), role="solid_volume")
        self.assertEqual(fluid.region_type, "solid")


class PatchType(_Case):
    def test_set_and_clear(self):
        s = self.surface("Front", ["Box.Face5"], role="symmetry")
        self.h.ok("SEM.SURFACE.SET_PATCH_TYPE", region=str(s.sem_id), patch_type="wedge")
        self.assertEqual(s.mesh_patch_type, "wedge")
        self.h.ok("SEM.SURFACE.SET_PATCH_TYPE", region=str(s.sem_id), patch_type=None)
        self.assertIsNone(s.mesh_patch_type)

    def test_refusals(self):
        s = self.surface("Front", ["Box.Face5"])
        self.refused("SEM.SURFACE.SET_PATCH_TYPE", region=str(s.sem_id), patch_type="cyclic")
        a, b = self.surface("Left", ["Box.Face1"]), self.surface("Right", ["Box.Face2"])
        self.pair(a, b, kind="cyclic")
        self.refused("SEM.SURFACE.SET_PATCH_TYPE", "from its pair", region=str(a.sem_id), patch_type="wall")
        volume = self.h.create("SEM.VOLUME.CREATE", "Air", members=["Box"])
        self.refused("SEM.SURFACE.SET_PATCH_TYPE", "not a surface", region=str(volume.sem_id), patch_type="wall")

    def test_the_regions_list_offers_it(self):
        """BUG-4664: a person can set it: the Named Regions menu offers the types, ticks the one in use, and offers
        none for a surface typed by its pair or for a volume."""
        from Gui.foammesh_model import patch_type_choices

        s = self.surface("Front", ["Box.Face5"], role="symmetry")

        def choices(region):
            row = next(r for r in self.h.facade.named_regions() if r["sem_id"] == str(region.sem_id))
            return dict(patch_type_choices(row))

        self.assertEqual([k for k, on in choices(s).items() if on], [None])
        self.h.ok("SEM.SURFACE.SET_PATCH_TYPE", region=str(s.sem_id), patch_type="wedge")
        self.assertEqual([k for k, on in choices(s).items() if on], ["wedge"])
        self.assertIn("wall", choices(s))
        a, b = self.surface("Left", ["Box.Face1"]), self.surface("Right", ["Box.Face2"])
        self.pair(a, b, kind="cyclic")
        self.assertEqual(choices(a), {})
        self.assertEqual(choices(self.h.create("SEM.VOLUME.CREATE", "Air", members=["Box"])), {})


class PairEdits(_Case):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.surface("Left", ["Box.Face1"]), self.surface("Right", ["Box.Face2"])
        self.p, _ = self.pair(self.a, self.b, kind="cyclic")

    def test_set_kind_rechecks(self):
        self.h.ok("SEM.INTERFACE.SET_KIND", pair=str(self.p.sem_id), kind="mapped")
        self.assertEqual(self.p.pair.kind, "mapped")
        self.assertEqual(self.p.pair.transform, {"type": "coincident"})
        self.assertEqual(self.p.pair.check["status"], "failed")  # the two ends of a box do not coincide
        self.h.ok("SEM.INTERFACE.SET_KIND", pair=str(self.p.sem_id), kind="cyclicNonConformal")
        self.assertEqual(self.p.pair.check["status"], "passed")
        self.assertEqual(self.p.pair.transform["type"], "translational")

    def test_swap_inverts_the_transform(self):
        self.h.ok("SEM.INTERFACE.SWAP", pair=str(self.p.sem_id))
        self.assertEqual(self.p.pair.sides, (self.b.sem_id, self.a.sem_id))
        self.assertEqual(self.p.pair.transform["separationVector"], [-10.0, 0.0, 0.0])
        self.assertEqual(self.p.pair.check["status"], "passed")

    def test_delete_keeps_the_sides(self):
        self.h.ok("SEM.INTERFACE.DELETE", pair=str(self.p.sem_id))
        self.assertNotIn(self.p.sem_id, self.h.regions.regions)
        self.assertIn(self.a.sem_id, self.h.regions.regions)
        self.refused("SEM.INTERFACE.DELETE", "not a pair", pair=str(self.a.sem_id))

    def test_check_all_and_one(self):
        c, d = self.surface("Front", ["Box.Face3"]), self.surface("Back", ["Box.Face5"])
        self.h.run("SEM.INTERFACE.CREATE", name="Bad", side_a=str(c.sem_id), side_b=str(d.sem_id), kind="cyclic")
        result = self.h.run("SEM.INTERFACE.CHECK")
        self.assertIn(result.status, (LifecycleState.COMMITTED, LifecycleState.REQUIRES_REVIEW), result.message)
        payload = self.h.payload(result, "interface_checks")
        self.assertEqual((payload["checked"], payload["failed"]), (2, 1))
        result = self.h.run("SEM.INTERFACE.CHECK", pair=str(self.p.sem_id))
        self.assertEqual(self.h.payload(result, "interface_checks")["checked"], 1)

    def test_unknown_kind_refused(self):
        self.refused("SEM.INTERFACE.SET_KIND", pair=str(self.p.sem_id), kind="glued")


class Find(_Case):
    def test_dry_run_then_accept_is_one_undo_step(self):
        result = self.h.ok("SEM.INTERFACE.FIND")
        payload = self.h.payload(result, "interface_proposals")
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["created"], [])
        self.assertEqual(len(payload["proposals"]), 3)
        self.assertEqual(len(self.h.regions.regions), 0)

        head = self.h.graph.head
        record = head_state(self.h.regions, head)
        ids = [p["id"] for p in payload["proposals"][:2]]
        result = self.h.ok("SEM.INTERFACE.FIND", accept=ids)
        created = self.h.payload(result, "interface_proposals")["created"]
        self.assertEqual([c["id"] for c in created], ids)
        pairs = [self.h.region(c["interface"]) for c in created]
        for p in pairs:
            self.assertEqual(p.pair.kind, "cyclic")
            self.assertEqual(p.pair.check["status"], "passed")
            side = self.h.regions.get_region(p.pair.side_a)
            self.assertTrue(side.display_name.startswith("periodic_Box_Face"), side.display_name)
        self.assertEqual(len(self.h.regions.regions), 6)
        self.assertEqual(self.h.graph.get(self.h.graph.head).parent, head, "one journaled revision")
        restore_head_state(self.h.regions, record, head)
        self.assertEqual(head_state(self.h.regions, head), record)
        self.assertEqual(len(self.h.regions.regions), 0)


    def test_paired_and_decided_faces_are_left_out(self):
        self.surface("In", ["Box.Face1"], role="inlet")
        payload = self.h.payload(self.h.ok("SEM.INTERFACE.FIND"), "interface_proposals")
        self.assertEqual(len(payload["proposals"]), 2)

    def test_paired_faces_are_left_out(self):
        self.pair(self.surface("Left", ["Box.Face1"]), self.surface("Right", ["Box.Face2"]), kind="cyclic")
        payload = self.h.payload(self.h.ok("SEM.INTERFACE.FIND"), "interface_proposals")
        self.assertEqual(len(payload["proposals"]), 2)

    def test_bodies_filter_and_unknown_id(self):
        payload = self.h.payload(self.h.ok("SEM.INTERFACE.FIND", bodies=["Other"]), "interface_proposals")
        self.assertEqual(payload["proposals"], [])
        self.refused("SEM.INTERFACE.FIND", "no proposal", accept=["prop_nope"])


class FindRotational(_Case):
    import math as _m
    signatures = {"S.Face1": sig(1.0, (1.5, 0, 0.5), (0, -1, 0), body="S"),
                  "S.Face2": sig(1.0, (1.5 * _m.cos(_m.radians(30)), 1.5 * _m.sin(_m.radians(30)), 0.5),
                                 (-_m.sin(_m.radians(30)), _m.cos(_m.radians(30)), 0), body="S")}

    def test_accept_records_sector_count(self):
        payload = self.h.payload(self.h.ok("SEM.INTERFACE.FIND", axis={"direction": [0, 0, 1]}), "interface_proposals")
        (proposal,) = payload["proposals"]
        result = self.h.ok("SEM.INTERFACE.FIND", accept=[proposal["id"]])
        p = self.h.region(self.h.payload(result, "interface_proposals")["created"][0]["interface"])
        self.assertEqual(p.pair.sector_count, 12)
        self.assertEqual(p.pair.transform["type"], "rotational")


class FromReport(_Case):
    signatures = {"Air.Face1": sig(4, (0, 0, 1), (0, 0, 1), body="Air"),
                  "Plate.Face2": sig(4, (0, 0, 1), (0, 0, -1), body="Plate"),
                  "Air.Face3": sig(2, (5, 0, 1), (0, 0, 1), body="Air"),
                  "Plate.Face4": sig(1, (5, 0.5, 1), (0, 0, -1), body="Plate"),
                  "Plate.Face5": sig(1, (5, -0.5, 1), (0, 0, -1), body="Plate")}

    CONFORMAL = {"a": "Air", "b": "Plate", "kind": "conformal", "paired": [{"a": "Face1", "b": "Face2", "area_mm2": 4}],
                 "unpaired": [], "action": "Share Topology"}
    NON_CONFORMAL = {"a": "Air", "b": "Plate", "kind": "non_conformal",
                     "paired": [{"a": "Face3", "b": "Face4", "area_mm2": 1}],
                     "unpaired": [{"side": "b", "face": "Face5", "area_mm2": 1, "covered_fraction": 1.0}],
                     "action": "Imprint"}

    def setUp(self):
        super().setUp()
        self.h.create("SEM.VOLUME.CREATE", "Air", members=["Air"])
        self.h.create("SEM.VOLUME.CREATE", "Plate", members=["Plate"], role="solid_volume")

    def test_conformal_and_non_conformal(self):
        payload = self.h.payload(self.h.ok("SEM.INTERFACE.FROM_REPORT", rows=[self.CONFORMAL, self.NON_CONFORMAL,
                                                                           {"a": "Air", "b": "X", "kind": "gapped"}]),
                                 "interface_proposals")
        kinds = {p["reportKind"]: p for p in payload["proposals"]}
        self.assertEqual(kinds["conformal"]["kind"], "mapped")  # fluid and solid
        self.assertEqual(kinds["non_conformal"]["sideB"], ["Plate.Face4", "Plate.Face5"])
        for p in payload["proposals"]:
            self.assertEqual(p["check"]["status"], "passed", p["check"]["reason"])
            self.assertEqual(p["transform"], {"type": "coincident"})
        self.assertEqual(payload["skipped"][0]["kind"], "gapped")
        result = self.h.ok("SEM.INTERFACE.FROM_REPORT", rows=[self.CONFORMAL, self.NON_CONFORMAL],
                           accept=[p["id"] for p in payload["proposals"]])
        self.assertEqual(len(self.h.payload(result, "interface_proposals")["created"]), 2)

    def test_overlapping_is_refused_with_the_reason(self):
        row = {"a": "Air", "b": "Plate", "kind": "overlapping", "action": "Decide which body owns the overlap."}
        self.refused("SEM.INTERFACE.FROM_REPORT", "Decide which body owns the overlap.", rows=[row])

    def test_edge_contact_gapped_separate_pair_nothing(self):
        rows = [{"a": "Air", "b": "Plate", "kind": k} for k in ("edge_contact", "gapped", "separate")]
        payload = self.h.payload(self.h.ok("SEM.INTERFACE.FROM_REPORT", rows=rows), "interface_proposals")
        self.assertEqual((payload["proposals"], len(payload["skipped"])), ([], 3))

    def test_failed_proposal_cannot_be_accepted(self):
        row = dict(self.CONFORMAL, paired=[{"a": "Face1", "b": "Face4", "area_mm2": 1}])
        payload = self.h.payload(self.h.ok("SEM.INTERFACE.FROM_REPORT", rows=[row]), "interface_proposals")
        self.assertEqual(payload["proposals"][0]["check"]["status"], "failed")
        self.refused("SEM.INTERFACE.FROM_REPORT", "failed its match check", rows=[row],
                     accept=[payload["proposals"][0]["id"]])


class CadPicks(_Case):
    def test_set_and_clear(self):
        rotor = self.h.create("SEM.VOLUME.CREATE", "Rotor", members=["Box"], role="rotating_volume")
        self.h.ok("SEM.VOLUME.SET_CAD_PICKS", region=str(rotor.sem_id), rotor_bodies=["Prop", "Hub"],
                  axis_source="Hub.Face3")
        self.assertEqual(rotor.cad, {"rotor_bodies": ["Hub", "Prop"], "axis_source": "Hub.Face3"})
        self.h.ok("SEM.VOLUME.SET_CAD_PICKS", region=str(rotor.sem_id))
        self.assertIsNone(rotor.cad)

    def test_surface_refused(self):
        s = self.surface("Left", ["Box.Face1"])
        self.refused("SEM.VOLUME.SET_CAD_PICKS", "not a volume", region=str(s.sem_id), axis_source="X")


if __name__ == "__main__":
    unittest.main()
