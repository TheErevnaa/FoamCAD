# SPDX-License-Identifier: LGPL-2.1-or-later
"""Every facade operation has a footprint rule (PLAN-019 4.1, wave P0-FP).

The scheduler runs two commands at once only when their read and write sets
do not meet, so an operation with no footprint rule would either serialise
everything or, worse, run unsafely. This test fails when a registered
operation has no rule, and checks the footprint of a sample of real ones.
Plain CPython: documents and objects are fakes.
"""
from __future__ import annotations

import csv
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.facade import footprint as fp  # noqa: E402
from foamcad.facade import value_types as vt  # noqa: E402
from foamcad.facade.footprint import Footprint, classify, footprint, references  # noqa: E402
from foamcad.facade.param_spec import SPEC  # noqa: E402

MATRIX = Path(__file__).resolve().parents[1] / "Resources" / "capability-assurance-matrix.csv"


class _Collector:
    def __init__(self):
        self.handlers = {}

    def register(self, command_id, handler):
        self.handlers[command_id] = handler


def _registered() -> set:
    collector = _Collector()
    register_families(collector)
    return set(collector.handlers)


def _matrix_ops() -> set:
    with MATRIX.open(newline="", encoding="utf-8") as handle:
        return {row["operation_id"] for row in csv.DictReader(handle)}


class FakeObject:
    def __init__(self, name, in_list=()):
        self.Name = name
        self.InListRecursive = list(in_list)


class FakeDocument:
    Name = "Doc"

    def __init__(self, **objects):
        self._objects = objects

    def getObject(self, name):
        return self._objects.get(name)


def _sample(t, tag):
    """A value of type `t` whose object references are all named `tag`, or None if it has none."""
    if not fp._has_ref(t):
        return None
    if isinstance(t, vt.AnyOf):
        for member in t.types:
            value = _sample(member, tag)
            if value is not None:
                return value
    if isinstance(t, vt.ListOf):
        return [_sample(t.item, tag)]
    if isinstance(t, vt.Mapping):
        return {k: _sample(m, tag) for k, m in t.properties.items() if fp._has_ref(m)}
    if t is vt.DOTTED or t is vt.FACE_DOTTED:
        return f"{tag}.Face1"
    if t is vt.SUPPORT_REFERENCE:
        return {"schema": "s", "document": "Doc", "object": tag, "subelement": "Face1"}
    return tag


def _sample_params(op):
    return {k: _sample(p.type, f"O_{k}") for k, p in SPEC[op].items() if fp._has_ref(p.type)}


class TestEveryOpHasARule(unittest.TestCase):
    def test_registered_ops_are_in_the_matrix(self):
        self.assertEqual(sorted(_registered() - _matrix_ops()), [])

    def test_every_registered_op_has_a_footprint(self):
        """The gate: a registered handler with no footprint rule fails here."""
        missing = []
        for op in sorted(_registered()):
            try:
                info = classify(op)
                result = footprint(op, _sample_params(op), FakeDocument())
            except Exception as exc:  # noqa: BLE001
                missing.append(f"{op}: {type(exc).__name__}: {exc}")
                continue
            if op not in SPEC:
                missing.append(f"{op}: no param_spec entry to derive references from")
            elif info["kind"] not in ("query", "batch", "whole", "create_only", "derived"):
                missing.append(f"{op}: unclassified")
            elif not isinstance(result, Footprint) or result.source not in ("derived", "table", "whole"):
                missing.append(f"{op}: no footprint")
        self.assertEqual(missing, [])

    def test_every_mutating_op_is_scoped_or_a_declared_fallback(self):
        """A mutating op must name what it changes, or be listed as whole-document / create-only."""
        unscoped = []
        for op in sorted(_registered()):
            info = classify(op)
            if not info["mutating"] or info["kind"] in ("whole", "batch", "create_only"):
                continue
            result = footprint(op, _sample_params(op), FakeDocument())
            if result.whole_document and op not in FALLBACK_WHOLE_WRITE:
                unscoped.append(op)
            if not result.whole_document and not (result.writes or result.creates):
                unscoped.append(op)
        self.assertEqual(unscoped, [], "give these a key role or add them to WHOLE_DOCUMENT with a reason")

    def test_ops_the_matrix_marks_as_modifying_resolve_a_write(self):
        weak = []
        caps = fp._capabilities()
        for op in sorted(_registered()):
            impact = caps.get(op).semantic_impact if op in caps else set()
            if not (set(impact) & {"modifies", "deletes"}):
                continue
            result = footprint(op, _sample_params(op), FakeDocument())
            if not (result.writes or result.whole_write):
                weak.append(op)
        self.assertEqual(weak, [])


#: Mutating ops with no resolvable object reference, so they act on the whole model. Listed so a
#: new one is a conscious choice (the report states the reason for each).
FALLBACK_WHOLE_WRITE = frozenset({
    "CFD.SIZE_HINT",
})


