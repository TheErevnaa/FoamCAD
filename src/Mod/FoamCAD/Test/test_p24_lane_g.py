# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 1-G: one ``faces`` contract for CAD.SPLIT_LINE (BUG-2742 / BUG-2968), the Split Line panel's
default method (23A A4-file), and the Insert Feature dialog's parameter line (23A A-L1L6-004)."""
import ast
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from foamcad.facade import Quantity, params  # noqa: E402
from foamcad.facade.params import InvalidParameter  # noqa: E402
from test_param_gui import _STUBS  # noqa: E402  FoamApp / FoamGui stand-ins under plain CPython

with _STUBS:
    from Gui import commands_history  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_GUI = os.path.join(os.path.dirname(__file__), "..", "Gui")


def _split(**extra):
    params.check("CAD.SPLIT_LINE", dict(target="Box", tool="Cut", mode="project", **extra))


class SplitLineFaces(unittest.TestCase):
    def test_every_spelling_the_spec_names_is_accepted(self):
        # the GUI panel's payload (a list of names), the bare name it pre-fills, indices, and a mix
        for faces in ("Box.Face6", ["Box.Face6"], ["Box.Face6", "Box.Face2"], [6], [6, 2], 6, ["6"],
                      ["Box.Face6", 2]):
            with self.subTest(faces=faces):
                _split(faces=faces)

    def test_wrong_items_are_refused_with_the_form(self):
        for faces in ([0], [-1], [True], ["Box.Edge1"], ["Box"], [], [1.5]):
            with self.subTest(faces=faces):
                with self.assertRaises(InvalidParameter) as caught:
                    _split(faces=faces)
                self.assertIn("faces", str(caught.exception))

    def test_index_only_ops_still_refuse_names(self):
        # the shared index-list rule (facade/params.py) is unchanged for ops whose spec takes indices only
        with self.assertRaises(InvalidParameter):
            params.check("CAD.SHELL", {"base": "Box", "faces": ["Box.Face6"], "thickness": Quantity(1, "mm")})
        params.check("CAD.SHELL", {"base": "Box", "faces": [6], "thickness": Quantity(1, "mm")})

    def test_the_panel_defaults_to_the_mcp_method(self):
        with open(os.path.join(_GUI, "commands_solid_features.py"), encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        split = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "SplitLine")
        modes = [c for c in ast.walk(split) if isinstance(c, ast.Call) and getattr(c.func, "id", "") == "OptionField"
                 and c.args and getattr(c.args[0], "value", None) == "mode"]
        self.assertEqual(len(modes), 1)
        self.assertEqual(getattr(modes[0].args[3], "value", None), "project")


class InsertParameters(unittest.TestCase):
    def test_key_value_and_json_give_the_same_parameters(self):
        want = {"edges": [1], "distance": Quantity(2.0, "mm")}
        self.assertEqual(commands_history.insert_params("edges=[1], distance=2 mm"), want)
        self.assertEqual(commands_history.insert_params('{"edges": [1], "distance": "2 mm"}'), want)
        tagged = '{"edges": [1], "distance": {"$type": "quantity", "value": 2.0, "unit": "mm"}}'
        self.assertEqual(commands_history.insert_params(tagged), want)

    def test_checked_against_the_operation_before_anything_runs(self):
        good = commands_history.insert_params('{"edges": [1], "distance": "2 mm"}', "CAD.CHAMFER", "Cut1")
        self.assertEqual(good["edges"], [1])
        for text, why in (('{"edges": [1]', "not valid JSON"), ("edges [1]", "is not key=value"),
                          ('["edges"]', "must be an object"), ("edges=[1], distance=2 mm, colour=red", "colour"),
                          ("edges=[1]", "distance")):
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError, why):
                    commands_history.insert_params(text, "CAD.CHAMFER", "Cut1")


if __name__ == "__main__":
    unittest.main()
