# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane A, KR: kernel robustness rows reproduced on plain doubles."""
import unittest
from types import SimpleNamespace
from unittest import mock

from foamcad.direct import stack


class Vector:  # a Base.Vector stand-in: no Name
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z


class TestStackOfBase(unittest.TestCase):
    """BUG-3554/3548: every direct edit (``_push``) measured ``stack_of`` and raised on a ``Base`` that is no link."""

    def test_partdesign_dress_up_link_sub(self):
        pad = SimpleNamespace(Name="Pad")
        fillet = SimpleNamespace(Name="Fillet", Base=(pad, ["Edge1", "Edge2"]))
        pull = SimpleNamespace(Name="Pull", Base=fillet)
        self.assertEqual([o.Name for o in stack.stack_of(pull)], ["Pull", "Fillet", "Pad"])

    def test_mirror_and_revolution_point_base(self):
        mirror = SimpleNamespace(Name="ArmRR", Base=Vector())
        pull = SimpleNamespace(Name="Pull", Base=mirror)
        self.assertEqual([o.Name for o in stack.stack_of(pull)], ["Pull", "ArmRR"])

    def test_empty_link_sub(self):
        self.assertIsNone(stack.base_object(SimpleNamespace(Name="F", Base=())))
        self.assertIsNone(stack.base_object(SimpleNamespace(Name="F")))


class TestCoaxialResizeNotice(unittest.TestCase):
    """BUG-3669: walls a cylindrical Pull changes away from the picked one are named; BUG-4541: a coaxial wall of the same
    radius elsewhere on the axis is no longer one of them."""

    def model(self):
        from foamcad.direct import relations as rel  # noqa: PLC0415
        two_pi = 6.283185307179586
        cyl = lambda i, r, lo, hi: rel.FaceGeom(i, "cylinder", (0.0, 0.0, 0.0), (0.0, 0.0, 1.0), r, False,  # noqa
                                                 two_pi / (2 if i == 4 else 1), (lo, hi))
        return rel, rel.Model([cyl(1, 10.0, 0.0, 10.0), cyl(2, 12.5, 10.0, 20.0), cyl(3, 10.0, 20.0, 30.0),
                               cyl(4, 10.0, 0.0, 10.0)])

    def test_the_other_step_is_apart_and_the_seam_half_is_not(self):
        rel, model = self.model()
        self.assertEqual(rel.apart_faces(model, [1], [1, 3, 4]), [3])
        self.assertEqual(rel.apart_faces(model, [1], [1, 4]), [])

    def test_bug4541_a_pull_of_one_journal_leaves_the_other(self):
        """BUG-4541: the two d20 journals (faces 1 and 3, the d25 step between them) are two walls, not one, and
        not a mirror pair about the mid plane z=15 either (they share one axis); the seam half 4 stays with 1."""
        rel, model = self.model()
        model = rel.Model(list(model.geoms.values()), planes=[((0.0, 0.0, 15.0), (0.0, 0.0, 1.0))])
        self.assertEqual(model.cyl(1).faces, (1, 4))
        self.assertEqual(model.cyl(3).faces, (3,))
        self.assertTrue(model.cyl(1).full and model.cyl(3).full)
        self.assertFalse([r for r in model.relations if r.kind == rel.KIND_SYMMETRIC])
        plan = rel.propagate(model, radius_delta={1: 2.0}, enabled=rel.default_enabled(model))
        self.assertEqual(plan.cylinders, [1])
        self.assertFalse(plan.conflicts)

    def test_the_handler_names_them(self):
        source = open(stack.__file__.replace("stack.py", "handlers.py"), encoding="utf-8").read()
        self.assertIn("also = rel.apart_faces(scope.model, picked,", source)
        self.assertIn("changed too: they share the", source)


class _V:
    def __init__(self, *c):
        self.c = c

    def __sub__(self, other):
        return _V(*(a - b for a, b in zip(self.c, other.c)))

    @property
    def Length(self):
        return sum(a * a for a in self.c) ** 0.5


class _Topo:
    def __init__(self, tag, area=0.0, centre=(0.0, 0.0, 0.0), edges=()):
        self.tag, self.Area, self.CenterOfMass, self.Edges = tag, area, _V(*centre), list(edges)

    def isSame(self, other):
        return self.tag == other.tag


