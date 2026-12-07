"""CAD.SURFACE.THICKEN: the output solid's own Shape.Volume (Plan/artifacts/thicken-w2-20261013/fix-round-2/volume).

  BUG-312  Part's Shape.Volume of a GeomOffsetSurface skin is 3-60 % high; the skin is now a B-spline fitted over
           the basis surface's own (u, v), with the same trim, and Shape.Volume agrees with the adaptive volume
  BUG-299  a planar face with a long wiggly B-spline edge: Shape.Volume stays off whatever is done to the edges
           (pinned, with the reason, in KNOWN_ISSUES ISSUE-50 (c)); the reported volume_mm3 is right
  BUG-300  OCCT's Solid.isInside answers False for points inside freeform solids; FoamCAD's own decisions use
           foamcad.cad.inside.contains (winding number of the tessellated boundary)

Judged on synthetic fixtures; the Porsche roof is judged by Lane A of the campaign harness.
"""
import ast
import math
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_surface_thicken_native import FoamApp, native_reason  # noqa: E402

if FoamApp is not None:
    import Part  # noqa: E402

    V = FoamApp.Vector

ROOT = Path(__file__).resolve().parent.parent


def patch(nu=20, nv=8, length=1500.0, width=800.0, amp=120.0, z0=900.0):
    """A bumpy B-spline patch of a roof's size, a metre above the origin."""
    poles = [[V(length * i / (nu - 1) + 600, width * (j / (nv - 1) - 0.5),
                z0 + amp * math.sin(3.1 * i / (nu - 1) * math.pi) * math.cos(1.3 * j / (nv - 1) * math.pi)
                + 15 * math.sin(i * 1.7 + j)) for j in range(nv)] for i in range(nu)]
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots(poles, [4] + [1] * (nu - 4) + [4], [4] + [1] * (nv - 4) + [4],
                               list(range(nu - 2)), list(range(nv - 2)), False, False, 3, 3)
    return s.toShape()


def wiggly_plane(n=200, length=2000.0, width=600.0, z=900.0):
    """A planar face whose one side is a 200-knot B-spline (the Porsche rear plane's shape of trouble)."""
    pts = [V(700 + length * i / (n - 1), width * 0.5 + 40 * math.sin(i * 0.9) + 25 * math.sin(i * 0.31), z)
           for i in range(n)]
    c = Part.BSplineCurve()
    c.interpolate(pts)
    q0, q1 = V(pts[0].x, -width * 0.5, z), V(pts[-1].x, -width * 0.5, z)
    return Part.Face(Part.Wire([c.toShape(), Part.makeLine(pts[-1], q1), Part.makeLine(q1, q0),
                                Part.makeLine(q0, pts[0])]))


