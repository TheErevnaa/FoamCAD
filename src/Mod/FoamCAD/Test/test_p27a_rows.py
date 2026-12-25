# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane A: single kernel rows on plain doubles (no FreeCAD needed)."""
import unittest
from types import SimpleNamespace

try:
    from _module_stubs import patch_modules
except ImportError:  # run as a package
    from Test._module_stubs import patch_modules

from foamcad.direct import handlers


class _V:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def __sub__(self, o):
        return _V(self.x - o.x, self.y - o.y, self.z - o.z)

    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z


class Plane:
    def __init__(self, z, normal=(0, 0, 1)):
        self.Position, self.Axis = _V(0, 0, z), _V(*normal)


def _face(z, normal=(0, 0, 1)):
    return SimpleNamespace(Surface=Plane(z, normal),
                           Vertexes=[SimpleNamespace(Point=_V(x, y, z)) for x, y in ((0, 0), (10, 0), (10, 5))])


class TestReplaceOntoOwnPlane(unittest.TestCase):
    """BUG-3965: Replace K01 Face6 onto the coplanar K03 Face6 at offset 0 built a sliver body."""

    def test_coplanar_target_is_nothing_to_replace(self):
        body = SimpleNamespace(Faces=[_face(0), _face(30)])
        target = SimpleNamespace(Faces=[_face(30, (0, 0, -1))])
        self.assertTrue(handlers._on_target_plane(body, ["Face2"], target, 1))

    def test_other_plane_is_replaced(self):
        body = SimpleNamespace(Faces=[_face(0), _face(30)])
        target = SimpleNamespace(Faces=[_face(35)])
        self.assertFalse(handlers._on_target_plane(body, ["Face2"], target, 1))
        self.assertFalse(handlers._on_target_plane(body, [], target, 1))

    def test_refusal_is_raised_before_the_edit(self):
        source = open(handlers.__file__, encoding="utf-8").read()
        body = source[source.index("def replace_face("):source.index("def _on_target_plane(")]
        self.assertLess(body.index("_on_target_plane("), body.index("stack.KIND_REPLACE_FACE"))


class _Body:
    """A solid double whose Boolean with the slab falls apart unless it is fuzzy (the drone spinner, BUG-3818)."""

    def __init__(self, volume, pieces=1):
        self.Volume, self.Solids, self.BoundBox = volume, [self] * pieces, SimpleNamespace(DiagonalLength=300.0)

    def isNull(self):
        return False

    def fuse(self, slab, fuzz=None):
        return _Body(self.Volume + slab.Volume - 140.0) if fuzz else _Body(580.0, pieces=4)

    def cut(self, slab, fuzz=None):
        return _Body(self.Volume - slab.Volume)


class _Shell:
    ShapeType = "Shell"

    def __init__(self, volume):
        self.Volume = volume

    def isNull(self):
        return False

    def copy(self):
        return _Shell(self.Volume)

    def reverse(self):
        self.Volume = -self.Volume


class TestSpinnerSlabOffset(unittest.TestCase):
    """BUG-3818: Offset face on the prop spinner (blades fused through it) was refused both ways."""

    def _run(self, distance, slab_volume):
        import sys  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415
        from foamcad.direct import stack  # noqa: PLC0415
        face = SimpleNamespace(copy=lambda: SimpleNamespace(
            makeOffsetShape=lambda d, tol, fill=False: SimpleNamespace(Solids=[], Shells=[_Shell(slab_volume)])))
        part = SimpleNamespace(Solid=lambda shell: _Body(shell.Volume))
        with patch_modules({"Part": part}),                 mock.patch.object(stack, "_tight_copy", side_effect=lambda s: s),                 mock.patch("foamcad.cad.tolerance_health.refined", side_effect=lambda s: s):
            return stack._slab_offset(_Body(167716.0), [face], distance, stack.DirectEditError("band refused"))

    def test_outward_slab_is_turned_and_fused_fuzzily(self):
        self.assertAlmostEqual(self._run(3.0, -40754.0).Volume, 167716.0 + 40754.0 - 140.0)

    def test_inward_slab_is_cut(self):
        self.assertAlmostEqual(self._run(-2.0, 24018.5).Volume, 167716.0 - 24018.5)

    def test_the_band_reason_stands_when_no_boolean_fits(self):
        from foamcad.direct import stack  # noqa: PLC0415
        with self.assertRaises(stack.DirectEditError) as caught:
            self._run(-2.0, 0.0)
        self.assertIn("band refused", str(caught.exception))