class TestFillKeepsFarFaces(unittest.TestCase):
    """BUG-3924/3944: OCCT defeaturing "healed" a boss cap by cutting a through hole (the box bottom lost a disc) and
    a sweep end cap by dropping 58 % of the pipe. A fill may reshape only the removed faces' neighbours."""

    def body(self):
        e = {n: _Topo(n) for n in ("cap_wall", "wall_top", "top_side", "side_bottom")}
        cap = _Topo("cap", 314.16, (25, 15, 40), [e["cap_wall"]])
        wall = _Topo("wall", 1675.5, (27, 15, 25), [e["cap_wall"], e["wall_top"]])
        top = _Topo("top", 900.0, (15, 15, 20), [e["wall_top"], e["top_side"]])
        bottom = _Topo("bottom", 961.4, (16, 15, 0), [e["side_bottom"]])
        shape = SimpleNamespace(Faces=[cap, wall, top, bottom], BoundBox=SimpleNamespace(DiagonalLength=50.0))
        return shape, cap, wall, top, bottom

    def test_a_through_hole_in_a_far_face_is_caught(self):
        shape, cap, wall, top, bottom = self.body()
        holed = _Topo("b2", bottom.Area - 314.16, (16.5, 15, 0))
        result = SimpleNamespace(Faces=[_Topo("w2", 2000.0, (27, 15, 20)), top, holed])
        self.assertEqual(stack.far_faces_lost(shape, [cap], result), [4])

    def test_neighbours_may_change(self):
        shape, cap, wall, top, bottom = self.body()
        result = SimpleNamespace(Faces=[_Topo("t2", 1214.0, (15, 15, 20)), _Topo("b2", bottom.Area, (16, 15, 0))])
        self.assertEqual(stack.far_faces_lost(shape, [cap, wall], result), [])

    def test_the_defeature_heal_uses_the_guard(self):
        source = open(stack.__file__, encoding="utf-8").read()
        start = source.index("def _defeature_heal")
        self.assertIn("if far_faces_lost(shape, removed, result):", source[start:source.index("def far_faces_lost")])


class TestPartDesignNodePlacement(unittest.TestCase):
    """BUG-3921/3736/3639: a Pull node in a PartDesign Body kept the identity Placement while its base feature (the M5
    PolarPattern, Roll 90 from the Revolution's profile) did not. The result lay turned on its side, and every
    protected relation was "lost: its faces were not found in the result"."""

    def test_a_partdesign_node_takes_the_shape_placement(self):
        placed = object()
        shape = SimpleNamespace(Placement=placed)
        node = SimpleNamespace(Shape=None, Placement="identity", isDerivedFrom=lambda t: t == "PartDesign::Feature")
        stack._assign(node, shape)
        self.assertIs(node.Shape, shape)
        self.assertIs(node.Placement, placed)


class TestSymmetricRadius(unittest.TestCase):
    """BUG-3661: a cylindrical Pull on one boom of a symmetric pair was refused ("would break ... Symmetric"); the
    partner now takes the same radius change."""

    def test_partner_follows_and_verify_holds(self):
        from foamcad.direct import relations as R  # noqa: PLC0415
        two_pi = 6.283185307179586
        cyl = lambda i, x: R.FaceGeom(i, "cylinder", (x, 5.0, 0.0), (0.0, 0.0, 1.0), 6.0, False, two_pi,  # noqa
                                      (0.0, 20.0))
        model = R.Model([cyl(2, -25.0), cyl(3, 25.0)], planes=[((0, 0, 0), (1, 0, 0))])
        rel = next(r for r in model.relations if r.kind == R.KIND_SYMMETRIC)
        plan = R.propagate(model, radius_delta={2: 0.5}, enabled=[rel.id])
        self.assertEqual(plan.conflicts, [])
        self.assertEqual(plan.radius_delta, {2: 0.5, 3: 0.5})
        moved = model.moved(radius_delta=plan.radius_delta)
        self.assertEqual(R.verify(model, moved, enabled=[rel.id]).conflicts, [])


class TestPullNoChangeText(unittest.TestCase):
    """BUG-3857: an inward planar Pull with Result Join on its own body said only "does not change the selected
    target"; it now names the Result that removes material."""

    def test_words(self):
        from foamcad.direct.pull_result import no_change_text  # noqa: PLC0415
        self.assertIn("choose Result Modify or Cut", no_change_text("join", True))
        self.assertIn("choose Result Modify or Join", no_change_text("cut", True))
        self.assertIn("Result New body", no_change_text("join", False))


class TestUpToReach(unittest.TestCase):
    """BUG-3878: the target plane was cut to a reach that ignored how far aside the pulled face lies, so the same
    up-to (top face up to K02's top) passed on K01 and was "not covered" on K03, K04, K09, K12 and K13. Headless on
    bodies.foamcad after the fix: all commit with face area x distance (24000, 18000, 20000, 20250)."""

    def test_reach_counts_the_lateral_distance(self):
        source = open(stack.__file__, encoding="utf-8").read()
        body = source[source.index("def up_to_tool"):source.index("def compute_pull_up_to")]
        self.assertIn("reach += max((face.BoundBox.Center - box.Center).Length for face in faces)", body)
        self.assertLess(body.index("reach += max("), body.index("stop = _extended_face(target, reach)"))

class _Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def __sub__(self, o):
        return _Vec(self.x - o.x, self.y - o.y, self.z - o.z)

    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z

    def cross(self, o):
        return _Vec(self.y * o.z - self.z * o.y, self.z * o.x - self.x * o.z, self.x * o.y - self.y * o.x)

    @property
    def Length(self):
        return self.dot(self) ** 0.5


