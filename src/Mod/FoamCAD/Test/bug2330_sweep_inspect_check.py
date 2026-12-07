# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2330 native check: a corrected CAD.SWEEP along an interpolated spline must not leave a face that stalls
document inspection.

The recipe is FoamScan's minimal_hang (a sketch circle on XZ swept along a 5-point spline running mostly +Y),
and a straight 5-point variant. Before the fix, Part::Sweep gave a face whose 909-pole control net spanned ~6x
the tube (wrong volume: -2.5 % and +15 %) and `document_inspect` never returned. Run under FoamCADCmd:
FoamCADCmd.exe Test/bug2330_sweep_inspect_check.py
"""

import math
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
if FoamApp is not None:
    from a7_env import Env, mm  # noqa: E402

R = 13.716885
SPLINE = [(2.857431, 8.793898, 101.392263), (23.810592, 73.281664, 98.006637), (52.383365, 161.219722, 93.943886),
          (76.194265, 234.501694, 90.558259), (95.242677, 293.126963, 87.849758)]
STRAIGHT = [(0.0, 75.0 * i, 100.0) for i in range(5)]


@unittest.skipIf(FoamApp is None, native_reason())
class SweepInspect(unittest.TestCase):
    def setUp(self):
        self.env = Env("B2330%d" % id(self))
        self.addCleanup(lambda: FoamApp.closeDocument(self.env.doc.Name))

    def build(self, points):
        env = self.env
        r = env.run("CAD.CURVE.CREATE", kind="spline", name="Path", closed=False,
                    points=[tuple(mm(c) for c in p) for p in points])
        self.assertTrue(r.succeeded, r.message)
        r = env.run("CAD.SKETCH.CREATE", name="S", plane="XZ", position=tuple(mm(c) for c in points[0]))
        self.assertTrue(r.succeeded, r.message)
        r = env.run("CAD.SKETCH.GEOMETRY.CREATE", sketch="S", geometry="circle", center=(mm(0), mm(0)), radius=mm(R))
        self.assertTrue(r.succeeded, r.message)
        r = env.run("CAD.SWEEP", name="Leg", profile="S", path="Path", solid=True)
        self.assertTrue(r.succeeded, r.message)
        return r, env.doc.getObject("Leg")

    def inspect_time(self):
        from foamcad.agent.workflow import WorkflowService  # noqa: PLC0415

        started = time.perf_counter()
        WorkflowService(self.env.facade, tempfile.mkdtemp(prefix="foamcad_b2330_")).inspect()
        return time.perf_counter() - started

    def inspect_fast(self, reference=0.0):
        # BUG-2469 (load): 2 s, or 3x the same document's inspect without the face under test when the machine is
        # slower than that (after-run 2: 2.60 s, every q19 step 2.5-3x its quiet time; quiet: 0.6-0.8 s). The fault
        # this guards never returned at all.
        spent = self.inspect_time()
        self.assertLess(spent, max(2.0, 3.0 * reference), f"inspect took {spent:.2f} s (reference {reference:.2f} s)")

    def check_rebuilt(self, result, obj, expect):
        from foamcad.cad.handlers import wild_control_net  # noqa: PLC0415

        self.assertTrue(any("BUG-2330" in w for w in result.warnings), result.warnings)
        self.assertEqual(obj.TypeId, "Part::FeaturePython")
        self.assertEqual(obj.Mode, "binormal")
        self.assertFalse(any(wild_control_net(f) for f in obj.Shape.Faces))
        self.assertTrue(obj.Shape.isValid())
        self.assertAlmostEqual(obj.Shape.Volume, expect, delta=expect * 0.005)

    def test_curved_spline_sweep_is_rebuilt_and_inspects_fast(self):
        result, obj = self.build(SPLINE)
        edge = self.env.doc.getObject("Path").Shape.Edges[0]
        skew = abs(edge.tangentAt(edge.FirstParameter).normalize().y)  # the section's normal is the XZ plane's, +Y
        length = edge.Length
        self.check_rebuilt(result, obj, math.pi * R * R * skew * length)  # Pappus for a rigidly carried section
        box = obj.Shape.optimalBoundingBox(False, False)
        self.assertAlmostEqual(box.XMin, min(p[0] for p in SPLINE) - R, delta=0.5)
        self.inspect_fast()

    def test_straight_spline_sweep_is_rebuilt_and_inspects_fast(self):
        result, obj = self.build(STRAIGHT)
        self.check_rebuilt(result, obj, math.pi * R * R * 300.0)
        self.inspect_fast()

    def test_a_wild_face_left_in_the_document_does_not_stall_the_tight_box(self):
        # the Part::Sweep the handler no longer keeps, built directly: optimal_bounds must not tessellate it
        from foamcad.cad.handlers import optimal_bounds, wild_control_net  # noqa: PLC0415

        self.build(SPLINE)
        reference = self.inspect_time()  # the document with the rebuilt sweep only, on this machine now
        raw = self.env.doc.addObject("Part::Sweep", "Raw")
        raw.Sections = [self.env.doc.getObject("S")]
        raw.Spine = (self.env.doc.getObject("Path"), [])
        raw.Solid, raw.Frenet = True, False
        self.env.doc.recompute()
        self.assertTrue(any(wild_control_net(f) for f in raw.Shape.Faces), "the kernel no longer gives a wild net")
        started = time.perf_counter()
        box = optimal_bounds(raw.Shape)
        self.assertLess(time.perf_counter() - started, 2.0)
        kernel = raw.Shape.optimalBoundingBox(False, False)
        self.assertAlmostEqual(box.XMin, kernel.XMin, delta=0.5)
        self.assertAlmostEqual(box.YMax, kernel.YMax, delta=0.5)
        self.inspect_fast(reference)


if __name__ == "__main__":
    unittest.main()
elif FoamApp is not None:  # run_checks.py runs a check as a module named after its file
    from _native import run_unittests_as_check
    raise SystemExit(run_unittests_as_check(__name__))
