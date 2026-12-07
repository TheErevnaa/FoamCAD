# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2328 (lane 1EH): the memoised undo record is the old full record, byte for byte.

`head_state` builds its text from pieces memoised by content key (Plan/artifacts/plan-021-20261111/1EH/
HEAD-STATE-DESIGN.md). Checked here: parity with the full encode after in-place mutation of every kind
of field, old records restore as before, a reused origin is the snapshot's text, and the verification
switch (FOAMCAD_VERIFY_INCREMENTAL=1) raises when a key lies.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # test_region_durability's FakeDocument
# BUG-2452: set only while this module runs, not for the whole discover run
_ENV = mock.patch.dict(os.environ, {"FOAMCAD_VERIFY_INCREMENTAL": os.environ.get("FOAMCAD_VERIFY_INCREMENTAL", "1")})
setUpModule, tearDownModule = _ENV.start, _ENV.stop

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.param import register_all  # noqa: E402
from foamcad.param.registry import (  # noqa: E402
    REGISTRY_ATTRIBUTE, Binding, BindingKind, Parameter, ParameterRegistry, new_parameter_id)
from foamcad.revision import OperationJournal, RevisionGraph, persistence  # noqa: E402
from foamcad.revision.persistence import (  # noqa: E402
    HeadStateMismatch, _head_state_full, head_state, restore_head_state)
from foamcad.semantic import (  # noqa: E402
    GeometricSignature, NameTriple, PublishIntent, RegionTable, SemanticRegion, SemanticRole, SurfaceType,
    TopologicalEntityRef, new_revision_id, new_surface_region_id)

from foamcad.semantic import names  # noqa: E402
from test_region_durability import FakeDocument  # noqa: E402


def _sig(area):
    return GeometricSignature(surface_type=SurfaceType.PLANE, area=area, centroid=(1.0, 2.0, 3.0),
                              normal=(0.0, 0.0, 1.0), edge_lengths=(1.0, 2.0))


def _table():
    table, head = RegionTable(), new_revision_id()
    registry = ParameterRegistry()
    for i in range(30):
        registry.add(Parameter(param_id=new_parameter_id(), names=NameTriple.from_display(f"P {i}"),
                               dimension="length", unit="mm", value=float(i),
                               formula=f"p_{i - 1} + 1 mm" if i % 3 == 2 else ""))
    setattr(table, REGISTRY_ATTRIBUTE, registry)
    for i in range(5):
        region = SemanticRegion(sem_id=new_surface_region_id(), names=NameTriple.from_display(f"Wall {i}"),
                                role=SemanticRole.WALL, intent=PublishIntent.PUBLISH_AS_SURFACE,
                                tags=frozenset({"a"}), color=(0.1, 0.2, 0.3))
        table.add_region(region)
        membership = table.membership(region.sem_id, head)
        membership.add(TopologicalEntityRef("Box", f"Face{i + 1}", "doc"))
        membership.signatures[f"doc#Box.Face{i + 1}"] = _sig(float(i + 1))
    return table, head


