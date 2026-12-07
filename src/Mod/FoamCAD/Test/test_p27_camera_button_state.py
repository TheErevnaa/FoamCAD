"""BUG-3654: the ribbon Perspective split button showed no sign of which camera mode is on.

The stock Std_PerspectiveCamera / Std_OrthographicCamera QActions are checkable and their isActive keeps the
check in step with the view's camera; the ribbon now mirrors that check on its button.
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
_APP.ActiveDocument = None
_APP.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                                     PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_APP.addDocumentObserver = lambda *_: None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": types.ModuleType("FoamGui")})

with _STUBS:
    from Gui import ribbon  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Action:
    def __init__(self, checked, checkable=True):
        self._checked, self._checkable = checked, checkable

    def isChecked(self):  # noqa: N802 - Qt API
        return self._checked

    def isCheckable(self):  # noqa: N802 - Qt API
        return self._checkable


class CameraButtonState(unittest.TestCase):
    def test_camera_buttons_follow_their_action(self):
        for name in ("Std_PerspectiveCamera", "Std_OrthographicCamera"):
            for state in (True, False):
                with self.subTest(name=name, state=state):
                    self.assertIs(ribbon._action_checked(name, _Action(state)), state)

    def test_other_commands_and_plain_actions_stay_plain(self):
        self.assertIsNone(ribbon._action_checked("Std_ViewFitAll", _Action(True)))
        self.assertIsNone(ribbon._action_checked("Std_PerspectiveCamera", _Action(True, checkable=False)))
        self.assertIsNone(ribbon._action_checked("Std_PerspectiveCamera", None))

    def test_ribbon_pass_uses_it(self):
        source = Path(ribbon.__file__).read_text(encoding="utf-8")
        self.assertIn("checked = _action_checked(name, action)", source)


if __name__ == "__main__":
    unittest.main()