class Plane:  # named like Part.Plane: _coplanar reads the type name
    def __init__(self, position, axis):
        self.Position, self.Axis = _Vec(*position), _Vec(*axis)


def _planar_face(position, axis):
    return SimpleNamespace(Surface=Plane(position, axis), BoundBox=SimpleNamespace(DiagonalLength=40.0))


class TestFillWholeOverhangingBoss(unittest.TestCase):
    """BUG-3925: Fill of the whole K07 boss (Face7+Face8) was refused before the kernel ran: the boss overhangs the
    side, splitting it into two faces on one plane, and the meet test saw no intersection between them. Headless on
    bodies.foamcad after the fix: COMMITTED, V 18000 (the 30x30x20 block); Face7 or Face8 alone still refuse."""

    def test_two_faces_on_one_plane_can_meet(self):
        self.assertTrue(stack._coplanar(_planar_face((30, 0, 0), (1, 0, 0)), _planar_face((30, 25, 5), (-1, 0, 0))))

    def test_parallel_planes_apart_cannot(self):
        self.assertFalse(stack._coplanar(_planar_face((0, 0, 0), (0, 0, 1)), _planar_face((0, 0, 20), (0, 0, 1))))

    def test_the_meet_test_uses_it(self):
        source = open(stack.__file__, encoding="utf-8").read()
        body = source[source.index("def _neighbours_cannot_meet"):source.index("def _coplanar(a, b)")]
        self.assertIn("_coplanar(a, b) or a.Surface.intersectSS(b.Surface)", body)


class TestUpToBehindNewBody(unittest.TestCase):
    """BUG-3937: on K08 tilt, rim up to K07 tilt top (34.6 mm behind the rim) with Result New body committed a
    PullResult of 13293 that duplicated the shell's own material. Headless after the fix: New body refuses in plain
    words; Modify cuts (V 2448); the aligned and r90 rim pulls (target 10 mm ahead) still give 3840."""

    def test_new_body_refuses_a_target_behind(self):
        from foamcad.direct import pull_result
        source = open(pull_result.__file__, encoding="utf-8").read()
        body = source[source.index("tool, _faces, ahead = stack.up_to_tool("):]
        self.assertIn("if ahead < 0 and policy not in ('join', 'cut'):", body[:600])
        self.assertIn("Choose Result Modify or Cut, or pick a target in front of the face", body[:900])


class TestKernelValueError(unittest.TestCase):
    """BUG-3758: a reverse Pull on a small shell leaked "ValueError: Null shape" as "the parameters could not be used
    (...); check each value's type against the operation's input schema" (BUG-3799 showed the same text). OCCT's own
    ValueError is a build the kernel could not do: plain words, the kernel text kept in failure_detail."""

    def test_plain_words_and_the_kernel_text_kept(self):
        from foamcad.facade import params
        exc = ValueError("Null shape")
        code, message = params.classify_failure("DIRECT.PULL.PLANAR", {}, exc)
        self.assertNotEqual(code, params.INVALID_INPUT)
        self.assertIn("the geometry kernel could not build this edit", message)
        self.assertNotIn("Null shape", message)
        self.assertNotIn("input schema", message)
        self.assertEqual(params.failure_detail(exc).get("kernel"), "Null shape")

    def test_a_handler_value_error_is_unchanged(self):
        from foamcad.facade import params
        code, message = params.classify_failure("DIRECT.PULL.PLANAR", {}, ValueError("faces must be a list"))
        self.assertEqual(code, params.INVALID_INPUT)


class _Box:
    def __init__(self, lo, hi):
        self.lo, self.hi = list(lo), list(hi)

    def enlarge(self, d):
        self.lo, self.hi = [v - d for v in self.lo], [v + d for v in self.hi]

    def isInside(self, p):
        return all(a <= v <= b for a, v, b in zip(self.lo, p, self.hi))


class _solid:  # a fresh BoundBox per read, as TopoShape gives
    Edges = ()

    def __init__(self, lo, hi):
        self.lo, self.hi = lo, hi
        self.Vertexes = [SimpleNamespace(Point=lo), SimpleNamespace(Point=hi)]

    @property
    def BoundBox(self):
        return _Box(self.lo, self.hi)


