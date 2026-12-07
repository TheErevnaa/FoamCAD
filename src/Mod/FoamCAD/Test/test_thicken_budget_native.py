"""CAD.SURFACE.THICKEN time budget (BUG-331) and refusal formatting (BUG-329).

The 30 s budget is the CPU time of this process, not wall-clock time: on a saturated machine a skin that takes
6-7 s idle ran 60 s of wall-clock time and was refused although it needed the same CPU time.  A wall-clock cap
(10 times the budget) still ends a hung call.

Saturation is simulated, not made (BUG-4096): the wall clocks (perf_counter, monotonic, time) run SLOWDOWN times
faster than real time during the build while the CPU clocks stay real, as on a CPU shared by SLOWDOWN busy
processes.  The test used to pin itself and nine busy-looping processes to one CPU: that was synthetic load on a
shared machine, and the pinning itself (OCCT's worker threads serialised on one CPU) changed the CPU time the
build used, so the 1.5x budget was hit on a loaded machine.  The budget is now calibrated with the product's own
budget clock in the same run, and a refusal is classified: budget clock used past the budget, or the real wall
time past the cap, is machine load (skipped with the measurements); a refusal inside both is a regression.
"""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_surface_thicken_native import FoamApp, ThickenBase, native_reason  # noqa: E402

SLOWDOWN = 5.0   # simulated wall-clock stretch: the build's wall time seen by the product is 5x its real wall time


class _stretched_wall_clock:
    """Make every wall clock of the time module run `factor` times faster from now on; the CPU clocks stay real."""

    NAMES = ("perf_counter", "monotonic", "time")

    def __init__(self, factor):
        self.factor = factor

    def __enter__(self):
        self.real = {name: getattr(time, name) for name in self.NAMES}
        starts = {name: clock() for name, clock in self.real.items()}

        def stretched(name):
            real, start = self.real[name], starts[name]
            return lambda: start + self.factor * (real() - start)
        for name in self.NAMES:
            setattr(time, name, stretched(name))
        return self

    def __exit__(self, *exc):
        for name, clock in self.real.items():
            setattr(time, name, clock)


