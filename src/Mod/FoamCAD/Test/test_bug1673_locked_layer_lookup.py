# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1673 (exact select): the layer-lock check on every pick asks the document for Draft layers by type.

``drop_locked_picks`` runs on a 0 ms timer after each pick, and ``locked_layer`` read ``Locked`` on every object
of the document (BUG-2604: a layer's Group is a hidden link list, so its children have no InList entry). On the
2,000-occurrence assembly each read went through an App::Link to its linked object: about 15 ms of the click's
event drain in the lane-K native samples (ExtensionContainerPy::getCustomAttributes). Draft layers are
``App::FeaturePython`` objects (``Draft.make_layer``), so the document finds them by type in C++. Plain CPython."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import draft_2d as D  # noqa: E402


class _Counted(SimpleNamespace):
    reads = 0

    def __getattribute__(self, name):
        if name == "Locked":
            type(self).reads += 1
        return super().__getattribute__(name)


def _layer(children, locked=True):
    return _Counted(Name="Layer", Locked=locked, Group=list(children),
                    Proxy=type("P", (), {"addObject": lambda *a: None})())


class _Document:
    def __init__(self, objects, layers):
        self.Objects, self._layers, self.asked = objects, layers, []

    def findObjects(self, Type=None, Name=None, Label=None):  # noqa: N802, N803 - FoamCAD API
        self.asked.append(Type)
        return list(self._layers) if Type == "App::FeaturePython" else list(self.Objects)


class LockedLayerLookup(unittest.TestCase):
    def setUp(self):
        _Counted.reads = 0

    def test_only_feature_python_objects_are_read(self):
        child = SimpleNamespace(Name="Line", InList=[])
        layer = _layer([child])
        links = [_Counted(Name="Occ%05d" % i) for i in range(2000)]
        doc = _Document(links + [child, layer], [layer])
        child.Document = doc
        self.assertIs(D.locked_layer(child), layer)
        self.assertEqual(doc.asked, ["App::FeaturePython"])
        self.assertEqual(_Counted.reads, 1)  # before: one per object of the document

    def test_unlocked_and_unrelated_layers(self):
        child = SimpleNamespace(Name="Line", InList=[])
        other = SimpleNamespace(Name="Box", InList=[])
        doc = _Document([child, other], [_layer([child], locked=False), _layer([other])])
        child.Document = doc
        self.assertIsNone(D.locked_layer(child))

    def test_in_list_parents_still_count(self):
        child = SimpleNamespace(Name="Line", InList=[])
        layer = _layer([child])
        child.InList.append(layer)
        child.Document = _Document([child, layer], [])
        self.assertIs(D.locked_layer(child), layer)

    def test_a_stand_in_document_is_walked_whole(self):
        child = SimpleNamespace(Name="Line", InList=[])
        layer = _layer([child])
        child.Document = SimpleNamespace(Objects=[child, layer])
        self.assertIs(D.locked_layer(child), layer)

    def test_a_refusing_find_falls_back_to_the_objects(self):
        child = SimpleNamespace(Name="Line", InList=[])
        layer = _layer([child])

        def refuse(**_kwargs):
            raise RuntimeError("closed")

        child.Document = SimpleNamespace(Objects=[child, layer], findObjects=refuse)
        self.assertIs(D.locked_layer(child), layer)

    def test_no_document(self):
        self.assertIsNone(D.locked_layer(SimpleNamespace(Name="Line", InList=[])))


if __name__ == "__main__":
    unittest.main()
