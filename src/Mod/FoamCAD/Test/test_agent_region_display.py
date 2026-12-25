# SPDX-License-Identifier: LGPL-2.1-or-later
"""A live agent's view update must not change its committed response."""

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


_MODULE_DIR = Path(__file__).resolve().parents[1]
if str(_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULE_DIR))

from contextlib import contextmanager

from Gui.agent_session import LiveAgentSession


class _History:
    """Stands in for the installed HistoryObserver and logs the calls."""

    def __init__(self, events):
        self.events = events

    def reconcile(self, document, label):
        self.events.append(("reconcile", label))

    @contextmanager
    def suspend(self, document):
        self.events.append(("suspend", document))
        yield
        self.events.append(("resume", document))


class TestAgentRegionDisplay(unittest.TestCase):
    def setUp(self):
        # Imported here, not at load time: other test modules re-import foamcad
        # while tests load, and test_history_observer needs the fresh copy.
        from Gui import history_observer

        self.history = []
        patcher = patch.object(history_observer, "_INSTANCE", _History(self.history))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_agent_step_is_reconciled_then_suspended_like_a_gui_command(self):
        # A live agent step recorded once (plan 2.2): without this the
        # facade's own transaction commit was journaled again as a native edit.
        document = types.SimpleNamespace(Name="Doc", HasPendingTransaction=False)  # a live document has a Name (BUG-4358)
        bridge = types.ModuleType("Gui.sketch_surface")
        bridge.ensure_document_region_displays = lambda doc: self.history.append(("view", doc))
        with patch_modules({"Gui.sketch_surface": bridge}):
            self.make_agent(document)._dispatch(
                lambda: self.history.append(("commit", document)))
        self.assertEqual(self.history, [
            ("reconcile", "Native changes before agent command"),
            ("suspend", document), ("commit", document), ("view", document),
            ("resume", document)])

    def make_agent(self, document):
        agent = object.__new__(LiveAgentSession)
        agent.facade = types.SimpleNamespace(document=document)
        agent._dispatcher = types.SimpleNamespace(call=lambda callback: callback())
        return agent

    def test_revision_read_reconciles_native_edits_on_the_owner_thread_only(self):
        # BUG-105: the revision an agent read after a native edit predated the
        # edit's reconcile, so its next request was refused once as stale.
        document = types.SimpleNamespace(Name="Doc", HasPendingTransaction=False)  # a live document has a Name (BUG-4358)
        agent = self.make_agent(document)
        agent._dispatcher.on_owner_thread = lambda: True
        agent._reconcile_native()
        self.assertEqual(self.history, [("reconcile", "Native changes before agent command")])
        agent._dispatcher.on_owner_thread = lambda: False  # an IPC worker: no FoamCAD access
        agent._reconcile_native()
        self.assertEqual(len(self.history), 1)

    def test_region_view_initializes_before_response(self):
        document = types.SimpleNamespace(Name="Doc", HasPendingTransaction=False)  # a live document has a Name (BUG-4358)
        events = []
        bridge = types.ModuleType("Gui.sketch_surface")
        bridge.ensure_document_region_displays = lambda doc: events.append(("view", doc))
        with patch_modules({"Gui.sketch_surface": bridge}):
            value = self.make_agent(document)._dispatch(
                lambda: events.append(("commit", document)) or "committed"
            )
        self.assertEqual(value, "committed")
        self.assertEqual(events, [("commit", document), ("view", document)])

    def test_view_error_does_not_turn_commit_into_transport_failure(self):
        bridge = types.ModuleType("Gui.sketch_surface")
        def fail(_document):
            raise RuntimeError("display unavailable")
        bridge.ensure_document_region_displays = fail
        warnings = []
        foamcad = types.ModuleType("FoamApp")
        foamcad.Console = types.SimpleNamespace(PrintWarning=warnings.append)
        with patch_modules({"Gui.sketch_surface": bridge, "FoamApp": foamcad}):
            value = self.make_agent(None)._dispatch(lambda: "committed")
        self.assertEqual(value, "committed")
        self.assertEqual(len(warnings), 1)
        self.assertIn("display unavailable", warnings[0])


if __name__ == "__main__":
    unittest.main()
