# SPDX-License-Identifier: LGPL-2.1-or-later
"""Owner 2026-12-12: the Design_00 FoamCAD starts with goes away when a file is opened while it is untouched.

FoamCAD's new model has its scene objects from the start, so the stock rule ("no objects") never let it go and every
open left a stray Design_00 tab. Untouched is now: auto-created, no undo step, not modified.
Its scene set-up leaves undo steps too, so those do not count either.
Live: p32_start_design_gui_check (steps 4 and 4b).
"""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from Gui import open_session  # noqa: E402
from _module_stubs import patch_modules  # noqa: E402


def _app(auto=True, undo=3, objects=5, modified=False, file=""):
    doc = SimpleNamespace(Name="Design_00", isAutoCreated=lambda: auto, UndoCount=undo, Objects=[object()] * objects,
                          FileName=file)
    gui = SimpleNamespace(Modified=modified)
    return SimpleNamespace(ActiveDocument=doc), SimpleNamespace(getDocument=lambda _name: gui)


class StartDesignUntouched(unittest.TestCase):
    def empty(self, **kwargs):
        app, foam_gui = _app(**kwargs)
        with patch_modules({"FoamGui": foam_gui}):
            return open_session._autocreated_empty(app)

    def test_scene_objects_alone_leave_it_untouched(self):
        self.assertEqual(self.empty(), "Design_00")
        self.assertEqual(self.empty(file=__file__ + ".none"), "Design_00")  # a project path not written yet

    def test_work_in_it_keeps_it(self):
        self.assertEqual(self.empty(modified=True), "")
        self.assertEqual(self.empty(file=__file__), "")  # saved once
        self.assertEqual(self.empty(auto=False), "")


if __name__ == "__main__":
    unittest.main()
