"""BUG-3645/BUG-3646: 'Clip the view' stayed unticked while a clip was on (Apply) and ticked after the bottom
Clear removed it, so Offset and Flip then acted on the wrong state. The box now mirrors the clip, signals blocked.
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.Console = types.SimpleNamespace(PrintMessage=lambda *a: None, PrintWarning=lambda *a: None,
                                     PrintError=lambda *a: None, PrintLog=lambda *a: None)
_APP.ActiveDocument = None
_APP.Version = lambda: ("1", "0", "0")
_GUI = types.ModuleType("FoamGui")
_GUI.Selection = types.SimpleNamespace(getSelection=lambda: [])
_GUI.addCommand = lambda *a: None
_GUI.getMainWindow = lambda: None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": _GUI})

with _STUBS:
    from Gui import panel  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Box:
    def __init__(self, checked):
        self.checked, self.blocked, self.log = checked, False, []

    def isChecked(self):  # noqa: N802 - Qt API
        return self.checked

    def blockSignals(self, on):  # noqa: N802 - Qt API
        self.blocked = on

    def setChecked(self, on):  # noqa: N802 - Qt API
        self.log.append((on, self.blocked))
        self.checked = on


class _Status:
    def setText(self, _text):  # noqa: N802 - Qt API
        pass


class SectionClipBox(unittest.TestCase):
    def test_box_follows_clip_with_signals_blocked(self):
        dock = types.SimpleNamespace(_foamcad_enabled=_Box(False))
        panel._show_clipping(dock, True)
        panel._show_clipping(dock, True)
        self.assertEqual(dock._foamcad_enabled.log, [(True, True)])
        self.assertFalse(dock._foamcad_enabled.blocked)

    def test_clear_unticks_the_box(self):
        dock = types.SimpleNamespace(_foamcad_enabled=_Box(True), _foamcad_clip=None, _foamcad_status=_Status())
        panel._clear_section(dock)
        self.assertFalse(dock._foamcad_enabled.checked)

    def test_apply_ticks_the_box(self):
        source = Path(panel.__file__).read_text(encoding="utf-8")
        body = source[source.index("def _apply_section("):source.index("def _scene_box(")]
        self.assertIn("_show_clipping(dock, True)", body)


if __name__ == "__main__":
    unittest.main()