class TestPieces(unittest.TestCase):
    def assert_same(self, table, head):
        self.assertEqual(persistence.state_text(table, head), _head_state_full(table, head))

    def test_equal_to_the_full_encode_after_every_kind_of_in_place_mutation(self):
        table, head = _table()
        self.assert_same(table, head)
        registry = getattr(table, REGISTRY_ATTRIBUTE)
        first, region = next(iter(registry)), next(iter(table.regions.values()))
        membership = table.memberships[(region.sem_id, head)]
        mutations = [
            lambda: setattr(first, "value", 7.5),
            lambda: setattr(first, "value", 7),          # 7 and 7.5 and 7.0 encode differently
            lambda: setattr(first, "value", 7.0),
            lambda: setattr(first, "value", -0.0),
            lambda: setattr(first, "binding", Binding(BindingKind.PROPERTY, "Sketch", "w")),
            lambda: setattr(first.binding, "target", "h"),  # nested in-place
            lambda: setattr(first.names, "display_name", "Renamed"),
            lambda: setattr(first, "constraints", ("p_0 > 1 mm",)),
            lambda: setattr(first, "may_change_topology", True),
            lambda: registry.configurations.append({"name": "A", "values": {"p_0": 1.0}, "suppressed": [],
                                                    "properties": {}}),
            lambda: registry.configurations[0]["values"].__setitem__("p_1", 2.0),
            lambda: setattr(registry, "active_configuration", "A"),
            lambda: setattr(region, "tags", frozenset({"a", "b"})),
            lambda: setattr(region, "color", (0.1, 0.2, 0.4)),
            lambda: setattr(region, "description", "moved"),
            lambda: setattr(region, "remainder_of", ("Body",)),
            lambda: membership.add(TopologicalEntityRef("Box", "Face9", "doc")),
            lambda: membership.signatures.__setitem__("doc#Box.Face9", _sig(-0.0)),
            lambda: registry.parameters.pop(first.param_id),
            lambda: table.regions.pop(region.sem_id),
        ]
        for i, mutate in enumerate(mutations):
            mutate()
            with self.subTest(mutation=i):
                self.assert_same(table, head)

    def test_the_registry_change_counter_keys_the_parameters(self):
        # PERF/2328-counter-api.md: `parameters_stamp` stands for the parameter keys; simulated here by a
        # counter bumped after each mutation, as the registry's own will be
        table, head = _table()
        registry = getattr(table, REGISTRY_ATTRIBUTE)
        counter = iter(range(1, 10**6))
        stamp = [next(counter)]
        first = next(iter(registry))
        with mock.patch.object(ParameterRegistry, "parameters_stamp", property(lambda self: stamp[0]), create=True):
            self.assert_same(table, head)
            self.assertEqual(persistence.state_key(table, head)[3][1], ("parameters_stamp", stamp[0]))
            with mock.patch.object(persistence, "_parameter_key", side_effect=AssertionError("re-keyed")):
                persistence.state_key(table, head)  # the stamp did not move: no parameter is read again
            for mutate in (lambda: setattr(first, "value", 3.25), lambda: setattr(first.binding, "target", "h"),
                           lambda: setattr(first.names, "display_name", "Again"),
                           lambda: registry.parameters.pop(first.param_id)):
                before = persistence.state_key(table, head)
                mutate()
                stamp[0] = next(counter)
                self.assertNotEqual(before, persistence.state_key(table, head))
                self.assert_same(table, head)
                self.assertEqual(head_state(table, head), _head_state_full(table, head))

    def test_a_moved_stamp_rereads_only_the_parameters_written(self):
        # PERF round 3: one PARAM.SET re-reads one parameter, not all of them (O(1) per command, not O(n))
        table, head = _table()
        registry = getattr(table, REGISTRY_ATTRIBUTE)
        first = next(iter(registry))
        self.assert_same(table, head)
        real = persistence._parameter_key
        with mock.patch.object(persistence, "_parameter_key", side_effect=real) as keyed:
            first.value = 7.5
            self.assert_same(table, head)
            self.assertEqual(keyed.call_count, 1)
            first.names.display_name = "Renamed"  # in place: found in names.DIRTY, so only its parameter
            self.assert_same(table, head)
            self.assertEqual(keyed.call_count, 2)
            names.DIRTY.clear()  # the facade's snapshot took them: the write below is not traceable, all re-read
            first.binding.target = "elsewhere"
            names.DIRTY.clear()
            self.assert_same(table, head)
            self.assertEqual(keyed.call_count, 2 + len(registry))

    def test_an_old_full_record_restores_as_before(self):
        table, head = _table()
        old = _head_state_full(table, head)
        restored, new_head = RegionTable(), new_revision_id()
        restore_head_state(restored, old, new_head)
        self.assertEqual(head_state(restored, new_head), old)

    def test_the_switch_raises_when_a_key_lies(self):
        table, head = _table()
        head_state(table, head)
        first = next(iter(getattr(table, REGISTRY_ATTRIBUTE)))

        def lying(p):  # a key that forgets the stamp, so a changed value hits the old piece
            return ("param", p.export_name)
        with mock.patch.object(persistence, "_parameter_key", lying):
            first.description = first.description  # moves parameters_stamp, so the lying keys are taken and stored
            head_state(table, head)
            first.value = 99.0
            with self.assertRaises(HeadStateMismatch):
                head_state(table, head)

    def test_a_write_restamps_and_a_snapshot_keeps_the_stamp(self):
        import pickle
        table, _ = _table()
        first = next(iter(getattr(table, REGISTRY_ATTRIBUTE)))
        stamp = first._stamp
        copy = pickle.loads(pickle.dumps(first))
        self.assertEqual(copy._stamp, stamp)
        first.value = first.value  # even an equal write restamps
        self.assertNotEqual(first._stamp, stamp)
        self.assertEqual(copy._stamp, stamp)

    def test_the_stamp_leaves_pickle_deepcopy_and_equality_as_before(self):
        import copy
        import pickle
        table, _ = _table()
        for parameter in getattr(table, REGISTRY_ATTRIBUTE):
            pickled, deep = pickle.loads(pickle.dumps(parameter)), copy.deepcopy(parameter)
            self.assertEqual(pickled, parameter)  # the worker replica and the `_freeze` snapshot rely on these
            self.assertEqual(deep, parameter)
            self.assertEqual((pickled._stamp, deep._stamp), (parameter._stamp, parameter._stamp))
            deep.value = parameter.value
            self.assertEqual(deep, parameter)  # the stamp is not a field: equal content compares equal
            self.assertNotEqual(deep._stamp, parameter._stamp)
        restored = pickle.loads(pickle.dumps(table))
        self.assertEqual(getattr(restored, REGISTRY_ATTRIBUTE).parameters,
                         getattr(table, REGISTRY_ATTRIBUTE).parameters)

    def test_the_rollback_snapshot_is_a_deep_copy_that_keeps_stamps(self):
        from foamcad.facade.dispatch import _freeze
        table, head = _table()
        state = vars(table)
        frozen = _freeze(state)  # the switch is on: also compared with deepcopy inside
        self.assertEqual(frozen, copy_module().deepcopy(state))
        registry, copied = state[REGISTRY_ATTRIBUTE], frozen[REGISTRY_ATTRIBUTE]
        self.assertIsNot(copied, registry)
        for pid, parameter in registry.parameters.items():
            twin = copied.parameters[pid]
            self.assertIsNot(twin, parameter)
            self.assertIsNot(twin.names, parameter.names)
            self.assertEqual(twin._stamp, parameter._stamp)
        for key, membership in table.memberships.items():
            self.assertIsNot(frozen["memberships"][key], membership)
            self.assertIsNot(frozen["memberships"][key].signatures, membership.signatures)
        first = next(iter(registry))
        first.names.display_name = "Changed after the snapshot"
        next(iter(table.regions.values())).tags = frozenset({"z"})
        self.assertEqual(head_state(frozen, head), _head_state_full(_table_from(frozen), head))
        self.assertNotEqual(head_state(frozen, head), head_state(table, head))


