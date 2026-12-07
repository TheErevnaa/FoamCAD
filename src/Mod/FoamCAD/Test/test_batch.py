# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.BATCH (SM-01b): ordering, references, refusals, rollback, deferral.

Stub handlers stand in for the real CAD ops; the batch's own lifecycle is
what is under test. The geometry side is `Test/batch_native_check.py`.
Runs without FoamCAD.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import codec  # noqa: E402
from foamcad.agent.codec import OutputRef  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    CancellationToken,
    Command,
    EntityRef,
    Facade,
    LifecycleState,
    Quantity,
    Source,
    params,
)
from foamcad.facade import batch  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph, SoftwareStamp  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

STAMP = SoftwareStamp(foamcad="0.0.1", core="1.1.1", occt="7.8.1")
SKETCH = "CAD.SKETCH.GEOMETRY.CREATE"


class _BatchFixture(unittest.TestCase):
    def setUp(self):
        # The batch imports the codec lazily; pin the module OutputRef came
        # from, as other suite tests purge and re-import foamcad modules.
        # Pin that one key only: `mock.patch.dict(sys.modules)` restores the
        # whole table on stop, dropping every module first imported during the
        # test (the batch's lazy `.preview`) while `foamcad.facade.preview`
        # still names it, so a later `from .preview import` loaded a second
        # copy that a test's mock of the first never reached (BUG-132).
        missing = object()
        previous = sys.modules.get("foamcad.agent.codec", missing)
        sys.modules["foamcad.agent.codec"] = codec
        self.addCleanup(lambda: sys.modules.pop("foamcad.agent.codec") if previous is missing
                        else sys.modules.__setitem__("foamcad.agent.codec", previous))
        self.graph = RevisionGraph(root_actor="user", software=STAMP)
        self.journal = OperationJournal()
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=self.journal)
        self.calls: list[tuple[str, dict]] = []
        self.token = CancellationToken()

        def create(ctx):
            self.calls.append((ctx.command.command_id, dict(ctx.command.params)))
            ctx.created.append(EntityRef("object", ctx.command.params["name"]))

        def fillet(ctx):
            self.calls.append((ctx.command.command_id, dict(ctx.command.params)))
            if ctx.command.params.get("radius") == "too-big":
                raise RuntimeError("fillet failed")
            ctx.modified.append(EntityRef("object", ctx.command.params["base"]))
            ctx.created.append(EntityRef("object", "Fillet"))

        def sketch_edit(ctx):
            # What cad.handlers._recompute does inside a batch.
            self.calls.append((ctx.command.command_id, dict(ctx.command.params)))
            ctx.modified.append(EntityRef("object", ctx.command.params["sketch"]))
            if ctx.deferred is not None:
                ctx.deferred.append(ctx.command.params["sketch"])

        def cancel_after(ctx):
            create(ctx)
            self.token.cancel()

        self.facade.register("CAD.PRIMITIVE.CREATE", create)
        self.facade.register("CAD.FILLET", fillet)
        self.facade.register(SKETCH, sketch_edit)
        self.facade.register("CAD.SKETCH.CREATE", cancel_after)
        self.facade.register("CAD.MEASURE", create)
        self.facade.register("CAD.BATCH", batch.make_handler(self.facade))
        declared = mock.patch.dict(params.DECLARED)
        declared.start()
        self.addCleanup(declared.stop)
        for op in ("CAD.PRIMITIVE.CREATE", "CAD.FILLET", SKETCH, "CAD.SKETCH.CREATE"):
            params.DECLARED.pop(op, None)
        self.flushes: list[list] = []
        flush = mock.patch("foamcad.cad.handlers.flush_deferred",
                           side_effect=lambda ctx, objects, already: self.flushes.append(objects))
        flush.start()
        self.addCleanup(flush.stop)

    def run_batch(self, steps, **kw):
        kw.setdefault("actor", Actor.AGENT)
        kw.setdefault("source", Source.API)
        return self.facade.execute(Command("CAD.BATCH", expected_revision=self.graph.head,
                                           idempotency_key=f"batch-{len(self.journal)}",
                                           params={"steps": steps}, **kw))

    @staticmethod
    def summary(result):
        found = [a.payload for a in result.artifacts if a.kind == "batch"]
        return found[-1] if found else None


