# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2481 / BUG-2488 (cost): `foamcad.cad.closure_health` finds sub-shapes with long location chains and rebuilds
the body with them baked in, keeping every element in order and the volume.

A cylinder whose faces were moved there and back five times carries the chains a chain of document features
leaves on the pavilion (10 items a face; the pavilion 8-30). The rebuild runs in memory when the build has
`Part.Shape.removeLocations` (build 3), through STEP otherwise; the test asserts which. A placed document body
keeps its Placement and its world position through either route. Run under FoamCADCmd
(run_checks' native lane).
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
#: 3A's pavilion vents50 bodies (programme tree, next to the product checkout)
_BUG2488 = Path(__file__).resolve().parents[5] / "Plan" / "artifacts" / "plan-021-20261111" / "3A" / "bug2488"


def _chained(shape, pairs=5):
    """``shape`` rebuilt from its faces, each translated there and back ``pairs`` times (a 2 x pairs chain)."""
    import FreeCAD
    import Part
    faces = []
    for i, face in enumerate(shape.Faces):
        face = face.copy()
        for k in range(pairs):
            step = FreeCAD.Vector(1 + i, 2 + k, 3)
            face.translate(step)
            face.translate(-step)
        faces.append(face)
    body = Part.Solid(Part.Shell(faces))
    return body if body.Volume > 0 else body.reversed()


@unittest.skipIf(FoamApp is None, native_reason())
class ClosureHealthTests(unittest.TestCase):
    def test_a_body_with_location_chains_is_found_and_rebuilt(self):
        import Part
        from foamcad.cad import closure_health
        body = _chained(Part.makeCylinder(10, 30))
        self.assertTrue(body.isValid())
        self.assertEqual(max(closure_health._chain_lengths(body.exportBrepToString())), 10)
        found = closure_health.unclosed(body)
        self.assertGreaterEqual(found, 3)                               # one chain at least on each face
        got = closure_health.reclosed(body)
        self.assertIsNotNone(got)
        copy, report = got
        self.assertEqual(report["route"], "in-memory" if hasattr(Part.Shape, "removeLocations") else "step")
        self.assertEqual(closure_health.unclosed(copy), 0)
        self.assertLessEqual(max(closure_health._chain_lengths(copy.exportBrepToString()), default=0), 1)
        self.assertEqual(report["faces_reclosed"], found)
        self.assertEqual((len(copy.Faces), len(copy.Edges), len(copy.Vertexes)),
                         (len(body.Faces), len(body.Edges), len(body.Vertexes)))
        for i, (a, b) in enumerate(zip(body.Faces, copy.Faces), 1):    # FaceN still names the same face
            self.assertEqual(type(a.Surface).__name__, type(b.Surface).__name__, "Face%d" % i)
            self.assertLess((a.CenterOfMass - b.CenterOfMass).Length, 1e-6 * a.BoundBox.DiagonalLength, "Face%d" % i)
            self.assertAlmostEqual(a.Area, b.Area, delta=a.Area * 1e-6, msg="Face%d" % i)
        self.assertTrue(copy.isValid())
        self.assertLessEqual(report["max_tolerance_after_mm"], report["max_tolerance_before_mm"])
        self.assertAlmostEqual(abs(copy.Volume), abs(body.Volume), delta=abs(body.Volume) * 1e-6)
        again = closure_health.reclosed(body)                           # once per body state: the memo's report
        self.assertIs(again[1], report)
        self.assertFalse(again[0].isPartner(copy))                      # BUG-2535: never the memo entry itself

    def test_a_reclosed_copy_changed_in_place_does_not_poison_the_memo(self):
        # BUG-2535: the memo handed its entry out; once installed, a document recompute that rewrote tolerances
        # in place (a MultiFuse refine on shared edges) left every later hit, preview clone included, damaged
        import Part
        from foamcad.cad import closure_health, tolerance_health
        body = _chained(Part.makeCylinder(10, 30))
        first, _report = closure_health.reclosed(body)
        clean = tolerance_health.max_tolerance(first)
        stamp = Part.ShapeFix.ShapeTolerance()
        for edge in first.Edges:
            stamp.setTolerance(edge, 5.0)                               # the in-place write, as the refine did
        self.assertGreaterEqual(tolerance_health.max_tolerance(first), 5.0)
        again, _report = closure_health.reclosed(body)
        self.assertEqual(tolerance_health.max_tolerance(again), clean)
        self.assertTrue(again.isValid())

    def test_a_placed_document_body_keeps_its_placement(self):
        import FreeCAD
        import Part
        from foamcad.cad import closure_health, tolerance_health
        body = _chained(Part.makeCylinder(10, 30))
        self.assertIsNotNone(closure_health.reclosed(body))            # the unplaced state is memoised first
        doc = FreeCAD.newDocument("ClosurePlaced")
        try:
            obj = doc.addObject("Part::Feature", "Body")
            obj.Shape = body                                            # the same TShape, now under a Placement
            placement = FreeCAD.Placement(FreeCAD.Vector(40, -25, 12), FreeCAD.Rotation(FreeCAD.Vector(1, 1, 0), 35))
            obj.Placement = placement
            shape = obj.Shape
            self.assertTrue(shape.Placement.isSame(placement, 1e-12))
            box, volume = shape.BoundBox, shape.Volume
            self.assertGreater(closure_health.unclosed(shape), 0)
            fixed, heal, again = tolerance_health.repair(shape)
            self.assertIsNone(heal)
            self.assertIsNotNone(again)
            self.assertEqual(again["route"], "in-memory" if hasattr(Part.Shape, "removeLocations") else "step")
            self.assertTrue(fixed.Placement.isSame(placement, 1e-12))
            obj.Shape = fixed                                           # as the facade installs it
            self.assertTrue(obj.Placement.isSame(placement, 1e-12))   # neither reset nor applied twice
            after = obj.Shape
            self.assertEqual(closure_health.unclosed(after), 0)
            self.assertTrue(after.isValid())
            self.assertAlmostEqual(after.Volume, volume, delta=abs(volume) * 1e-6)
            for name in ("XMin", "YMin", "ZMin", "XMax", "YMax", "ZMax"):  # the world-frame body did not move
                self.assertAlmostEqual(getattr(after.BoundBox, name), getattr(box, name), delta=1e-6, msg=name)
            for i, (a, b) in enumerate(zip(shape.Faces, after.Faces), 1):
                self.assertLess((a.CenterOfMass - b.CenterOfMass).Length, 1e-6, "Face%d" % i)
        finally:
            FreeCAD.closeDocument(doc.Name)

    @unittest.skipUnless((_BUG2488 / "vents50_healed.bin").exists() and (_BUG2488 / "vents50_normalised.bin").exists(),
                         "3A's vents50 bodies (Plan/artifacts/plan-021-20261111/3A/bug2488) are not here")
    def test_the_placed_pavilion_body_and_its_rebuild_pass_the_guards(self):
        """2A r12: the pavilion vents50 body under a Placement far from the origin. BRepCheck calls the placed
        body Unorientable (9 B-spline faces) though it is valid where it was built; the guards judged validity
        in the placed frame and so refused every rebuild of a placed pavilion (3A: reclosed 29.3 s -> None)."""
        import FreeCAD
        import Part
        from foamcad.cad import closure_health
        placement = FreeCAD.Placement(FreeCAD.Vector(1000, -2000, 300), FreeCAD.Rotation(30, 0, 0))
        bodies = []
        for name in ("vents50_healed.bin", "vents50_normalised.bin"):   # chained source, its STEP re-read
            shape = Part.Shape()
            shape.importBinary(str(_BUG2488 / name))
            shape = shape.Solids[0]
            shape.Placement = placement
            bodies.append(shape)
        source, rebuilt = bodies
        found = closure_health.unclosed(source)
        self.assertGreater(found, 0)
        self.assertEqual(closure_health.unclosed(rebuilt), 0)
        self.assertFalse(source.isValid())                              # the frame, not the body
        report = closure_health._same_body(source, rebuilt, found)
        self.assertIsNotNone(report)
        self.assertTrue(rebuilt.Placement.isSame(placement, 1e-12))
        for name in ("XMin", "YMin", "ZMin", "XMax", "YMax", "ZMax"):
            self.assertAlmostEqual(getattr(rebuilt.BoundBox, name), getattr(source.BoundBox, name), delta=1e-3, msg=name)

    def test_a_body_without_chains_is_left_alone(self):
        import Part
        from foamcad.cad import closure_health
        for body in (Part.makeCylinder(10, 30), Part.makeBox(10, 20, 30)):
            self.assertEqual(closure_health.unclosed(body), 0)
            self.assertIsNone(closure_health.reclosed(body))

    def test_an_edit_of_the_body_gets_a_fresh_answer(self):
        # BUG-2644: the scan is memoised per body state, a clean answer too; an edit of the document body is a new
        # body state and is scanned again, both ways (clean -> chained -> rebuilt)
        import FreeCAD
        import Part
        from unittest import mock
        from foamcad.cad import closure_health
        scans = []
        real = closure_health._chain_lengths

        def counted(text):
            scans.append(1)
            return real(text)

        doc = FreeCAD.newDocument("ClosureMemo")
        try:
            obj = doc.addObject("Part::Feature", "Body")
            obj.Shape = Part.makeBox(10, 20, 30)
            with mock.patch.object(closure_health, "_chain_lengths", counted):
                self.assertEqual(closure_health.unclosed(obj.Shape), 0)
                self.assertEqual(closure_health.unclosed(obj.Shape), 0)    # the next edit: the clean answer again
                self.assertEqual(len(scans), 1)
                obj.Shape = _chained(Part.makeCylinder(10, 30))             # the edit
                self.assertGreaterEqual(closure_health.unclosed(obj.Shape), 3)
                self.assertEqual(len(scans), 2)
                fixed, _report = closure_health.reclosed(obj.Shape)
                obj.Shape = fixed                                           # the rebuild the heal installs
                self.assertEqual(closure_health.unclosed(obj.Shape), 0)
                self.assertEqual(len(scans), 3)
                obj.Placement = FreeCAD.Placement(FreeCAD.Vector(5, 0, 0), FreeCAD.Rotation())
                self.assertEqual(closure_health.unclosed(obj.Shape), 0)    # another Placement: scanned again
                self.assertEqual(len(scans), 4)
        finally:
            FreeCAD.closeDocument(doc.Name)


class _Placed:
    """A Placement stand-in."""

    def __init__(self, at=0.0):
        self.at = at

    def isSame(self, other, _tol):
        return self.at == other.at


class _Body:
    """A topology stand-in: `tshape` is the body state, `chains` what its BRep text would hold."""

    def __init__(self, tshape, chains, at=0.0):
        self.tshape, self.chains, self.Placement, self.exports = tshape, chains, _Placed(at), 0

    def isPartner(self, other):
        return self.tshape is other.tshape

    def exportBrepToString(self):
        self.exports += 1
        return self.chains


class UnclosedMemoTests(unittest.TestCase):
    """BUG-2644 under plain CPython: what the memo keys on and what it never keeps."""

    def setUp(self):
        from unittest import mock
        from foamcad.cad import closure_health
        self.health = closure_health
        patcher = mock.patch.object(closure_health, "_UNCLOSED", [])
        patcher.start()
        self.addCleanup(patcher.stop)
        lengths = mock.patch.object(closure_health, "_chain_lengths", lambda chains: chains)
        lengths.start()
        self.addCleanup(lengths.stop)

    def test_a_clean_answer_is_memoised_for_the_same_body_state(self):
        state = object()
        first, again = _Body(state, [1, 2]), _Body(state, [1, 2])     # obj.Shape twice: one TShape
        self.assertEqual(self.health.unclosed(first), 0)
        self.assertEqual(self.health.unclosed(again), 0)
        self.assertEqual((first.exports, again.exports), (1, 0))

    def test_an_edit_or_a_move_is_scanned_again(self):
        state = object()
        self.assertEqual(self.health.unclosed(_Body(state, [1])), 0)
        edited = _Body(object(), [9, 12, 1])                             # an edit: another TShape
        self.assertEqual(self.health.unclosed(edited), 2)
        self.assertEqual(edited.exports, 1)
        moved = _Body(state, [1], at=5.0)                               # the first state under another Placement
        self.assertEqual(self.health.unclosed(moved), 0)
        self.assertEqual(moved.exports, 1)

    def test_the_memo_is_bounded_and_keeps_no_stand_in(self):
        class Bare:
            def exportBrepToString(self):
                return [9]

        self.assertEqual(self.health.unclosed(Bare()), 1)
        self.assertEqual(self.health._UNCLOSED, [])
        for _ in range(self.health._UNCLOSED_KEEP + 3):
            self.health.unclosed(_Body(object(), [1]))
        self.assertEqual(len(self.health._UNCLOSED), self.health._UNCLOSED_KEEP)


class HealExemptTests(unittest.TestCase):
    """BUG-2644: PREP.PROTECT only writes the protected-set property; it is never healed (the pavilion scan ran on
    the GUI thread for every protect)."""

    def test_protect_and_the_inexact_edge_repair_are_never_healed(self):
        from types import SimpleNamespace
        from unittest import mock
        from foamcad.facade.dispatch import Facade
        self.assertTrue({"PREP.PROTECT", "PREP.FIX_INEXACT_EDGES"} <= Facade.HEAL_EXEMPT)
        document = mock.Mock()
        owner = SimpleNamespace(HEAL_PREFIXES=Facade.HEAL_PREFIXES, HEAL_EXEMPT=Facade.HEAL_EXEMPT,
                                _document=document)
        for command_id in ("PREP.PROTECT", "PREP.FIX_INEXACT_EDGES"):
            ctx = SimpleNamespace(command=SimpleNamespace(command_id=command_id, params={"target": "Body"}),
                                  dry_run=False, warnings=[], modified=[])
            Facade._heal_inherited(owner, ctx)
            self.assertEqual(ctx.warnings, [])
        document.getObject.assert_not_called()                          # no body was even looked up

    def test_an_edit_under_a_heal_prefix_still_looks_its_body_up(self):
        from types import SimpleNamespace
        from unittest import mock
        from foamcad.facade.dispatch import Facade
        document = mock.Mock()
        document.getObject.return_value = None                          # no such body: nothing to heal
        owner = SimpleNamespace(HEAL_PREFIXES=Facade.HEAL_PREFIXES, HEAL_EXEMPT=Facade.HEAL_EXEMPT,
                                _document=document)
        ctx = SimpleNamespace(command=SimpleNamespace(command_id="PREP.DEFEATURE.RULE", params={"target": "Body"}),
                              dry_run=False, warnings=[], modified=[])
        try:
            Facade._heal_inherited(owner, ctx)
        except ImportError as exc:                                      # tolerance_health needs the native runtime
            self.skipTest("foamcad.cad.tolerance_health does not import here: %s" % exc)
        document.getObject.assert_called_with("Body")

    def test_a_worker_healed_operand_is_primed_for_the_history_tracker(self):
        """P24-W6C3 (offload_cost commit turn 1.1 s): the healed operand the worker sent is installed with its file
        digest as the tracker's token, so the snapshot after the commit does not export it on the GUI thread."""
        from types import SimpleNamespace
        from unittest import mock
        from foamcad.cad import offload_result
        from foamcad.facade.dispatch import Facade
        old_shape, healed_shape = SimpleNamespace(getTolerance=lambda *a: 0.5), object()
        body = SimpleNamespace(TypeId="Part::Feature", Label="Base", Shape=old_shape, purgeTouched=lambda: None)
        document = mock.Mock()
        document.getObject.side_effect = lambda name: body if name == "Base" else None
        owner = SimpleNamespace(HEAL_PREFIXES=Facade.HEAL_PREFIXES, HEAL_EXEMPT=Facade.HEAL_EXEMPT,
                                _document=document)
        pre = SimpleNamespace(payload={"healed": {"Base": {"sha256": "abc"}}},
                              healed_operand=lambda name: (healed_shape, {"sha256": "abc"}))
        ctx = SimpleNamespace(command=SimpleNamespace(command_id="CAD.BOOLEAN.CUT", params={"base": "Base"}),
                              dry_run=False, warnings=[], modified=[], precomputed=pre)
        primed = []
        saved = offload_result.identity_hook
        offload_result.set_identity_hook(lambda *args: primed.append(args))
        try:
            Facade._heal_inherited(owner, ctx)
        except ImportError as exc:                                      # tolerance_health needs the native runtime
            self.skipTest("foamcad.cad.tolerance_health does not import here: %s" % exc)
        finally:
            offload_result.set_identity_hook(saved)
        self.assertIs(body.Shape, healed_shape)
        self.assertEqual(primed, [(document, "Base", healed_shape, "offload-healed:abc")])


if __name__ == "__main__":
    unittest.main()
