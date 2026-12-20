# SPDX-License-Identifier: LGPL-2.1-or-later
"""A6-03: Name Surface is a loop -- pick faces, type the name, Enter, pick the next faces.

It used to refuse to open with nothing selected, read its faces once at open (so the faces could not be
changed in the form), and showed a Lock box that could never be ticked. These tests hold the pure half
under plain CPython (FoamApp/FoamGui stubbed): the form has a Faces pick box, the parameters it sends to
SEM.SURFACE.CREATE, and which fields the 2B loop host resets after each Enter. The live half (Enter, the
form staying open, picking the next faces) is `Test/name_surface_loop_gui_check.py`.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_param_gui import _STUBS  # noqa: E402  BUG-2453: its FoamApp / FoamGui stand-ins, while this runs

with _STUBS:
    from Gui import commands  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _activated_source() -> str:
    tree = ast.parse(Path(commands.__file__).read_text(encoding="utf-8"))
    owner = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "NameSurface")
    method = next(node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == "Activated")
    return ast.unparse(method)


class NameSurfaceForm(unittest.TestCase):
    """The form is built inline in `Activated` (the GP2 contract in test_gui_shell reads it there)."""

    def test_faces_are_a_pick_box_of_faces(self):
        # Named after SEM.SURFACE.CREATE's `members` input, so the MCP option map traces it by name.
        self.assertIn("OptionField('members', 'Faces', 'pick', refs, kinds=('Face',), limit=0", _activated_source())

    def test_the_form_opens_with_nothing_picked(self):
        self.assertNotIn("user_error", _activated_source())

    def test_the_review_lock_can_be_ticked(self):
        source = _activated_source()
        self.assertIn("'lock_after_review'", source)
        self.assertNotIn("enabled=False", source)


class NameSurfaceParams(unittest.TestCase):
    def test_picked_faces_become_the_members(self):
        found = commands.name_surface_params({"members": ("Box.Face1", "Box.Face2"), "name": "Inlet",
                                              "export_name": "", "role": "inlet", "lock_after_review": False})
        self.assertEqual(found, {"members": ["Box.Face1", "Box.Face2"], "name": "Inlet", "role": "inlet"})

    def test_lock_and_export_name_are_sent_when_set(self):
        found = commands.name_surface_params({"members": ("Box.Face1",), "name": "Inlet", "export_name": "inlet_a",
                                              "role": "inlet", "lock_after_review": True})
        self.assertEqual(found["export_name"], "inlet_a")
        self.assertIs(found["lock_after_review"], True)

    def test_no_faces_is_refused_with_the_reason(self):
        with self.assertRaisesRegex(ValueError, "pick the faces"):
            commands.name_surface_params({"members": (), "name": "Inlet", "role": "wall"})


class ExportSuggestion(unittest.TestCase):
    """BUG-2415: a blank Name, or one with no usable characters, gives no suggestion instead of a traceback."""

    def test_no_usable_characters_suggest_nothing(self):
        for display in ("", "   ", "\u65e5\u672c", None):
            self.assertEqual(commands.export_suggestion(display), "")

    def test_a_usable_name_is_suggested(self):
        self.assertEqual(commands.export_suggestion(" Inlet Main "), "inlet_main")

    def test_a_new_volume_name_follows_the_model(self):
        """M7 D-B033-7: with no volume the panel said Volume 1 then Volume 2, 3... on each start."""
        self.assertEqual(commands.next_region_name("Volume", []), "Volume 1")
        self.assertEqual(commands.next_region_name("Volume", []), "Volume 1")
        rows = [{"display_name": "Volume 1", "export_name": "volume_1"}, {"display_name": "Fan", "export_name": "volume_2"}]
        self.assertEqual(commands.next_region_name("Volume", rows), "Volume 3")

    def test_the_rule_is_there_to_show(self):
        self.assertIn("letter", commands.EXPORT_NAME_RULE)


class LoopContinues(unittest.TestCase):
    """A loop tool through the 2B host (reset=True), not a re-run of the command after each commit."""

    def test_faces_and_names_reset_role_and_lock_keep(self):
        source = _activated_source()
        for name in ("members", "name", "export_name"):
            with self.subTest(field=name):
                self.assertRegex(source, r"OptionField\('%s', (?:(?!OptionField\().)*?reset=True" % name)
        for name in ("role", "lock_after_review"):
            with self.subTest(field=name):
                self.assertNotRegex(source, r"OptionField\('%s', (?:(?!OptionField\().)*?reset=True" % name)

    def test_no_reopen_chain(self):
        source = _activated_source()
        self.assertNotIn("runCommand", source)
        self.assertNotIn("then=", source)
        self.assertFalse(hasattr(commands, "loop_faces"))


if __name__ == "__main__":
    unittest.main()
