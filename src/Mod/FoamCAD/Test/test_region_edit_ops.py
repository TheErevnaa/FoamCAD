# SPDX-License-Identifier: LGPL-2.1-or-later
"""Named Regions list edits (PLAN-021 lane 1FG for lane 3E, audit A6-02).

SEM.REGION.DELETE, SEM.SURFACE.REMOVE_MEMBER, SEM.REGION.SET_COLOR and SEM.SURFACE.CREATE.BATCH: success,
each refusal (which changes nothing), and undo. Undo here is the record DOC.HISTORY.UNDO restores the names
from (`persistence.head_state` written before the command, `restore_head_state` after it): restoring it
must give back the table exactly, ids, roles, names, members in order, review state and colours. The
live undo through the document is in Test/region_edit_ops_check.py.

Plain CPython: naming has never needed a document.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Source  # noqa: E402
from foamcad.naming import register_all  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.revision.persistence import head_state, restore_head_state, to_json  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.semantic.ids import new_surface_region_id  # noqa: E402
from foamcad.semantic.region import InterfacePair, palette_color  # noqa: E402

UNKNOWN = str(new_surface_region_id())  # well formed, in no table
OPS = ("SEM.REGION.DELETE", "SEM.SURFACE.REMOVE_MEMBER", "SEM.REGION.SET_COLOR", "SEM.SURFACE.CREATE.BATCH")


class _Case(unittest.TestCase):
    def setUp(self):
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal())
        self.bound = register_all(self.facade)
        self._keys = 0
        self.inlet = self.create("Inlet", members=["Box.Face1", "Box.Face2", "Box.Face3"], role="inlet")
        self.wall = self.create("Wall", members=["Box.Face4", "Box.Face5"])

    def run_command(self, command_id, **params):
        self._keys += 1
        return self.facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                           expected_revision=self.graph.head,
                                           idempotency_key=f"re-{self._keys}", params=params))

    def create(self, name, **params):
        result = self.run_command("SEM.SURFACE.CREATE", name=name, **params)
        self.assertTrue(result.succeeded, result.message)
        return self.regions.get_region(result.semantic_impacts[0].sem_id)

    def members(self, region):
        return [str(r) for r in self.regions.membership(region.sem_id, self.graph.head).members]

    def payload(self, result, kind):
        return next(a.payload for a in result.artifacts if a.kind == kind)

    def refused(self, command_id, *fragments, **params):
        """The command is refused, its reason holds `fragments`, and nothing changed."""
        before, head = to_json(self.regions), self.graph.head
        result = self.run_command(command_id, **params)
        self.assertIsNot(result.status, LifecycleState.COMMITTED, result.message)
        for fragment in fragments:
            self.assertIn(fragment, result.message)
        self.assertEqual(self.graph.head, head)
        self.assertEqual(to_json(self.regions), before)
        return result

    def undoes(self, command_id, **params):
        """Run the command once (one revision), then restore the undo record taken before it: the table
        is back exactly."""
        head = self.graph.head
        record, before = head_state(self.regions, head), to_json(self.regions)
        names = sorted((str(r.sem_id), r.display_name, r.export_name, r.role, r.review_state, r.color)
                       for r in self.regions.regions.values())  # the undo record keeps regions in id order
        result = self.run_command(command_id, **params)
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.graph.get(self.graph.head).parent, head, "one journaled revision")
        self.assertNotEqual(to_json(self.regions), before, "the command changed the names")
        restore_head_state(self.regions, record, head)
        self.assertEqual(head_state(self.regions, head), record)
        self.assertEqual(sorted((str(r.sem_id), r.display_name, r.export_name, r.role, r.review_state, r.color)
                                for r in self.regions.regions.values()), names)
        return result


class TestRegistration(_Case):
    def test_the_four_operations_are_bound_and_declared(self):
        from foamcad.facade.param_spec import SPEC

        self.assertEqual(sorted(set(OPS) - set(self.bound)), [])
        self.assertEqual(sorted(op for op in OPS if op not in SPEC), [])


class TestRegionDelete(_Case):
    def test_delete_releases_its_faces_and_reports_the_ids(self):
        result = self.run_command("SEM.REGION.DELETE", regions=[str(self.inlet.sem_id)])
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.payload(result, "semantic_regions_deleted"),
                         {"deleted": [str(self.inlet.sem_id)],
                          "released_faces": ["Box.Face1", "Box.Face2", "Box.Face3"]})
        self.assertNotIn(self.inlet.sem_id, self.regions.regions)
        self.assertEqual(self.members(self.wall), ["Box.Face4", "Box.Face5"])

    def test_a_face_another_region_names_is_not_released(self):
        other = self.create("Overlap", members=["Box.Face1"], role="analysis_group", intent="authoring_geometry")
        result = self.run_command("SEM.REGION.DELETE", regions=str(self.inlet.sem_id))
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.payload(result, "semantic_regions_deleted")["released_faces"],
                         ["Box.Face2", "Box.Face3"])
        self.assertIn(other.sem_id, self.regions.regions)

    def test_undo_restores_ids_names_members_and_review_state(self):
        self.inlet.review_state = type(self.inlet.review_state)("reviewed_ok")
        self.undoes("SEM.REGION.DELETE", regions=[str(self.inlet.sem_id), str(self.wall.sem_id)])

    def test_unknown_id_is_refused(self):
        self.refused("SEM.REGION.DELETE", "no region", regions=[UNKNOWN])

    def test_locked_region_is_refused_even_with_force(self):
        self.inlet.lock("user")
        self.refused("SEM.REGION.DELETE", "locked", regions=[str(self.inlet.sem_id)], force=True)

    def test_an_interface_reference_is_refused_unless_forced(self):
        interface = self.create("Pair", members=["Box.Face6"])
        interface.pair = InterfacePair(side_a=self.inlet.sem_id, side_b=self.wall.sem_id)
        self.refused("SEM.REGION.DELETE", "interface 'Pair' (side a)", "force", regions=[str(self.inlet.sem_id)])
        result = self.run_command("SEM.REGION.DELETE", regions=[str(self.inlet.sem_id)], force=True)
        self.assertTrue(result.succeeded, result.message)
        self.assertTrue(any("deleted with force" in w for w in result.warnings), result.warnings)


class TestRemoveMember(_Case):
    def test_remove_keeps_the_rest_in_order(self):
        result = self.run_command("SEM.SURFACE.REMOVE_MEMBER", region=str(self.inlet.sem_id),
                                  members=["Box.Face2"])
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.payload(result, "semantic_members_removed"),
                         {"region": str(self.inlet.sem_id), "removed": ["Box.Face2"], "remaining": 2})
        self.assertEqual(self.members(self.inlet), ["Box.Face1", "Box.Face3"])

    def test_undo_restores_the_members_in_their_original_order(self):
        head = self.graph.head
        self.undoes("SEM.SURFACE.REMOVE_MEMBER", region=str(self.inlet.sem_id), members=["Box.Face1"])
        self.assertEqual([str(r) for r in self.regions.membership(self.inlet.sem_id, head).members],
                         ["Box.Face1", "Box.Face2", "Box.Face3"])

    def test_unknown_region_is_refused(self):
        self.refused("SEM.SURFACE.REMOVE_MEMBER", "no region", region=UNKNOWN,
                     members=["Box.Face1"])

    def test_a_face_that_is_not_a_member_is_refused_and_listed(self):
        self.refused("SEM.SURFACE.REMOVE_MEMBER", "Box.Face4", "not a member", region=str(self.inlet.sem_id),
                     members=["Box.Face1", "Box.Face4"])

    def test_removing_every_member_says_to_delete_the_region(self):
        self.refused("SEM.SURFACE.REMOVE_MEMBER", "SEM.REGION.DELETE", region=str(self.wall.sem_id),
                     members=["Box.Face4", "Box.Face5"])

    def test_locked_region_is_refused(self):
        self.inlet.lock("user")
        self.refused("SEM.SURFACE.REMOVE_MEMBER", "locked", region=str(self.inlet.sem_id), members=["Box.Face1"])


class TestSetColor(_Case):
    def test_set_then_clear(self):
        ids = [str(self.inlet.sem_id), str(self.wall.sem_id)]
        state = self.inlet.review_state
        result = self.run_command("SEM.REGION.SET_COLOR", regions=ids, color=[1.0, 0.5, 0.0])
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.payload(result, "semantic_region_color"), {"regions": ids, "color": [1.0, 0.5, 0.0]})
        self.assertEqual((self.inlet.color, self.wall.color), ((1.0, 0.5, 0.0), (1.0, 0.5, 0.0)))
        self.assertIs(self.inlet.review_state, state)
        result = self.run_command("SEM.REGION.SET_COLOR", regions=[str(self.wall.sem_id)], color=None)
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.wall.color, palette_color(1))  # its default: the second region added

    def test_a_locked_region_can_be_recoloured(self):
        self.inlet.lock("user")
        result = self.run_command("SEM.REGION.SET_COLOR", regions=[str(self.inlet.sem_id)], color=[0, 0, 1])
        self.assertTrue(result.succeeded, result.message)

    def test_undo_restores_each_previous_colour(self):
        self.undoes("SEM.REGION.SET_COLOR", regions=[str(self.inlet.sem_id), str(self.wall.sem_id)],
                    color=[0.2, 0.2, 0.2])

    def test_unknown_id_is_refused(self):
        self.refused("SEM.REGION.SET_COLOR", "no region", regions=[UNKNOWN], color=[0, 0, 0])

    def test_malformed_colour_is_refused(self):
        for bad in ([1, 0], [0, 0, 2], ["red", 0, 0]):
            self.refused("SEM.REGION.SET_COLOR", "color", regions=[str(self.inlet.sem_id)], color=bad)


class TestCreateBatch(_Case):
    ENTRIES = [{"name": "Fin 1", "members": ["Box.Face6"]},
               {"name": "Fin 2", "members": ["Box.Face7"], "role": "symmetry", "export_name": "fin_two",
                "description": "suggested from STEP name FIN_2"}]

    def test_creates_all_in_input_order_in_one_revision(self):
        head = self.graph.head
        result = self.run_command("SEM.SURFACE.CREATE.BATCH", regions=self.ENTRIES)
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.graph.get(self.graph.head).parent, head)
        created = self.payload(result, "semantic_regions_created")["created"]
        regions = [self.regions.regions[r.sem_id] for r in self.regions.regions.values() if str(r.sem_id) in created]
        self.assertEqual([str(r.sem_id) for r in regions], created)
        self.assertEqual([(r.display_name, r.export_name, r.role.value) for r in regions],
                         [("Fin 1", "fin_1", "wall"), ("Fin 2", "fin_two", "symmetry")])
        self.assertEqual([r.description for r in regions], ["", "suggested from STEP name FIN_2"])

    def test_undo_removes_them_all(self):
        self.undoes("SEM.SURFACE.CREATE.BATCH", regions=self.ENTRIES)

    def test_an_empty_member_list_is_refused_with_its_index(self):
        self.refused("SEM.SURFACE.CREATE.BATCH", "entry 1", "empty member list",
                     regions=[self.ENTRIES[0], {"name": "Empty", "members": []}])

    def test_a_duplicate_export_name_is_refused_with_its_index(self):
        self.refused("SEM.SURFACE.CREATE.BATCH", "entry 1", "already used",
                     regions=[self.ENTRIES[0], {"name": "Other", "members": ["Box.Face8"], "export_name": "fin_1"}])
        self.refused("SEM.SURFACE.CREATE.BATCH", "entry 0", "already used",
                     regions=[{"name": "Wall", "members": ["Box.Face8"]}])

    def test_a_face_another_new_entry_claims_is_refused(self):
        self.refused("SEM.SURFACE.CREATE.BATCH", "entry 1", "Box.Face6", "entry 0",
                     regions=[self.ENTRIES[0], {"name": "Twin", "members": ["Box.Face6"]}])

    def test_an_unknown_key_is_refused(self):
        self.refused("SEM.SURFACE.CREATE.BATCH", "regions", regions=[{"name": "X", "members": ["Box.Face9"],
                                                                      "colour": [1, 0, 0]}])


if __name__ == "__main__":
    unittest.main()