@unittest.skipIf(FoamApp is None, native_reason())
class OffsetSkinVolumeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from foamcad.cad import surface_utils as su
        cls.face = patch()
        cls.solid, cls.report = su.thicken([cls.face], 1.0, 0.0, 0.01, False)

    def test_bug_312_shape_volume_is_the_adaptive_volume(self):
        gap = abs(self.solid.Volume - self.report["volume_mm3"]) / self.report["volume_mm3"]
        self.assertLess(gap, 1e-3, f"Shape.Volume {self.solid.Volume:.6g} against {self.report['volume_mm3']:.6g}")
        self.assertTrue(self.report["shape_volume"]["applied"], self.report["shape_volume"])
        self.assertEqual(self.report["raw_volume_mm3"], self.solid.Volume)

    def test_bug_312_no_offset_surface_is_left(self):
        kinds = {f.Surface.TypeId for f in self.solid.Faces}
        self.assertNotIn("Part::GeomOffsetSurface", kinds)
        self.assertTrue(self.solid.isValid())
        self.assertEqual(len(self.solid.Solids), 1)
        self.assertTrue(self.solid.isClosed() if hasattr(self.solid, "isClosed") else True)

    def test_bug_312_far_skin_stays_within_the_tolerance(self):
        u0, u1, v0, v1 = self.face.ParameterRange
        worst = 0.0
        for i in range(1, 30):
            for j in range(1, 10):
                u, v = u0 + (u1 - u0) * i / 30, v0 + (v1 - v0) * j / 10
                p = self.face.valueAt(u, v) + self.face.normalAt(u, v) * 1.0
                worst = max(worst, self.solid.distToShape(Part.Vertex(p))[0])
        self.assertLess(worst, 0.01)

    def test_bug_312_fit_deviation_is_below_its_tolerance(self):
        from foamcad.cad import offset_fit
        raw = self.face.makeOffsetShape(1.0, 1e-7, False, False, 0, 0, True).Solids[0]
        skin = [f for f in raw.Faces if f.Surface.TypeId == "Part::GeomOffsetSurface"][0]
        u0, u1, v0, v1 = skin.ParameterRange
        surf, dev = offset_fit.fit_offset_surface(skin.Surface, (u0, u1), (v0, v1), 1e-3)
        self.assertIsNotNone(surf, dev)
        self.assertLessEqual(dev, 1e-3)
        worst = 0.0
        for i in range(40):
            for j in range(15):
                u, v = u0 + (u1 - u0) * (i + 0.31) / 40, v0 + (v1 - v0) * (j + 0.57) / 15
                worst = max(worst, (surf.value(u, v) - skin.Surface.value(u, v)).Length)
        self.assertLess(worst, 1.3e-3)

    def test_bug_312_a_failed_edge_cut_keeps_the_refit(self):
        """OCCT's general fuse failed on the Porsche roof (2 mm reverse): the refit alone is kept."""
        from foamcad.cad import surface_utils as su
        from foamcad.cad import thicken_finish
        raw, report = su._thicken([self.face], 1.0, 0.0, 0.01, False)
        real = thicken_finish.split_at_knots

        def boom(solid, per=2):
            raise RuntimeError("GeneralFuse failed")
        thicken_finish.split_at_knots = boom
        try:
            out, info = thicken_finish.finish(raw, 0.01, report["volume_mm3"])
        finally:
            thicken_finish.split_at_knots = real
        self.assertTrue(info["applied"], info)
        self.assertEqual(info["edge_cuts"], 0)
        self.assertIn("GeneralFuse failed", info["edge_cut_note"])
        self.assertLess(info["shape_volume_gap"], 0.5 * abs(raw.Volume - report["volume_mm3"]) / report["volume_mm3"])
        self.assertTrue(out.isValid())

    def test_an_exact_solid_is_left_alone(self):
        from foamcad.cad import thicken_finish
        box = Part.makeBox(10, 10, 10)
        out, info = thicken_finish.finish(box, 0.01)
        self.assertIs(out, box)
        self.assertFalse(info["applied"])


@unittest.skipIf(FoamApp is None, native_reason())
class LongEdgeVolumeTests(unittest.TestCase):
    def test_bug_299_reported_volume_is_right_and_the_limit_is_stated(self):
        from foamcad.cad import surface_utils as su
        from foamcad.cad.volume import mesh_volume
        solid, report = su.thicken([wiggly_plane()], 5.0, 0.0, 0.01, False)
        self.assertAlmostEqual(report["volume_mm3"], mesh_volume(solid), delta=1e-4 * report["volume_mm3"])
        info = report["shape_volume"]
        # OCCT integrates the planar face's wiggly boundary 0.4 % off whatever the edges are cut to; the
        # solid is kept as it was (no change that does not help) and the gap is reported.
        self.assertLess(info["shape_volume_gap"], 1e-2)
        self.assertEqual(report["raw_volume_mm3"], solid.Volume)