class TestFuzzyFuseKeepsOperands(unittest.TestCase):
    """BUG-3933: Combine Merge with merge gap 1 mm returned K01_box alone (V 24000) for K01 + an overlapping K02_cyl;
    gap 0 gives 39685.91. OCCT's fuzzy fuse drops the body; a Fuse that lost an operand is refused plainly."""

    def test_a_dropped_operand_is_refused(self):
        from foamcad.cad import fuzzy_boolean
        from foamcad.cad.safe_solid import InvalidResultError
        box, cyl = _solid((0, 0, 0), (40, 30, 20)), _solid((15, 0, 0), (45, 30, 40))
        with self.assertRaises(InvalidResultError) as caught:
            fuzzy_boolean.require_operands_kept(_solid((0, 0, 0), (40, 30, 20)), [box, cyl], 1.0)
        self.assertIn("use a smaller merge gap, or 0 for an exact merge", str(caught.exception))

    def test_a_whole_merge_passes(self):
        from foamcad.cad import fuzzy_boolean
        box, cyl = _solid((0, 0, 0), (40, 30, 20)), _solid((15, 0, 0), (45, 30, 40))
        fuzzy_boolean.require_operands_kept(_solid((0, 0, 0), (45, 30, 40)), [box, cyl], 1.0)

    def test_the_shell_ladder_is_not_guarded(self):
        """closed_shell.OperandFuse judges each gap/rotation itself: the guard in `_compute` refused its first try
        (closed_shell_tree_native_check failed)."""
        import inspect
        from foamcad.cad import fuzzy_boolean, offload_compute
        self.assertNotIn("require_operands_kept", inspect.getsource(fuzzy_boolean._compute))
        self.assertIn("require_operands_kept(", inspect.getsource(fuzzy_boolean.FuzzyBooleanFeature.execute))
        self.assertIn("require_operands_kept(shape, [base, *tools]", inspect.getsource(offload_compute))


class TestRevolveSketchSurface(unittest.TestCase):
    """BUG-3585: Revolve of the picked sketch region (Sketch_Surface) about V_Axis on M5 failed "Body: object is not
    allowed": the derived surface was moved into the PartDesign Body. Headless on M5 after the fix: COMMITTED, Body
    V 432290.51, the same as revolving the Sketch itself."""

    def test_the_surface_stands_for_its_sketch(self):
        from foamcad.cad import partdesign
        source = open(partdesign.__file__, encoding="utf-8").read()
        body = source[source.index("def build("):source.index("def _build_scoped_pocket")]
        self.assertIn('elif getattr(profile, "SourceSketch", None) is not None:', body)
        self.assertLess(body.index("profile = profile.SourceSketch"), body.index("check_profile(ctx, profile)"))


class TestEnclosedVoidWarning(unittest.TestCase):
    """BUG-3597/3599: a cylinder Pull +1 on a shaft with a keyway sealed the keyway as an inner shell (shells 1 -> 2),
    and a Pocket wholly inside the material did the same, with no word. Headless after the fix (shaft r10 with a
    4x3x20 keyway, Pull Cylindrical +1): COMMITTED with the warning "the result encloses 1 void inside the material"."""

    def test_count_and_words(self):
        from foamcad.direct import handlers
        one = SimpleNamespace(Shells=[1], Solids=[1])
        two = SimpleNamespace(Shells=[1, 2], Solids=[1])
        self.assertEqual(handlers.enclosed_voids(one, two), 1)
        self.assertEqual(handlers.enclosed_voids(two, one), 0)
        split = SimpleNamespace(Shells=[1, 2], Solids=[1, 2])  # two solids: no void
        self.assertEqual(handlers.enclosed_voids(one, split), 0)
        self.assertEqual(handlers.enclosed_voids(SimpleNamespace(Shells=[1], Solids=[]), one), 0)
        ctx = SimpleNamespace(warnings=[], command=SimpleNamespace(command_id="DIRECT.PULL.CYLINDRICAL"))
        handlers.warn_enclosed_void(ctx, one, two)
        self.assertIn("encloses 1 void inside the material", ctx.warnings[0])
        handlers.warn_enclosed_void(ctx, one, one)
        self.assertEqual(len(ctx.warnings), 1)

    def test_both_routes_call_it(self):
        from foamcad.cad import partdesign
        from foamcad.direct import handlers
        self.assertIn("warn_enclosed_void(ctx, base.Shape, obj.Shape)", open(handlers.__file__, encoding="utf-8").read())
        self.assertIn("warn_enclosed_void(ctx, before, body.Shape)", open(partdesign.__file__, encoding="utf-8").read())


class TestHoleOnCurvedFace(unittest.TestCase):
    """BUG-3672: a Hole on a cylindrical outer face went to a PartDesign Hole, whose sketch cannot sit on a curved
    face, and reported "removed no material". Headless on bodies.foamcad after the fix: K02_cyl Face1 diameter 5
    through all removes 586.97 (K02_cyl_tilt the same), blind 5 mm removes 97.14; a planar face still builds a Body."""

    def test_planar_face(self):
        from foamcad.cad import features
        plane = SimpleNamespace(Surface=Plane((0, 0, 0), (0, 0, 1)))
        cyl = SimpleNamespace(Surface=SimpleNamespace())
        base = SimpleNamespace(Shape=SimpleNamespace(getElement=lambda n: {"Face1": cyl, "Face2": plane}[n]))
        self.assertFalse(features._planar_face(base, "Face1"))
        self.assertTrue(features._planar_face(base, "Face2"))
        self.assertTrue(features._planar_face(base, "Face9"))  # cannot tell: PartDesign decides

    def test_the_default_route_checks_it(self):
        from foamcad.cad import features
        source = open(features.__file__, encoding="utf-8").read()
        self.assertIn("curved_part_hole(params, lambda: _planar_face(base, face_name))", source)
        self.assertIn("if partdesign.hole_wanted(params) and not curved:", source)


