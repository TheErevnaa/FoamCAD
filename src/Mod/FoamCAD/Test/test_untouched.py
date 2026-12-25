# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5113: FoamCAD's own steps on a model it has just made leave it unmarked in every order; an edit stays marked."""
import itertools
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import untouched  # noqa: E402


class Untouched(unittest.TestCase):
    def setUp(self):
        self.gui = types.SimpleNamespace(Modified=False)
        self.enterContext(mock.patch.object(untouched, "_gui_document",
                                            lambda name: self.gui if name == "Design_00" else None))
        self.addCleanup(untouched._AWAITED.clear)

    def edit(self):
        self.gui.Modified = True

    def name_file(self):
        with untouched.own_step("Design_00"):
            self.gui.Modified = True

    def run_scene(self):  # the queued command runs: its transaction opens, its objects mark, it ends
        untouched.transaction_opened("Design_00")
        self.gui.Modified = True
        untouched.command_done("Design_00")

    def test_every_order_of_the_own_steps_leaves_it_unmarked(self):
        send = lambda: untouched.await_command("Design_00")  # noqa: E731
        for order in itertools.permutations((self.name_file, send, self.run_scene)):
            if order.index(send) > order.index(self.run_scene):
                continue
            self.gui.Modified = False
            for step in order:
                step()
            self.assertFalse(self.gui.Modified, [step.__name__ for step in order])

    def test_an_edit_anywhere_keeps_the_mark(self):
        send = lambda: untouched.await_command("Design_00")  # noqa: E731
        own = (send, self.name_file, self.run_scene)
        for at in range(len(own) + 1):
            self.gui.Modified = False
            for step in own[:at] + (self.edit,) + own[at:]:
                step()
            self.assertTrue(self.gui.Modified, "edit before step %d" % at)

    def test_the_users_own_transaction_before_the_queued_command_keeps_the_mark(self):
        untouched.await_command("Design_00")
        untouched.transaction_opened("Design_00")  # the user's: the mark is still off here
        self.edit()
        self.run_scene()
        self.assertTrue(self.gui.Modified)

    def test_a_scene_added_to_an_opened_file_stays_marked(self):
        untouched.await_command("Design_00")
        untouched.transaction_opened("Design_00")
        self.edit()
        untouched.command_done("Design_00", own=False)
        self.assertTrue(self.gui.Modified)
        self.assertEqual(untouched._AWAITED, {})

    def test_other_and_closed_documents_are_left_alone(self):
        untouched.transaction_opened("Other")
        self.assertEqual(untouched._AWAITED, {})
        with untouched.own_step("Closed"):
            pass
        untouched.await_command("Closed")
        untouched.transaction_opened("Closed")
        untouched.command_done("Closed")

    def test_the_steps_use_it(self):
        gui = Path(__file__).resolve().parents[1] / "Gui"
        scene = (gui / "scene_fx" / "pb_scene.py").read_text(encoding="utf-8")
        populate = scene[scene.index("def _populate("):scene.index("def _new_document(")]
        self.assertLess(populate.index("untouched.await_command(name)"), populate.index("invoke(m.OP_ENSURE"))
        self.assertIn("untouched.command_done(name, own=empty)", populate)
        self.assertNotIn("Modified = False", populate)
        self.assertIn("transaction_opened(doc.Name)", scene)
        create = (gui / "commands_document.py").read_text(encoding="utf-8")
        self.assertIn("with own_step(document.Name):", create)


if __name__ == "__main__":
    unittest.main()