@unittest.skipIf(FoamApp is None, native_reason())
class RefitGateTests(unittest.TestCase):
    """Fix round 3: the Shape.Volume refit costs 15-35 s on the Porsche roof, so it runs only where it can help
    (an offset skin and a Shape.Volume more than 0.1 % off) and never for a live preview."""

    def setUp(self):
        from foamcad.cad import thicken_finish
        self.module = thicken_finish
        self.calls = []
        self.real = thicken_finish.refit_skins

        def counting(solid, tolerance):
            self.calls.append(tolerance)
            return self.real(solid, tolerance)
        thicken_finish.refit_skins = counting

    def tearDown(self):
        self.module.refit_skins = self.real

    def test_a_live_preview_does_not_refit(self):
        from uuid import uuid4

        from foamcad.agent.discovery import register_families
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import Actor, Command, Facade, Source
        from foamcad.facade.envelope import Quantity
        from foamcad.facade.preview import geometry_preview
        from foamcad.revision import OperationJournal, RevisionGraph
        from foamcad.semantic import RegionTable
        doc = FoamApp.newDocument("RefitGate")
        try:
            doc.UndoMode = 1
            fac = Facade(graph=RevisionGraph(root_actor="user"), journal=OperationJournal(), regions=RegionTable(),
                         capabilities=CapabilityRegistry.from_csv(), document=doc)
            register_families(fac)
            src = doc.addObject("Part::Feature", "Src")
            src.Shape = patch()
            doc.recompute()

            def command():
                return Command("CAD.SURFACE.THICKEN", Actor.USER, Source.API, fac.head, uuid4().hex,
                               {"name": "Thk", "source": ["Src"], "offset1": Quantity(1.0, "mm")})
            shown = geometry_preview(fac, command())
            self.assertTrue(shown.artifacts, shown.message)  # a solid came back
            self.assertEqual(self.calls, [], "the live preview paid the refit")
            done = fac.execute(command())
            self.assertTrue(done.succeeded, done.message)
            self.assertEqual(len(self.calls), 1, "the commit must refit")
        finally:
            FoamApp.closeDocument(doc.Name)

    def test_the_preview_context_skips_and_says_why(self):
        from foamcad.cad import surface_utils as su
        raw, report = su._thicken([patch()], 1.0, 0.0, 0.01, False)
        with self.module.preview():
            out, info = self.module.finish(raw, 0.01, report["volume_mm3"])
        self.assertIs(out, raw)
        self.assertFalse(info["applied"])
        self.assertIn("preview", info["reason"])
        self.assertEqual(self.calls, [])
        out, info = self.module.finish(raw, 0.01, report["volume_mm3"])  # the context is left again
        self.assertTrue(info["applied"], info)

    def test_a_gap_below_a_tenth_of_a_percent_is_left_alone(self):
        from foamcad.cad import surface_utils as su
        raw, report = su._thicken([patch()], 1.0, 0.0, 0.01, False)
        exact = raw.Volume / (1 + 5e-4)
        out, info = self.module.finish(raw, 0.01, exact)
        self.assertIs(out, raw)
        self.assertFalse(info["applied"])
        self.assertAlmostEqual(info["shape_volume_gap"], 5e-4, delta=1e-6)
        self.assertEqual(self.calls, [])

    def test_a_solid_without_an_offset_skin_is_left_alone(self):
        from foamcad.cad import surface_utils as su
        solid, report = su.thicken([wiggly_plane()], 5.0, 0.0, 0.01, False)
        self.assertEqual(self.calls, [])
        info = report["shape_volume"]
        self.assertFalse(info["applied"])
        self.assertIn("no offset-surface skin", info["reason"])
        self.assertGreater(info["shape_volume_gap"], 1e-3)  # off by more than the trigger, and still skipped


class _Flaky:
    """A real solid whose isInside answers False (the BUG-300 symptom), everything else delegated."""

    def __init__(self, solid):
        self._solid = solid

    def isInside(self, *args):
        return False

    def __getattr__(self, name):
        return getattr(self._solid, name)


