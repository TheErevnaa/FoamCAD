# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2189 native: an operand touched and recomputed unchanged, or rebuilt identical, is not stale; a moved base or
a hole moved inside the same totals is.

Runs the in-process launcher of test_offload_service_native (the worker's own compute step) under the
default "inputs" stale policy: the operand's Shape is replaced while the job runs.
Run: FoamCADCmd Test/test_offload_stale_content_native.py  (or python -m unittest in the native env)
"""
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
if FoamApp is None:
    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest Test.test_offload_stale_content_native`
        raise unittest.SkipTest(native_reason())
    OffloadCutTests = unittest.TestCase  # the tests are skipped by setUpModule
else:

    from test_offload_service_native import InProcessLauncher, OffloadCutTests  # noqa: E402
    from foamcad.offload.states import JobOutcome  # noqa: E402


class StaleContentTests(OffloadCutTests):
    def _run_with_edit(self, edit):
        gate = threading.Event()
        service = self._service(InProcessLauncher(self.root, gate), stale_policy="inputs")
        job = service.submit(self._cut())
        edit()
        gate.set()
        self._pump(job)
        return job

    def test_rebuilt_identical_operand_still_commits(self):
        base = self.doc.getObject("Base")

        def rebuild():
            copy = base.Shape.copy()
            self.assertNotEqual(copy.hashCode(2 ** 31 - 1), base.Shape.hashCode(2 ** 31 - 1))
            base.Shape = copy
        job = self._run_with_edit(rebuild)
        self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)

    def _offset_base(self):
        """A non-identity placement before the job (an identity location is empty, so re-setting it is a no-op)."""
        self.doc.getObject("Base").Placement = FoamApp.Placement(FoamApp.Vector(1, 0, 0), FoamApp.Rotation())
        self.doc.recompute()

    def _touch_recompute(self):
        """What a spurious touch and recompute does to an unchanged Part::Feature: Feature::execute applies the
        placement again, a new TopLoc_Location, so a new hashCode on the same TShape (measured on build 2)."""
        base = self.doc.getObject("Base")
        before = base.Shape
        base.touch()
        self.doc.recompute()
        self.assertNotEqual(base.Shape.hashCode(2 ** 31 - 1), before.hashCode(2 ** 31 - 1))  # BUG-2189 mechanism
        self.assertTrue(base.Shape.isPartner(before))

    def test_hashcode_only_rule_refuses_a_touched_unchanged_operand(self):
        """The mechanism, deterministically: under the hashCode-only rule this commit was refused stale_input."""
        from foamcad.cad import offload_tasks as tasks
        real = tasks.same_content
        tasks.same_content = lambda *_a, **_k: False
        self._offset_base()
        try:
            job = self._run_with_edit(self._touch_recompute)
        finally:
            tasks.same_content = real
        self.assertEqual(job.outcome, JobOutcome.STALE_INPUT, job.detail)

    def test_touched_and_recomputed_unchanged_operand_commits(self):
        self._offset_base()
        job = self._run_with_edit(self._touch_recompute)
        self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)

    def test_moved_base_is_stale(self):
        base = self.doc.getObject("Base")

        def move():
            base.Placement = FoamApp.Placement(FoamApp.Vector(0.5, 0, 0), FoamApp.Rotation())
        job = self._run_with_edit(move)
        self.assertEqual(job.outcome, JobOutcome.STALE_INPUT, job.detail)
        self.assertIsNone(self.doc.getObject("Cut"))

    def test_moved_tool_with_the_same_totals_is_stale(self):
        import Part
        V = FoamApp.Vector
        tool = self.doc.getObject("Tool")

        def move_one_hole():
            tools = [Part.makeCylinder(3, 40, V(10 + 20 * i + (7 if i == 1 else 0), 50, -10)) for i in range(4)]
            tool.Shape = Part.makeCompound(tools)
        job = self._run_with_edit(move_one_hole)
        self.assertEqual(job.outcome, JobOutcome.STALE_INPUT, job.detail)
        self.assertIsNone(self.doc.getObject("Cut"))


    def _judging(self, verdict=None, during=None):
        """Wrap `same_content`: record the thread it runs on; `during` is posted to the owner thread from inside it."""
        from foamcad.cad import offload_tasks as tasks
        real, seen = tasks.same_content, []

        def spy(before, after):
            seen.append(threading.get_ident())
            if during is not None and len(seen) == 1:
                self.posts.put(during)          # runs on the owner (test) thread before the verdict is posted
            return real(before, after) if verdict is None else verdict
        tasks.same_content = spy
        return real, seen

    def test_rebuilt_operand_is_compared_off_the_owner_thread(self):
        """BUG-2189 remainder: comparing a rebuilt TShape samples every face (1.6-1.9 s on the pavilion); it must not
        run in the owner (GUI) thread's turn. The owner thread here is the test thread that drains the posts."""
        from foamcad.cad import offload_tasks as tasks
        base = self.doc.getObject("Base")
        real, seen = self._judging()
        try:
            job = self._run_with_edit(lambda: setattr(base, "Shape", base.Shape.copy()))
        finally:
            tasks.same_content = real
        self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)
        self.assertTrue(seen, "the rebuilt operand was not compared")
        self.assertNotIn(threading.get_ident(), seen)

    def test_an_edit_made_while_comparing_is_judged_again(self):
        """The verdict is for the shape it compared: an operand moved while the comparison ran is compared again."""
        from foamcad.cad import offload_tasks as tasks
        base = self.doc.getObject("Base")

        def move():
            base.Placement = FoamApp.Placement(FoamApp.Vector(0.5, 0, 0), FoamApp.Rotation())
        real, seen = self._judging(during=move)
        try:
            job = self._run_with_edit(lambda: setattr(base, "Shape", base.Shape.copy()))
        finally:
            tasks.same_content = real
        self.assertEqual(job.outcome, JobOutcome.STALE_INPUT, job.detail)
        self.assertEqual(len(seen), 2, "the moved operand was not compared again")
        self.assertIsNone(self.doc.getObject("Cut"))


