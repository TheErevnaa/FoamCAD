# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3756: the Scale preview of the 2336-face pavilion took 100 s: BRepCheck of the scaled body (20-40 s) ran in
`check_solid` and again in the commit rule. A uniform-scale preview is drawn unchecked; a commit checks once and the
commit rule reads that verdict (`stack.mark_valid`). Plain CPython.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.cad import feature_common, thicken_finish  # noqa: E402


class Solid:
    def __init__(self, valid=True):
        self.valid, self.checks = valid, 0
        self.Solids, self.Volume = [object()], 1.0

    def isNull(self):
        return False

    def isValid(self):
        self.checks += 1
        return self.valid


class CheckSolid(unittest.TestCase):
    def test_validate_false_skips_brepcheck_only(self):
        shape = Solid(valid=False)
        self.assertIs(feature_common.check_solid("CAD.SCALE", shape, validate=False), shape)
        self.assertEqual(shape.checks, 0)

    def test_the_default_still_refuses_an_invalid_result(self):
        shape = Solid(valid=False)
        with self.assertRaises(Exception):
            feature_common.check_solid("CAD.SCALE", shape)
        self.assertEqual(shape.checks, 1)


class Previewing(unittest.TestCase):
    def test_the_flag_follows_the_preview_context(self):
        self.assertFalse(thicken_finish.previewing())
        with thicken_finish.preview():
            self.assertTrue(thicken_finish.previewing())
        self.assertFalse(thicken_finish.previewing())


class ScaleSource(unittest.TestCase):
    def test_scale_checks_a_commit_once_and_skips_a_uniform_preview(self):
        source = (ROOT / "foamcad" / "cad" / "scale_feature.py").read_text(encoding="utf-8")
        body = source[source.index("def scale(ctx"):source.index("def tight_box(")]
        self.assertIn("validate = not (exact and previewing())", body)
        self.assertIn("validate=validate)", body)
        self.assertIn("mark_valid(result)", body)  # the commit rule (`_checked_valid`) then finds it validated


if __name__ == "__main__":
    unittest.main()
