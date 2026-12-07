# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 1EH: `geometry_signature` reuses a Volume already measured on the very same shape.

`direct.stack.material_volume` measures the Pull result's Volume; `cad.handlers._record` measured it again
(1.95 s on the pavilion). `cad.shape_memo.remember_volume` / `recall_volume` match only an equal shape
(same TShape, location and orientation), so the signature is the one a fresh measurement gives.
"""
from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import shape_memo  # noqa: E402
from foamcad.revision.model import geometry_signature  # noqa: E402


class _Shape:
    """A Part.Shape stand-in: TShape identity, location and orientation; counts Volume reads. *frame* is the
    Volume of the same TShape at the identity placement (OCCT integrates a located shape in world coordinates, so
    the two differ in the last digits); a frame copy's reads count as reads of the shape it was made from."""

    def __init__(self, tshape, volume, base=(0.0, 0.0, 0.0), orientation="Forward", frame=None, origin=None):
        self.tshape, self._volume, self.base, self.orientation = tshape, volume, base, orientation
        self.frame = volume if frame is None else frame
        self.origin = origin
        self.volume_reads = 0
        vec = type("V", (), {"x": base[0], "y": base[1], "z": base[2]})()
        rot = type("R", (), {"Q": (0.0, 0.0, 0.0, 1.0)})()
        self.Placement = type("P", (), {"Base": vec, "Rotation": rot})()
        self.BoundBox = type("B", (), dict(XMin=base[0], YMin=base[1], ZMin=base[2],
                                           XMax=base[0] + 1, YMax=base[1] + 2, ZMax=base[2] + 3))()
        self.Solids = [object()]

    @property
    def Volume(self):
        self.volume_reads += 1
        if self.origin is not None:
            self.origin.volume_reads += 1
        return self._volume

    def isNull(self):
        return False

    def isPartner(self, other):
        return self.tshape is other.tshape

    def isEqual(self, other):
        return self.tshape is other.tshape and self.base == other.base and self.orientation == other.orientation


def _fake_part():
    """``Part.Shape(shape)``: a new reference to the same TShape (its Placement is then set to the identity)."""
    module = types.ModuleType("Part")
    module.Shape = lambda shape: _Shape(shape.tshape, shape.frame, orientation=shape.orientation, origin=shape)
    return module


def _use_fake_part(case):
    patcher = patch_modules({"Part": _fake_part()})
    patcher.start()
    case.addCleanup(patcher.stop)


class _Body:
    def __init__(self, shape):
        self.Shape = shape
        self.Document = type("D", (), {"Name": "D"})()


class SignatureVolumeMemo(unittest.TestCase):
    def setUp(self):
        _use_fake_part(self)
        shape_memo.clear()
        self.addCleanup(shape_memo.clear)

    def test_hit_and_miss_give_the_same_signature(self):
        tshape = object()
        missed = geometry_signature(_Body(_Shape(tshape, 1234.5678901234)))
        measured_by_the_edit = _Shape(tshape, 1234.5678901234)
        shape_memo.remember_volume(measured_by_the_edit, measured_by_the_edit.Volume)
        committed = _Shape(tshape, 1234.5678901234)  # obj.Shape: a new wrapper of the same shape
        hit = geometry_signature(_Body(committed))
        self.assertEqual(hit, missed)
        self.assertEqual(committed.volume_reads, 0, "the committed shape's Volume is not measured again")

    def test_a_signed_volume_stays_signed(self):
        tshape = object()
        shape_memo.remember_volume(_Shape(tshape, -42.0), -42.0)
        self.assertEqual(geometry_signature(_Body(_Shape(tshape, -42.0)))["volume"], -42.0)

    def test_another_shape_never_gets_this_volume(self):
        tshape = object()
        shape_memo.remember_volume(_Shape(tshape, 10.0, base=(1.0, 0.0, 0.0)), 10.0)  # measured where it was placed
        cases = {
            "another TShape": _Shape(object(), 20.0),
            "an edited shape (new TShape)": _Shape(object(), 11.0),
            "the same TShape moved": _Shape(tshape, 10.000001, base=(5.0, 0.0, 0.0)),
            "the same TShape reversed": _Shape(tshape, -10.0, orientation="Reversed"),
        }
        for label, shape in cases.items():
            with self.subTest(label):
                signature = geometry_signature(_Body(shape))
                self.assertEqual(shape.volume_reads, 1, "measured")
                self.assertEqual(signature["volume"], round(shape._volume, 6) + 0.0)

    def test_bounded_and_cleared(self):
        for _ in range(shape_memo.VOLUME_LIMIT + 5):
            shape = _Shape(object(), 1.0)
            shape_memo.remember_volume(shape, 1.0)
        self.assertLessEqual(len(shape_memo._VOLUMES), shape_memo.VOLUME_LIMIT)
        self.assertEqual(shape_memo.recall_volume(shape), 1.0)
        shape_memo.remember_volume(shape, 2.0)  # a new measurement of the same shape replaces the old one
        self.assertEqual([v for s, v in shape_memo._VOLUMES if s is shape], [2.0])
        shape_memo.clear()
        self.assertIsNone(shape_memo.recall_volume(shape))