class TestSerialValidityCheck(unittest.TestCase):
    """BUG-3903: Split Body on K05_loft "produced an invalid shape" on one run and succeeded on the next. The parallel
    BRepCheck (PLAN-019 P1-PAR) is not deterministic: the same split compound read invalid in 8 of 18 checks in one
    FoamCADCmd process; with FOAMCAD_OCCT_SERIAL=1, 0 of 18. Serial is the default; parallel is opt-in."""

    def test_the_check_is_serial_by_default(self):
        from pathlib import Path
        source = Path(__file__).resolve().parents[3] / "Mod/Part/App/FCBRepAlgoAPI_BooleanOperation.cpp"
        if not source.is_file():
            self.skipTest("core source not in this tree")
        text = source.read_text(encoding="utf-8")
        body = text[text.index("bool FCBRepAlgoAPIHelper::parallelCheck()"):][:300]
        self.assertIn('&& std::getenv("FOAMCAD_OCCT_PARALLEL_CHECK") != nullptr;', body)


class TestShellOfPlacedFuse(unittest.TestCase):
    """BUG-3894: Shell of K07_fused (a MultiFuse) gave V 8621 aligned, 11171 at r90 and "invalid shape" at tilt: the
    offset operands were rebuilt without the fuse's own Placement. Headless on bodies.foamcad after the fix, face 3:
    1 mm V 4646.61 and 2 mm V 8620.61 in all three orientations."""

    def test_the_tree_takes_the_source_placement(self):
        from foamcad.cad import closed_shell
        source = open(closed_shell.__file__, encoding="utf-8").read()
        self.assertIn("shape.Placement = own.multiply(shape.Placement)", source)
        # MERGE-ALL: lane C fixed the same fault (BUG-3714); its node.Placement line is the one kept
        self.assertIn("node.Placement = obj.Placement", source)


try:
    import Part  # noqa: E402 - present under FoamCADCmd only
except ImportError:
    Part = None


@unittest.skipIf(Part is None, "needs the FoamCAD kernel (FoamCADCmd)")
class TestRevolveSurface(unittest.TestCase):
    """BUG-3799: Revolve Pull on a face-only base (K15_surface, about its own Edge1) fused the swept solid with the
    lone face and leaked "ValueError: Null shape". Headless on bodies.foamcad after the fix: 90 deg V 28274.33 and
    360 deg V 113097.34 (pi * 30^2 * 40) on K15 aligned, r90 and tilt."""

    def face(self):
        return Part.Face(Part.makePolygon([(0, 0, 0), (40, 0, 0), (40, 30, 0), (0, 30, 0), (0, 0, 0)]))

    def test_the_surface_becomes_the_solid(self):
        import math
        result = stack.compute_pull_revolve(self.face(), ["Face1"], 0.0, axis="X", angle_deg=360)
        self.assertEqual(len(result.Solids), 1)
        self.assertAlmostEqual(result.Volume, math.pi * 30 ** 2 * 40, places=3)

    def test_cut_on_a_surface_is_refused_plainly(self):
        with self.assertRaises(stack.DirectEditError) as caught:
            stack.compute_pull_revolve(self.face(), ["Face1"], 0.0, axis="X", angle_deg=90, cut=True)
        self.assertIn("a surface has none to cut", str(caught.exception))


