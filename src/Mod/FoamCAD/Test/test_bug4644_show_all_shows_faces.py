# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4644: Show all left faces hidden one by one (Hide face, CAD.VISIBILITY.FACES) hidden.

Show all now shows the objects and every hidden face of the bodies that have some, as one CAD.BATCH (one undo
step). Plain CPython: the step builder, and the command reads the bodies' hidden faces.
"""

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# the stand-ins are in sys.modules only while this module imports and runs (BUG-2453)
_STUBS = ModuleStubs({})
for _name in ("FoamApp", "FoamGui"):
    if _name not in sys.modules:
        _STUBS.stubs[_name] = types.ModuleType(_name)
with _STUBS:
    from Gui import commands_display  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class ShowAllShowsFaces(unittest.TestCase):
    def setUp(self):
        self.display = commands_display

    def test_steps_show_objects_then_every_hidden_face(self):
        steps = self.display.show_all_steps(["Body", "Box"], ["Box"])
        self.assertEqual([s["operation"] for s in steps], ["CAD.VISIBILITY.SET", "CAD.VISIBILITY.FACES"])
        self.assertEqual(steps[1]["params"], {"targets": [{"object": "Box"}], "visible": True})
        self.assertEqual(steps[0]["params"], {"objects": ["Body", "Box"], "visible": True})

    def test_no_hidden_faces_adds_no_face_step(self):
        self.assertEqual(len(self.display.show_all_steps(["Box"], [])), 1)

    def test_batch_takes_the_face_step(self):
        # the first fix built these steps but CAD.BATCH refused CAD.VISIBILITY.FACES (found in the GUI)
        from foamcad.facade import batch
        for step in self.display.show_all_steps(["Box"], ["Box"]):
            self.assertIn(step["operation"], batch.BATCH_DISPLAY)

    def test_command_reads_hidden_faces(self):
        text = (ROOT / "Gui" / "commands_display.py").read_text(encoding="utf-8")
        body = text[text.index("class ShowAll("):]
        body = body[:body.index("\nclass ", 1)]
        self.assertIn("face_visibility.hidden_faces(obj)", body)
        self.assertIn('_invoke("CAD.BATCH", steps=show_all_steps(names, faces))', body)


if __name__ == "__main__":
    unittest.main()