class TestSampledFootprints(unittest.TestCase):
    def test_boolean_cut_reads_tool_and_writes_base(self):
        result = footprint("CAD.BOOLEAN.CUT", {"base": "Box", "tool": "Cyl"}, FakeDocument())
        self.assertEqual(result.reads, frozenset({"Cyl"}))
        self.assertEqual(result.writes, frozenset({"Box"}))
        self.assertTrue(result.creates)
        self.assertFalse(result.whole_document)

    def test_fillet_writes_its_body(self):
        result = footprint("CAD.FILLET", {"base": "Body1", "rows": []}, FakeDocument())
        self.assertEqual(result.writes, frozenset({"Body1"}))
        self.assertEqual(result.reads, frozenset())

    def test_dotted_face_reference_resolves_to_the_object(self):
        refs = references("CAD.PAD", {"profile": "Sketch.Face2", "up_to_face": "Other.Face1"})
        self.assertEqual({k: sorted(v) for k, v in refs.items()},
                         {"profile": ["Sketch"], "up_to_face": ["Other"]})

    def test_enum_choice_is_not_an_object(self):
        refs = references("CAD.PAD", {"direction": "normal"})
        self.assertEqual(refs, {})

    def test_doc_save_is_a_whole_document_read(self):
        result = footprint("DOC.SAVE", {}, FakeDocument())
        self.assertTrue(result.whole_document)
        self.assertFalse(result.whole_write)
        self.assertFalse(result.mutates)

    def test_undo_and_recompute_are_whole_document_writes(self):
        for op in ("DOC.HISTORY.UNDO", "DOC.RECOMPUTE", "DOC.REVERT"):
            result = footprint(op, {}, FakeDocument())
            self.assertTrue(result.whole_write, op)

    def test_import_creates_without_reading(self):
        result = footprint("DOC.IMPORT.STEP", {"path": "x.step"}, FakeDocument())
        self.assertTrue(result.creates)
        self.assertEqual((result.reads, result.writes, result.whole_document), (frozenset(),) * 2 + (False,))

    def test_read_only_op_reads_what_it_names(self):
        result = footprint("CAD.ANALYZE.DRAFT", {"target": "Body1"}, FakeDocument())
        self.assertEqual(result.reads, frozenset({"Body1"}))
        self.assertFalse(result.mutates)

    def test_downstream_dependents_join_the_writes(self):
        document = FakeDocument(Body1=FakeObject("Body1", [FakeObject("Cut1"), FakeObject("Fillet1")]))
        result = footprint("CAD.FILLET", {"base": "Body1"}, document)
        self.assertEqual(result.writes, frozenset({"Body1", "Cut1", "Fillet1"}))

    def test_creator_lists_its_requested_name(self):
        result = footprint("CAD.BOOLEAN.FUSE", {"base": "A", "tool": "B", "name": "Fused"}, FakeDocument())
        self.assertIn("Fused", result.writes)

    def test_batch_is_the_union_of_its_steps(self):
        steps = [{"id": "a", "operation": "CAD.FILLET", "params": {"base": "Body1"}},
                 {"id": "b", "operation": "CAD.BOOLEAN.CUT", "params": {"base": "Body2", "tool": "Tool"}}]
        result = footprint("CAD.BATCH", {"steps": steps}, FakeDocument())
        self.assertEqual(result.writes, frozenset({"Body1", "Body2"}))
        self.assertEqual(result.reads, frozenset({"Tool"}))
        self.assertTrue(result.creates)

    def test_empty_batch_falls_back_to_the_whole_document(self):
        self.assertTrue(footprint("CAD.BATCH", {"steps": []}, FakeDocument()).whole_write)

    def test_queries_only_read(self):
        result = footprint("QUERY.CAPABILITIES", {}, FakeDocument())
        self.assertFalse(result.mutates)

    def test_conflict_rules(self):
        fillet_a = footprint("CAD.FILLET", {"base": "A"}, FakeDocument())
        fillet_b = footprint("CAD.FILLET", {"base": "B"}, FakeDocument())
        cut_a = footprint("CAD.BOOLEAN.CUT", {"base": "A", "tool": "B"}, FakeDocument())
        imp = footprint("DOC.IMPORT.STEP", {"path": "x"}, FakeDocument())
        save = footprint("DOC.SAVE", {}, FakeDocument())
        self.assertFalse(fillet_a.conflicts_with(fillet_b))
        self.assertTrue(fillet_a.conflicts_with(cut_a))      # same target
        self.assertTrue(fillet_b.conflicts_with(cut_a))      # b is the cut's tool: read vs write
        self.assertFalse(fillet_a.conflicts_with(imp))       # fillet and import run together
        self.assertTrue(save.conflicts_with(fillet_a))       # a save waits for edits
        self.assertFalse(save.conflicts_with(footprint("CAD.ANALYZE.DRAFT", {"target": "A"}, FakeDocument())))

    def test_facade_accessor(self):
        from foamcad.facade.dispatch import Facade  # noqa: PLC0415
        from foamcad.facade.envelope import Actor, Command, Source  # noqa: PLC0415
        facade = Facade.__new__(Facade)
        facade._document = FakeDocument()
        command = Command(command_id="CAD.FILLET", actor=Actor.USER, source=Source.CLI,
                          expected_revision="r0", idempotency_key="k", params={"base": "B"})
        self.assertEqual(facade.footprint(command).writes, frozenset({"B"}))


if __name__ == "__main__":
    unittest.main()
