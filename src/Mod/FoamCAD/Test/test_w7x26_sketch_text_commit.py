# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X26 (BUG-3497): a background commit is waited for, never read early, and never lost to a later Esc.

The Sketch Text dialog's OK hands CAD.SKETCH.TEXT to a worker (2D.2); its undo step lands when the worker ends. The
dialog did not track that command: Esc or Cancel closed the dialog while it ran and the text was still added later
(or rolled back against a model that had moved on), a second OK could start a second command, and the result was
shown in a dialog already deleted. ``PendingCommit`` holds the running command: OK stays disabled while it runs and
closing the dialog cancels it.

The live check ``w7x3_contract_p24_gui_check`` read the undo count a fixed 0.8 s after OK / Done / the empty click;
on a busy machine the routed commit had not landed yet and the next section's Esc then cancelled it. It now waits
for the undo step and until no command runs (``job_wait.jobs_idle``).

Runs without FoamCAD.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

TEST = Path(__file__).resolve().parent
sys.path.insert(0, str(TEST))
sys.path.insert(0, str(TEST.parent))

from Gui.sketch_text_dialog import PendingCommit  # noqa: E402
from foamcad.sched.tasks import Receipt  # noqa: E402


def _receipt():
    receipt = Receipt(command=None)
    receipt.cancelled = []
    receipt.cancel_hook = receipt.cancelled.append
    return receipt


class PendingCommitTests(unittest.TestCase):
    def test_a_pending_receipt_is_running_until_it_ends(self):
        pending, receipt = PendingCommit(), _receipt()
        pending.started(receipt)
        self.assertTrue(pending.running())
        receipt._finish("COMMITTED", object(), "")
        self.assertFalse(pending.running())

    def test_closing_cancels_a_running_command(self):
        pending, receipt = PendingCommit(), _receipt()
        pending.started(receipt)
        pending.close()
        self.assertEqual(receipt.cancelled, [receipt])
        self.assertTrue(pending.closed)

    def test_closing_after_the_command_ended_cancels_nothing(self):
        pending, receipt = PendingCommit(), _receipt()
        pending.started(receipt)
        receipt._finish("COMMITTED", object(), "")
        pending.close()
        self.assertEqual(receipt.cancelled, [])

    def test_nothing_started_is_not_a_running_command(self):
        pending = PendingCommit()   # an inline result: the command already ended, nothing to track
        self.assertFalse(pending.running())
        pending.close()
        self.assertTrue(pending.closed)


class DialogWiringTests(unittest.TestCase):
    SOURCE = (TEST.parent / "Gui" / "sketch_text_dialog.py").read_text(encoding="utf-8")

    def test_closing_the_dialog_closes_the_pending_commit(self):
        self.assertIn("dialog.finished.connect(lambda _r: job.close())", self.SOURCE)

    def test_ok_is_disabled_while_the_command_runs(self):
        self.assertIn("ok.setEnabled(False)", self.SOURCE)
        self.assertIn("if job.closed:", self.SOURCE)


class CheckWaitsForTheJobTests(unittest.TestCase):
    SOURCE = (TEST / "w7x3_contract_p24_gui_check.py").read_text(encoding="utf-8")

    def test_each_routed_commit_is_settled_before_its_undo_count_is_read(self):
        for click in ('live.ptr(action="click", point=[25, -18, 0], wait_ms=1500)',
                      'item="OK", wait_ms=2000)', 'live.commit("Done", wait_ms=3000)'):
            at = self.SOURCE.index(click)
            after = self.SOURCE[at + len(click):]
            self.assertIn("settle(live, ", after[:after.index("live.undo()")], click)

    def test_settle_waits_on_the_job_end(self):
        self.assertIn("from job_wait import jobs_idle", self.SOURCE)


if __name__ == "__main__":
    unittest.main()
