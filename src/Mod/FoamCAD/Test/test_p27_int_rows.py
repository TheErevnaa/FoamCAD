# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 INT: semantic conflicts between fix lanes that merged without a textual conflict."""

import unittest
from types import SimpleNamespace
from unittest import mock

from foamcad.cad import scale_feature, surface_deform


class _Matrix:
    def __init__(self, tag="S"):
        self.tag, self.A11, self.A22, self.A33 = tag, 1.0, 1.0, 1.0

    def multiply(self, other):
        return _Matrix(f"{self.tag}*{other.tag}")

    def inverse(self):
        return _Matrix(f"{self.tag}^-1")


class TestScaleAboutFrameKeepsPlanes(unittest.TestCase):
    """Lane A BUG-3729 x lane D5 BUG-3723/D18: a per-axis scale about a coordinate system skipped the plane
    restore, so a box's flat faces came out as B-splines, with no warning (the warning names curved faces only)."""

    def _run(self, frame):
        transformed = object()
        restored = object()
        shape = SimpleNamespace(copy=lambda: SimpleNamespace(transformGeometry=lambda m: transformed))
        app = SimpleNamespace(Matrix=_Matrix)
        seen = []

        def keep(result, tol):
            seen.append((result, tol))
            return restored, 1

        with mock.patch.object(scale_feature, "_foamcad", return_value=app), \
                mock.patch.object(surface_deform, "_keep_planes", side_effect=keep):
            out, exact = scale_feature._scaled(shape, (2.0, 1.0, 1.0), SimpleNamespace(x=0, y=0, z=0), frame)
        return out, exact, seen, transformed, restored

    def test_coordinate_system_scale_restores_planes(self):
        frame = SimpleNamespace(toMatrix=lambda: _Matrix("F"))
        out, exact, seen, transformed, restored = self._run(frame)
        self.assertFalse(exact)
        self.assertEqual(seen, [(transformed, 1e-5)])
        self.assertIs(out, restored)

    def test_world_axes_scale_still_restores_planes(self):
        out, exact, seen, transformed, restored = self._run(None)
        self.assertEqual(seen, [(transformed, 1e-5)])
        self.assertIs(out, restored)


if __name__ == "__main__":
    unittest.main()
