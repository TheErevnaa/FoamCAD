# SPDX-License-Identifier: LGPL-2.1-or-later
"""ISSUE-28: a branch the workflow panel opens keeps one facade (one journal)
for the GUI's commands and the branch's agent session (plain CPython)."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_QT = types.SimpleNamespace(QtCore=types.SimpleNamespace(), QtWidgets=types.SimpleNamespace())
with patch_modules({"PySide": types.SimpleNamespace(**vars(_QT)),
                              "PySide.QtCore": _QT.QtCore, "PySide.QtWidgets": _QT.QtWidgets}):
    from Gui import workflow_panel  # noqa: E402
from Gui import agent_session  # noqa: E402

#: Gui.commands imports FoamCAD; adopt_branch only needs its facade cache.
commands = types.ModuleType("Gui.commands")
commands._SESSIONS = {}


def facade(name="Branch"):
    return types.SimpleNamespace(document=types.SimpleNamespace(Name=name))


class AdoptBranchTests(unittest.TestCase):
    def setUp(self):
        self.started = []
        p = patch_modules({"Gui.commands": commands})
        p.start()
        self.addCleanup(p.stop)
        for target, value in ((commands, "_SESSIONS"), (agent_session, "_LIVE")):
            p = patch.dict(getattr(target, value), clear=True)
            p.start()
            self.addCleanup(p.stop)
        def start(f):
            self.started.append(f)
            live = agent_session._LIVE[f.document.Name] = types.SimpleNamespace(
                facade=f, session_id="s")
            return live

        p = patch.object(agent_session, "start_live_agent_session", start)
        p.start()
        self.addCleanup(p.stop)

    def test_branch_facade_becomes_the_gui_and_agent_facade(self):
        branch = facade()
        with patch.object(agent_session, "automatic_sessions_enabled", lambda: True):
            workflow_panel.adopt_branch(branch)
            workflow_panel.adopt_branch(branch)  # idempotent
        self.assertIs(commands._SESSIONS["Branch"], branch)
        self.assertEqual(self.started, [branch])

    def test_a_session_on_another_facade_is_moved_to_the_branch_one(self):
        branch, other = facade(), facade()
        commands._SESSIONS["Branch"] = other
        agent_session._LIVE["Branch"] = types.SimpleNamespace(facade=other)
        workflow_panel.adopt_branch(branch)
        self.assertIs(commands._SESSIONS["Branch"], branch)
        self.assertIs(agent_session._LIVE["Branch"].facade, branch)

    def test_setting_off_adopts_for_the_gui_only(self):
        branch = facade()
        with patch.object(agent_session, "automatic_sessions_enabled", lambda: False):
            workflow_panel.adopt_branch(branch)
        self.assertIs(commands._SESSIONS["Branch"], branch)
        self.assertEqual(self.started, [])


if __name__ == "__main__":
    unittest.main()