@unittest.skipIf(Part is None, "needs the FoamCAD kernel (FoamCADCmd)")
class TestCylinderRadius(unittest.TestCase):
    """BUG-3791/3792/3599 (PLAN-027): Pull Cylindrical. Before: a blind hole d10 x 10 at +1 removed 1476.55 (the pad
    cut 10 mm past the bottom; hand 345.58); a counterbore +1 removed 3675.66 (659.73); a D-shaped boss +1 added a
    whole ring 1319.47 (659.73); the two halves of one bore refused "no material ... can be removed"; a shaft +1
    capped its cross hole and its keyway; a shaft -1 cut the branch standing on it loose."""

    def pull(self, shape, distance, *faces, radius=None):
        targets = list(faces) or [f"Face{i}" for i, f in enumerate(shape.Faces, 1)
                                  if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - radius) < 1e-6]
        result = stack.compute_pull_cylindrical(shape, targets, distance)
        self.assertTrue(result.isValid())
        self.assertEqual(len(result.Solids), 1)
        return self.volume(result) - self.volume(shape)

    def volume(self, shape):  # `Shape.Volume` is 0.08 mm3 off on a bar with a cross hole; the adaptive one is not
        return shape.preciseVolume(1e-7)[0]

    def ring(self, r, d, height, turn=1.0):
        import math
        return turn * math.pi * ((r + d) ** 2 - r * r) * height

    def block(self):
        return Part.makeBox(40, 40, 40)

    def cyl(self, r, h, x, y, z, *more):
        import FoamApp
        return Part.makeCylinder(r, h, FoamApp.Vector(x, y, z), *more)

    def test_a_blind_hole_keeps_its_depth(self):
        shape = self.block().cut(self.cyl(5, 10, 20, 20, 30))
        self.assertAlmostEqual(self.pull(shape, 1.0, radius=5), -self.ring(5, 1, 10), places=3)

    def test_a_counterbore_keeps_its_shoulder(self):
        shape = self.block().cut(self.cyl(5, 40, 20, 20, 0)).cut(self.cyl(10, 10, 20, 20, 30))
        self.assertAlmostEqual(self.pull(shape, 1.0, radius=10), -self.ring(10, 1, 10), places=3)
        self.assertAlmostEqual(self.pull(shape, 1.0, radius=5), -self.ring(5, 1, 30), places=3)

    def test_a_through_hole_in_a_round_bar_is_cut_to_its_exits(self):
        import FoamApp
        bar = Part.makeCylinder(20, 60).cut(self.cyl(5, 50, -25, 0, 30, FoamApp.Vector(1, 0, 0)))
        want = Part.makeCylinder(20, 60).cut(self.cyl(6, 50, -25, 0, 30, FoamApp.Vector(1, 0, 0)))
        self.assertAlmostEqual(self.pull(bar, 1.0, radius=5), self.volume(want) - self.volume(bar), places=2)

    def test_a_part_turn_wall_keeps_its_angle(self):
        import FoamApp
        dee = Part.makeCylinder(10, 20, FoamApp.Vector(), FoamApp.Vector(0, 0, 1), 180)
        for distance in (1.0, -1.0):
            self.assertAlmostEqual(self.pull(dee, distance, radius=10), self.ring(10, distance, 20, 0.5), places=3)
        pocket = Part.makeBox(60, 60, 20, FoamApp.Vector(-30, -30, 0)).cut(dee)
        for distance in (1.0, -1.0):
            self.assertAlmostEqual(self.pull(pocket, distance, radius=10), -self.ring(10, distance, 20, 0.5), places=3)

    def test_two_halves_are_one_bore(self):
        import FoamApp
        up, centre = FoamApp.Vector(0, 0, 1), FoamApp.Vector(20, 20, 0)
        half = Part.makeCylinder(4, 10, centre, up, 180)
        shape = Part.makeBox(40, 40, 10).cut(half).cut(half.mirror(centre, FoamApp.Vector(0, 1, 0)))
        faces = [f"Face{i}" for i, f in enumerate(shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder"]
        self.assertEqual(len(faces), 2)
        for targets in (faces, faces[:1]):
            for distance in (1.0, -1.0):
                self.assertAlmostEqual(self.pull(shape, distance, *targets), -self.ring(4, distance, 10), places=3)

    def test_a_cross_hole_and_a_keyway_stay_open(self):
        import FoamApp
        shaft = Part.makeCylinder(10, 40)
        for tool in (self.cyl(3, 40, -20, 0, 20, FoamApp.Vector(1, 0, 0)),
                     Part.makeBox(5, 4, 20, FoamApp.Vector(7, -2, 10))):
            shape = shaft.cut(tool)
            grown = stack.compute_pull_cylindrical(shape, [next(
                f"Face{i}" for i, f in enumerate(shape.Faces, 1)
                if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - 10) < 1e-6)], 1.0)
            self.assertEqual(len(grown.Shells), 1)
            for x in (8.0, 10.5):
                self.assertFalse(grown.isInside(FoamApp.Vector(x, 0, 20), 1e-6, False))

    def test_shrinking_keeps_what_stands_on_the_wall(self):
        import FoamApp
        shape = Part.makeCylinder(10, 40).fuse(self.cyl(4, 25, 0, 0, 20, FoamApp.Vector(1, 0, 0)))
        self.assertGreater(self.pull(shape, -1.0, radius=10), self.ring(10, -1, 40))


@unittest.skipIf(Part is None, "needs the FoamCAD kernel (FoamCADCmd)")
class TestExtendTurnedPlane(unittest.TestCase):
    """BUG-3873: Extend of a planar face whose edges are not along the plane's own axes was refused as trimmed.
    Headless after the fix: 40 x 40 + 10 = 2000 on every edge, aligned, turned 20/45, 90 about X and tilted."""

    def test_a_turned_square(self):
        import FoamApp
        from foamcad.cad import surface_utils
        for rotation in (FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 20), FoamApp.Rotation(FoamApp.Vector(1, 2, 3), 50)):
            points = [rotation.multVec(FoamApp.Vector(*p)) for p in ((0, 0, 0), (40, 0, 0), (40, 40, 0), (0, 40, 0),
                                                                    (0, 0, 0))]
            face = Part.Face(Part.makePolygon(points))
            for edge in face.Edges:
                out, _report = surface_utils.extend(face, edge, 10.0)
                self.assertAlmostEqual(out.Area, 2000.0, places=6)
                self.assertAlmostEqual(out.normalAt(0, 0).dot(face.normalAt(0, 0)), 1.0, places=9)


