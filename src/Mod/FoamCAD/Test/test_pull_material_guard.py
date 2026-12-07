# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2A.0 (BUG-2345, BUG-2337): a planar pull whose material change is wrong is refused (plain CPython).

Door jamb `Pavilion_Shell_vents50.Face1647` +437.2 mm: OCCT's fuse returned the 6-face slab alone (valid), the
commit hid the 2172-face body and reported done. Slot wall `Pavilion_Shell.Face1303` +20 mm: the fuse grew the
body by 48 %. The numbers below are the measured ones (register rows BUG-2345, BUG-2337, BUG-2351).
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

# BUG-2453: FoamApp, and Part (imported lazily by the code under test), are in sys.modules only while this
# module imports and runs: a module-level setdefault left them there for every test discover runs, and
# test_feature_history / test_edge_refind took the empty Part.
_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "Part": types.ModuleType("Part")})
with _STUBS:
    from foamcad.direct import stack  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


JAMB_BEFORE = 886897128595.0
JAMB_AREA = 212939.0


class CheckPullMaterialTest(unittest.TestCase):
    def refused(self, *args, **kw):
        with self.assertRaises(stack.DirectEditError) as caught:
            stack.check_pull_material(*args, **kw)
        return str(caught.exception)

    def test_door_jamb_slab_alone_is_refused(self):
        after = JAMB_BEFORE - 886804031707.0
        text = self.refused(JAMB_BEFORE, after, 2172, 6, JAMB_AREA, 437.2, bound_mm3=437.2 * JAMB_AREA)
        self.assertIn("a pull out should add material", text)
        self.assertIn("the body had 2172 faces and the result has 6", text)
        self.assertIn("The previous revision is kept", text)

    def test_door_jamb_is_refused_at_commit_without_the_bound(self):
        text = self.refused(JAMB_BEFORE, 93096888.0, 2172, 6, JAMB_AREA, 437.2)
        self.assertIn("2172 faces", text)

    def test_slot_wall_growth_is_refused_by_the_bound(self):
        before, area = 886295614105.0, 29377.0
        text = self.refused(before, 1308399333260.0, 2336, 2340, area, 20.0, bound_mm3=20.0 * area)
        self.assertIn("the pulled slab holds only", text)
        self.assertNotIn("should add", text)

    def test_curved_neighbour_shortfall_commits(self):
        # pavilion vents50 Face65 +20 mm: 563,340 of 587,542 mm3 (the slab overlaps a curved wall)
        stack.check_pull_material(886.9e9, 886.9e9 + 563340.0, 2172, 2176, 29377.1, 20.0, bound_mm3=587542.0)

    def test_box_pull_out_and_in_commit(self):
        stack.check_pull_material(1e6, 1e6 + 5e4, 6, 6, 1e4, 5.0, bound_mm3=5e4)
        stack.check_pull_material(1e6, 1e6 - 5e4, 6, 6, 1e4, -5.0, bound_mm3=5e4)

    def test_pull_in_that_adds_material_is_refused(self):
        self.assertIn("a pull in should remove material", self.refused(1e6, 1e6 + 10.0, 6, 6, 1e4, -5.0))

    def test_pull_in_may_drop_many_faces(self):
        # a cut through half a perforated plate legitimately removes half its faces
        stack.check_pull_material(1e6, 5e5, 906, 400, 1e4, -60.0, bound_mm3=6e5)

    def test_bound_slack(self):
        stack.check_pull_material(1e6, 1e6 + 5e4 * 1.049, 6, 6, 1e4, 5.0, bound_mm3=5e4)
        self.refused(1e6, 1e6 + 5e4 * 1.06, 6, 6, 1e4, 5.0, bound_mm3=5e4)


class _Shape:
    def __init__(self, volume, faces):
        self.Volume, self.Faces = volume, [types.SimpleNamespace(Area=1.0)] * faces
        self.Solids = [self]
        self.valid_calls = 0

    def isNull(self):
        return False

    def removeSplitter(self):
        return self

    def isValid(self):
        self.valid_calls += 1
        return True


