# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-10-4, F-6-17: the one place where what points at a body follows the feature that replaced it."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.cad import linked_edit as LE  # noqa: E402
from foamcad.facade import params, succession  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class OneHook(unittest.TestCase):
    def test_every_command_passes_the_hook(self):
        """No list of commands decides whose result linked copies show: the dispatcher asks after each one."""
        text = (ROOT / "foamcad" / "facade" / "dispatch.py").read_text(encoding="utf-8")
        run = text.index("linked_edit.run(ctx, self._handlers[command.command_id])")
        self.assertLess(run, text.index("succession.follow(ctx, before_names, was_shown)"))
        body = {"base", "target", "body", "bodies"}
        for command in params.DECLARED:
            if command.startswith(("CAD.", "DIRECT.", "PREP.")) and body & set(params.DECLARED[command]):
                self.assertTrue(command.startswith(succession._FAMILIES), command)

    def test_commands_named_in_linked_edit_exist(self):
        for command in LE._CAD_EDITS | LE._PLACED_EDITS | LE._ON_BODIES:
            self.assertIn(command, params.DECLARED)
        self.assertFalse(LE._ON_BODIES & (LE._CAD_EDITS | LE._PLACED_EDITS))


class PicksOnAnInstance(unittest.TestCase):
    def test_a_place_on_the_instance_is_carried_to_the_source(self):
        def turned(p):  # a quarter turn about Z, then a shift
            return (7 - p[1], 5 + p[0], 100 + p[2])

        def mirrored(p):
            return (-p[0], p[1], p[2])

        for motion in (turned, mirrored):
            for a, b in zip(LE._back(motion, motion((20.0, 15.0, 3.0))), (20, 15, 3)):
                self.assertAlmostEqual(a, b)
        for a, b in zip(LE._back(turned, (0.0, 1.0, 0.0), free=True), (1, 0, 0)):
            self.assertAlmostEqual(a, b)

    def test_a_face_keeps_the_form_it_was_given_in(self):
        self.assertEqual(LE._as_given("Face6", [3]), "Face3")
        self.assertEqual(LE._as_given(6, [3]), 3)
        self.assertEqual(LE._as_given([1, 2], [4, 5]), [4, 5])


if __name__ == "__main__":
    unittest.main()