@unittest.skipIf(FoamApp is None, native_reason())
class InsideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from foamcad.cad import surface_utils as su
        face = patch(12, 6)
        cls.face = face
        cls.solid, _ = su.thicken([face], 4.0, 0.0, 0.01, False)

    def _probe(self, depth):
        u0, u1, v0, v1 = self.face.ParameterRange
        u, v = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
        return self.face.valueAt(u, v) + self.face.normalAt(u, v) * depth

    def test_bug_300_a_false_from_occt_on_a_freeform_solid_is_confirmed(self):
        from foamcad.cad import inside
        flaky, point = _Flaky(self.solid), self._probe(2.0)
        self.assertFalse(flaky.isInside(point, 1e-6, True))  # the bug
        self.assertTrue(inside.contains(flaky, point, 1e-6, True))
        self.assertAlmostEqual(inside.winding_number(self.solid, point), 1.0, delta=0.01)

    def test_bug_300_outside_points_stay_outside(self):
        from foamcad.cad import inside
        flaky = _Flaky(self.solid)
        for depth in (-1.0, 6.0, 300.0):
            self.assertFalse(inside.contains(flaky, self._probe(depth), 1e-6, True), depth)
        self.assertAlmostEqual(inside.winding_number(self.solid, self._probe(-1.0)), 0.0, delta=0.01)

    def test_bug_300_on_surface_follows_isinside(self):
        from foamcad.cad import inside
        flaky = _Flaky(self.solid)
        on_face = self._probe(0.0)
        self.assertTrue(inside.contains(flaky, on_face, 1e-4, True))
        self.assertFalse(inside.contains(flaky, on_face, 1e-4, False))

    def test_an_analytic_solid_uses_occt_alone(self):
        from foamcad.cad import inside
        box = Part.makeBox(10, 10, 10)
        self.assertTrue(inside.contains(box, V(5, 5, 5)))
        self.assertFalse(inside.contains(box, V(15, 5, 5)))
        self.assertFalse(inside.contains(_Flaky(box), V(5, 5, 5)))  # trusted: nothing to confirm with

    def test_bug_300_strictly_inside_is_not_on_the_boundary(self):
        """distToShape of a solid answers 0 inside it: that must not read as 'on the surface'."""
        from foamcad.cad import inside
        flaky = _Flaky(self.solid)
        self.assertTrue(inside.contains(flaky, self._probe(2.0), 1e-9, False))
        self.assertFalse(inside.contains(flaky, self._probe(-2.0), 1e-9, False))

    def test_a_point_outside_the_bounding_box_needs_no_mesh(self):
        from foamcad.cad import inside
        before = len(inside._cache)
        far = V(1e5, 1e5, 1e5)
        self.assertFalse(inside.contains(_Flaky(self.solid), far, 1e-6, True))
        self.assertEqual(len(inside._cache), before)


