# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3069: an undo, a redo or a change-set apply that restores a property feeding a container's compound
drops the containers' cached compound, not only a Group change (BUG-2986).

Part clears ``_Part_ShapeCache`` when the owner's own Group or Shape changes; a restored child Shape, Placement,
Visibility or link target leaves the containers above it with the old compound. Plain CPython, fake objects.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import merge_observer  # noqa: E402
from foamcad.cad.merge_observer import SHAPE_CACHE  # noqa: E402


class _Doc:
    Transacting = False
    Restoring = False
    ApplyingChangeSet = False


class _Obj:
    def __init__(self, doc, parents=(), type_id="Part::Feature"):
        self.Document, self.TypeId = doc, type_id
        self.InListRecursive = list(parents)
        self.PropertiesList = [SHAPE_CACHE]
        setattr(self, SHAPE_CACHE, "cached")


def _observer():
    observer = merge_observer.MergeFrameObserver.__new__(merge_observer.MergeFrameObserver)
    observer._syncing, observer.skip, observer._moved = False, None, {}
    return observer


class ShapeCacheSweep(unittest.TestCase):
    def setUp(self):
        stub = types.ModuleType("FoamApp")
        stub.getActiveTransaction = lambda: None
        self._had = sys.modules.get("FoamApp")
        sys.modules["FoamApp"] = stub

    def tearDown(self):
        if self._had is None:
            sys.modules.pop("FoamApp", None)
        else:
            sys.modules["FoamApp"] = self._had

    def _scene(self, **flags):
        doc = _Doc()
        for key, value in flags.items():
            setattr(doc, key, value)
        assembly = _Obj(doc, type_id="App::Part")
        child = _Obj(doc, parents=[assembly])
        return assembly, child

    def test_a_restored_child_property_clears_the_containers_above(self):
        for flag in ("Transacting", "Restoring", "ApplyingChangeSet"):
            for prop in ("Shape", "Placement", "Visibility", "LinkedObject"):
                assembly, child = self._scene(**{flag: True})
                _observer().slotChangedObject(child, prop)
                self.assertIsNone(getattr(assembly, SHAPE_CACHE), (flag, prop))

    def test_an_ordinary_edit_leaves_the_cache_to_part(self):
        assembly, child = self._scene()
        _observer().slotChangedObject(child, "Placement")
        self.assertEqual(getattr(assembly, SHAPE_CACHE), "cached")

    def test_a_group_change_still_clears(self):  # BUG-2986
        assembly, child = self._scene()
        _observer().slotChangedObject(child, "Group")
        self.assertIsNone(getattr(assembly, SHAPE_CACHE))

    def test_an_unrelated_property_is_left_alone(self):
        assembly, child = self._scene(Transacting=True)
        _observer().slotChangedObject(child, "Label")
        self.assertEqual(getattr(assembly, SHAPE_CACHE), "cached")


if __name__ == "__main__":
    unittest.main()
