# SPDX-License-Identifier: LGPL-2.1-or-later
"""D50 (owner 2026-11-24; BUG-3663): before the Pull material guard refuses, the change is measured exactly
from the two differences of the bodies (plain CPython).

Propeller tip (Pusher_Drone Face7, +10 mm, probe ns4_3663c): slab 19.472 mm3, the whole-body readings differ by
39 mm3, so the slab bound refused a valid pull. The door jamb (the fuse returned the slab alone) stays refused.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "Part": types.ModuleType("Part")})
with _STUBS:
    from foamcad.direct import stack  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

BODY = 160000.0
SLAB = 19.472


class _Body:
    """A body whose `cut` returns pieces of known volume: ``added`` = self - other, keyed by the other's name."""

    def __init__(self, name, volume, faces, cuts):
        self.name, self.Volume, self.cuts = name, volume, cuts
        self.Faces = [types.SimpleNamespace(Area=1.0)] * faces

    def cut(self, other):
        return types.SimpleNamespace(Volume=self.cuts[other.name])


class ExactChangeTest(unittest.TestCase):
    def check(self, before, result, adaptive):
        face = types.SimpleNamespace(Area=SLAB / 10.0)
        slab = types.SimpleNamespace(Volume=SLAB)
        with mock.patch.object(stack, "adaptive_volume", side_effect=lambda s: adaptive.get(getattr(s, "name", None))):
            return stack.check_pull_shapes(before, result, before.Volume, result.Volume, [face], 10.0,
                                           tools=[slab])

    def test_noisy_thin_body_pull_commits_on_the_exact_change(self):
        before = _Body("before", BODY, 12, {"after": 0.0})
        after = _Body("after", BODY + 39.13, 13, {"before": SLAB})
        got = self.check(before, after, {"before": BODY, "after": BODY + 39.13})
        self.assertEqual(got, (BODY, BODY + SLAB))

    def test_slab_alone_is_still_refused(self):
        before = _Body("before", BODY, 12, {"after": BODY})
        slab_only = _Body("after", SLAB, 6, {"before": SLAB})
        with self.assertRaises(stack.DirectEditError):
            self.check(before, slab_only, {"before": BODY, "after": SLAB})

    def test_exact_change_past_the_slab_is_still_refused(self):
        # the exact differences say the pull added twice the slab: a wrong body, refused as before
        before = _Body("before", BODY, 12, {"after": 0.0})
        after = _Body("after", BODY + 39.13, 13, {"before": 2.0 * SLAB})
        with self.assertRaises(stack.DirectEditError) as caught:
            self.check(before, after, {"before": BODY, "after": BODY + 39.13})
        self.assertIn("the pulled slab holds only", str(caught.exception))

    def test_uncuttable_bodies_keep_the_refusal(self):
        before = _Body("before", BODY, 12, {})
        after = _Body("after", BODY + 39.13, 13, {})
        with self.assertRaises(stack.DirectEditError):
            self.check(before, after, {"before": BODY, "after": BODY + 39.13})


if __name__ == "__main__":
    unittest.main()
