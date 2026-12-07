# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2C.3: the issue list's rows, next / previous and fix action."""
import unittest

from Gui.issue_list import FIXING, Issue, IssueList, row_text


class IssueListTests(unittest.TestCase):
    def setUp(self):
        self.fixed = []

        def fix(issue):
            self.fixed.append(issue.key)
            return "Removed " + issue.refs[0]

        def refuse(_issue):
            raise RuntimeError("the face is shared")

        self.model = IssueList([
            Issue("Sliver face", "error", ("Box.Face3",), "Remove sliver", fix, key="a"),
            Issue("Short edge", "warning", ("Box.Edge7", "Box.Edge8"), key="b"),
            dict(text="Gap 0.01 mm", level="info", refs=("Box.Edge1",), fix_label="Close gap", fix=refuse, key="c"),
        ])

    def test_counts_and_position(self):
        self.assertEqual(self.model.summary(), "1 error, 1 warning, 1 info")
        self.assertEqual(self.model.position(), "1 of 3")
        self.assertEqual(IssueList().summary(), "No issues")
        self.assertEqual(IssueList().position(), "0 of 0")

    def test_next_and_previous_wrap_and_skip_fixed_rows(self):
        self.assertEqual(self.model.step(1).key, "b")
        self.assertEqual(self.model.step(1).key, "c")
        self.assertEqual(self.model.step(1).key, "a")  # wraps
        self.assertEqual(self.model.step(-1).key, "c")
        self.model.select(0)
        self.model.run_fix()
        self.model.select(1)
        self.assertEqual(self.model.step(1).key, "c")
        self.assertEqual(self.model.step(1).key, "b")  # the fixed row "a" is skipped

    def test_fix_runs_once_and_a_refusal_stays_on_its_row(self):
        self.assertEqual(self.model.run_fix(0), "Removed Box.Face3")
        self.assertEqual(self.model.run_fix(0), "Already fixed.")
        self.assertEqual(self.fixed, ["a"])
        self.assertEqual(self.model.summary(), "1 warning, 1 info")
        self.assertEqual(self.model.run_fix(1), "This issue has no automatic fix.")
        self.assertEqual(self.model.run_fix(2), "not fixed: the face is shared")
        self.assertIn("[not fixed: the face is shared]", row_text(self.model.issues[2]))

    def test_row_text_names_where(self):
        many = Issue("Free edges", refs=tuple("B.Edge%d" % i for i in range(6)))
        self.assertEqual(row_text(many), "Free edges  (B.Edge0, B.Edge1, B.Edge2, B.Edge3 …)")



class _Result:
    def __init__(self, ok, message=""):
        self.succeeded, self.message = ok, message


class _Receipt:
    """A pending worker Receipt: ``finish`` ends it and runs the done callbacks."""

    def __init__(self):
        self.done, self.result, self.detail, self.outcome, self._callbacks = False, None, "", "", []

    def add_done_callback(self, callback):
        self._callbacks.append(callback)

    def finish(self, result=None, outcome="", detail=""):
        self.done, self.result, self.outcome, self.detail = True, result, outcome, detail
        for callback in self._callbacks:
            callback(self)


class WorkerFixTests(unittest.TestCase):
    """Receipt audit: a fix routed to a worker is fixed only when its Receipt is done and succeeded."""

    def run_pending(self, finish):
        receipt = _Receipt()
        model = IssueList([Issue("Gap", "warning", ("Box.Edge1",), "Close gap", lambda _i: receipt, key="g")])
        settled = []
        model.settled = lambda index, text: settled.append((index, text))
        self.assertEqual(model.run_fix(0), "Fixing: Gap")
        self.assertEqual(model.issues[0].state, FIXING, "pending: not shown as fixed")
        self.assertEqual(model.run_fix(0), "The fix is still running.")
        finish(receipt)
        return model, settled

    def test_a_pending_fix_that_succeeds_is_fixed_when_it_ends(self):
        model, settled = self.run_pending(lambda r: r.finish(_Result(True, "Closed 1 gap")))
        self.assertEqual(model.issues[0].state, "fixed")
        self.assertEqual(settled, [(0, "Closed 1 gap")])

    def test_a_pending_fix_that_is_refused_shows_why(self):
        model, settled = self.run_pending(lambda r: r.finish(_Result(False, "the edge is not free")))
        self.assertEqual(model.issues[0].state, "not fixed: the edge is not free")
        self.assertEqual(settled, [(0, "not fixed: the edge is not free")])
        self.assertEqual(model.summary(), "1 warning", "a refused row still counts")

    def test_a_cancelled_receipt_without_a_result_is_not_fixed(self):
        model, _settled = self.run_pending(lambda r: r.finish(None, outcome="cancelled"))
        self.assertIn("not fixed", model.issues[0].state)
        self.assertIn("cancelled", model.issues[0].state)

    def test_a_done_receipt_or_a_refused_result_returned_at_once(self):
        done = _Receipt()
        done.finish(_Result(False, "refused"))
        model = IssueList([Issue("A", fix=lambda _i: done), Issue("B", fix=lambda _i: _Result(False, "no"))])
        self.assertEqual(model.run_fix(0), "not fixed: refused")
        self.assertEqual(model.run_fix(1), "not fixed: no")


if __name__ == "__main__":
    unittest.main()
