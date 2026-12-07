"""BUG-3847: DRAWING.NEW_SHEET was rolled back for a stale joint that failed the recompute it triggered.

A drawing reads the model and never edits it: a model object already waiting for a rebuild is not the new sheet's
fault. Elsewhere a touched object may be one the command edited, so its failure still counts.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import handlers  # noqa: E402


class _Obj:
    def __init__(self, name, type_id, state=(), users=()):
        self.Name = self.Label = name
        self.TypeId, self.State, self.InListRecursive = type_id, list(state), list(users)


class StaleModelObjects(unittest.TestCase):
    def setUp(self):
        self.joint = _Obj("R3", "App::FeaturePython", ["Touched"])
        self.settled = _Obj("Body", "PartDesign::Body", ["Up-to-date"])
        self.view = _Obj("View", "TechDraw::DrawViewPart", ["Touched"])
        self.page = _Obj("Sheet", "TechDraw::DrawPage", ["Touched"])
        self.doc = types.SimpleNamespace(Objects=[self.joint, self.settled, self.view, self.page])

    def test_a_drawing_is_not_blamed_for_a_stale_joint(self):
        self.assertEqual(handlers._stale_model_objects(self.doc, self.page), {"R3"})

    def test_what_reads_the_drawing_object_still_counts(self):
        self.page.InListRecursive = [self.joint]
        self.assertEqual(handlers._stale_model_objects(self.doc, self.page), set())

    def test_a_model_command_is_still_blamed(self):
        self.assertEqual(handlers._stale_model_objects(self.doc, self.settled), set())

    def _recompute(self, target):
        joint = self.joint
        self.doc.recompute = lambda *_: joint.State.append("Invalid")
        ctx = types.SimpleNamespace(command=types.SimpleNamespace(command_id="OP"), warnings=[], modified=[],
                                    created=[], document=self.doc, deferred=None, add_time=lambda *_: None)
        patches = [("_doc", lambda _ctx: self.doc), ("_follow_derived", lambda *_: None),
                   ("_settled_loft_faults", lambda _o: set()), ("_loft_faults", lambda _o: {}),
                   ("_diagnosis", lambda *_: None)]
        from unittest import mock

        from foamcad.cad import merge_observer, partdesign

        with mock.patch.multiple(handlers, **dict(patches)), \
                mock.patch.object(merge_observer, "take_moved", lambda _doc: []), \
                mock.patch.object(partdesign, "sync_merge_frames", lambda _doc: []):
            handlers._recompute(ctx, target)
        return ctx

    def test_new_sheet_commits_and_names_the_stale_object(self):
        ctx = self._recompute(self.page)
        self.assertIn("R3", " ".join(ctx.warnings))

    def test_one_already_failed_is_not_reported_again(self):
        self.joint.State.append("Invalid")
        self.assertEqual(self._recompute(self.page).warnings, [])

    def test_a_model_command_is_rolled_back(self):
        with self.assertRaisesRegex(handlers.GeometryError, "R3"):
            self._recompute(self.settled)


if __name__ == "__main__":
    unittest.main()