class TestSnapshotReuse(unittest.TestCase):
    """BUG-2328: an unchanged parameter's snapshot copy is reused; anything that changed is copied again."""

    def test_unchanged_copies_are_reused_and_changed_ones_recopied(self):
        from foamcad.facade.dispatch import _freeze
        table, _ = _table()
        state = vars(table)
        registry = state[REGISTRY_ATTRIBUTE]
        live = list(registry)
        first = _freeze(state)[REGISTRY_ATTRIBUTE].parameters
        live[0].value = 99.0                         # a field write: new stamp
        live[1].names.display_name = "Edited"        # nested, in place: no stamp, keyed by content
        live[2].binding.target = "moved"             # nested Binding, in place
        second = _freeze(state)
        copies = second[REGISTRY_ATTRIBUTE].parameters
        for index, parameter in enumerate(live):
            with self.subTest(parameter=index):
                if index < 3:
                    self.assertIsNot(copies[parameter.param_id], first[parameter.param_id])
                else:
                    self.assertIs(copies[parameter.param_id], first[parameter.param_id])
        self.assertEqual(second, copy_module().deepcopy(state))

    def test_a_restored_copy_is_not_reused(self):
        from foamcad.facade.dispatch import _freeze
        table, _ = _table()
        state = vars(table)
        snapshot = _freeze(state)
        state.clear()
        state.update(snapshot)                       # what `_restore_semantics` does: the copies are now live
        again = _freeze(state)
        for pid, parameter in state[REGISTRY_ATTRIBUTE].parameters.items():
            self.assertIsNot(again[REGISTRY_ATTRIBUTE].parameters[pid], parameter)
        parameter.value = 5.0
        self.assertNotEqual(again[REGISTRY_ATTRIBUTE].parameters[pid].value, 5.0)


def copy_module():
    import copy
    return copy


def _table_from(state):
    return persistence._table_from_state(state)


class TestOriginReuse(unittest.TestCase):
    def setUp(self):
        self.document = FakeDocument()
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.document)
        register_all(self.facade)
        self.keys = 0

    def ok(self, command_id, **params):
        self.keys += 1
        result = self.facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                             expected_revision=self.graph.head,
                                             idempotency_key=f"hs-{self.keys}", params=params))
        self.assertTrue(result.succeeded, result.message)

    def test_the_origin_is_reused_and_is_the_snapshot_text(self):
        hits = []
        real = persistence.known_text

        def counted(key):
            text = real(key)
            hits.append(text is not None)
            return text
        with mock.patch.object(persistence, "known_text", counted):
            for i in range(6):
                self.ok("PARAM.REGISTER", name=f"w{i}", value=Quantity(float(i + 1), "mm"))
        self.assertTrue(any(hits[1:]), "after the first command the previous record is reused")
        # The switch is on: each reuse was compared with the encode of the thawed snapshot.

    def test_undo_records_match_the_old_encoder(self):
        for i in range(4):
            self.ok("PARAM.REGISTER", name=f"w{i}", value=Quantity(float(i + 1), "mm"))
        record = persistence.read_undo_record(self.document)
        self.assertEqual(record, _head_state_full(self.regions, self.graph.head))


