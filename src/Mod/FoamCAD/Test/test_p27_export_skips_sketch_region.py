# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3797: a default export (no objects named) leaves a sketch's derived region face out when the model has a
solid; it wrote Sketch004_Surface and Sketch005_Surface beside the part as loose open shells. Plain CPython."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import foamcad.cad  # noqa: E402,F401 - the import order the app uses
from foamcad.publish import handlers as H  # noqa: E402


class SketchDerivedFeature:  # the proxy class name foamcad.cad.sketch_surface gives the region face
    pass


def _obj(name, solids, region=False):
    shape = types.SimpleNamespace(isNull=lambda: False, Faces=[1], countElement=lambda _kind: 1, Solids=[1] * solids)
    obj = types.SimpleNamespace(Name=name, Shape=shape, InList=[], TypeId="Part::FeaturePython",
                                isDerivedFrom=lambda _kind: False)
    if region:
        obj.Proxy, obj.SourceSketch = SketchDerivedFeature(), object()
    return obj


def _ctx(objects, names=None):
    document = types.SimpleNamespace(Objects=objects, getObject=lambda n: next(o for o in objects if o.Name == n))
    command = types.SimpleNamespace(params={"objects": names} if names else {}, command_id="DOC.EXPORT.STEP")
    return types.SimpleNamespace(document=document, command=command)


class ExportSkipsSketchRegion(unittest.TestCase):
    def test_region_left_out_beside_a_solid(self):
        part, region = _obj("Pull", 1), _obj("Sketch004_Surface", 0, region=True)
        self.assertEqual(H._export_objects(_ctx([part, region])), [part])

    def test_region_alone_is_still_written(self):
        region = _obj("Sketch_Surface", 0, region=True)
        self.assertEqual(H._export_objects(_ctx([region])), [region])

    def test_named_region_is_written(self):
        part, region = _obj("Pull", 1), _obj("Sketch_Surface", 0, region=True)
        self.assertEqual(H._export_objects(_ctx([part, region], ["Pull", "Sketch_Surface"])), [part, region])

    def test_plain_surface_body_is_kept(self):
        part, sheet = _obj("Pull", 1), _obj("Sheet", 0)
        self.assertEqual(H._export_objects(_ctx([part, sheet])), [part, sheet])


if __name__ == "__main__":
    unittest.main()