@unittest.skipIf(Part is None, "needs the FoamCAD kernel (FoamCADCmd)")
class TestRuledFold(unittest.TestCase):
    """BUG-3767: a ruled surface between two circles side by side in one plane folds back on itself and cannot be
    thickened; it committed with no word."""

    @staticmethod
    def circle(x, y, z, r, normal=(0, 0, 1)):
        import FoamApp
        return Part.Wire(Part.makeCircle(r, FoamApp.Vector(x, y, z), FoamApp.Vector(*normal)))

    def test_side_by_side_circles_fold(self):
        from foamcad.cad import surface_create
        face, _ = surface_create.ruled(self.circle(0, 0, 0, 10), self.circle(40, 0, 0, 10), "auto")
        self.assertTrue(any(map(surface_create.folded, face.Faces)))

    def test_facing_and_concentric_do_not(self):
        from foamcad.cad import surface_create
        for other in (self.circle(0, 0, 20, 10), self.circle(0, 0, 0, 5), self.circle(5, 3, 30, 6)):
            face, _ = surface_create.ruled(self.circle(0, 0, 0, 10), other, "auto")
            self.assertFalse(any(map(surface_create.folded, face.Faces)))


class TestHoleOfABodysTip(unittest.TestCase):
    """BUG-3830: Hole Up To Next on a face of a Body (pick = its last feature) cut the feature and left the Body shown
    beside the drilled copy. K03 aligned, r90 and tilted: V 23858.628, removed 141.372, and the Body hidden."""

    def test_the_body_is_drilled(self):
        import inspect
        from foamcad.cad import features
        source = inspect.getsource(features.hole)
        self.assertIn("body.Tip is base", source)
        self.assertIn("_hole_face_tool(ctx, base, face_name, spec, frame)", source)


class TestPadEndNeedsABody(unittest.TestCase):
    """BUG-3802: Pad Through All / Up To First / Up To Last with no body to end at failed with "No faces found in this
    direction". Headless: refused plainly with no base, committed with base=Body (V 25508)."""

    def test_the_refusal_is_before_the_feature(self):
        import inspect
        from foamcad.cad import partdesign
        source = inspect.getsource(partdesign.build)
        self.assertIn("needs a body to reach", source)
        self.assertLess(source.index("needs a body to reach"), source.index("before"))


class TestSweepAdvice(unittest.TestCase):
    """BUG-3804: every failed Sweep blamed a self-intersecting path or a large profile. Headless: rect 10x6 along two
    45 deg bends fails only with Transformed; a profile not square to the path start fails with Right/Round corner."""

    def test_the_advice_names_the_cause(self):
        from foamcad.cad.features import sweep_advice
        square = sweep_advice((1.0, 0.0, 0.0), [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], [45.0, 45.0], "Transformed")
        self.assertIn("2 sharp corner(s) (the sharpest turns 45 deg)", square)
        self.assertNotIn("self-intersecting", square)
        tilted = sweep_advice((1.0, 0.0, 0.0), [(0.0, 1.0, 0.0)], [], "Right corner")
        self.assertIn("90 deg off square to the path", tilted)
        self.assertIn("self-intersecting", sweep_advice(None, [], [], "Right corner"))


@unittest.skipIf(Part is None, "needs the FoamCAD kernel (FoamCADCmd)")
class TestSweepRing(unittest.TestCase):
    """BUG-3601: a Sweep of a ring profile (two concentric circles) failed; a tube took two sweeps and a Subtract."""

    @staticmethod
    def wires(*radii):
        import FoamApp
        return Part.makeCompound([Part.Wire(Part.makeCircle(r, FoamApp.Vector(0, 0, 0), FoamApp.Vector(1, 0, 0)))
                                  for r in radii])

    def test_a_tube(self):
        import math
        from foamcad.cad import sweep_laws
        import FoamApp
        points = [FoamApp.Vector(*p) for p in ((0, 0, 0), (40, 0, 0), (60, 20, 0), (100, 20, 0))]
        for spine in (Part.makePolygon(points[:2]), Part.makePolygon(points)):
            shape, report = sweep_laws.build([self.wires(5, 3)], spine, "corrected", (0, 0, 1), None, None, None, 0.01,
                                             True, "Right corner")
            self.assertAlmostEqual(shape.Volume, math.pi * 16 * spine.Length, delta=2.0)
            self.assertEqual((len(shape.Solids), report["holes"]), (1, 1))

    def test_two_regions_are_refused(self):
        from foamcad.cad import sweep_laws
        with self.assertRaisesRegex(ValueError, "2 separate closed regions"):
            sweep_laws.profile_loops(self.wires(6, 4, 2))


