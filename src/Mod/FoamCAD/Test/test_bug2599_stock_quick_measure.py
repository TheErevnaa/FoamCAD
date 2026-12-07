# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2599: FoamCAD's status bar retires Measure's stock QuickMeasure label.

QuickMeasure measures only while its label (`rightSideLabel`) is visible, and on the 2172-face pavilion its native
area computation (Measure::Measurement::area -> BRepGProp) was a 330-830 ms GUI turn after each pick; FoamCAD's own
measurement zone already shows the reading. The label's setVisible stores QuickMeasureEnabled, so the user's value
is put back: hiding it is a session state, not a preference change. Plain CPython: the function is read from source.
"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

_SOURCE = Path(__file__).resolve().parents[1] / "Gui" / "statusbar.py"
_NAMES = ("STOCK_QUICK_MEASURE", "STOCK_QUICK_MEASURE_PARAM", "retire_stock_quick_measure")


def _load():
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8"))
    body = [node for node in tree.body
            if (isinstance(node, ast.FunctionDef) and node.name in _NAMES)
            or (isinstance(node, ast.Assign) and any(getattr(t, "id", "") in _NAMES for t in node.targets))]
    namespace = {}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(_SOURCE), "exec"), namespace)
    return namespace


class _Group:
    def __init__(self, bools):
        self.bools = dict(bools)

    def GetBools(self):  # noqa: N802 - FoamApp parameter API
        return list(self.bools)

    def GetBool(self, name, default):  # noqa: N802
        return self.bools.get(name, default)

    def SetBool(self, name, value):  # noqa: N802
        self.bools[name] = value

    def RemBool(self, name):  # noqa: N802
        self.bools.pop(name, None)


class _Label:
    """StatusBarLabel: hiding it writes QuickMeasureEnabled = False (Gui/StatusBarLabel.cpp setVisible)."""

    def __init__(self, group, hidden=False):
        self.group, self.hidden = group, hidden

    def isHidden(self):  # noqa: N802 - Qt API
        return self.hidden

    def hide(self):
        self.group.SetBool("QuickMeasureEnabled", False)
        self.hidden = True


class RetireStockQuickMeasure(unittest.TestCase):
    def setUp(self):
        self.ns = _load()

    def test_the_label_is_hidden_and_an_unset_preference_stays_unset(self):
        group = _Group({})
        label = _Label(group)
        self.assertTrue(self.ns["retire_stock_quick_measure"](label, group))
        self.assertTrue(label.hidden, "hidden: QuickMeasure::shouldMeasure then never measures")
        self.assertEqual(group.bools, {})

    def test_a_stored_preference_keeps_its_value(self):
        group = _Group({"QuickMeasureEnabled": True, "Other": False})
        label = _Label(group)
        self.ns["retire_stock_quick_measure"](label, group)
        self.assertEqual(group.bools, {"QuickMeasureEnabled": True, "Other": False})

    def test_an_already_hidden_or_missing_label_is_left_alone(self):
        group = _Group({"QuickMeasureEnabled": False})
        self.assertFalse(self.ns["retire_stock_quick_measure"](_Label(group, hidden=True), group))
        self.assertFalse(self.ns["retire_stock_quick_measure"](None, group))
        self.assertEqual(group.bools, {"QuickMeasureEnabled": False})

    def test_the_status_bar_install_retires_it(self):
        source = _SOURCE.read_text(encoding="utf-8")
        install = source[source.index("def install_statusbar"):]
        end = install.find("\ndef ", 1)
        install = install if end < 0 else install[:end]
        self.assertIn("retire_stock_quick_measure(bar.findChild(QtWidgets.QLabel, STOCK_QUICK_MEASURE)", install)
        self.assertEqual(self.ns["STOCK_QUICK_MEASURE"], "rightSideLabel")
        self.assertEqual(self.ns["STOCK_QUICK_MEASURE_PARAM"][1], "QuickMeasureEnabled")


if __name__ == "__main__":
    unittest.main()
