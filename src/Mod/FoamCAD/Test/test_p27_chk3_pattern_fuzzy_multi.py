# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 CHK3: pattern copies the copy-at-a-time fuse cannot join get one fuzzy fuse of them all (BUG-4005).

bug2506_pattern_axis_on_face_native_check on 1c0a7f836c: since D47 the YZ circles' seams of the loft lie at world +Y,
and CAD.PATTERN.CIRCULAR (count 5 and 6 about Z, the axis on the loft's flat end face) rolled back: the one-shot
fuse left the copies apart and the 1e-3 mm copy-at-a-time fuse gave no solid (count 5) or an invalid one (count 6).
A headless probe on that build: one fuse of all the copies with the same fuzzy value is one valid solid of
866351 mm3 (expected 866364) and 1024946 mm3. Plain stand-ins; runs without FoamCAD.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import pattern_ext  # noqa: E402


class _Solid:
    def __init__(self, volume):
        self.Volume = volume


class _Shape:
    def __init__(self, volume, solids=1, valid=True):
        self._valid = valid
        self.Solids = [_Solid(volume / solids) for _ in range(solids)] if solids else []
        self.multi = self.seq = self.all_at_once = None
        self.calls = []

    def isNull(self):
        return False

    def isValid(self):
        return self._valid

    def multiFuse(self, others):
        return self.multi

    def removeSplitter(self):
        return self

    def fuse(self, other, tolerance=0.0):
        self.calls.append(("all" if isinstance(other, list) else "one", tolerance))
        return self.all_at_once if isinstance(other, list) else self.seq


class TestFuzzyFuseOfAllCopies(unittest.TestCase):
    def _copies(self, seq):
        first = _Shape(100.0)
        first.multi = _Shape(300.0, solids=4)  # one-shot: copies left apart (one solid more than the copies)
        first.seq = seq
        if seq is not None:
            seq.seq = seq
        return first, [first, _Shape(100.0), _Shape(100.0)]

    def test_no_solid_from_the_copy_at_a_time_fuse_tries_one_fuzzy_fuse_of_all(self):
        first, parts = self._copies(_Shape(0.0, solids=0))  # count 5: no solid at all
        union = _Shape(270.0)
        first.all_at_once = union
        self.assertIs(pattern_ext.fuse_copies(parts), union)
        self.assertIn(("all", pattern_ext.FUSE_FUZZY_MM), first.calls)

    def test_an_invalid_copy_at_a_time_result_tries_one_fuzzy_fuse_of_all(self):
        first, parts = self._copies(_Shape(270.0, valid=False))  # count 6: one solid, invalid
        union = _Shape(270.0)
        first.all_at_once = union
        self.assertIs(pattern_ext.fuse_copies(parts), union)

    def test_still_refused_in_plain_words_when_that_fails_too(self):
        first, parts = self._copies(_Shape(0.0, solids=0))
        first.all_at_once = _Shape(50.0)  # smaller than one copy
        with self.assertRaises(pattern_ext.PatternExtError) as caught:
            pattern_ext.fuse_copies(parts)
        self.assertIn("flat face of the base holds the pattern axis", str(caught.exception))

    def test_a_good_copy_at_a_time_fuse_is_kept_without_the_extra_fuse(self):
        good = _Shape(270.0)
        first, parts = self._copies(good)
        self.assertIs(pattern_ext.fuse_copies(parts), good)
        self.assertNotIn("all", [kind for kind, _ in first.calls + good.calls])


if __name__ == "__main__":
    unittest.main()
