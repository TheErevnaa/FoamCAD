# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 11 lane A: BUG-4343, a whole-body offset that does not end, on plain doubles.

CAD.SHELL 1.9 mm on the drone's PullResult.Face1 gave no result after 200 s: Part::Thickness refused in 0.1 s,
then the closed-shell fallback's Part::Offset (Join=Intersection) of the 49-face body ran over 9.5 minutes. The
kernel now stops such an offset at `Part.setKernelDeadline`; these pin the Python side: the deadline is set
around each offset and cleared after, a stopped rung is a failed rung that skips the other join, and the
message says the offset was stopped instead of suggesting a thinner wall (whose probe would run as long).
"""
import unittest
from types import SimpleNamespace
try:
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
from foamcad.cad import closed_shell, features, occt_threads

STOPPED = "BRepOffsetAPI_MakeOffsetShape stopped at its time budget"


class _FakePart:
    def __init__(self):
        self.calls = []

    def setKernelDeadline(self, seconds):  # noqa: N802 - the kernel's name
        self.calls.append(seconds)


class TestKernelDeadline(unittest.TestCase):
    def test_sets_and_clears_the_deadline(self):
        part = _FakePart()
        with patch_modules({"Part": part}):
            with occt_threads.kernel_deadline() as bounded:
                self.assertTrue(bounded)
                self.assertEqual(part.calls, [occt_threads.KERNEL_DEADLINE_S])
        self.assertEqual(part.calls, [occt_threads.KERNEL_DEADLINE_S, 0.0])

    def test_cleared_when_the_block_raises(self):
        part = _FakePart()
        with patch_modules({"Part": part}):
            with self.assertRaises(RuntimeError), occt_threads.kernel_deadline(5):
                raise RuntimeError(STOPPED)
        self.assertEqual(part.calls, [5.0, 0.0])

    def test_a_kernel_without_the_deadline_runs_unbounded(self):
        with patch_modules({"Part": SimpleNamespace()}):
            with occt_threads.kernel_deadline() as bounded:
                self.assertFalse(bounded)

    def test_stopped_text(self):
        self.assertTrue(occt_threads.stopped_by_deadline(RuntimeError(STOPPED)))
        self.assertFalse(occt_threads.stopped_by_deadline(RuntimeError("BRep_API: command not done")))


class _Doc:
    def __init__(self):
        self.added, self.removed = [], []

    def addObject(self, type_id, name):  # noqa: N802 - FreeCAD's name
        obj = SimpleNamespace(TypeId=type_id, Name=f"{name}{len(self.added)}")
        self.added.append(obj)
        return obj

    def removeObject(self, name):  # noqa: N802
        self.removed.append(name)


class TestStoppedRung(unittest.TestCase):
    def test_attempt_names_the_time_budget(self):
        def recompute(obj):
            raise RuntimeError(STOPPED)

        error = closed_shell._attempt(SimpleNamespace(TypeId="Part::Offset"), recompute)
        self.assertTrue(error.startswith(closed_shell.TIMED_OUT), error)
        self.assertIn(f"{occt_threads.KERNEL_DEADLINE_S:g} s", error)

    def test_only_an_offset_runs_under_the_deadline(self):
        """BUG-4382: the boolean tree's _Inner node (a fuse, common or cut of offset operands) ran under the
        deadline, OCCT's boolean stopped with "User aborted", and Porsche/airliner shells (~70 s) failed."""
        part, seen = _FakePart(), []
        shape = SimpleNamespace(Solids=[1])
        with patch_modules({"Part": part}):
            for type_id in ("Part::Cut", "Part::MultiCommon", "Part::FeaturePython"):
                node = SimpleNamespace(TypeId=type_id, Shape=shape)
                self.assertIsNone(closed_shell._attempt(node, lambda obj: seen.append(list(part.calls))))
            self.assertEqual(part.calls, [])
            closed_shell._attempt(SimpleNamespace(TypeId="Part::Offset"),
                                  lambda obj: seen.append(list(part.calls)) or (_ for _ in ()).throw(
                                      RuntimeError("BRep_API: command not done")))
        self.assertEqual(seen[-1], [occt_threads.KERNEL_DEADLINE_S])
        self.assertEqual(part.calls, [occt_threads.KERNEL_DEADLINE_S, 0.0])

    def test_other_failures_keep_the_kernel_text(self):
        def recompute(obj):
            raise RuntimeError("BRep_API: command not done")

        self.assertEqual(closed_shell._attempt(SimpleNamespace(TypeId="Part::Offset"), recompute), "BRep_API: command not done")

    def test_a_stopped_offset_does_not_try_the_other_join(self):
        doc, joins = _Doc(), []

        def recompute(obj):
            joins.append(obj.Join)
            raise RuntimeError(STOPPED)

        body = SimpleNamespace(TypeId="Part::Feature", Name="PullResult")
        with self.assertRaises(closed_shell.ShellFailed) as caught:
            closed_shell._build(doc, body, 1.9, True, "Shell", recompute)
        self.assertEqual(joins, [closed_shell._JOINS[0]])
        self.assertEqual(len(caught.exception.args[0]), 1)
        self.assertIn(closed_shell.TIMED_OUT, caught.exception.args[0][0])
        self.assertEqual(doc.removed, [doc.added[0].Name])

    def test_a_refused_offset_still_tries_the_other_join(self):
        doc, joins = _Doc(), []

        def recompute(obj):
            joins.append(obj.Join)
            raise RuntimeError("BRep_API: command not done")

        body = SimpleNamespace(TypeId="Part::Feature", Name="PullResult")
        with self.assertRaises(closed_shell.ShellFailed):
            closed_shell._build(doc, body, 1.9, True, "Shell", recompute)
        self.assertEqual(joins, list(closed_shell._JOINS))


class _SlowProbe:
    Faces = [object()]

    def copy(self):
        return self

    def makeThickness(self, *args):  # noqa: N802
        raise RuntimeError("BRepOffsetAPI_MakeThickSolid stopped at its time budget")

    def makeOffsetShape(self, *args, **kw):  # noqa: N802
        raise RuntimeError(STOPPED)


class TestThinnerHintStopped(unittest.TestCase):
    def test_a_stopped_probe_says_the_faces_take_too_long(self):
        for faces in ([1], []):
            text = features.thinner_hint(_SlowProbe(), faces, 1.9)
            self.assertIn("did not finish within", text)
            self.assertNotIn("try a smaller thickness", text)


if __name__ == "__main__":
    unittest.main()
