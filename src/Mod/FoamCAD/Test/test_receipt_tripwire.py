# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2421: a Receipt answers the CommandResult fields only once its command ended.

Pending: reading `created` / `succeeded` / ... raises `ResultPending`, which getattr's default and hasattr cannot
swallow. Done: the fields come from the final result. Cancelled / superseded / crashed: a CANCELLED / FAILED
result naming why, never None.
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade.envelope import CommandResult, LifecycleState  # noqa: E402
from foamcad.sched import tasks  # noqa: E402
from foamcad.sched.tasks import Receipt, ResultPending  # noqa: E402


def _command(command_id="CAD.BOOLEAN.CUT"):
    return SimpleNamespace(command_id=command_id)


class PendingReceipt(unittest.TestCase):
    def test_result_fields_raise_while_queued_or_running(self):
        receipt = Receipt(_command())
        for state in ("queued", "running", "cancelling"):
            receipt.state = state
            for name in ("created", "succeeded", "modified", "artifacts", "status", "message"):
                with self.subTest(state=state, name=name), self.assertRaises(ResultPending):
                    getattr(receipt, name)

    def test_getattr_default_and_hasattr_do_not_hide_it(self):
        receipt = Receipt(_command())
        self.assertFalse(issubclass(ResultPending, AttributeError))
        with self.assertRaises(ResultPending):
            getattr(receipt, "created", None)
        with self.assertRaises(ResultPending):
            hasattr(receipt, "succeeded")

    def test_own_attributes_and_unknown_names_are_unchanged(self):
        receipt = Receipt(_command())
        self.assertIsNone(receipt.outcome)
        self.assertIsNone(receipt.result)
        self.assertEqual(receipt.timings, {})
        self.assertEqual(receipt.command_id, "CAD.BOOLEAN.CUT")
        self.assertFalse(receipt.done)
        self.assertFalse(hasattr(receipt, "to_dict"))  # serialisers probe it: plain AttributeError
        self.assertIsNone(getattr(receipt, "no_such_field", None))


class DoneReceipt(unittest.TestCase):
    def test_committed_delegates_to_the_final_result(self):
        result = CommandResult(status=LifecycleState.COMMITTED, command_id="CAD.BOOLEAN.CUT", message="committed")
        receipt = Receipt(_command())
        receipt._finish(tasks.COMMITTED, result)
        self.assertIs(receipt.final_result(), result)
        self.assertTrue(receipt.succeeded)
        self.assertEqual(receipt.created, [])
        self.assertIs(receipt.status, LifecycleState.COMMITTED)
        self.assertEqual(receipt.message, "committed")

    def test_completed_inline_receipt_reads_at_once(self):
        result = CommandResult(status=LifecycleState.COMMITTED, command_id="X")
        self.assertTrue(Receipt.completed(_command("X"), result).succeeded)

    def test_cancelled_and_superseded_give_a_cancelled_result_naming_why(self):
        for outcome in (tasks.CANCELLED, tasks.SUPERSEDED):
            receipt = Receipt(_command())
            receipt._finish(outcome, None, "the user pressed Esc")
            with self.subTest(outcome=outcome):
                final = receipt.final_result()
                self.assertIsNotNone(final)
                self.assertIs(final.status, LifecycleState.CANCELLED)
                self.assertFalse(receipt.succeeded)
                self.assertIn("the user pressed Esc", receipt.message)

    def test_crashed_gives_a_failed_result_naming_why(self):
        receipt = Receipt(_command())
        receipt._finish(tasks.CRASHED, None, "worker exited with 3221225477")
        self.assertIs(receipt.status, LifecycleState.FAILED)
        self.assertFalse(receipt.succeeded)
        self.assertEqual(receipt.created, [])
        self.assertIn("CAD.BOOLEAN.CUT", receipt.message)
        self.assertIn("3221225477", receipt.message)

    def test_refused_without_detail_names_the_outcome(self):
        receipt = Receipt(_command())
        receipt._finish(tasks.REFUSED, None)
        self.assertIs(receipt.status, LifecycleState.FAILED)
        self.assertIn("refused", receipt.message)


if __name__ == "__main__":
    unittest.main()
