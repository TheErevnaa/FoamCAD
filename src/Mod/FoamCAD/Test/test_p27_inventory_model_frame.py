# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3939: the inventory reports a feature inside a Body (a Hole) where the model shows it, not in the Body's own
frame (bbox 0..40 for a body at y 95..135). Plain CPython with stand-ins for placements and shapes."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.query import read_models as R  # noqa: E402


class _Placement:
    def __init__(self, y):
        self.y = y

    def multiply(self, other):
        return _Placement(self.y + other.y)


class _Shape:
    def __init__(self, y):
        self.Placement = _Placement(y)

    def copy(self):
        return _Shape(self.Placement.y)


class InventoryModelFrame(unittest.TestCase):
    def test_feature_in_a_body_is_moved_by_the_body(self):
        body = types.SimpleNamespace(getGlobalPlacement=lambda: _Placement(95.0))
        hole = types.SimpleNamespace(getParentGeoFeatureGroup=lambda: body)
        local = _Shape(0.0)
        placed = R._in_model_frame(hole, local)
        self.assertEqual(placed.Placement.y, 95.0)
        self.assertEqual(local.Placement.y, 0.0)   # the document's own shape is untouched

    def test_top_level_object_as_read(self):
        shape = _Shape(5.0)
        self.assertIs(R._in_model_frame(types.SimpleNamespace(getParentGeoFeatureGroup=lambda: None), shape), shape)
        self.assertIs(R._in_model_frame(object(), shape), shape)

    def test_inventory_uses_it(self):
        with open(R.__file__, encoding="utf-8") as handle:
            source = handle.read()
        body = source[source.index("    def document_inventory(self)"):source.index("    def _volume(shape")]
        self.assertIn("framed = _in_model_frame(obj, shape)", body)  # BUG-4288: the framed shape is also kept
        self.assertIn("self._shape_summary(framed)", body)


if __name__ == "__main__":
    unittest.main()
