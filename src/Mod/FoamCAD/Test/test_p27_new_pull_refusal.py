# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane NEW: BUG-3986, the Pull material refusal on a self-intersecting body names the crossing.

Probed headless on a Pusher_Drone copy (FilletFinBoom Face25 +20 mm): the refusal now says the body's faces
cross next to Face25 instead of blaming the kernel. These pin the decisions on plain doubles.
"""
import unittest
from types import SimpleNamespace
from unittest import mock

from foamcad.cad import crossing
from foamcad.direct import handlers

WRONG = ("the kernel returned a wrong body for this pull and it was refused: the material changed by -4,027 mm3. "
         "The previous revision is kept.")


def _ctx():
    return SimpleNamespace(command=SimpleNamespace(command_id="DIRECT.PULL.PLANAR"))


def _base():
    return SimpleNamespace(Name="FilletFinBoom", Label="Airframe", Shape=object())


class TestPullRefusalText(unittest.TestCase):

    def _refusal(self, text=WRONG, step=None, stored=None, local=False):
        with mock.patch.object(handlers, "crossing_step", return_value=step), \
                mock.patch.object(crossing, "stored", return_value=stored), \
                mock.patch.object(crossing, "local_crossing", return_value=local) as near:
            return str(handlers._pull_refusal(_ctx(), _base(), ["Face25"], Exception(text))), near

    def test_a_stored_crossing_names_its_step(self):
        text, near = self._refusal(step="The crossing starts at the step Fillet: change or remove that step, "
                                        "then pull again.", stored=crossing.CROSSING)
        self.assertIn("Airframe's faces cross each other", text)
        self.assertIn("starts at the step Fillet", text)
        self.assertNotIn("kernel returned", text)
        near.assert_not_called()

    def test_no_verdict_checks_the_picked_faces(self):
        text, near = self._refusal(local=True)
        self.assertTrue(text.startswith("DIRECT.PULL.PLANAR: Airframe's faces cross each other"))
        self.assertIn("next to Face25", text)
        self.assertIn("Check Self-Intersection", text)
        self.assertEqual(near.call_args[0][1], [25])

    def test_a_sound_body_keeps_the_material_text(self):
        text, _ = self._refusal(local=False)
        self.assertEqual(text, "DIRECT.PULL.PLANAR: " + WRONG)

    def test_a_stored_clean_verdict_is_not_rechecked(self):
        text, near = self._refusal(stored=crossing.CLEAN, local=True)
        self.assertIn("kernel returned", text)
        near.assert_not_called()

    def test_other_refusals_pass_through(self):
        text, near = self._refusal(text="Face9 no longer exists", local=True)
        self.assertEqual(text, "DIRECT.PULL.PLANAR: Face9 no longer exists")
        near.assert_not_called()


if __name__ == "__main__":
    unittest.main()
