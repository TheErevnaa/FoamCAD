# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3926: Convert Entities takes model faces and edges clicked in the view while the sketch is in edit.

In sketch edit the viewer's selection is off (ViewProviderSketch::setEdit) and a click on empty sketch space
clears it, so Convert, which read only the selection, could convert nothing picked in the view (only bodies
picked in the tree). The form now keeps the clicked model elements (`model_pick_ref` names the front one that is
not the sketch) and `convert_sources` / `convert_params` take them with the selection. Runs without FoamCAD."""

from __future__ import annotations

import sys
import types
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({_name: types.ModuleType(_name) for _name in ("FoamApp", "FoamGui")})

with _STUBS:
    from Gui import sketch_tools  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def hit(obj, component, parent=None):
    info = {"Document": "D", "Object": obj, "Component": component, "x": 0.0, "y": 0.0, "z": 0.0}
    if parent is not None:
        info["ParentObject"] = types.SimpleNamespace(Name=parent)
    return info


class ConvertClicks(unittest.TestCase):
    def test_front_model_element_past_the_sketch(self):
        infos = [hit("Sketch", "Edge1"), hit("Pad", "Face3", parent="Body")]
        self.assertEqual(sketch_tools.model_pick_ref(infos, ("Sketch",)), "Body.Face3")

    def test_plain_object_edge(self):
        self.assertEqual(sketch_tools.model_pick_ref([hit("K07_fused_r90", "Edge12")], ("Sketch",)),
                         "K07_fused_r90.Edge12")

    def test_nothing_but_the_sketch(self):
        self.assertEqual(sketch_tools.model_pick_ref([hit("Sketch", "Edge1")], ("Sketch",)), "")
        self.assertEqual(sketch_tools.model_pick_ref(None, ("Sketch",)), "")

    def test_clicked_picks_are_sources_with_nothing_selected(self):
        sketch = types.SimpleNamespace(Name="Sketch")
        selection = types.SimpleNamespace(getSelectionEx=lambda *a: [])
        with unittest.mock.patch.object(sketch_tools.FoamGui, "Selection", selection, create=True):
            with self.assertRaises(ValueError):
                sketch_tools.convert_params(sketch, {"mode": "project", "link": False})
            params = sketch_tools.convert_params(sketch, {"mode": "project", "link": False},
                                                 ["K07_fused_r90.Face3", "K07_fused_r90.Edge12"])
        self.assertEqual(params["source"], ["K07_fused_r90.Face3", "K07_fused_r90.Edge12"])


if __name__ == "__main__":
    unittest.main()
