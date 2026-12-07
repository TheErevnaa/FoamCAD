# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2403: the exact Pull preview draws a slab-path pull's added / removed material from the slabs the edit built,
not from three Booleans of the whole body with the result (minutes on the pavilion). Plain CPython, fake shapes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.direct import stack  # noqa: E402
from foamcad.facade import preview  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402


class Shape:
    """A stand-in with what the preview reads: Faces, Volume, copy/transformShape, isPartner and Booleans."""

    def __init__(self, name, volume, faces=6, tshape=None):
        self.name, self.Volume, self.Faces = name, volume, [None] * faces
        self.tshape = tshape if tshape is not None else object()
        self.calls = []
        self.moved = None
        self.Solids = [self]

    def isValid(self):
        self.calls.append(("isValid",))
        return True

    def copy(self):
        twin = Shape(self.name, self.Volume, len(self.Faces), self.tshape)
        twin.calls = self.calls
        return twin

    def transformShape(self, matrix):
        self.moved = matrix

    def isPartner(self, other):
        return self.tshape is other.tshape

    def isNull(self):
        return False

    def _boolean(self, op, other, volume):
        self.calls.append((op, other.name))
        return Shape("%s.%s(%s)" % (self.name, op, other.name), volume)

    def cut(self, other):
        return self._boolean("cut", other, 150.0)

    def common(self, other):
        return self._boolean("common", other, 150.0)

    def fuse(self, others):
        self.calls.append(("fuse", len(others)))
        return Shape("fused", sum(o.Volume for o in others) + self.Volume)


class SlabPiecesTests(unittest.TestCase):
    def setUp(self):
        self.original = Shape("Body", 1000.0)
        self.after = Shape("Result", 1200.0)
        self.slab = Shape("slab", 200.0)

    def pieces(self, known, matrix=None):
        return preview._slab_pieces(known, matrix, "Body", "Pull", self.original, self.after)

    def test_a_pull_out_wholly_outside_the_body_uses_the_slab_with_no_boolean(self):
        got = self.pieces(((self.slab,), True, 1000.0, 1200.0, 200.0, 6), matrix="M")
        (role0, name0, kept, vol0, val0), (role1, name1, piece, vol1, val1) = got
        self.assertEqual((role0, name0, kept, vol0, val0), ("original", "Body", self.original, 1000.0, False))
        self.assertEqual((role1, name1, piece.name, vol1, val1), ("added", "Pull", "slab", 200.0, False))
        self.assertEqual(piece.moved, "M")                      # into the result's frame
        self.assertEqual(self.slab.calls, [])                   # no Boolean ran
        self.assertIsNot(piece, self.slab)                      # the edit's own slab is not moved

    def test_a_pull_in_keeps_the_result_and_removes_the_slab(self):
        self.after.Volume = 800.0
        got = self.pieces(((self.slab,), False, 1000.0, 800.0, 200.0, 6))
        self.assertEqual([(r, n, s.name, v) for r, n, s, v, _ in got],
                         [("original", "Body", "Result", 800.0), ("removed", "Body", "slab", 200.0)])
        self.assertEqual(self.slab.calls, [])

    def test_a_slab_partly_in_material_is_cut_from_the_body_once(self):
        self.after.Volume = 1150.0
        got = self.pieces(((self.slab,), True, 1000.0, 1150.0, 200.0, 6))
        self.assertEqual(self.slab.calls, [("cut", "Body")])    # one Boolean: the slab with the body
        self.assertEqual((got[1][3], got[1][4]), (150.0, True))  # its own volume, validated

    def test_a_record_measured_from_another_body_means_the_boolean_path(self):
        """BUG-3546: a Modify Pull on a Pull node pulls the stack's base (Battery +10 +40 -39 = +11 on Battery);
        its slabs, measured from Battery (1000), are not the change of the node on screen (Battery +50: 1500)."""
        self.original.Volume = 1500.0
        self.assertIsNone(self.pieces(((self.slab,), True, 1000.0, 1200.0, 200.0, 6)))
        self.assertEqual(self.slab.calls, [])

    def test_no_record_or_another_body_means_the_boolean_path(self):
        self.assertIsNone(self.pieces(None))
        self.assertIsNone(self.pieces(((self.slab,), True, 1000.0, 1200.0, 200.0, 7)))

    def test_a_change_the_slabs_do_not_account_for_shows_the_result_whole(self):
        # door jamb +437.2 mm: the result is not body + slab, and the whole-body split took minutes; the preview
        # draws the exact result itself, uncoloured, with its known volume and no further Boolean
        self.after.Volume = 1100.0
        got = self.pieces(((self.slab,), True, 1000.0, 1100.0, 200.0, 6))   # the cut gives 150, the edit changed 100
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0][0], got[0][2], got[0][3], got[0][4]), ("result", self.after, 1100.0, False))


