"""Native invalidation proves cached state cannot survive edits or undo."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import model_state


@unittest.skipIf(FoamApp is None, native_reason())
class NativeStateTests(unittest.TestCase):
    def test_real_notifications_invalidate_reuse_and_undo(self):
        doc = FoamApp.newDocument('NativeStateCache')
        doc.UndoMode = 1
        builds = []
        def build(document):
            builds.append(1)
            return tuple((obj.Name, obj.Shape.Volume) for obj in document.Objects
                         if hasattr(obj, 'Shape'))
        try:
            box = doc.addObject('Part::Box', 'Box')
            doc.recompute()
            baseline = model_state.exact_stamp(doc, build)
            self.assertEqual(model_state.exact_stamp(doc, build), baseline)
            self.assertEqual(len(builds), 1, 'Native state cache was not used')
            doc.openTransaction('Change dimension')
            box.Length = 25
            doc.recompute()
            doc.commitTransaction()
            changed = model_state.exact_stamp(doc, build)
            self.assertNotEqual(changed, baseline)
            doc.undo()
            doc.recompute()
            self.assertEqual(model_state.exact_stamp(doc, build), baseline)
            self.assertEqual(len(builds), 3)
        finally:
            key = id(doc)
            FoamApp.closeDocument(doc.Name)
        self.assertNotIn(key, model_state._CACHE.values)


if __name__ == '__main__':
    unittest.main()