class SlabPathTest(unittest.TestCase):
    """compute_pull_planar refuses the slab-only result before the (slow) isValid, so the worker refuses too."""

    def run_pull(self, result, distance=437.2):
        base = _Shape(JAMB_BEFORE, 2172)
        face = types.SimpleNamespace(Area=JAMB_AREA, extrude=lambda v: _Shape(JAMB_AREA * abs(distance), 6))
        with mock.patch.object(stack, "_resolve_faces", return_value=[face]), \
                mock.patch.object(stack, "_require_planar"), \
                mock.patch.object(stack, "require_sound_body"), \
                mock.patch.object(stack, "extends_planar_neighbours", return_value=False), \
                mock.patch.object(stack, "shaped_neighbours", return_value=[]), \
                mock.patch.object(stack, "_boolean_material", return_value=base), \
                mock.patch.object(stack, "outward_normal", return_value=types.SimpleNamespace(multiply=lambda d: d)), \
                mock.patch.object(stack, "_apply_slabs", return_value=result), \
                mock.patch.object(stack, "_pull_corners", return_value=[]), \
                mock.patch.object(stack, "keep_imprints", side_effect=lambda _b, r: r):
            return stack.compute_pull_planar(base, ["Face1647"], distance)

    def test_slab_alone_is_refused_without_isValid(self):
        slab = _Shape(JAMB_AREA * 437.2, 6)
        with self.assertRaises(stack.DirectEditError) as caught:
            self.run_pull(slab)
        self.assertIn("result has 6", str(caught.exception))
        self.assertEqual(slab.valid_calls, 0)

    def test_right_result_is_returned(self):
        good = _Shape(JAMB_BEFORE + JAMB_AREA * 437.2, 2176)
        self.assertIs(self.run_pull(good), good)
        self.assertEqual(good.valid_calls, 1)


class SoundBodyTest(unittest.TestCase):
    """2A.3: a body whose classifier puts a point just outside the face inside is refused before any Boolean;
    the solid that owns the face is probed, once per body state."""

    def setUp(self):
        stack._SOUND.clear()

    def face(self):
        face = types.SimpleNamespace(ParameterRange=(0.0, 7.0, 0.0, 7.0), isPartOfDomain=lambda u, v: True,
                                     valueAt=lambda u, v: _Vec(u, v, 10.0), normalAt=lambda u, v: _Vec(0, 0, 1))
        face.isSame = lambda other: other is face
        return face

    def solid(self, inside, faces):  # what the classifier answers; one TShape per solid
        solid = types.SimpleNamespace(probes=[], Faces=faces)
        solid.isInside = lambda p, tol, on: solid.probes.append(p) or inside
        solid.isPartner = lambda other: other is solid
        return solid

    def test_a_point_outside_classified_inside_is_refused(self):
        face = self.face()
        solid = self.solid(True, [face])
        with self.assertRaises(stack.DirectEditError) as caught:
            stack.require_sound_body(types.SimpleNamespace(Solids=[solid]), face, "Face1647")
        self.assertIn("inside/outside test fails at Face1647", str(caught.exception))
        self.assertIn("Choose Result New body", str(caught.exception))  # PLAN-027 RW (BUG-3683): no bug number
        self.assertAlmostEqual(solid.probes[0].z, 10.0 + stack.SOUND_PROBE_MM)  # outside: along the normal

    def test_a_sound_body_is_probed_once_per_state(self):
        face, other = self.face(), self.face()
        solid = self.solid(False, [face, other])
        shape = types.SimpleNamespace(Solids=[solid])
        stack.require_sound_body(shape, face, "Face1")
        stack.require_sound_body(shape, face, "Face1")      # precheck, then execute
        stack.require_sound_body(shape, other, "Face2")     # another face of the unchanged body
        self.assertEqual(len(solid.probes), 1)
        changed = self.solid(False, [face])                 # the body after a pull: a new TShape, probed again
        stack.require_sound_body(types.SimpleNamespace(Solids=[changed]), face, "Face1")
        self.assertEqual(len(changed.probes), 1)

    def test_a_cached_refusal_names_the_face_it_was_found_at(self):
        face, other = self.face(), self.face()
        solid = self.solid(True, [face, other])
        shape = types.SimpleNamespace(Solids=[solid])
        with self.assertRaises(stack.DirectEditError):
            stack.require_sound_body(shape, face, "Face1303")
        with self.assertRaises(stack.DirectEditError) as caught:
            stack.require_sound_body(shape, other, "Face9")
        self.assertIn("fails at Face1303", str(caught.exception))
        self.assertEqual(len(solid.probes), 1)

    def test_the_solid_owning_the_face_is_probed(self):
        face = self.face()
        sound, damaged = self.solid(False, [self.face()]), self.solid(True, [face])
        with self.assertRaises(stack.DirectEditError):
            stack.require_sound_body(types.SimpleNamespace(Solids=[sound, damaged]), face, "Face7")
        self.assertEqual((len(sound.probes), len(damaged.probes)), (0, 1))

    def test_a_probe_next_to_an_edge_is_moved_inward(self):
        """BUG-3879: the centre of K07's Face3 lies on the cylinder's circle; the point above it is ON the cylinder
        wall and the classifier calls it inside. The next grid point clear of the edges is probed instead."""
        face = self.face()
        # one edge through the grid centre (u = 3.5): the centre is on it, (2.5, 2.5) is 1 mm away
        edge = types.SimpleNamespace(distToShape=lambda vertex: (abs(vertex.x - 3.5), None, None))
        face.Edges = [edge]
        solid = self.solid(False, [face])
        part = types.SimpleNamespace(Vertex=lambda p: p)
        with patch_modules({"Part": part}):
            stack.require_sound_body(types.SimpleNamespace(Solids=[solid]), face, "Face3")
        self.assertEqual(len(solid.probes), 1)
        self.assertAlmostEqual(solid.probes[0].x, 2.5)  # not the centre, which is on the edge

    def test_a_face_on_no_solid_is_not_probed(self):
        stack.require_sound_body(types.SimpleNamespace(Solids=[]), self.face(), "Face1")


