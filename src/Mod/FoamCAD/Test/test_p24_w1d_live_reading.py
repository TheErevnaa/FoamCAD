# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2849: an analysis panel's live reading that falls due after the panel closed stops instead of reading the
retired form (AttributeError '_foamcad_values', crash reports in the PLAN-023 audit).

Pure Python: ``_live_reading`` is read from the source and run with a stand-in QTimer and dock; the close is what
``options_host._retire`` does to the dock (its ``_foamcad_*`` attributes dropped, ``_foamcad_retired`` set).
"""
from __future__ import annotations

import ast
import sys
import types
import unittest
from pathlib import Path

_SOURCE = Path(__file__).resolve().parents[1] / "Gui" / "commands_surface.py"


class _Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class _Timer:
    made = []

    def __init__(self, parent=None):
        self.timeout, self.active = _Signal(), False
        _Timer.made.append(self)

    def setSingleShot(self, _on):  # noqa: N802 - Qt API
        pass

    def setInterval(self, _ms):  # noqa: N802 - Qt API
        pass

    def start(self):
        self.active = True

    def stop(self):
        self.active = False

    def fire(self):
        self.active = False
        self.timeout.emit()


class _Field:
    def __init__(self):
        self.valueChanged = _Signal()


class _Status:
    def __init__(self):
        self.text = ""

    def setText(self, text):  # noqa: N802 - Qt API
        self.text = text


class _Dock:
    def __init__(self):
        self.field = _Field()
        self._foamcad_fields = {"samples": (self.field, None)}
        self._foamcad_values = lambda: {"samples": 64}
        self._foamcad_status = _Status()

    def retire(self):
        """What options_host._retire leaves of the dock's Python side."""
        for name in [k for k in vars(self) if k.startswith("_foamcad_")]:
            delattr(self, name)
        self._foamcad_retired = True


def _live_reading():
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_live_reading")
    namespace = {"_LIVE_DELAY_MS": 400}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(_SOURCE), "exec"), namespace)
    return namespace["_live_reading"]


class LiveReadingAfterClose(unittest.TestCase):
    def setUp(self):
        qtcore = types.SimpleNamespace(QTimer=_Timer)
        self._saved = sys.modules.get("PySide")
        sys.modules["PySide"] = types.SimpleNamespace(QtCore=qtcore)
        _Timer.made.clear()

    def tearDown(self):
        if self._saved is None:
            sys.modules.pop("PySide", None)
        else:
            sys.modules["PySide"] = self._saved

    def test_an_open_panel_reads_after_an_edit(self):
        readings, dock = [], _Dock()
        _live_reading()(dock, readings.append)
        timer = _Timer.made[-1]
        timer.fire()                      # the reading at open
        dock.field.valueChanged.emit(65)  # an edit restarts the delay
        self.assertTrue(timer.active)
        timer.fire()
        self.assertEqual(readings, [{"samples": 64}, {"samples": 64}])

    def test_a_reading_due_when_the_panel_closes_stops_without_reading(self):
        readings, dock = [], _Dock()
        _live_reading()(dock, readings.append)
        timer = _Timer.made[-1]
        timer.fire()
        dock.field.valueChanged.emit(65)  # edit ...
        dock.retire()                     # ... then close within the delay
        timer.fire()                      # raised AttributeError '_foamcad_values' before BUG-2849
        self.assertEqual(readings, [{"samples": 64}])
        self.assertFalse(timer.active)
        dock.field.valueChanged.emit(66)  # a late signal of a widget still alive restarts it, and it stops again
        timer.fire()
        self.assertEqual(readings, [{"samples": 64}])


if __name__ == "__main__":
    unittest.main()
