# SPDX-License-Identifier: LGPL-2.1-or-later
"""Region identity is independent of the document name; rules and region
display work from what the model actually stores.

TD-L3-001 / L6-001 / L7-001: members were keyed by `doc.Name`, so a file
reopened as a copy (or after Save As) reported every face unassigned and
every member missing. TD-L6-005: Evaluate Rule sent templates without their
required fields and the handler rolled back on a bare KeyError. TD-L3-007 /
L6-003 / L6-004: Color by Region had no colours and interfaces no members.

The FoamCAD half of TD-L3-001 (real geometry, SEM.VALIDATE under two names)
is `Test/region_docname_check.py`.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.naming import register_all  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.revision.persistence import from_json, to_json  # noqa: E402
from foamcad.semantic import RegionTable, TopologicalEntityRef  # noqa: E402
from foamcad.semantic import rules  # noqa: E402
from foamcad.semantic.region import GeometricSignature, SurfaceType  # noqa: E402


class _Doc:
    def __init__(self, name):
        self.Name = name


def _sig():
    return GeometricSignature(SurfaceType.PLANE, 1.0, (0.0, 0.0, 0.0))


class _Session(unittest.TestCase):
    def facade(self, regions=None, document=None):
        self.regions = RegionTable() if regions is None else regions
        self.graph = RevisionGraph(root_actor="user")
        f = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
            document=document,
        )
        register_all(f)
        self._keys = 0
        return f

    def run_command(self, f, command_id, **params):
        self._keys += 1
        return f.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=self.graph.head,
                idempotency_key=f"rid-{self._keys}",
                params=params,
            )
        )


class TestDocumentNameIsNotIdentity(_Session):
    def test_refs_differing_only_in_document_name_are_the_same_entity(self):
        a = TopologicalEntityRef("Block", "Face1", "Unnamed")
        b = TopologicalEntityRef("Block", "Face1", "V2Work")
        self.assertEqual(a, b)
        self.assertEqual({a}, {b})
        self.assertEqual(set(), {a} - {b})

    def _saved_under(self, name):
        """A table as a file saved under document `name` stores it."""
        f = self.facade(document=_Doc(name))
        created = self.run_command(
            f, "SEM.SURFACE.CREATE", name="Inlet", role="inlet",
            members=[f"{name}#Block.Face1"],
        )
        self.assertTrue(created.succeeded, created.message)
        sem_id = created.semantic_impacts[0].sem_id
        membership = self.regions.membership(sem_id, self.graph.head)
        membership.signatures[f"{name}#Block.Face1"] = _sig()
        return to_json(self.regions), sem_id

    def test_a_table_read_into_a_differently_named_document_is_rebound(self):
        text, sem_id = self._saved_under("Unnamed")
        regions = from_json(text)
        head = next(rev for (sid, rev) in regions.memberships if sid == sem_id)
        membership = regions.memberships[(sem_id, head)]
        self.assertEqual([str(m) for m in membership.members], ["Unnamed#Block.Face1"])

        Facade(graph=RevisionGraph(root_actor="user"), regions=regions,
               capabilities=CapabilityRegistry.from_csv(), document=_Doc("V2Work"))

        self.assertEqual([str(m) for m in membership.members], ["V2Work#Block.Face1"])
        self.assertEqual(sorted(membership.signatures), ["V2Work#Block.Face1"])

    def test_both_names_give_the_same_members_and_keys(self):
        text, sem_id = self._saved_under("F29")
        seen = []
        for name in ("F29", "F29_param_named_published"):
            regions = from_json(text)
            Facade(graph=RevisionGraph(root_actor="user"), regions=regions,
                   capabilities=CapabilityRegistry.from_csv(), document=_Doc(name))
            (membership,) = [m for (sid, _), m in regions.memberships.items() if sid == sem_id]
            seen.append(
                ([m.object_name + "." + m.subelement for m in membership.members],
                 sorted(k.split("#", 1)[1] for k in membership.signatures),
                 all(k.startswith(name + "#") for k in membership.signatures))
            )
        self.assertEqual(seen[0], seen[1])
        self.assertTrue(seen[1][2])

    def test_a_member_named_under_another_document_joins_this_one(self):
        f = self.facade(document=_Doc("Current"))
        created = self.run_command(
            f, "SEM.SURFACE.CREATE", name="Wall", members=["Stale#Block.Face2"]
        )
        self.assertTrue(created.succeeded, created.message)
        membership = self.regions.membership(created.semantic_impacts[0].sem_id, self.graph.head)
        self.assertEqual([str(m) for m in membership.members], ["Current#Block.Face2"])


class TestEveryRuleTemplateEvaluates(_Session):
    def test_all_registered_predicates_have_a_template_the_handler_accepts(self):
        kinds = rules.registered_predicates()
        self.assertEqual(len(kinds), 39)
        f = self.facade()
        failures = {}
        for kind in kinds:
            body = rules.predicate_template(kind)
            # What `ask_rule` sends: nulls dropped as "not constrained".
            sent = {k: v for k, v in body.items() if v is not None or k == "predicate"}
            result = self.run_command(
                f, "SEM.RULE.EVALUATE",
                rule={"predicate": sent, "entity_kind": "face", "name": kind},
            )
            if not result.succeeded:
                failures[kind] = result.message
        self.assertEqual(failures, {})

    def test_a_missing_required_field_is_named_not_a_key_error(self):
        f = self.facade()
        result = self.run_command(
            f, "SEM.RULE.EVALUATE",
            rule={"predicate": {"predicate": "axis_parallel_to"}, "entity_kind": "face"},
        )
        self.assertFalse(result.succeeded)
        self.assertIn("needs the field 'axis'", result.message)
        self.assertNotIn("KeyError", result.message)

    def test_a_rule_with_no_predicate_names_the_field(self):
        f = self.facade()
        result = self.run_command(f, "SEM.RULE.EVALUATE", rule={"entity_kind": "face"})
        self.assertFalse(result.succeeded)
        self.assertIn("missing the field 'predicate'", result.message)


class TestInterfaceRowsCarryTheirSides(_Session):
    def test_interface_row_lists_both_sides_faces(self):
        f = self.facade()
        a = self.run_command(f, "SEM.SURFACE.CREATE", name="Rotor side",
                             role="interface_side", members=["Rotor.Face1"])
        b = self.run_command(f, "SEM.SURFACE.CREATE", name="Stator side",
                             role="interface_side", members=["Stator.Face4"])
        self.assertTrue(a.succeeded and b.succeeded)
        sa, sb = a.semantic_impacts[0].sem_id, b.semantic_impacts[0].sem_id
        pair = self.run_command(f, "SEM.INTERFACE.CREATE", side_a=str(sa), side_b=str(sb), name="MRF")
        self.assertTrue(pair.succeeded, pair.message)
        row = next(r for r in f.named_regions() if r["kind"] == "interface")
        self.assertEqual(row["members"], ["Rotor.Face1", "Stator.Face4"])
        self.assertEqual(row["member_count"], 2)
        self.assertEqual((row["side_a"], row["side_b"]), (str(sa), str(sb)))


class TestRegionColourIsStoredAtCreation(_Session):
    """ISSUE-26: a region gets a stable colour when it is created, not only on display."""

    def _create(self, f, name, index):
        created = self.run_command(f, "SEM.SURFACE.CREATE", name=name, role="wall",
                                   members=[f"D#Block.Face{index}"])
        self.assertTrue(created.succeeded, created.message)
        return self.regions.get_region(created.semantic_impacts[0].sem_id)

    def test_created_regions_store_distinct_colours_that_survive_save_and_open(self):
        f = self.facade(document=_Doc("D"))
        first, second = self._create(f, "Wall A", 1), self._create(f, "Wall B", 2)
        self.assertIsNotNone(first.color)
        self.assertIsNotNone(second.color)
        self.assertNotEqual(first.color, second.color)
        reopened = from_json(to_json(self.regions))
        self.assertEqual(reopened.get_region(first.sem_id).color, first.color)
        self.assertEqual(reopened.get_region(second.sem_id).color, second.color)
        row = next(r for r in f.named_regions() if r["sem_id"] == str(first.sem_id))
        self.assertEqual(tuple(row["color"]), first.color)

    def test_same_creation_order_gives_the_same_colours(self):
        colours = []
        for _ in range(2):
            f = self.facade(document=_Doc("D"))
            colours.append([self._create(f, n, i).color for i, n in enumerate("ABC", 1)])
        self.assertEqual(colours[0], colours[1])

    def test_an_explicit_colour_is_kept(self):
        f = self.facade(document=_Doc("D"))
        region = self._create(f, "Wall A", 1)
        region.color = (0.1, 0.2, 0.3)
        self.assertEqual(from_json(to_json(self.regions)).get_region(region.sem_id).color,
                         (0.1, 0.2, 0.3))

    def test_a_region_saved_without_a_colour_gets_one_when_read(self):
        import json  # noqa: PLC0415

        f = self.facade(document=_Doc("D"))
        region = self._create(f, "Wall A", 1)
        payload = json.loads(to_json(self.regions))
        for entry in payload["regions"]:
            entry["color"] = None  # as a document saved before ISSUE-26 stores it
        reopened = from_json(json.dumps(payload))
        self.assertIsNotNone(reopened.get_region(region.sem_id).color)


class TestDisplayColourFallback(unittest.TestCase):
    def setUp(self):
        patch_modules({"FoamApp": types.ModuleType("FoamApp"),
                                 "FoamGui": types.ModuleType("FoamGui")}).start()
        self.addCleanup(patch.stopall)
        import importlib  # noqa: PLC0415

        import Gui.region_display as module  # noqa: PLC0415

        self.rd = importlib.reload(module)

    def test_rows_without_a_stored_colour_get_a_deterministic_one(self):
        rows = [
            {"display_name": "A", "color": None, "members": ["B.Face1"]},
            {"display_name": "B", "color": [0.1, 0.2, 0.3], "members": ["B.Face2"]},
            {"display_name": "C", "members": ["B.Face3"]},
        ]
        first = self.rd.with_display_colors(rows)
        self.assertEqual(first, self.rd.with_display_colors(rows))
        self.assertEqual(first[1]["color"], [0.1, 0.2, 0.3])
        self.assertIsNotNone(self.rd.normalise_color(first[0]["color"]))
        self.assertIsNotNone(self.rd.normalise_color(first[2]["color"]))
        self.assertNotEqual(first[0]["color"], first[2]["color"])
        self.assertIsNone(rows[0]["color"])  # the read model is not mutated

    def test_find_object_ignores_a_stale_document_prefix(self):
        body = types.SimpleNamespace(Name="Body")
        document = types.SimpleNamespace(Name="Copy", getObject=lambda n: body if n == "Body" else None)
        reference = self.rd.parse_reference("Original#Body.Face1")
        self.assertIs(self.rd._find_object(document, reference), body)


if __name__ == "__main__":
    unittest.main()
