# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane A4, owner decision D20 (BUG-3737/3971): a Move or Pull that changes nothing is a quiet note.

Lane A2 refused such a step as ROLLED_BACK ("No change ... nothing was committed"), which the GUI said as an error
and MCP as isError. Now the facade aborts the transaction (no undo step, empty or not), creates no revision and
returns COMMITTED (PLANNED for a dry run) with a ``no_change`` artifact; the GUI says it as a plain status note.
Runs without FoamCAD.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.mcp import failed_result  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, LifecycleState, Source  # noqa: E402
from foamcad.facade.envelope import EntityRef  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

TEXT = ("DIRECT.MOVE.BODY: No change: K08 would be exactly as before (same shape and place), so nothing was "
        "committed. Give a non-zero distance or angle, or pick a face the tool can move.")


class _Doc:
    Name = "doc"
    Objects = []
    UndoMode = 1

    def __init__(self):
        self.calls = []

    def openTransaction(self, label):
        self.calls.append("open")

    def commitTransaction(self):
        self.calls.append("commit")

    def abortTransaction(self):
        self.calls.append("abort")


class NoChangeNote(unittest.TestCase):
    def setUp(self):
        self.doc = _Doc()
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal(),
                             document=self.doc)

        def handler(ctx):
            ctx.modified.append(EntityRef(kind="object", identifier="K08"))

        self.facade.register("DIRECT.MOVE.BODY", handler)
        self.facade._noop_rule = lambda ctx, shapes_before: TEXT  # A2's detection, tested in test_p27a2_messages
        self.facade._tolerance_rule = lambda ctx, shapes_before: self.fail("a no-change step is not judged further")

    def run_move(self, mode=ExecutionMode.EXECUTE):
        command = Command(command_id="DIRECT.MOVE.BODY", actor=Actor.USER, source=Source.GUI,
                          expected_revision=self.facade.head, idempotency_key=f"k-{mode.value}",
                          params={"base": "K08"}, mode=mode)
        return self.facade.execute(command)

    def test_no_change_is_a_success_without_revision_or_undo_step(self):
        head = self.facade.head
        result = self.run_move()
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        self.assertIsNone(result.new_revision)
        self.assertEqual(self.facade.head, head)
        self.assertEqual((result.created, result.modified, result.deleted), ([], [], []))
        self.assertEqual(result.error_code, "")
        self.assertEqual(result.message, TEXT)
        self.assertIn("no_change", [a.kind for a in result.artifacts])
        self.assertEqual(self.doc.calls, ["open", "abort"])  # opened for the handler, aborted: no step left
        self.assertEqual(result.history[-1], LifecycleState.COMMITTED)
        entry = list(self.facade.journal)[-1]
        self.assertEqual((entry.status, entry.idempotency_key, entry.modified), ("COMMITTED", "", []))

    def test_mcp_reads_it_as_not_an_error(self):
        value = {**self.run_move().to_dict(), "ok": True}
        self.assertFalse(failed_result("session_execute", value))
        self.assertIn("No change", value["message"])

    def test_dry_run_is_planned_not_refused(self):
        result = self.run_move(ExecutionMode.DRY_RUN)
        self.assertIs(result.status, LifecycleState.PLANNED, result.message)
        self.assertIn("no_change", [a.kind for a in result.artifacts])
        self.assertEqual(self.doc.calls, ["open", "abort"])


class GuiNote(unittest.TestCase):
    """The GUI's report line and panel text are the plain note (`statusbar.user_message`, not `user_error`)."""

    def setUp(self):
        from Gui import result_text
        self.result_text = result_text

    def test_report_line_and_panel_text(self):
        result = SimpleNamespace(status=LifecycleState.COMMITTED, command_id="DIRECT.MOVE.BODY", message=TEXT,
                                 artifacts=[SimpleNamespace(kind="no_change", payload={"reason": TEXT})],
                                 created=[], modified=[], deleted=[], warnings=[], succeeded=True)
        line = self.result_text.report_line(result)
        self.assertIn("No change", line)
        self.assertNotIn("DIRECT.MOVE.BODY", line)
        self.assertNotIn("done", line)
        source = (Path(__file__).resolve().parents[1] / "Gui" / "options_host.py").read_text(encoding="utf-8")
        self.assertIn("no_change_line(result) or kernel_words(message)", source)

    def test_other_results_unchanged(self):
        result = SimpleNamespace(status=LifecycleState.COMMITTED, command_id="DIRECT.MOVE.BODY", message="",
                                 artifacts=[], created=[], modified=[], deleted=[])
        self.assertEqual(self.result_text.no_change_line(result), "")


if __name__ == "__main__":
    unittest.main()
