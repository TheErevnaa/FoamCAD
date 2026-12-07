# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 NS3, BUG-3866: a Pull on a sketch surface region follows the resized sketch.

M11 flange: the sketch 120x80 was resized to 140x90; the sketch surface followed, but the PullResult found no face
matching the 120x80 region's signature, kept its old shape and went invalid, and nothing downstream followed.
The region the edited loop bounds at the same place is now followed, as for a Pull on an imprint (TI-C-003);
an imprint (a solid source) or a source with no sketch is left to the refusal (plain CPython; fails on 9c2efcde80).
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.direct import pull_result, stack  # noqa: E402


def _surface(solids=()):
    faces = [object()]
    sketch = types.SimpleNamespace(Name="Sketch")
    return types.SimpleNamespace(Name="Sketch_Surface", SourceSketch=sketch,
                                 Shape=types.SimpleNamespace(Faces=faces, Solids=list(solids))), sketch, faces


class PullSketchRegion(unittest.TestCase):
    def test_the_region_the_resized_loop_bounds_is_followed(self):
        source, sketch, faces = _surface()
        with mock.patch.object(stack, "_relink_sketch_regions", return_value=[1]) as relink:
            self.assertEqual(pull_result._sketch_regions(source, ["Face1"], ["sig"]), [faces[0]])
        self.assertIs(relink.call_args.kwargs["sketch"], sketch)

    def test_a_region_that_cannot_be_followed_keeps_the_refusal(self):
        source, _sketch, _faces = _surface()
        with mock.patch.object(stack, "_relink_sketch_regions", return_value=None):
            self.assertIsNone(pull_result._sketch_regions(source, ["Face1"], ["sig"]))

    def test_an_imprint_or_no_sketch_is_not_followed_here(self):
        source, _sketch, _faces = _surface(solids=[object()])
        self.assertIsNone(pull_result._sketch_regions(source, ["Face1"], ["sig"]))
        source, _sketch, _faces = _surface()
        source.SourceSketch = None
        self.assertIsNone(pull_result._sketch_regions(source, ["Face1"], ["sig"]))


if __name__ == "__main__":
    unittest.main()
