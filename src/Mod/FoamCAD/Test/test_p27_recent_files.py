"""BUG-3860: File > Recent holds ten files by default (stock four), and files opened or saved under a new name
through MCP are recorded as the menu commands record them (plain CPython; the C++ default is a source guard)."""

import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import agent_session, save_driver, save_recovery  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_GUI = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "Gui"))


class RecentFiles(unittest.TestCase):
    def test_default_is_ten(self):
        with open(os.path.join(_GUI, "Action.cpp"), encoding="utf-8") as handle:
            action = handle.read()
        constructor = action[action.index("RecentFilesAction::RecentFilesAction("):]
        self.assertIn("visibleItems(10)", constructor[:constructor.index("{")])
        with open(os.path.join(_GUI, "PreferencePages", "DlgSettingsGeneral.cpp"), encoding="utf-8") as handle:
            self.assertIn('GetInt("RecentFiles", 10)', handle.read())
        group = types.SimpleNamespace(GetInt=lambda _name, default: default,
                                      GetString=lambda name, _d: name if name in ("MRU0", "MRU9") else "")
        stub = types.SimpleNamespace(ParamGet=lambda _path: group)
        with mock.patch.object(save_recovery, "FoamApp", stub):
            self.assertEqual(save_recovery.recent_files(), ["MRU0", "MRU9"])

    def test_mcp_open_and_save_as_are_recorded(self):
        recorded = []
        saved = types.SimpleNamespace(Name="Doc", FileName="old.foamcad", Label="old")

        def save_as(path):
            saved.FileName = path
        saved.saveAs = save_as
        foam = types.ModuleType("FoamApp")
        foam.openDocument = lambda path: types.SimpleNamespace(Name="Opened")
        foam.getDocument = lambda _name: saved
        gui = types.ModuleType("FoamGui")
        gui.getDocument = lambda _name: None
        host = agent_session._GuiAppHost.__new__(agent_session._GuiAppHost)
        with patch_modules({"FoamApp": foam, "FoamGui": gui}), \
                mock.patch.object(save_driver, "add_recent_file", recorded.append):
            self.assertEqual(host.open_document("C:/m/part.foamcad"), "Opened")
            host.save_document("Doc", "C:/m/new.foamcad")
        self.assertEqual(recorded, ["C:/m/part.foamcad", "C:/m/new.foamcad"])


if __name__ == "__main__":
    unittest.main()