class TestTangentEdgeBlend(unittest.TestCase):
    """BUG-3833: a fillet on the M10 line between the top plane and a tangent cylinder was refused as 'no suitable
    edges' and reported as failing at every size; it has no corner to round."""

    def _shape(self, second_normal):
        class N:
            def __init__(self, *v):
                self.v = v

            def dot(self, o):
                return sum(a * b for a, b in zip(self.v, o.v))
        surface = SimpleNamespace(parameter=lambda p: (0.0, 0.0))
        top = SimpleNamespace(Surface=surface, normalAt=lambda u, v: N(0, 0, 1))
        side = SimpleNamespace(Surface=surface, normalAt=lambda u, v: N(*second_normal))
        edge = SimpleNamespace(FirstParameter=0.0, LastParameter=1.0, valueAt=lambda u: None,
                               isSeam=lambda f: False)
        return SimpleNamespace(Edges=[edge], ancestorsOfType=lambda e, kind: [top, side]), edge

    def test_tangent_edge_is_named_without_trials(self):
        import sys  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415
        from foamcad.cad import handlers as cad  # noqa: PLC0415
        with patch_modules({"Part": SimpleNamespace(Face=object)}),                 mock.patch.object(cad, "_blend_works", side_effect=AssertionError("no trial expected")):
            shape, edge = self._shape((0, 0, 1))
            self.assertTrue(cad._smooth_edge(shape, edge))
            found = {}
            text = cad._blend_diagnosis(shape, "Part::Fillet", [1], 0.9, 0.9, "radius", found)
        self.assertIn("Edge1: its two faces already meet smoothly (tangent), so there is no corner to round", text)
        self.assertEqual(found["edges"], [1])

    def test_a_corner_is_not_smooth(self):
        import sys  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415
        from foamcad.cad import handlers as cad  # noqa: PLC0415
        with patch_modules({"Part": SimpleNamespace(Face=object)}):
            shape, edge = self._shape((-1, 0, 0))
            self.assertFalse(cad._smooth_edge(shape, edge))


class _P:
    def __init__(self, y):
        self.y = y

    def __sub__(self, o):
        return _P(self.y - o.y)

    def __mul__(self, k):
        return _P(self.y * k)

    @property
    def Length(self):
        return abs(self.y)


class TestProjectNearSide(unittest.TestCase):
    """BUG-3810: a circle projected along +Y onto K02's cylinder landed on both sides (2 edges)."""

    def _behind(self, y):
        import sys  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415
        from foamcad.cad import curves  # noqa: PLC0415
        part = SimpleNamespace(makeLine=lambda a, b: (min(a.y, b.y), max(a.y, b.y)))
        # the cylinder wall is crossed at y = -15 and y = +15
        target = SimpleNamespace(distToShape=lambda seg: (0.0 if any(seg[0] <= w <= seg[1] for w in (-15, 15))
                                                          else 1.0,))
        edge = SimpleNamespace(FirstParameter=0.0, LastParameter=1.0, valueAt=lambda u: _P(y))
        with patch_modules({"Part": part}):
            return curves._behind(edge, target, _P(1.0), 500.0, 1e-4)

    def test_far_side_edge_is_behind(self):
        self.assertTrue(self._behind(15.0))

    def test_near_side_edge_is_kept(self):
        self.assertFalse(self._behind(-15.0))

    def test_new_projections_keep_the_near_side(self):
        from foamcad.cad import curves  # noqa: PLC0415
        source = open(curves.__file__, encoding="utf-8").read()
        self.assertIn("project(shape, faces, mode, direction, near_only=True, one_way=True)", source)
        self.assertIn('getattr(obj, "NearSideOnly", False)', source)