class SlabRecordTests(unittest.TestCase):
    def tearDown(self):
        del stack._SLABS[:]

    def test_the_record_is_found_for_the_result_or_a_moved_copy_only(self):
        result = Shape("Result", 1200.0)
        stack._remember(stack._SLABS, (result, ("slab",), True, 1000.0, 1200.0, 200.0, 6))
        self.assertEqual(stack.pull_slabs(result.copy()), (("slab",), True, 1000.0, 1200.0, 200.0, 6))
        self.assertIsNone(stack.pull_slabs(Shape("Other", 1200.0)))

    def test_the_slabs_follow_a_result_placed_after_they_were_built(self):
        """BUG-4075: K02_cyl sits at x = 100; the pull is computed in its own frame (BUG-2497) and the result placed
        there afterwards, so the slab at the origin was drawn at x = 0, a cylinder-sized ghost left of K01_box."""
        result = Shape("Result", 1200.0)
        result.Placement = Shift(0.0)                       # where the slabs were built: the body's own frame
        stack._remember(stack._SLABS, (result, (Shape("slab", 200.0),), True, 1000.0, 1200.0, 200.0, 6,
                                       Shift(0.0)))
        result.Placement = Shift(100.0)                     # compute_pull_planar places the result on the body
        slabs, adds, before, after, slab_mm3, faces = stack.pull_slabs(result)
        self.assertEqual(slabs[0].moved, ("T", 100.0))
        self.assertEqual((adds, before, after, slab_mm3, faces), (True, 1000.0, 1200.0, 200.0, 6))
        result.Placement = Shift(0.0)                       # a result still where its slabs are: nothing moves
        self.assertIsNone(stack.pull_slabs(result)[0][0].moved)

    def test_a_placed_pull_records_its_slabs_frame(self):
        text = (Path(__file__).resolve().parents[1] / "foamcad" / "direct" / "stack.py").read_text(encoding="utf-8")
        record = text[text.index("_remember(_SLABS, (result,"):]
        self.assertIn("type(built)(built)", record[:record.index("return result")])


