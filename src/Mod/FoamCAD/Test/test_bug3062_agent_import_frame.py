# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3062: an agent DOC.IMPORT.* that commits frames the document's view, as GUI File > Import does."""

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

from Gui import agent_session  # noqa: E402
from foamcad.agent.protocol import ApiRequest  # noqa: E402


class _Response:
    def __init__(self, status):
        self.status = status


class AgentImportFrame(unittest.TestCase):
    def run_request(self, operation_id, status, mode="execute"):
        framed = []
        native = types.ModuleType("Gui.native_calls")
        native.frame = lambda name, always=False: framed.append((name, always))
        session = agent_session.LiveAgentSession.__new__(agent_session.LiveAgentSession)
        session.facade = types.SimpleNamespace(document=types.SimpleNamespace(Name="Doc7"))
        response = _Response(status)
        session._execute_unguarded = lambda request: response
        request = ApiRequest.from_dict({"operation_id": operation_id, "mode": mode, "session_id": "s"})
        with patch_modules({"Gui.native_calls": native}), patch.object(agent_session, "open_tool_panel", lambda: ""):
            self.assertIs(session._execute_guarded(request), response)
        return framed

    def test_committed_import_is_framed_always(self):
        for op in ("DOC.IMPORT.STEP", "DOC.IMPORT.STL", "DOC.IMPORT.BREP"):
            self.assertEqual(self.run_request(op, "COMMITTED"), [("Doc7", True)], op)
        self.assertEqual(self.run_request("DOC.IMPORT.IGES", "REQUIRES_REVIEW"), [("Doc7", True)])

    def test_scheduled_import_is_framed_on_the_owner_thread_once_finished(self):
        import threading

        framed, timers = [], []
        native = types.ModuleType("Gui.native_calls")
        native.frame = lambda name, always=False: framed.append((name, always))
        session = agent_session.LiveAgentSession.__new__(agent_session.LiveAgentSession)
        session.facade = types.SimpleNamespace(document=types.SimpleNamespace(Name="Doc8"))
        pending = types.SimpleNamespace(finished=threading.Event(), response=None)
        request = ApiRequest.from_dict({"operation_id": "DOC.IMPORT.STEP", "session_id": "s"})
        with patch_modules({"Gui.native_calls": native}), \
                patch.object(agent_session, "_later", lambda ms, fn: timers.append(fn)):
            session._frame_import(request, pending)
            timers.pop()()  # the owner-thread timer fires while the import still runs
            self.assertEqual(framed, [])  # not before the scheduler finished it
            pending.response = _Response("COMMITTED")
            pending.finished.set()
            timers.pop()()
        self.assertEqual((framed, timers), ([("Doc8", True)], []))

    def test_nothing_else_is_framed(self):
        self.assertEqual(self.run_request("DOC.IMPORT.STEP", "FAILED"), [])
        self.assertEqual(self.run_request("DOC.IMPORT.STEP", "COMMITTED", mode="dry_run"), [])
        self.assertEqual(self.run_request("CAD.BOX", "COMMITTED"), [])


if __name__ == "__main__":
    unittest.main()