class _Target:
    def __init__(self, shape):
        self.Shape = shape
        self.Document = type("D", (), {"Name": "D"})()


class RigidMoveCarriesVolume(unittest.TestCase):
    """BUG-2349: CAD.ASSEMBLY.PLACE (Move body) keeps the body's volume from its inventory row instead of
    integrating it again (1.8 s on a cold worker replica of the pavilion)."""

    def setUp(self):
        from foamcad.cad.features import _carry_volume
        self.carry = _carry_volume
        _use_fake_part(self)
        shape_memo.clear()
        self.addCleanup(shape_memo.clear)

    def row(self, shape, volume):
        bb = shape.BoundBox
        return {"bbox": [bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax], "volume": volume}

    def test_a_moved_body_keeps_its_row_volume_unmeasured(self):
        tshape = object()
        before = _Shape(tshape, 1234.5678901234)
        moved = _Shape(tshape, 1234.5678912, base=(5.0, 0.0, 0.0))  # the integral differs in the last digits
        self.carry(before, _Target(moved), self.row(before, 1234.56789))
        signature = geometry_signature(_Body(moved))
        self.assertEqual(moved.volume_reads, 0)
        self.assertEqual(signature["volume"], 1234.56789)

    def test_no_carry_unless_the_row_describes_this_shape(self):
        from foamcad.cad.handlers import RIGID
        tshape = object()
        before = _Shape(tshape, 10.0)
        cases = {
            "a new TShape (the move rebuilt it)": (before, _Shape(object(), 11.0), self.row(before, 10.0)),
            "a row of an older shape (another box)": (before, _Shape(tshape, 10.0, base=(1.0, 0.0, 0.0)),
                                                      dict(self.row(before, 9.0), bbox=[0, 0, 0, 9, 9, 9])),
            "no row": (before, _Shape(tshape, 10.0, base=(2.0, 0.0, 0.0)), None),
            "a row without a volume": (before, _Shape(tshape, 10.0, base=(3.0, 0.0, 0.0)),
                                       {"bbox": self.row(before, 0)["bbox"]}),
            "an App::Part": (RIGID, _Shape(tshape, 10.0, base=(4.0, 0.0, 0.0)), self.row(before, 10.0)),
        }
        for label, (old, new, prior) in cases.items():
            with self.subTest(label):
                shape_memo.clear()
                self.carry(old, _Target(new), prior)
                signature = geometry_signature(_Body(new))
                self.assertEqual(new.volume_reads, 1, "measured")
                self.assertEqual(signature["volume"], round(new._volume, 6) + 0.0)


