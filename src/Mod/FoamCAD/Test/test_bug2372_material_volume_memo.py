# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2372 (lane J): `direct.stack.material_volume` reads a Volume already in `cad.shape_memo`.

The worker seeds the host's operand volume (and the repair remembers the repaired body's) in `shape_memo`; the
Pull's inverted-operand check measured it again through `material_volume` (2.1 s on the pavilion per commit).
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import shape_memo  # noqa: E402
from foamcad.direct import stack  # noqa: E402


class _Shape:
    """A Part.Shape stand-in: one TShape identity; counts Volume reads."""

    def __init__(self, volume):
        self._volume = volume
        self.reads = 0

    @property
    def Volume(self):  # noqa: N802 - Part API name
        self.reads += 1
        return self._volume

    def isEqual(self, other):  # noqa: N802
        return other is self

    def isPartner(self, other):  # noqa: N802
        return other is self


class MaterialVolumeMemo(unittest.TestCase):
    def setUp(self):
        shape_memo.clear()
        del stack._VOLUMES[:]

    def test_remembered_volume_is_not_measured_again(self):
        shape = _Shape(-12.5)
        shape_memo.remember_volume(shape, -12.5)
        self.assertEqual(stack.material_volume(shape), 12.5)
        self.assertEqual(shape.reads, 0)

    def test_unknown_shape_is_measured_once_and_remembered(self):
        shape = _Shape(7.0)
        self.assertEqual(stack.material_volume(shape), 7.0)
        self.assertEqual(stack.material_volume(shape), 7.0)
        self.assertEqual(shape.reads, 1)
        self.assertEqual(shape_memo.recall_volume(shape), 7.0)


if __name__ == "__main__":
    unittest.main()