@unittest.skipIf(Part is None, "needs the FoamCAD kernel (FoamCADCmd)")
class TestConvertOutline(unittest.TestCase):
    """BUG-3927: Convert of a whole body copied its top and bottom edges onto each other, so the region could not be
    pulled ("Removing splitter failed"). Headless after the fix: K01, K02, K03, K04, K08, K09 and K10 all pull."""

    def test_one_curve_per_outline_edge(self):
        import FoamApp
        from foamcad.cad.sketch_edit import convert_geometry
        sketch = SimpleNamespace(getGlobalPlacement=lambda: FoamApp.Placement())
        ring = Part.makeCylinder(10, 5).cut(Part.makeCylinder(6, 5))
        for shape, count in ((Part.makeBox(40, 30, 20), 4), (Part.makeCylinder(15, 40), 1), (ring, 2)):
            results, approximate = convert_geometry(sketch, [(None, shape)], "project")
            self.assertEqual((len(results), approximate), (count, []))


class TestPullCheckedOnAdaptiveVolume(unittest.TestCase):
    """BUG-3764 / 3665: a pull of the drone's prop blade tip or wing tip was refused as "the kernel returned a wrong
    body": `Shape.Volume` of the airframe read -6,706 mm3 where the adaptive volume reads +299 (slab 280 to 300).
    Headless after the fix: blade tip +10/+5/-5/-10 = +20.16/+10.08/-9.91/-19.63; both wing tips +20 commit."""

    def setUp(self):  # the doubles must not meet the real shapes another test left in the memo
        memo = mock.patch.object(stack, "_ADAPTIVE", [])
        memo.start()
        self.addCleanup(memo.stop)

    def check(self, before, after, tools):
        def shape(volume, adaptive, kind="BSplineSurface"):
            made = SimpleNamespace(Volume=volume, preciseVolume=lambda eps: (adaptive, 0.0),
                                   Faces=[SimpleNamespace(Surface=type(kind, (), {})())] * 46)
            made.isPartner = lambda other: made is other
            return made
        shapes = [shape(*v) for v in (before, after, *tools)]
        face = SimpleNamespace(Area=18.0)
        return stack.check_pull_shapes(shapes[0], shapes[1], before[0], after[0], [face], 20.0, shapes[2:])

    def test_noise_is_measured_again(self):
        self.assertEqual(self.check((14103203.7, 13190845.4), (14096497.7, 13191144.5), [(280.4, 300.0)]),
                         (13190845.4, 13191144.5))

    def test_a_wrong_body_is_still_refused(self):
        with self.assertRaisesRegex(stack.DirectEditError, "wrong body"):
            self.check((14103203.7, 13190845.4), (14096497.7, 13183000.0), [(280.4, 300.0)])

    def test_an_analytic_body_is_not_measured_again(self):
        with self.assertRaisesRegex(stack.DirectEditError, "wrong body"):
            self.check((24000.0, 24000.0, "Plane"), (20000.0, 25000.0, "Plane"), [(1000.0, 1000.0, "Plane")])

    def test_a_good_reading_costs_nothing_more(self):
        self.assertEqual(self.check((100.0, 0.0), (110.0, 0.0), [(10.0, 0.0)]), (100.0, 110.0))


class TestPlainTexts(unittest.TestCase):
    def test_planar_only_names_the_surface_in_words(self):
        """BUG-3908: Move said "Face1 is a SurfaceOfRevolution ... (artifact 1: geometry_class=analytic_solid)"."""
        from foamcad.facade import params
        for kind, words in (("SurfaceOfRevolution", "revolved surface"), ("OffsetSurface", "offset surface"),
                            ("BSplineSurface", "freeform surface"), ("Toroid", "torus"), ("Cylinder", "cylinder")):
            with self.assertRaises(stack.DirectEditError) as caught:
                stack._require_planar(SimpleNamespace(Surface=type(kind, (), {})()), "Face1", "DIRECT.MOVE.FACE")
            text = str(caught.exception)
            self.assertIn(f"Face1 is a {words}, not a plane", text)
            self.assertNotIn("geometry_class", text)
            self.assertIn("pick a planar face", params.add_next_action(text))

    def test_a_refused_coincident_names_flip(self):
        """BUG-3688: the advice was "try Distance between planar faces" where Flip is what makes it solve."""
        from foamcad.cad.assembly_mates import _refusal_hint
        plane = {"kind": "plane"}
        self.assertIn("Flip", _refusal_hint("Coincident", plane, plane))
        self.assertNotIn("Distance between", _refusal_hint("Coincident", plane, plane))
        self.assertIn("edge-to-face", _refusal_hint("Coincident", plane, {"kind": "line"}))

    def test_a_sketch_fillet_says_the_lines_must_meet(self):
        """BUG-3604: the solver's own text was shown for two lines that do not share a point."""
        import inspect
        from foamcad.cad import sketch_operations
        source = inspect.getsource(sketch_operations.sketch_fillet)
        self.assertIn("must share a point", source)
        self.assertNotIn("mm: {exc}", source)


if __name__ == "__main__":
    unittest.main()