class DifferenceTests(unittest.TestCase):
    """`_pull_difference_artifacts` of a Modify pull with a slab record runs no whole-body Boolean and no isValid
    of a shape the edit already validated."""

    def setUp(self):
        self.saved = (preview._boolean_pieces, preview._geometry_artifact, preview.global_placement)
        self.boolean_calls = []
        preview._boolean_pieces = lambda *a: self.boolean_calls.append(a) or ()
        preview._geometry_artifact = lambda name, shape, cache, role=None, volume=None: (role, name, volume)
        preview.global_placement = lambda obj: Placement()

    def tearDown(self):
        preview._boolean_pieces, preview._geometry_artifact, preview.global_placement = self.saved
        del stack._SLABS[:]
        del stack._VALID[:]

    def test_a_modify_pull_with_slabs(self):
        result = Shape("Result", 1200.0)
        stack.mark_valid(result)
        stack._remember(stack._SLABS, (result, (Shape("slab", 200.0),), True, 1000.0, 1200.0, 200.0, 6))
        original = Shape("Body", 1000.0)
        feature = type("F", (), {"Name": "Pull", "Shape": result})()
        source = type("S", (), {"Name": "Body", "Placement": Placement()})()
        staged = type("D", (), {"getObject": lambda self, n: {"Pull": feature, "Body": source}.get(n)})()
        command = type("C", (), {"params": {"base": "Body"}, "command_id": "DIRECT.PULL.PLANAR"})()
        made = type("R", (), {"created": [type("Ref", (), {"identifier": "Pull"})()], "artifacts": []})()
        artifacts = preview._pull_difference_artifacts(staged, made, command, {"Body": original}, None,
                                                       ("modify", None))
        self.assertEqual(artifacts[1:], [("added", "Pull", 200.0)])
        unchanged = artifacts[0].payload                        # the body itself: nothing tessellated
        self.assertEqual((unchanged["role"], unchanged["object"], unchanged["volume"], unchanged["unchanged"],
                          unchanged["inventor"]), ("original", "Body", 1000.0, True, ""))
        self.assertEqual(self.boolean_calls, [])
        self.assertEqual(result.calls, [])                      # no isValid of the validated result (BUG-2403)

    def _no_record(self, faces):
        result = Shape("Result", 1150.0)
        stack.mark_valid(result)
        stack.seed_volume(result, 1150.0)
        original = Shape("Body", 1000.0, faces=faces)
        feature = type("F", (), {"Name": "Pull", "Shape": result})()
        source = type("S", (), {"Name": "Body", "Placement": Placement()})()
        staged = type("D", (), {"getObject": lambda self, n: {"Pull": feature, "Body": source}.get(n)})()
        command = type("C", (), {"params": {"base": "Body"}, "command_id": "DIRECT.PULL.PLANAR"})()
        made = type("R", (), {"created": [type("Ref", (), {"identifier": "Pull"})()], "artifacts": []})()
        return preview._pull_difference_artifacts(staged, made, command, {"Body": original}, None, ("modify", None))

    def test_a_large_body_with_no_slab_record_shows_the_result_whole_without_a_boolean(self):
        artifacts = self._no_record(preview.SPLIT_MAX_FACES + 1)     # the pavilion: 2172 faces
        self.assertEqual(artifacts, [(None, "Pull", 1150.0)])       # uncoloured exact result, its known volume
        self.assertEqual(self.boolean_calls, [])

    def test_the_tool_colours_the_add_over_a_result_shown_whole(self):
        saved = preview.ghost_pieces
        preview.ghost_pieces = lambda doc, command_id, params: [("added", Shape("tool", 50.0)), ("moved", Shape("x", 1.0))]
        try:
            artifacts = self._no_record(preview.SPLIT_MAX_FACES + 1)
        finally:
            preview.ghost_pieces = saved
        self.assertEqual(artifacts, [(None, "Pull", 1150.0), ("added", "Pull", 50.0)])
        self.assertEqual(self.boolean_calls, [])

    def test_a_small_body_with_no_slab_record_is_still_split(self):
        artifacts = self._no_record(6)
        self.assertEqual(artifacts[1:], [("added", "Pull", 150.0)])  # one Boolean: the result minus the body
        self.assertEqual(self.boolean_calls, [])                    # not the three-way split


