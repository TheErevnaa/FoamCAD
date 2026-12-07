"""BUG-3711: an imported IFC storey is a tree folder; the inventory gives it no shape of its own, so it is not a
second top-level solid beside the element it files. Geometry queries on a folder still read its compound."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.query import read_models  # noqa: E402


def obj(type_id):
    shape = NS(isNull=lambda: False)
    return NS(Shape=shape, isDerivedFrom=lambda kind: kind == type_id)


class InventoryFolders(unittest.TestCase):
    def test_a_storey_folder_has_no_shape_of_its_own(self):
        self.assertIsNone(read_models._own_shape(obj("App::DocumentObjectGroup")))

    def test_a_body_keeps_its_shape(self):
        body = obj("Part::Feature")
        self.assertIs(read_models._own_shape(body), body.Shape)

    def test_geometry_queries_still_read_a_folder(self):
        folder = obj("App::DocumentObjectGroup")
        self.assertIs(read_models._shape(folder), folder.Shape)


if __name__ == "__main__":
    unittest.main()