class MovedBodySignsLikeAFreshMeasurement(unittest.TestCase):
    """BUG-2374: OCCT integrates a located shape in world coordinates, so one body's Volume differs in the last
    digits from one placement to the next (pavilion: .4631 against .4622 at 6 decimals). The BUG-672 move memo
    gave the moved body the volume measured at the old placement, so the inventory signature after a
    placement-only move was not the one a fresh measurement gives. The signature volume is now the body's volume
    in its own frame, which no placement changes."""

    TSHAPE = object()
    FRAME = 646435.2094627

    def setUp(self):
        _use_fake_part(self)
        shape_memo.clear()
        self.addCleanup(shape_memo.clear)
        patcher = mock.patch.object(shape_memo, "MIN_COST_S", 0.0)  # every measurement counts as slow
        patcher.start()
        self.addCleanup(patcher.stop)

    def placed(self, x, volume):
        return _Shape(self.TSHAPE, volume, base=(x, 0.0, 0.0), frame=self.FRAME)

    def fresh(self, shape):
        saved = (list(shape_memo._ENTRIES), list(shape_memo._VOLUMES))
        shape_memo.clear()
        try:
            return geometry_signature(_Body(shape))
        finally:
            shape_memo._ENTRIES[:], shape_memo._VOLUMES[:] = saved

    def test_a_recalled_move_signs_like_a_fresh_measurement(self):
        geometry_signature(_Body(self.placed(10.0, 646435.2094622)))  # the move memo keeps this measurement
        moved = self.placed(5000.0, 646435.2094631)
        hits = shape_memo.stats["hits"]
        recalled = geometry_signature(_Body(moved))
        self.assertEqual(shape_memo.stats["hits"], hits + 1, "answered by the move memo")
        self.assertEqual(recalled, self.fresh(self.placed(5000.0, 646435.2094631)))
        self.assertEqual(moved.volume_reads, 0, "the move is still not measured again (BUG-672)")

    def test_a_move_from_the_identity_placement_reuses_its_volume(self):
        at_origin = self.placed(0.0, self.FRAME)
        shape_memo.remember_volume(at_origin, at_origin.Volume)  # direct.stack measured the edit's result
        moved = self.placed(-73541.77, 646435.2094631)
        signature = geometry_signature(_Body(moved))
        self.assertEqual(signature, self.fresh(self.placed(-73541.77, 646435.2094631)))
        self.assertEqual(moved.volume_reads, 0, "an identity-placement volume is the frame volume")

    def test_a_volume_measured_at_another_placement_is_not_carried(self):
        placed = self.placed(10.0, 646435.2094622)
        shape_memo.remember(_Body(placed).Document, placed, [10, 0, 0, 11, 2, 3], 646435.2094622)  # a worker's
        moved = self.placed(5000.0, 646435.2094631)
        self.assertEqual(geometry_signature(_Body(moved)), self.fresh(self.placed(5000.0, 646435.2094631)))

    def test_an_attested_volume_at_another_placement_is_not_the_signature(self):
        placed = self.placed(10.0, 646435.2094622)
        attested = {"bbox": [10, 0, 0, 11, 2, 3], "volume": 646435.2094622}
        self.assertEqual(geometry_signature(_Body(placed), attested),
                         self.fresh(self.placed(10.0, 646435.2094622)))

    def test_an_attested_own_frame_volume_is_the_signature_at_any_placement(self):
        # round 13: the worker measures a placed result in its own frame (`frame_volume`); the owner signs it
        # without integrating the pavilion again, and it is what a fresh measurement gives
        placed = self.placed(10.0, 646435.2094622)
        attested = {"bbox": [10, 0, 0, 11, 2, 3], "volume": self.FRAME, "frame_volume": True}
        self.assertEqual(geometry_signature(_Body(placed), attested), self.fresh(self.placed(10.0, 646435.2094622)))
        self.assertEqual(placed.volume_reads, 0, "not measured on the owner")


if __name__ == "__main__":
    unittest.main()
