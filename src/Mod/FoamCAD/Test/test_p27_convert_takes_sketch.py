# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3981: Convert Entities refused another sketch as its source.

convert_sources dropped every Sketcher object from the selection, so a tree click or an edge click on a
second sketch left the tool with nothing and it answered "pick the faces, edges or bodies ... first".
The facade (CAD.SKETCH.CONVERT, convert_shapes) takes any object with a Shape. Only the sketch being
edited is left out now.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({_name: types.ModuleType(_name) for _name in ("FoamApp", "FoamGui")})
with _STUBS:
    from Gui import sketch_tools  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _entry(obj, *subs):
    return types.SimpleNamespace(Object=obj, SubElementNames=subs)


class ConvertTakesASketch(unittest.TestCase):
    def _sources(self, active, entries):
        selection = types.SimpleNamespace(getSelectionEx=lambda *_a: entries)
        with mock.patch.object(sketch_tools, "FoamGui", types.SimpleNamespace(Selection=selection)):
            return sketch_tools.convert_sources(active)

    def test_other_sketch_edge_and_whole_sketch(self):
        active = types.SimpleNamespace(Name="Sketch", TypeId="Sketcher::SketchObject")
        other = types.SimpleNamespace(Name="K16_sketch_r90", TypeId="Sketcher::SketchObject")
        self.assertEqual(self._sources(active, [_entry(other, "Edge2")]), ["K16_sketch_r90.Edge2"])
        self.assertEqual(self._sources(active, [_entry(other)]), ["K16_sketch_r90"])

    def test_the_edited_sketch_is_still_left_out(self):
        active = types.SimpleNamespace(Name="Sketch", TypeId="Sketcher::SketchObject")
        self.assertEqual(self._sources(active, [_entry(active, "Edge1")]), [])


if __name__ == "__main__":
    unittest.main()
