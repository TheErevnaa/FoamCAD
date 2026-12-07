"""BUG-3754, BUG-3823: the inventory's bounding box is the real extent, not the display mesh's or the spline control
polygon's, whichever the shape happened to have."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.query import read_models  # noqa: E402


def box(low, high):
    return NS(XMin=0.0, YMin=0.0, ZMin=low, XMax=1.0, YMax=1.0, ZMax=high)


class Shape:
    ShapeType, Solids, Shells, Faces, Edges, Vertexes, Area = "Face", (), (), (), (), (), 1.0
    CenterOfMass = None

    def __init__(self, loose):
        self.BoundBox = loose


class Tight(Shape):
    def optimalBoundingBox(self, mesh, tolerance):  # noqa: N802 - Part API
        assert not mesh and not tolerance
        return box(-180.0, 202.0)


class InventoryBox(unittest.TestCase):
    def test_the_box_does_not_depend_on_the_mesh(self):
        boxes = [read_models.shape_summary(Tight(loose))["bounding_box"]
                 for loose in (box(-180.0, 203.0), box(-1170.0, 1255.0))]
        self.assertEqual(boxes[0], boxes[1])
        self.assertEqual((boxes[0]["z_min"], boxes[0]["z_max"]), (-180.0, 202.0))

    def test_a_build_without_the_tight_box_keeps_the_loose_one(self):
        self.assertEqual(read_models.shape_summary(Shape(box(-5.0, 5.0)))["bounding_box"]["z_length"], 10.0)


if __name__ == "__main__":
    unittest.main()