class TestConsumedRelationFace(unittest.TestCase):
    """BUG-3792 / BUG-4014. A relation whose face the edit consumes is judged on what is left of that face on the
    same surface. M8 (tube wall +1.6): the r10 saddle end Face42+43 (two half walls, 2 x 3.142 rad) leaves two r10
    faces of 1.233 rad on the same axis, so Coaxial r9/r10 is KEPT and the pull commits. Q05 (flange top -17): the
    r15 counterbore is cut away, no r15 face is left, so Coaxial r10/r15 is LOST and the pull is refused."""

    def _models(self, remnant):
        import math  # noqa: PLC0415
        from foamcad.direct import relations as R  # noqa: PLC0415

        def bore(index, radius, lo, hi, turn=2 * math.pi):
            return R.FaceGeom(index, "cylinder", (0.0, 0.0, 0.0), (0.0, 0.0, 1.0), radius, True, turn, (lo, hi))
        before = R.Model([bore(1, 9.0, 0.0, 37.0), bore(2, 10.0, 37.0, 40.0)])
        left = [bore(2, 10.0, 39.1, 40.0, 1.233), bore(3, 10.0, 39.1, 40.0, 1.233)] if remnant else []
        after = R.Model([bore(1, 9.0, 0.0, 38.4)] + left)
        return R, before, after

    def test_lost_without_the_test(self):
        R, before, after = self._models(remnant=True)
        report = R.verify(before, before, after)
        self.assertTrue(any(o.status == R.LOST for o in report.outcomes))

    def test_covered_in_part_is_judged_on_the_remnant(self):
        R, before, after = self._models(remnant=True)
        report = R.verify(before, before, after, consumed=lambda f: f == 2)
        self.assertEqual([o.status for o in report.outcomes], [R.KEPT])
        self.assertIn("what the edit leaves of Face2", report.outcomes[0].reason)
        self.assertFalse(report.conflicts)

    def test_face_on_another_axis_is_no_remnant(self):
        import math  # noqa: PLC0415
        from foamcad.direct import relations as R  # noqa: PLC0415
        before = self._models(remnant=True)[1]
        moved = R.FaceGeom(2, "cylinder", (0.5, 0.0, 0.0), (0.0, 0.0, 1.0), 10.0, True, 1.233, (39.1, 40.0))
        after = R.Model([R.FaceGeom(1, "cylinder", (0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 9.0, True, 2 * math.pi,
                                    (0.0, 38.4)), moved])
        report = R.verify(before, before, after, consumed=lambda f: f == 2)
        self.assertEqual([o.status for o in report.outcomes], [R.LOST])
        self.assertTrue(report.conflicts)

    def test_feature_cut_away_is_lost_and_refused(self):
        R, before, after = self._models(remnant=False)
        report = R.verify(before, before, after, consumed=lambda f: f == 2)
        self.assertEqual([o.status for o in report.outcomes], [R.LOST])
        self.assertIn("removes Face2 entirely", report.outcomes[0].reason)
        self.assertTrue(report.conflicts)
        self.assertIn("protected relation", report.refusal("DIRECT.PULL.PLANAR"))
        released = R.verify(before, before, after, enabled=[], consumed=lambda f: f == 2)
        self.assertFalse(released.conflicts)


class _Doc:
    def __init__(self):
        self.removed = []

    def removeObject(self, name):
        self.removed.append(name)


class TestRepeatPullFolds(unittest.TestCase):
    """D21 / BUG-3662: +1 then -1 on the drone boom face left a different body (the fillets the first pull consumed
    did not come back). Back-to-back pulls of the same face are one step with one distance."""

    def _setup(self, moved_z=1.0, picked_z=11.0):
        from foamcad.direct import stack  # noqa: PLC0415
        lower = SimpleNamespace(Name="Boom", Label="Boom", Visibility=False, Shape=SimpleNamespace(Faces=[]))
        node = SimpleNamespace(Name="Pull", Label="Pull", EditKind=stack.KIND_PULL_PLANAR, Suppressed=False,
                               ExpressionEngine=[], InList=[], OutListRecursive=[], TypeId="Part::FeaturePython",
                               Base=lower, Targets=["Face6"],
                               TargetSignatures=[""], Distance=SimpleNamespace(Value=moved_z),
                               Shape=SimpleNamespace(BoundBox=SimpleNamespace(DiagonalLength=50.0)))
        node.Proxy = object.__new__(stack.DirectEdit)
        faces = {id(lower.Shape): [_face(10.0)], id(node.Shape): [_face(picked_z)]}
        saved = stack._resolve_faces, stack.outward_normal
        stack._resolve_faces = lambda shape, targets, signatures=None: faces[id(shape)]
        stack.outward_normal = lambda face: face.Surface.Axis
        self.addCleanup(lambda: setattr(stack, "_resolve_faces", saved[0]))
        self.addCleanup(lambda: setattr(stack, "outward_normal", saved[1]))
        doc = _Doc()
        ctx = SimpleNamespace(command=SimpleNamespace(command_id="DIRECT.PULL.PLANAR"), warnings=[], deleted=[],
                              document=doc)
        return stack, lower, node, ctx, doc

    def test_second_pull_of_the_moved_face_is_one_step(self):
        stack, lower, node, ctx, doc = self._setup()
        base, targets, distance = handlers.fold_repeat_pull(ctx, node, stack.KIND_PULL_PLANAR, ["Face9"], 2.0)
        self.assertIs(base, lower)
        self.assertEqual((targets, distance), (["Face6"], 3.0))
        self.assertEqual(doc.removed, ["Pull"])
        self.assertTrue(lower.Visibility)

    def test_pull_back_to_zero_restores_the_original(self):
        stack, lower, node, ctx, doc = self._setup()
        saved = handlers._record
        handlers._record = lambda ctx, obj, created=True: None
        self.addCleanup(lambda: setattr(handlers, "_record", saved))
        base, _targets, distance = handlers.fold_repeat_pull(ctx, node, stack.KIND_PULL_PLANAR, ["Face9"], -1.0)
        self.assertIsNone(base)
        self.assertEqual(distance, 0.0)
        self.assertEqual(doc.removed, ["Pull"])
        self.assertIn("is as it was", ctx.warnings[0])

    def test_another_face_or_a_used_pull_is_not_folded(self):
        stack, lower, node, ctx, doc = self._setup(picked_z=4.0)
        self.assertIs(handlers.fold_repeat_pull(ctx, node, stack.KIND_PULL_PLANAR, ["Face2"], 1.0)[0], node)
        stack, lower, node, ctx, doc = self._setup()
        node.InList = [SimpleNamespace(Group=[node], TypeId="App::Part"), SimpleNamespace(Name="Fusion", TypeId="Part::Fuse")]
        self.assertIs(handlers.fold_repeat_pull(ctx, node, stack.KIND_PULL_PLANAR, ["Face9"], 1.0)[0], node)
        self.assertEqual(doc.removed, [])


if __name__ == "__main__":
    unittest.main()
