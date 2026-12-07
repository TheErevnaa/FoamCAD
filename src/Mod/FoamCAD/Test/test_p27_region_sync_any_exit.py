# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3730: a sketch left by any path (Edit Sketch, Sketch Mode, tree double-click) gets its region sync.

Only New Sketch's ``draw_session.begin`` ran CAD.SKETCH.REGION.SYNC on leaving, so a closed sketch opened any other
way stayed a bare outline. The observer's slotResetEdit now hands every sketch to ``draw_session.sketch_left_edit``.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({_name: types.ModuleType(_name) for _name in ("FoamApp", "FoamGui")})
with _STUBS:
    from Gui import draw_session  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_GUI = Path(__file__).resolve().parents[1] / "Gui"


class Decision(unittest.TestCase):
    def test_native_exit_syncs(self):
        self.assertTrue(draw_session.native_edit_sync(False, False, True))

    def test_begin_session_syncs_itself(self):
        self.assertFalse(draw_session.native_edit_sync(True, False, True))  # no second sync for New Sketch

    def test_extrude_region_took_it(self):
        self.assertFalse(draw_session.native_edit_sync(False, True, True))

    def test_consumed_sketch_gets_no_surface(self):
        self.assertFalse(draw_session.native_edit_sync(False, False, False))


class OnlyRegionsUse(unittest.TestCase):
    def _sketch(self, *users):
        return types.SimpleNamespace(Name="Sketch", InList=list(users))

    def test_unused_sketch(self):
        self.assertTrue(draw_session._only_regions_use(self._sketch()))

    def test_own_region(self):
        sketch = self._sketch()
        sketch.InList.append(types.SimpleNamespace(SourceSketch=types.SimpleNamespace(Name="Sketch")))
        self.assertTrue(draw_session._only_regions_use(sketch))

    def test_pad_uses_it(self):
        self.assertFalse(draw_session._only_regions_use(self._sketch(types.SimpleNamespace(Name="Pad"))))

    def test_region_of_another_sketch(self):
        other = types.SimpleNamespace(SourceSketch=types.SimpleNamespace(Name="Sketch001"))
        self.assertFalse(draw_session._only_regions_use(self._sketch(other)))


class Wiring(unittest.TestCase):
    def test_observer_hands_every_exit_to_draw_session(self):
        source = (_GUI / "sketch_tool_settings.py").read_text(encoding="utf-8")
        reset = source.split("def slotResetEdit", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("draw_session.sketch_left_edit(sketch.Document, sketch.Name)", reset)

    def test_begin_marks_its_sketch_owned(self):
        source = (_GUI / "draw_session.py").read_text(encoding="utf-8")
        body = source.split("\ndef begin(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("key = (document.Name, name)", body)
        self.assertIn("_DRAWING.add(key)", body)  # REV-G: the cleanup's failure paths discard the same key
        self.assertIn("_DRAWING.discard((document.Name, name))", body)
        self.assertIn("_sync_regions(document, name)", body)


if __name__ == "__main__":
    unittest.main()