class _Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def __add__(self, other):
        return _Vec(self.x + other.x, self.y + other.y, self.z + other.z)

    def __mul__(self, k):
        return _Vec(self.x * k, self.y * k, self.z * k)


class CommitGuardTest(unittest.TestCase):
    """`_push` tests the committed node's material whatever computed it (worker, precheck or execute)."""

    def test_slab_only_node_is_removed_and_refused(self):
        from foamcad.direct import handlers
        from foamcad.cad.handlers import GeometryError

        base = types.SimpleNamespace(Name="Body", Visibility=True, Shape=_Shape(JAMB_BEFORE, 2172))
        node = types.SimpleNamespace(Name="Pull", Shape=_Shape(JAMB_AREA * 437.2, 6))
        doc = mock.Mock()
        ctx = types.SimpleNamespace(command=types.SimpleNamespace(command_id="DIRECT.PULL.PLANAR", params={}),
                                    precomputed=None, artifacts=[], modified=[], warnings=[])
        face = types.SimpleNamespace(Area=JAMB_AREA)
        with mock.patch.object(handlers, "_doc", return_value=doc), \
                mock.patch.object(handlers, "_recompute"), \
                mock.patch.object(handlers, "_record") as record, \
                mock.patch.object(stack, "_resolve_faces", return_value=[face]), \
                mock.patch.object(stack, "precheck"), \
                mock.patch.object(stack, "create", return_value=node):
            with self.assertRaises(GeometryError) as caught:
                handlers._push(ctx, base, stack.KIND_PULL_PLANAR, ["Face1647"], 437.2, "Pull")
        self.assertIn("DIRECT.PULL.PLANAR: the kernel returned a wrong body", str(caught.exception))
        doc.removeObject.assert_called_once_with("Pull")
        self.assertTrue(base.Visibility)
        record.assert_not_called()