class TestRecordPieces(unittest.TestCase):
    """BUG-2328 round 5: a long undo record is held in pieces, and only the changed pieces are set."""

    @staticmethod
    def text(ids, fill):  # the registry header (it changes with each parameter), then the parameter list
        return ('{"table": {"parameters": {"evaluation_order": [%s], "parameters": [' % ", ".join(
            '"%s"' % pid[-4:] for pid in ids) + ", ".join(
            '{"param_id": "%s", "v": "%s"}' % (pid, "y" * fill[pid]) for pid in ids) + "]}}}")

    def test_a_stamped_record_is_not_read_back(self):
        doc = FakeDocument()
        doc.Name = "Stamped"  # the cache is per document name
        doc.openTransaction("a")
        persistence.write_undo_record(doc, "{\"table\": {}}")
        doc.commitTransaction()
        record = doc.getObject(persistence.UNDO_RECORD_OBJECT)
        record.FoamCADState = "changed behind the stamp"
        with mock.patch.dict(os.environ, {"FOAMCAD_VERIFY_INCREMENTAL": "0"}):
            self.assertEqual(persistence.read_undo_record(doc, cached=True), "{\"table\": {}}")  # trusted by stamp
        with self.assertRaises(HeadStateMismatch):  # the verification switch reads it back and sees the lie
            persistence.read_undo_record(doc, cached=True)
        record.FoamCADStateStamp = "another writer"
        self.assertEqual(persistence.read_undo_record(doc, cached=True), "changed behind the stamp")

    def test_the_incremental_split_equals_a_full_split(self):
        import random
        rnd = random.Random(2328)
        digits = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
        for _ in range(300):
            ids = sorted("param_" + "".join(rnd.choice(digits) for _ in range(26)) for _ in range(rnd.randint(20, 200)))
            fill = {pid: rnd.randint(50, 900) for pid in ids}
            old = persistence._chunks(self.text(ids, fill))
            new_ids = list(ids)
            for _ in range(rnd.randint(1, 3)):
                if rnd.random() < 0.5 or len(new_ids) < 2:
                    pid = "param_" + "".join(rnd.choice(digits) for _ in range(26))
                    fill[pid] = rnd.randint(50, 900)
                    new_ids.insert(rnd.randint(0, len(new_ids)), pid)
                else:
                    new_ids.pop(rnd.randrange(len(new_ids)))
            fill[rnd.choice(new_ids)] += 1
            new_ids.append("param_ZZZ" + "".join(rnd.choice(digits) for _ in range(23)))  # a new id sorts last
            fill[new_ids[-1]] = 300
            text = self.text(new_ids, fill)
            self.assertEqual(persistence._chunks_from(old, text), persistence._chunks(text))

    def test_a_long_record_is_written_in_pieces_and_undoes_whole(self):
        doc = FakeDocument()
        digits = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
        ids = ["param_" + "0" * 25 + digits[i % 32] + "%03d" % i for i in range(200)]
        fill = {pid: 300 for pid in ids}
        first = self.text(ids, fill)
        doc.openTransaction("a")
        self.assertTrue(persistence.write_undo_record(doc, first))
        doc.commitTransaction()
        record = doc.getObject(persistence.UNDO_RECORD_OBJECT)
        count = getattr(record, persistence.UNDO_RECORD_COUNT)
        self.assertGreater(count, 4)
        self.assertEqual(persistence.read_undo_record(doc), first)
        fill[ids[100]] += 7
        second = self.text(ids, fill)
        before = {n: v for n, v in vars(record).items() if n.startswith("FoamCADState")}
        doc.openTransaction("b")
        self.assertTrue(persistence.write_undo_record(doc, second))
        doc.commitTransaction()
        record = doc.getObject(persistence.UNDO_RECORD_OBJECT)
        changed = [n for n, v in vars(record).items() if n.startswith("FoamCADState") and before.get(n) != v
                   and n != persistence.UNDO_RECORD_STAMP]
        self.assertEqual(len(changed), 1, changed)
        self.assertEqual(persistence.read_undo_record(doc, cached=True), second)
        self.assertEqual(persistence.read_undo_record(doc), second)
        doc.do_undo()
        self.assertEqual(persistence.read_undo_record(doc), first)
        self.assertEqual(persistence.read_undo_record(doc, cached=True), first)  # the stamp went back with it
        doc.do_redo()
        self.assertEqual(persistence.read_undo_record(doc), second)
        self.assertEqual(persistence.read_undo_record(doc, cached=True), second)
        doc.openTransaction("c")  # back to a short record: one piece, the rest emptied
        self.assertTrue(persistence.write_undo_record(doc, "{}"))
        doc.commitTransaction()
        self.assertEqual(persistence.read_undo_record(doc), "{}")
        self.assertEqual(getattr(doc.getObject(persistence.UNDO_RECORD_OBJECT), persistence.UNDO_RECORD_COUNT), 1)


if __name__ == "__main__":
    unittest.main()