class OneBooleanTests(unittest.TestCase):
    """The Pull paths with no slab record: one Boolean of the body with the result, not three."""

    def test_a_pure_add_is_one_cut_and_keeps_the_body(self):
        original, after = Shape("Body", 1000.0), Shape("Result", 1150.0)
        got = preview._one_boolean_pieces("Body", "Pull", original, after)
        self.assertEqual(after.calls, [("cut", "Body")])
        self.assertIs(got[0][2], original)
        self.assertEqual((got[1][0], got[1][3], got[1][4]), ("added", 150.0, True))

    def test_a_pure_removal_keeps_the_result(self):
        original, after = Shape("Body", 1000.0), Shape("Result", 850.0)
        got = preview._one_boolean_pieces("Body", "Pull", original, after)
        self.assertEqual(original.calls, [("cut", "Result")])
        self.assertEqual([(r, n, s.name, v) for r, n, s, v, _ in got],
                         [("original", "Body", "Result", 850.0), ("removed", "Body", "Body.cut(Result)", 150.0)])

    def test_a_mixed_change_falls_back_to_the_three_way_split(self):
        original, after = Shape("Body", 1000.0), Shape("Result", 1100.0)   # the cut finds 150, not 100
        self.assertIsNone(preview._one_boolean_pieces("Body", "Pull", original, after))

    def test_the_kept_volume_is_the_edits_measure_within_its_tolerance(self):
        # slot_wall -20 mm on the pavilion (2A g-bug2403-2460/pv_pav.log): the edit measured the raw Boolean,
        # 886292039912.89 mm3; the delivered result after removeSplitter measures 886292035567.91 -- two equal
        # solids with different faces, 4.9e-9 apart. `_slab_pieces` tolerates 1e-8 of the body.
        before, after_raw, after_final = 886296035567.91, 886292039912.89, 886292035567.91
        self.assertLess(abs(after_raw - after_final) / after_final, 1e-8)
        slab = Shape("slab", before - after_raw)
        got = preview._slab_pieces(((slab,), False, before, after_raw, before - after_raw, 6), None, "Body", "Pull",
                                   Shape("Body", before), Shape("Result", after_final))
        self.assertEqual(got[0][3], after_raw)                  # the payload carries the edit's own measure


class GhostTests(unittest.TestCase):
    """Stage 1 refusals with fakes; every kind's shape is checked on real geometry in test_ghost_kinds_native."""

    class Face:
        def __init__(self, surface="Plane"):
            self.Surface = type(surface, (), {})()
            self.swept = None

        def copy(self):
            return self

        def transformShape(self, matrix):
            self.matrix = matrix

        def extrude(self, vector):
            self.swept = vector
            return ("prism", vector)

    def setUp(self):
        self.faces = {"Face3": self.Face(), "Face4": self.Face("Cylinder")}
        shape = type("S", (), {"getElement": lambda _s, name: self.faces[name]})()
        self.obj = type("O", (), {"Shape": shape, "Placement": Placement()})()
        self.doc = type("D", (), {"getObject": lambda _s, name: self.obj if name == "Body" else None})()
        self.saved = (preview.global_placement, stack.outward_normal)
        preview.global_placement = lambda obj: Placement()
        stack.outward_normal = lambda face: 2.0                 # stands for the unit normal

    def tearDown(self):
        preview.global_placement, stack.outward_normal = self.saved

    def test_no_ghost_where_no_cheap_shape_stands_for_the_edit(self):
        pull = {"base": "Body", "faces": [3], "distance": Quantity(5.0, "mm")}
        self.assertEqual(preview.ghost_pieces(self.doc, "DIRECT.PULL.SWEEP", pull), [])     # no builder
        self.assertEqual(preview.ghost_pieces(self.doc, "DIRECT.PULL.PLANAR", dict(pull, faces=[4])), [])
        self.assertEqual(preview.ghost_pieces(self.doc, "DIRECT.PULL.PLANAR", dict(pull, faces=None, seed=3)), [])
        self.assertEqual(preview.ghost_pieces(self.doc, "DIRECT.PULL.PLANAR", dict(pull, distance=Quantity(0.0, "mm"))), [])
        self.assertEqual(preview.ghost_pieces(self.doc, "DIRECT.PULL.PLANAR", dict(pull, distance=5.0)), [])


class Shift:
    """A translation along x: the placement algebra `pull_slabs` uses."""

    def __init__(self, x):
        self.x = x

    def multiply(self, other):
        return Shift(self.x + other.x)

    def inverse(self):
        return Shift(-self.x)

    def isIdentity(self):  # noqa: N802 - FoamCAD API
        return self.x == 0.0

    def toMatrix(self):  # noqa: N802 - FoamCAD API
        return ("T", self.x)


class Placement:
    def multiply(self, other):
        return self

    def inverse(self):
        return self

    def toMatrix(self):
        return "I"


if __name__ == "__main__":
    unittest.main()
