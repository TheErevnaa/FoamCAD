# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-D / BUG-2777: the Repair Check dock sends PREP.ANALYZE's Advanced keys (helpers compiled alone).

Goes with the lane's repair_check.py patch request (W3/D/patches/repair_check.diff).
"""

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.facade import Quantity  # noqa: E402
from Gui import surface_keys_params as kp  # noqa: E402

PATH = "Gui/repair_check.py"


def _functions(*names):
    tree = ast.parse((ROOT / PATH).read_text(encoding="utf-8"))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    namespace = {"Quantity": Quantity, "kp": kp, "tr": lambda text: text}
    exec(compile(ast.Module(nodes, []), PATH, "exec"), namespace)  # noqa: S102 - our own source
    return namespace


class Spin:
    def __init__(self, value, suffix=""):
        self._value, self._suffix = value, suffix

    def value(self):
        return self._value

    def suffix(self):
        return self._suffix


class Line:
    def __init__(self, text):
        self._text = text

    def text(self):
        return self._text


class Label:
    def setText(self, text):  # noqa: N802 - Qt name
        self.text = text


class Dock:
    def __init__(self, min_feature=0.0, **extra):
        self._foamcad_min_feature = Spin(min_feature)
        self._foamcad_advanced = Label()
        defaults = {"surface_quality": Line(""), "samples": Spin(8), "min_draft": Spin(0.0, " deg"),
                    "pull_direction": Line(""), "reference": Line(""),
                    "target_size": Spin(0.0, " mm"), "gap": Spin(0.0, " mm")}  # BUG-3491 (W7-X19)
        defaults.update(extra)
        self._foamcad_extra = defaults


class AnalyzeParams(unittest.TestCase):
    def setUp(self):
        ns = _functions("_feature_params", "_advanced_values", "_analyze_params", "_mark_advanced")
        self.params, self.mark = ns["_analyze_params"], ns["_mark_advanced"]

    def test_untouched_dock_sends_nothing(self):
        self.assertEqual(self.params(Dock()), {})

    def test_typed_keys_are_sent(self):
        out = self.params(Dock(0.5, surface_quality=Line("draft"), samples=Spin(12),
                               pull_direction=Line("0, 0, 1")))
        self.assertEqual(float(out["min_feature"]), 0.5)
        self.assertEqual(out["surface_quality"], ["draft"])
        self.assertEqual(out["samples"], 12)
        self.assertEqual(out["pull_direction"], [0.0, 0.0, 1.0])

    def test_a_bad_value_is_refused_with_its_field(self):
        with self.assertRaises(ValueError) as caught:
            self.params(Dock(pull_direction=Line("0, 1")))
        self.assertEqual(caught.exception.field, "pull_direction")

    def test_the_collapsed_group_says_when_it_holds_a_value(self):
        dock = Dock()
        self.mark(dock)
        self.assertEqual(dock._foamcad_advanced.text, "Advanced")
        dock = Dock(samples=Spin(16))
        self.mark(dock)
        self.assertEqual(dock._foamcad_advanced.text, "Advanced (set)")

    def test_every_advanced_key_but_min_feature_gets_a_control(self):
        source = (ROOT / PATH).read_text(encoding="utf-8")
        self.assertIn('kp.ADVANCED["PREP.ANALYZE"]', source)
        self.assertIn('"FoamCADRepair_" + key.name', source)
        self.assertEqual({k.name for k in kp.ADVANCED["PREP.ANALYZE"]} - set(Dock()._foamcad_extra), {"min_feature"})


if __name__ == "__main__":
    unittest.main()