class LargeOperandCostTests(unittest.TestCase):
    """The comparison runs on the GUI thread when an operand's hashCode differs. The 2026-11-09 fingerprint (mass
    properties of every face) took 17 s per shape on the 2336-face pavilion; a touched-and-recomputed operand must
    now be judged in O(1)."""

    def test_touched_large_operand_is_judged_unchanged_in_o1(self):
        import time
        import Part
        from foamcad.cad import offload_tasks as tasks
        V = FoamApp.Vector
        doc = FoamApp.newDocument("StaleCost")
        try:
            holes = Part.makeCompound([Part.makeCylinder(2, 30, V(5 + 10 * i, 5 + 10 * j, -5))
                                       for i in range(20) for j in range(20)])
            plate = doc.addObject("Part::Feature", "Plate")
            plate.Shape = Part.makeBox(200, 200, 20).cut(holes)
            plate.Placement = FoamApp.Placement(V(1, 2, 3), FoamApp.Rotation(V(0, 0, 1), 15))
            doc.recompute()
            before = plate.Shape
            self.assertGreater(len(before.Faces), 400)
            plate.touch()
            doc.recompute()
            started = time.perf_counter()
            same = tasks.same_content(before, plate.Shape)
            elapsed = time.perf_counter() - started
            self.assertTrue(same)
            self.assertLess(elapsed, 0.05, "%.3f s" % elapsed)
            plate.Placement = FoamApp.Placement(V(1, 2, 3.001), FoamApp.Rotation(V(0, 0, 1), 15))
            doc.recompute()
            self.assertFalse(tasks.same_content(before, plate.Shape))     # a real move is still a change
        finally:
            FoamApp.closeDocument(doc.Name)


for _name in [n for n in dir(OffloadCutTests) if n.startswith("test_")]:
    setattr(StaleContentTests, _name, None)  # do not re-run the parent's cases here

if __name__ == "__main__":
    unittest.main()
