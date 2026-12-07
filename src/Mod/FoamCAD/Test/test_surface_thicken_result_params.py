# SPDX-License-Identifier: LGPL-2.1-or-later
"""T5: what the Thicken panel sends for Result = new / add / cut (`Gui.surface_params`), plain CPython."""

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(os.environ.get("FOAMCAD_ROOT") or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(ROOT))

from foamcad.facade import Quantity  # noqa: E402
from Gui import surface_params as sp  # noqa: E402

PICKS = [("Src", "Face1", None)]
VALUES = {"offset1": Quantity(2.0, "mm"), "offset2": Quantity(0.0, "mm"), "reverse": False,
          "tolerance": Quantity(0.01, "mm")}


class ThickenResultPayload(unittest.TestCase):
    def test_default_is_new_and_sends_no_result_keys(self):
        payload = sp.thicken(PICKS, dict(VALUES))
        self.assertNotIn("result", payload)
        self.assertNotIn("target", payload)
        payload = sp.thicken(PICKS, dict(VALUES, result="New solid", target="Box"))
        self.assertNotIn("target", payload)  # a leftover Target never reaches result=new (the op refuses it)

    def test_add_and_cut_send_result_and_target(self):
        for text, key in (("Add to body", "add"), ("Cut from body", "cut")):
            payload = sp.thicken(PICKS, dict(VALUES, result=text, target="Top plate (Box)"))
            self.assertEqual((payload["result"], payload["target"]), (key, "Box"))
            self.assertEqual(payload["source"], ["Src.Face1"])

    def test_add_without_a_target_is_a_panel_message(self):
        with self.assertRaises(ValueError) as caught:
            sp.thicken(PICKS, dict(VALUES, result="Add to body", target=""))
        self.assertIn("add to", str(caught.exception))

    def test_target_name(self):
        self.assertEqual(sp.target_name("Box"), "Box")
        self.assertEqual(sp.target_name("Top plate (Box)"), "Box")
        self.assertEqual(sp.target_name(""), "")

    def test_legacy_thickness_path_also_carries_the_result(self):
        payload = sp.thicken(PICKS, {"thickness": Quantity(1, "mm"), "side": "Normal",
                                     "tolerance": Quantity(0.01, "mm"), "result": "Cut from body", "target": "Box"})
        self.assertEqual((payload["result"], payload["target"]), ("cut", "Box"))


if __name__ == "__main__":
    unittest.main()