class UpToPrecheckCacheTest(unittest.TestCase):
    """The up-to precheck's result is taken by the node's first execute, for the same target only."""

    def tearDown(self):
        stack._PRECHECKED[0] = None

    def hold(self, base, target, result):
        stack._PRECHECKED[0] = (base, ["Face6"], 0.0, result, stack.time.monotonic(), stack.KIND_PULL_UP_TO,
                                (target, "Face1"))

    def test_same_target_is_taken_once(self):
        base, target, result = mock.Mock(), mock.Mock(), object()
        base.isSame.return_value = target.isSame.return_value = True
        self.hold(base, target, result)
        self.assertIs(stack._take_prechecked(base, ["Face6"], 0.0, stack.KIND_PULL_UP_TO, (target, "Face1")), result)
        self.assertIsNone(stack._take_prechecked(base, ["Face6"], 0.0, stack.KIND_PULL_UP_TO, (target, "Face1")))

    def test_other_face_or_kind_is_not_taken(self):
        base, target = mock.Mock(), mock.Mock()
        base.isSame.return_value = target.isSame.return_value = True
        self.hold(base, target, object())
        self.assertIsNone(stack._take_prechecked(base, ["Face6"], 0.0, stack.KIND_PULL_UP_TO, (target, "Face2")))
        self.hold(base, target, object())
        self.assertIsNone(stack._take_prechecked(base, ["Face6"], 0.0))  # a planar pull never takes it


class _Checked:
    """A shape whose TShape is `tshape`; counts `isValid` calls."""

    def __init__(self, tshape, valid=True):
        self.tshape, self.valid, self.asked = tshape, valid, 0

    def isNull(self):
        return False

    def isPartner(self, other):
        return self.tshape == getattr(other, "tshape", None)

    def isValid(self):
        self.asked += 1
        return self.valid


class RecomputeCheckReuseTest(unittest.TestCase):
    """PLAN-021 2A: the commit's `_check_recomputed` does not validate again a shape the compute validated."""

    def setUp(self):
        from foamcad.cad import handlers
        self.handlers = handlers
        stack._VALID.clear()
        self.addCleanup(stack._VALID.clear)

    def check(self, shape):
        ctx = types.SimpleNamespace(command=types.SimpleNamespace(command_id="DIRECT.PULL.PLANAR"), precomputed=None,
                                    document=types.SimpleNamespace(Objects=[]))
        obj = types.SimpleNamespace(Name="Pull001", Label="Pull001", State=[], Shape=shape, OutList=[], InList=[],
                                    TypeId="Part::FeaturePython")
        self.handlers._check_recomputed(ctx, ctx.document, obj, set())

    def test_a_shape_the_compute_validated_is_not_validated_again(self):
        stack.mark_valid(_Checked("pulled"))
        shape = _Checked("pulled")  # the node's Shape: the same TShape as the compute's result
        self.check(shape)
        self.assertEqual(shape.asked, 0)

    def test_a_new_shape_is_validated_once_then_remembered(self):
        shape = _Checked("new")
        self.check(shape)
        self.assertEqual(shape.asked, 1)
        self.assertTrue(stack.known_valid(_Checked("new")))  # the commit's own `_push` check reuses it

    def test_an_invalid_shape_still_fails_with_the_same_text(self):
        stack.mark_valid(_Checked("other"))
        shape = _Checked("broken", valid=False)
        with self.assertRaises(self.handlers.GeometryError) as caught:
            self.check(shape)
        self.assertEqual(caught.exception.args[0],
                         "DIRECT.PULL.PLANAR: Pull001 produced an invalid shape. The previous revision is preserved.")
        self.assertEqual(shape.asked, 1)
        self.assertFalse(stack.known_valid(shape))  # a failed check is never remembered as valid

    def test_a_mock_partner_answer_is_not_a_match(self):
        stack.mark_valid(mock.MagicMock())  # isPartner returns a truthy Mock, not True
        shape = _Checked("x", valid=False)
        with self.assertRaises(self.handlers.GeometryError):
            self.check(shape)


if __name__ == "__main__":
    unittest.main()
