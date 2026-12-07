# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3225: an open tool panel never refuses an agent's read, and a panel kept open after its commit (D9 C14)
with no new edit does not hold the document; a panel with a typed edit still does (BUG-296)."""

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


class _Dock:
    def __init__(self, visible=True, preview=True, pending=None, summary=False):
        self._visible = visible
        self._foamcad_preview = (lambda: None) if preview else None
        self._foamcad_context_summary = summary
        if pending is not None:
            self._foamcad_pending_edit = pending

    def isVisible(self):  # noqa: N802 - Qt API
        return self._visible


class PanelGuards(unittest.TestCase):
    def test_reads_are_never_guarded(self):
        for op in ("CAD.CAMERA.GET", "CAD.CAMERA.RENDER", "CAD.MEASURE", "DOC.EXPORT.STEP", "QUERY.OBJECTS",
                   "DOC.SAVE"):
            self.assertFalse(agent_session.panel_guards(op), op)

    def test_changes_are_guarded(self):
        for op in ("CAD.CAMERA.SET", "CAD.CAMERA.DELETE", "DIRECT.PULL.PLANAR", "PREP.AUTO"):
            self.assertTrue(agent_session.panel_guards(op), op)


class PanelHoldsDocument(unittest.TestCase):
    def test_no_panel_or_no_preview_holds_nothing(self):
        self.assertFalse(agent_session.panel_holds_document(None))
        self.assertFalse(agent_session.panel_holds_document(_Dock(visible=False)))
        self.assertFalse(agent_session.panel_holds_document(_Dock(preview=False)))
        self.assertFalse(agent_session.panel_holds_document(_Dock(summary=True)))

    def test_a_panel_that_cannot_say_holds_as_before(self):
        self.assertTrue(agent_session.panel_holds_document(_Dock()))

    def test_an_idle_kept_open_panel_holds_nothing(self):
        self.assertFalse(agent_session.panel_holds_document(_Dock(pending=lambda: False)))

    def test_a_typed_edit_holds_the_document(self):
        self.assertTrue(agent_session.panel_holds_document(_Dock(pending=lambda: True)))

    def test_a_panel_being_torn_down_holds(self):
        def broken():
            raise RuntimeError("wrapped C/C++ object has been deleted")

        self.assertTrue(agent_session.panel_holds_document(_Dock(pending=broken)))


class ExecuteGuarded(unittest.TestCase):
    def run_request(self, operation_id, panel="Camera"):
        session = agent_session.LiveAgentSession.__new__(agent_session.LiveAgentSession)
        session.facade = types.SimpleNamespace(document=types.SimpleNamespace(Name="Doc1"))
        session.service = types.SimpleNamespace(revision="rev_1")
        ran = []
        session._execute_unguarded = lambda request: ran.append(request.operation_id) or "ran"
        request = ApiRequest.from_dict({"operation_id": operation_id, "mode": "execute", "session_id": "s"})
        with patch.object(agent_session, "open_tool_panel", lambda: panel):
            response = session._execute_guarded(request)
        return ran, response

    def test_get_runs_beside_a_panel_holding_an_edit(self):
        ran, response = self.run_request("CAD.CAMERA.GET")
        self.assertEqual((ran, response), (["CAD.CAMERA.GET"], "ran"))

    def test_set_is_refused_while_a_panel_holds_an_edit(self):
        ran, response = self.run_request("CAD.CAMERA.SET")
        self.assertEqual(ran, [])
        error = response.to_dict()["errors"][0]
        self.assertEqual(error["code"], "BUSY_DOCUMENT")
        self.assertEqual(error["details"]["reason"], "tool_panel_open")

    def test_set_runs_when_no_panel_holds_the_document(self):
        ran, response = self.run_request("CAD.CAMERA.SET", panel="")
        self.assertEqual((ran, response), (["CAD.CAMERA.SET"], "ran"))


if __name__ == "__main__":
    unittest.main()
