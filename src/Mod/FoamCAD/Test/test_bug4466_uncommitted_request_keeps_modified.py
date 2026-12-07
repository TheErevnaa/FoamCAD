# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4466: a failed session_execute (CAD.PRIMITIVE.CREATE with unitless numbers, INVALID_INPUT) left the document
marked modified although nothing was committed (ERE-3, OWNER-ITEMS-20261203).

Before the facade refused the parameters, the session's base checkpoint (`SessionRecorder.before` ->
`WorkflowService.checkpoint`) wrote the workflow property, which marks the document modified. BUG-4407 kept the mark
only around reads; now any request that commits no revision leaves every document's mark as it found it. A request
that commits keeps the mark, and one handed to a worker (no revisions yet) is left to its own commit.

R29 (ERE-3, build 18aa327e2a) reopened it: CAD.PRIMITIVE.CREATE is routed to a worker, so `_execute_guarded` got
the pending job (no revisions) and left the mark, and the worker's refusal finished later on the owner thread with
nothing restoring it. Now the base checkpoint itself runs inside the host's `keep_modified` (`AsyncRefusalTests`), so it
never marks the document, whichever way the request ends.

Plain CPython: the fakes of test_bug4397_read_keeps_transaction and the owner/offload fakes of test_async_mcp.
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from _module_stubs import patch_modules
except ImportError:  # run as the Test package
    from Test._module_stubs import patch_modules
try:
    from test_bug4397_read_keeps_transaction import FakeApp, FakeDocument, FakeGuiDocument
except ImportError:  # run as the Test package
    from Test.test_bug4397_read_keeps_transaction import FakeApp, FakeDocument, FakeGuiDocument


class UncommittedRequestTests(unittest.TestCase):
    def setUp(self):
        self.app = FakeApp()
        self.gui_doc = FakeGuiDocument()
        gui = types.ModuleType("FoamGui")
        gui.getDocument = lambda name: self.gui_doc if name == "Doc" else None
        patcher = patch_modules({"FoamApp": self.app, "FoamGui": gui})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.doc = FakeDocument(self.app)

    def run_request(self, operation_id, response):
        from Gui.agent_session import LiveAgentSession

        agent = object.__new__(LiveAgentSession)
        agent.facade = types.SimpleNamespace(document=self.doc)
        agent._frame_import = lambda request, response: None

        def execute(request):
            self.gui_doc.Modified = True  # the base checkpoint wrote the workflow property
            return response
        agent._execute_unguarded = execute
        with mock.patch("Gui.agent_session.open_tool_panel", return_value=""):
            return agent._execute_guarded(types.SimpleNamespace(mode="execute", operation_id=operation_id,
                                                                request_id="r"))

    def test_bug4466_a_refused_create_leaves_a_clean_document_clean(self):
        from foamcad.agent.errors import CadApiError, ErrorCode
        from foamcad.agent.protocol import ApiResponse

        refused = ApiResponse.from_error("CAD.PRIMITIVE.CREATE", CadApiError(
            ErrorCode.INVALID_INPUT, "length: a bare number has no unit"), revision="rev_7")
        self.run_request("CAD.PRIMITIVE.CREATE", refused)
        self.assertFalse(self.gui_doc.Modified, "a refused request marked the document modified")

    def test_a_document_already_modified_stays_modified(self):
        self.gui_doc.Modified = True
        self.run_request("CAD.PRIMITIVE.CREATE", types.SimpleNamespace(before_revision="r1", after_revision="r1"))
        self.assertTrue(self.gui_doc.Modified)

    def test_a_committed_request_keeps_the_mark(self):
        self.run_request("CAD.PRIMITIVE.CREATE", types.SimpleNamespace(before_revision="r1", after_revision="r2"))
        self.assertTrue(self.gui_doc.Modified)

    def test_a_request_handed_to_a_worker_is_left_to_its_commit(self):
        self.run_request("CAD.BOOLEAN.FUSE", types.SimpleNamespace(job_id="job-1"))  # no revisions yet
        self.assertTrue(self.gui_doc.Modified)


class AsyncRefusalTests(unittest.TestCase):
    """BUG-4466 (R29): the request runs in a worker and is refused there, after `_execute_guarded` returned."""

    def setUp(self):
        try:
            from test_async_mcp import FakeOffload, Owner
        except ImportError:  # run as the Test package
            from Test.test_async_mcp import FakeOffload, Owner
        from foamcad.agent.session import SessionService

        self.app = FakeApp()
        self.gui_doc = FakeGuiDocument()
        gui = types.ModuleType("FoamGui")
        gui.getDocument = lambda name: self.gui_doc if name == "Doc" else None
        patcher = patch_modules({"FoamApp": self.app, "FoamGui": gui})
        patcher.start()
        self.addCleanup(patcher.stop)
        FakeDocument(self.app)
        self.facade = types.SimpleNamespace(head="r0", document=types.SimpleNamespace(Name="Doc"))
        self.owner = Owner()
        self.addCleanup(self.owner.stop)
        self.offload = FakeOffload(self.facade, self.owner)
        self.service = SessionService(self.facade, owner_mode="headless")
        self.addCleanup(self.service.close)
        self.service.set_owner_dispatcher(self.owner.call)
        self.service.offload_submitter = self.offload.submit
        gui_doc = self.gui_doc

        class CheckpointingRecorder:
            def before(self, revision):
                gui_doc.Modified = True  # WorkflowService.checkpoint wrote the workflow property

            def record(self, *args, **kwargs):
                pass

        self.service.recorder = CheckpointingRecorder()

    def refuse_in_worker(self):
        import threading

        from foamcad.agent.protocol import ApiRequest
        from foamcad.offload.states import JobOutcome

        box = []
        request = ApiRequest(operation_id="CAD.PRIMITIVE.CREATE", params={"kind": "box", "height": 10},
                             expected_revision="r0", request_id="req-unitless", mode="execute")
        thread = threading.Thread(target=lambda: box.append(self.service.execute_command(request)), daemon=True)
        thread.start()
        job = self.offload.wait_submitted()
        job.result = types.SimpleNamespace(
            status=types.SimpleNamespace(value="FAILED"), succeeded=False, error_code="INVALID_INPUT",
            message="CAD.PRIMITIVE.CREATE: height must be a length Quantity (e.g. 10 mm); got int 10",
            warnings=[], created=[], modified=[], deleted=[])
        self.offload.finish(job, JobOutcome.COMMAND_REFUSED, "refused")
        thread.join(5)
        return box[0]

    def live_guard(self):
        """What `LiveAgentSession.__init__` gives its service (nothing before the fix)."""
        import inspect

        from Gui import agent_session

        if "keep_modified = _keeping_modified" in inspect.getsource(agent_session.LiveAgentSession.__init__):
            self.service.keep_modified = agent_session._keeping_modified

    def test_bug4466_a_create_refused_in_a_worker_leaves_a_clean_document_clean(self):
        self.live_guard()
        response = self.refuse_in_worker()
        self.assertFalse(response.ok)
        self.assertEqual(response.before_revision, response.after_revision)
        self.assertFalse(self.gui_doc.Modified, "a request refused in a worker marked the document modified")

    def test_a_modified_document_stays_modified_through_the_checkpoint(self):
        self.gui_doc.Modified = True
        self.live_guard()
        self.refuse_in_worker()
        self.assertTrue(self.gui_doc.Modified)


if __name__ == "__main__":
    unittest.main()