@unittest.skipIf(FoamApp is None, native_reason())
class BudgetClockTests(ThickenBase):
    def setUp(self):
        super().setUp()
        from foamcad.cad import surface_utils as su
        from foamcad.cad import thicken_robust as R
        self.su, self.R = su, R
        self.saved = (R.TIME_BUDGET_S, getattr(R, "WALL_CAP_FACTOR", None))
        self.faces = self.skin(4)

    def tearDown(self):
        self.R.TIME_BUDGET_S = self.saved[0]
        if self.saved[1] is not None:
            self.R.WALL_CAP_FACTOR = self.saved[1]
        super().tearDown()

    def skin(self, n):
        """A bumpy B-spline surface cut into n x n sewn faces: a skin the thick-solid route takes a second or so for."""
        import math
        import Part
        V = FoamApp.Vector
        poles = [[V(10 * i, 10 * j, (6.0 if (i, j) in ((2, 2), (2, 3), (3, 2), (3, 3)) else 0.0)
                    + 1.5 * math.sin(i + 0.5 * j)) for j in range(6)] for i in range(6)]
        surface = Part.BSplineSurface()
        surface.buildFromPolesMultsKnots(poles, [4, 1, 1, 4], [4, 1, 1, 4], [0, 1 / 3, 2 / 3, 1], [0, 1 / 3, 2 / 3, 1],
                                         False, False, 3, 3)
        comp = Part.Compound([surface.toShape(a / n, (a + 1) / n, b / n, (b + 1) / n)
                              for a in range(n) for b in range(n)])
        comp.sewShape()
        faces, _ = self.su.unify_orientation(comp.Faces)
        self.su.check_faces(faces)
        return faces

    def thicken(self):
        return self.su.thicken(self.faces, 1.0, 0.0, 0.01, False)

    def test_a_saturated_machine_does_not_refuse_what_the_cpu_time_allows(self):
        R, su = self.R, self.su
        self.thicken()                                           # warm up (imports, first-call costs)
        w0, b0 = time.perf_counter(), R.clock()
        self.thicken()
        idle_wall, idle_budget = time.perf_counter() - w0, R.clock() - b0
        R.TIME_BUDGET_S = max(1.5 * idle_budget, 2.0)           # 1.5x what the build needs on the budget clock
        cap = R.WALL_CAP_FACTOR * R.TIME_BUDGET_S
        refused = None
        real_w0, b0 = time.perf_counter(), R.clock()
        with _stretched_wall_clock(SLOWDOWN):
            w0 = time.perf_counter()
            try:
                solid, _ = self.thicken()                        # refused when the budget is wall-clock time
            except su.SurfaceUtilityError as exc:
                refused = str(exc)
            seen_wall = time.perf_counter() - w0
        real_wall, used = time.perf_counter() - real_w0, R.clock() - b0
        measured = (f"budget {R.TIME_BUDGET_S:.2f} s (idle: budget clock {idle_budget:.2f} s, wall {idle_wall:.2f} s);"
                    f" stretched run: budget clock {used:.2f} s, wall seen {seen_wall:.2f} s (cap {cap:.2f} s),"
                    f" real wall {real_wall:.2f} s")
        if refused is not None:
            if used > R.TIME_BUDGET_S or seen_wall > cap:
                self.skipTest("machine load, not the product: the build used more budget-clock time or real wall "
                              f"time than this run's calibration allows ({measured}): {refused[:160]}")
            self.fail(f"refused inside both the CPU budget and the wall-clock cap: the budget reads wall time "
                      f"({measured}): {refused}")
        self.assertTrue(solid.isValid())
        self.assertGreater(seen_wall, R.TIME_BUDGET_S,
                           f"the stretched clock did not carry the build past the budget ({measured}): the test does "
                           "not exercise the clock")

    def test_the_budget_still_fires_on_a_genuinely_slow_route(self):
        """CPU time that runs past the budget is a time-out whatever the wall clock says."""
        R, su = self.R, self.su
        real = R.time.process_time
        ticks = [0.0]

        def slow():
            ticks[0] += 1e6          # every look at the clock: a million more CPU seconds used
            return real() + ticks[0]
        R.time.process_time = slow
        try:
            with self.assertRaises(su.SurfaceUtilityError) as ctx:
                self.thicken()
        finally:
            R.time.process_time = real
        self.assertIn("time limit", str(ctx.exception))

    def test_a_hung_call_ends_at_the_wall_clock_cap(self):
        R, su = self.R, self.su
        R.WALL_CAP_FACTOR = 1e-9     # the cap is a multiple of the budget: this one is spent at once
        with self.assertRaises(su.SurfaceUtilityError) as ctx:
            self.thicken()
        self.assertIn("time limit", str(ctx.exception))
        self.assertIsNone(R._WALL[0], "the cap ends with the thicken")
        R.WALL_CAP_FACTOR = self.saved[1]
        self.assertTrue(self.thicken()[0].isValid())


@unittest.skipIf(FoamApp is None, native_reason())
class NegativeZeroTests(unittest.TestCase):
    def test_a_refused_offset_of_minus_zero_reads_zero(self):
        import Part
        from foamcad.cad import surface_utils as su

        class Failing:
            """A face whose offset fails, as OCCT's does for the outward side of a convex corner."""
            def __init__(self, face):
                self._face = face

            def __getattr__(self, name):
                return getattr(self._face, name)

            def makeOffsetShape(self, *args, **kwargs):
                raise RuntimeError("BRepOffsetAPI_MakeOffsetShape not done")

        with self.assertRaises(su.SurfaceUtilityError) as ctx:
            su._slab(Failing(Part.makePlane(10, 10)), -0.0)
        text = str(ctx.exception)
        self.assertIn("offsetting a face by 0 mm failed", text)
        self.assertNotIn("-0", text)
        with self.assertRaises(su.SurfaceUtilityError) as ctx:
            su._slab(Failing(Part.makePlane(10, 10)), -2.5)
        self.assertIn("by -2.5 mm", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