class TestBatchRuns(_BatchFixture):
    def test_steps_run_in_order_as_one_revision(self):
        head = self.graph.head
        result = self.run_batch([
            {"id": "box", "operation": "CAD.PRIMITIVE.CREATE", "params": {"name": "Base"}},
            {"id": "round", "operation": "CAD.FILLET",
             "params": {"base": OutputRef("box"), "radius": Quantity(1.0, "mm")}},
        ])
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual([c[0] for c in self.calls], ["CAD.PRIMITIVE.CREATE", "CAD.FILLET"])
        self.assertEqual(self.calls[1][1]["base"], "Base", "the OutputRef resolves to step box's output")
        self.assertEqual(len(self.journal), 1)
        self.assertEqual(self.graph.get(self.graph.head).parent, head)
        self.assertEqual(list(result.created), [EntityRef("object", "Base"), EntityRef("object", "Fillet")])
        self.assertEqual(list(result.modified), [], "Base was created by this batch, so it is not 'modified'")
        self.assertEqual([s["status"] for s in self.summary(result)["steps"]], ["done", "done"])

    def test_sketch_edits_share_one_rebuild_until_a_barrier(self):
        result = self.run_batch([
            {"id": "s1", "operation": SKETCH, "params": {"sketch": "A"}},
            {"id": "s2", "operation": SKETCH, "params": {"sketch": "B"}},
            {"id": "box", "operation": "CAD.PRIMITIVE.CREATE", "params": {"name": "Base"}},
            {"id": "s3", "operation": SKETCH, "params": {"sketch": "C"}},
        ])
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.flushes, [["A", "B"], ["C"]])
        summary = self.summary(result)
        self.assertEqual((summary["barriers"], summary["deferred_edits"]), (2, 3))
        self.assertEqual([s["deferred"] for s in summary["steps"]], [True, True, False, True])

    def test_a_failed_rebuild_names_every_deferred_step_and_rolls_back(self):
        head = self.graph.head
        with mock.patch("foamcad.cad.handlers.flush_deferred", side_effect=RuntimeError("Sketch invalid")):
            result = self.run_batch([
                {"id": "s1", "operation": SKETCH, "params": {"sketch": "A"}},
                {"id": "s2", "operation": SKETCH, "params": {"sketch": "B"}},
            ])
        self.assertFalse(result.succeeded)
        self.assertEqual(self.graph.head, head)
        self.assertIn("'s1', 's2'", result.message)
        self.assertEqual([s["status"] for s in self.summary(result)["steps"]], ["failed", "failed"])


class TestBatchRefusals(_BatchFixture):
    def refused(self, steps, fragment):
        head = self.graph.head
        result = self.run_batch(steps)
        self.assertFalse(result.succeeded)
        self.assertIn(fragment, result.message)
        self.assertEqual(self.calls, [], "nothing runs when the batch is malformed")
        self.assertEqual(self.graph.head, head)

    def test_forward_reference(self):
        self.refused([
            {"id": "round", "operation": "CAD.FILLET", "params": {"base": OutputRef("box")}},
            {"id": "box", "operation": "CAD.PRIMITIVE.CREATE", "params": {"name": "Base"}},
        ], "not an earlier step")

    def test_nested_batch(self):
        self.refused([{"id": "inner", "operation": "CAD.BATCH", "params": {"steps": []}}],
                     "do not nest")

    def test_unadmitted_operation(self):
        self.refused([{"id": "m", "operation": "CAD.MEASURE", "params": {"name": "x"}}],
                     "cannot run inside a batch")

    def test_duplicate_id(self):
        self.refused([{"id": "a", "operation": "CAD.PRIMITIVE.CREATE", "params": {"name": "A"}},
                      {"id": "a", "operation": "CAD.PRIMITIVE.CREATE", "params": {"name": "B"}}],
                     "used twice")

    def test_unknown_step_key(self):
        self.refused([{"id": "a", "operation": "CAD.PRIMITIVE.CREATE", "args": {}}], "unknown key")

    def test_empty(self):
        self.refused([], "non-empty list")

    def test_human_review_child(self):
        self.facade.register("SEM.AUTO_GROUP", lambda ctx: None)
        with mock.patch.object(batch, "admitted", return_value=frozenset({"SEM.AUTO_GROUP"})):
            self.refused([{"id": "g", "operation": "SEM.AUTO_GROUP", "params": {}}],
                         "separate command")


class TestBatchRollback(_BatchFixture):
    def test_a_failing_step_rolls_back_the_whole_batch(self):
        head = self.graph.head
        result = self.run_batch([
            {"id": "box", "operation": "CAD.PRIMITIVE.CREATE", "params": {"name": "Base"}},
            {"id": "round", "operation": "CAD.FILLET", "params": {"base": OutputRef("box"), "radius": "too-big"}},
        ])
        self.assertIs(result.status, LifecycleState.ROLLED_BACK)
        self.assertEqual(self.graph.head, head)
        self.assertIn("step 'round' (CAD.FILLET)", result.message)
        steps = self.summary(result)["steps"]
        self.assertEqual([s["status"] for s in steps], ["done", "failed"])

    def test_a_child_failing_validation_rolls_back(self):
        result = self.run_batch([
            {"id": "box", "operation": "CAD.PRIMITIVE.CREATE", "params": {"name": "Base"}},
            {"id": "round", "operation": "CAD.FILLET", "params": {"base": "Base", "radius": 1.5}},
        ])
        self.assertFalse(result.succeeded)
        self.assertIn("bare number", result.message)
        self.assertEqual([c[0] for c in self.calls], ["CAD.PRIMITIVE.CREATE"])

    def test_cancellation_stops_before_the_next_step(self):
        head = self.graph.head
        result = self.run_batch([
            {"id": "sk", "operation": "CAD.SKETCH.CREATE", "params": {"name": "S"}},
            {"id": "box", "operation": "CAD.PRIMITIVE.CREATE", "params": {"name": "Base"}},
        ], cancellation_token=self.token)
        self.assertIs(result.status, LifecycleState.CANCELLED)
        self.assertEqual(self.graph.head, head)
        self.assertEqual([c[0] for c in self.calls], ["CAD.SKETCH.CREATE"])


if __name__ == "__main__":
    unittest.main()
