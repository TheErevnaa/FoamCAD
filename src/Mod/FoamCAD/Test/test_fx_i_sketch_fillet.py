# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5206: a sketch fillet too small to be seen is refused, by the facade op and by the panel's box."""

import types
import unittest
from unittest import mock

from _module_stubs import patch_modules
from foamcad.cad import sketch_operations as ops


class SmallRadius(unittest.TestCase):
    def test_facade_refuses_before_touching_the_sketch(self):
        sketch = mock.Mock(GeometryCount=2)
        ctx = mock.Mock()
        ctx.command.params = {"radius": {}, "corners": [[0, 1]]}
        with patch_modules({"Sketcher": types.ModuleType("Sketcher")}), \
                mock.patch.object(ops, "_foamcad"), mock.patch.object(ops, "_sketch", return_value=sketch), \
                mock.patch.object(ops, "_require"), mock.patch.object(ops, "to_mm", return_value=0.0001):
            with self.assertRaisesRegex(ops.GeometryError, "too small to make a fillet"):
                ops.sketch_fillet(ctx)
        sketch.addConstraint.assert_not_called()

    def test_panel_and_facade_share_the_floor(self):
        with patch_modules({"FoamApp": mock.Mock(), "FoamGui": mock.Mock()}):
            from Gui import sketch_fillet
        self.assertEqual(sketch_fillet.RADIUS_MIN, ops.MIN_FILLET_RADIUS)


if __name__ == "__main__":
    unittest.main()
