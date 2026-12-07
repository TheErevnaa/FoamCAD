# SPDX-License-Identifier: LGPL-2.1-or-later
"""Agent proposals of human_review_required ops (MCP plan P7, owner decision D4).

A proposal never commits without a GUI confirmation; a confirmed one commits
exactly once; a proposal whose model moved is stale. Real Facade and capability
matrix, a stand-in handler. `Test/mcp_history_mixed_gui_check.py` drives the
GUI panel.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.errors import CadApiError, ErrorCode  # noqa: E402
from foamcad.agent.protocol import ApiRequest  # noqa: E402
from foamcad.agent.session import SessionService  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Quantity, Source  # noqa: E402
from foamcad.facade import params  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic.region import RegionTable  # noqa: E402

OP = "SEM.AUTO_GROUP"


class ProposalTests(unittest.TestCase):
    def setUp(self):
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
        self.runs = []
        self.facade.register(OP, lambda ctx: self.runs.append(ctx.command.actor))
        self.facade.register("CAD.PRIMITIVE.CREATE", lambda ctx: None)
        self.facade.register("SEM.REVIEW.RESOLVE", lambda ctx: None)
        from unittest import mock
        declared = mock.patch.dict(params.DECLARED)  # the stand-in reads no keys
        declared.start()
        self.addCleanup(declared.stop)
        params.DECLARED.pop(OP, None)
        self.service = SessionService(self.facade, session_id="prop", owner_mode="live_gui")
        self.service.set_owner_dispatcher(lambda callback: callback())
        self.seen = []
        self.service.proposals.listener = lambda p: self.seen.append(p.status)

    def _propose(self, op=OP):
        return self.service.propose(ApiRequest(operation_id=op, params={},
                                               expected_revision=str(self.facade.head)), "group the inlets")

    def test_the_agent_cannot_execute_it(self):
        result = self.facade.execute(Command(command_id=OP, actor=Actor.AGENT, source=Source.API,
                                             expected_revision=self.facade.head, idempotency_key="a"))
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("human", result.message.lower())
        self.assertIn("proposal_submit", result.message)

    def test_a_proposal_never_commits_without_confirmation(self):
        head = self.facade.head
        proposal = self._propose()
        self.assertEqual(proposal["status"], "pending")
        self.assertEqual(proposal["preview"]["status"], "PLANNED")
        self.assertEqual(proposal["rationale"], "group the inlets")
        self.assertEqual(self.facade.head, head)
        self.assertEqual(self.runs, [Actor.AGENT])        # the dry run only
        self.assertEqual(self.seen, ["pending"])
        self.assertEqual(self.service.proposal_status()["proposals"][0]["status"], "pending")

    def test_a_confirmed_proposal_commits_exactly_once(self):
        proposal = self._propose()
        head = self.facade.head
        result = self.service.confirm_proposal(proposal["proposal_id"])
        self.assertTrue(result["new_revision"])
        self.assertEqual(result["status"], "REQUIRES_REVIEW")   # advisory: its result still enters review
        self.assertNotEqual(self.facade.head, head)
        self.assertEqual(self.runs, [Actor.AGENT, Actor.USER])
        with self.assertRaises(CadApiError) as again:
            self.service.confirm_proposal(proposal["proposal_id"])
        self.assertIn("at most once", again.exception.message)
        self.assertEqual(self.runs, [Actor.AGENT, Actor.USER])
        status = self.service.proposal_status(proposal["proposal_id"])
        self.assertEqual(status["status"], "committed")
        self.assertEqual(status["result"]["new_revision"], result["new_revision"])
        events = [e["data"]["status"] for e in self.service.get_events() if e["event_type"] == "PROPOSAL"]
        self.assertEqual(events, ["pending", "committed"])

    def test_a_moved_model_makes_it_stale(self):
        proposal = self._propose()
        self.facade.execute(Command(command_id="CAD.PRIMITIVE.CREATE", actor=Actor.USER, source=Source.GUI,
                                    expected_revision=self.facade.head, idempotency_key="b",
                                    params={"kind": "box", "length": Quantity(1.0, "mm")}))
        with self.assertRaises(CadApiError) as caught:
            self.service.confirm_proposal(proposal["proposal_id"])
        self.assertIs(caught.exception.code, ErrorCode.STALE_REVISION)
        self.assertEqual(self.service.proposal_status(proposal["proposal_id"])["status"], "stale")
        self.assertEqual(self.runs, [Actor.AGENT])

    def test_reject(self):
        proposal = self._propose()
        self.service.reject_proposal(proposal["proposal_id"], reason="not now")
        with self.assertRaises(CadApiError):
            self.service.confirm_proposal(proposal["proposal_id"])
        self.assertEqual(self.runs, [Actor.AGENT])

    def test_only_human_review_ops_are_proposed(self):
        for op in ("SEM.REVIEW.RESOLVE", "CAD.PRIMITIVE.CREATE"):
            with self.subTest(op=op), self.assertRaises(CadApiError) as caught:
                self._propose(op)
            self.assertIs(caught.exception.code, ErrorCode.INVALID_INPUT)

    def test_headless_session_refuses(self):
        headless = SessionService(self.facade, session_id="headless")
        with self.assertRaises(CadApiError) as caught:
            headless.propose(ApiRequest(operation_id=OP, params={}))
        self.assertIs(caught.exception.code, ErrorCode.UNSUPPORTED_OPERATION)

    def test_ipc_has_no_confirm(self):
        source = (Path(__file__).resolve().parents[1] / "foamcad" / "agent" / "session.py").read_text(encoding="utf-8")
        self.assertNotIn('cmd_type == "confirm', source)
        self.assertNotIn("confirm_proposal", source.split("class SessionServer", 1)[1])

    def test_agent_dry_run_is_allowed_and_ok(self):
        response = self.service.execute_command(ApiRequest(operation_id=OP, params={}, mode="dry_run"))
        self.assertTrue(response.ok, response.errors)       # NEW-12
        self.assertEqual(response.status, "PLANNED")


if __name__ == "__main__":
    unittest.main()