def face_bound_names(text: str) -> dict:
    """{line: names} -- per line, the names its enclosing function (or the module) binds to a face of a shape:
    a loop or comprehension over an expression that reads `.Faces`, or an assignment from one.

    BUG-300: `Face.isInside(point, tol, True)` asks whether a point on the face's surface lies inside its
    trimming boundary -- a 2D question OCCT answers reliably. `Solid.isInside` is the unreliable 3D one. Both
    take the same arguments, so the scan tells them apart by where the receiver comes from.
    """
    tree = ast.parse(text)
    scopes = [tree] + [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    bound = {}
    for scope in scopes:
        names = set()
        for node in ast.walk(scope):
            pairs = []
            if isinstance(node, (ast.For, ast.comprehension)):
                pairs.append((node.target, node.iter))
            elif isinstance(node, ast.Assign):
                pairs.extend((target, node.value) for target in node.targets)
            for target, source in pairs:
                if isinstance(target, ast.Name) and any(
                        isinstance(n, ast.Attribute) and n.attr == "Faces" for n in ast.walk(source)):
                    names.add(target.id)
        if scope is tree:  # module level: only names bound outside every function count
            continue
        for line in range(scope.lineno, scope.end_lineno + 1):
            bound.setdefault(line, set()).update(names)
    return bound


class InsideScanTests(unittest.TestCase):
    """BUG-300 static scan: no decision on a solid reads OCCT's isInside directly (runs without FoamCAD)."""

    #: wave E7 (BUG-300): every App-side module, not the seven first converted; inside.py is the guard itself
    GUARDED = tuple(sorted(str(p.relative_to(ROOT)).replace("\\", "/") for p in (ROOT / "foamcad").rglob("*.py")
                           if p.name != "inside.py" or p.parent.name != "cad"))
    #: receivers that are not solids (a face, a bounding box); a coarse screen over many samples, or a probe of
    #: OCCT's own classifier (direct/stack.py, BUG-2351: the answer under test is OCCT's), is marked isInside-ok
    NOT_SOLIDS = {"face", "box", "f", "tight", "b"}
    PATTERN = re.compile(r"(\b[\w\.\[\]]+)\.isInside\(")

    def findings(self, text: str) -> list:
        faces = face_bound_names(text)
        found = []
        for no, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith("#") or "isInside-ok" in line:
                continue
            for receiver in self.PATTERN.findall(line):
                name = receiver.split(".")[-1].split("[")[0]
                if name not in self.NOT_SOLIDS and name not in faces.get(no, ()):
                    found.append((no, receiver))
        return found

    def test_bug_300_no_decision_on_a_solid_reads_isinside_directly(self):
        """Every `.isInside(` in the guarded modules is on a face (by name, or drawn from `.Faces`) or a box,
        or in a loop over many cells where the answer is a coarse screen; the others go through
        inside.contains."""
        found = [f"{rel}:{no} reads {receiver}.isInside directly"
                 for rel in self.GUARDED for no, receiver in self.findings((ROOT / rel).read_text(encoding="utf8"))]
        self.assertEqual(found, [])

    def test_the_scan_tells_a_face_from_a_solid_by_where_it_comes_from(self):
        source = (
            "def probe(piece, solid, point):\n"
            "    for own in list(piece.Faces)[:24]:\n"
            "        if own.isInside(point, 1e-6, True):\n"
            "            return own\n"
            "    top = piece.Faces[0]\n"
            "    hit = [g for g in piece.Faces if g.isInside(point, 1e-6, True)]\n"
            "    return top.isInside(point, 1e-6, True) or solid.isInside(point, 1e-6, True)\n"
            "def other(point, own):\n"
            "    return own.isInside(point, 1e-6, True)\n")
        self.assertEqual(self.findings(source), [(7, "solid"), (9, "own")])


@unittest.skipIf(FoamApp is None, native_reason())
class InsideSpeedTests(unittest.TestCase):
    """fix round 3: the 0.01 mm mesh made one `contains` on a roof-sized skin 81 s (shell checks timed out)."""

    def test_probes_a_millimetre_from_a_roof_sized_skin_are_decided_in_seconds(self):
        import time
        from foamcad.cad import inside, surface_utils as su
        face = patch(20, 8)
        solid, _ = su.thicken([face], 4.0, 0.0, 0.01, False)
        u0, u1, v0, v1 = face.ParameterRange
        at = lambda a, b, depth: (face.valueAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b)
                                  + face.normalAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b) * depth)
        flaky = _Flaky(solid)
        inside._cache[:] = []
        start = time.time()
        for a in (0.2, 0.5, 0.8):
            self.assertTrue(inside.contains(flaky, at(a, 0.5, 2.0), 1e-6, True))
            self.assertFalse(inside.contains(flaky, at(a, 0.5, -1.0), 1e-6, True))
            self.assertFalse(inside.contains(flaky, at(a, 0.5, 6.0), 1e-6, True))
        self.assertLess(time.time() - start, 30.0, "was 81 s for the first probe alone")


if __name__ == "__main__":
    unittest.main()
