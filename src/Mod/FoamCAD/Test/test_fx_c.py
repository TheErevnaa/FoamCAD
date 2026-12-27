# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5189/5190/5156 (what a redo recomputes), BUG-5176 (package folder), BUG-5178 (repaint of a dimension)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():
        raise unittest.SkipTest(native_reason())
else:
    from foamcad.facade import history
    from Gui import commands_publish, drawing_ready


class RedoLeavesSoundFeaturesAlone(unittest.TestCase):
    def test_foamcads_own_and_drafts_features_hold_their_state_in_properties(self):
        for module, held in (("foamcad.cad.sketch_surface", True), ("draftobjects.array", True), ("somebody.macro", False)):
            proxy = type("Proxy", (), {"__module__": module})()
            self.assertIs(history._state_in_properties(SimpleNamespace(Proxy=proxy)), held, module)

    def test_the_shape_a_link_builds_at_each_read_is_not_compared(self):
        shape = SimpleNamespace(isNull=lambda: False)
        self.assertIsNone(history._shape_of(SimpleNamespace(Shape=shape, PropertiesList=["LinkedObject"])))
        self.assertIs(history._shape_of(SimpleNamespace(Shape=shape, PropertiesList=["Shape"])), shape)

    def test_a_plain_group_is_never_left_to_recompute(self):
        self.assertTrue(history._holds_recorded_state(SimpleNamespace(Name="G", TypeId="App::DocumentObjectGroup"), {}))
        self.assertFalse(history._holds_recorded_state(SimpleNamespace(Name="F", TypeId="Part::Fillet"), {}))


class PackageFolderFollowsTheModel(unittest.TestCase):
    def test_a_folder_holding_another_models_package_is_not_used(self):
        with tempfile.TemporaryDirectory() as root:
            first, second = (SimpleNamespace(Name=n, Label=n, FileName=str(Path(root) / (n + ".foamcad"))) for n in ("one", "two"))
            folder = Path(commands_publish.package_directory(first, ""))
            self.assertEqual(folder.name, "one_package")
            folder.mkdir()
            self.assertEqual(Path(commands_publish.package_directory(second, str(folder))), folder)  # still empty
            (folder / "manifest.json").write_text(json.dumps({"document_name": "one"}), encoding="utf-8")
            self.assertEqual(Path(commands_publish.package_directory(first, str(folder))), folder)
            self.assertEqual(Path(commands_publish.package_directory(second, str(folder))), Path(root) / "two_package")


class DimensionFromAWorker(unittest.TestCase):
    def test_a_changed_dimension_is_computed_again_in_the_window(self):
        dim = SimpleNamespace(TypeId="TechDraw::DrawViewDimension", touch=lambda: None)
        done = []
        doc = SimpleNamespace(getObject=lambda name: dim, recompute=done.extend)
        result = SimpleNamespace(created=(), modified=(SimpleNamespace(kind="object", identifier="Length"),))
        drawing_ready.after_apply(SimpleNamespace(_document=doc), None, result, schedule=lambda _ms, run: run())
        self.assertEqual(done, [dim])


if __name__ == "__main__":
    unittest.main()
