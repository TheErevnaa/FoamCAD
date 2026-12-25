# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane A, systemic item 4 (FS): the status line says what the document says.

BUG-3948/3973/3950/3960/3924: ROLLED_BACK shown while the model changed and an undo step was added.
BUG-3571/3562: a tool reopened on its result replaced the commit's report with its first preview's
("ROLLED_BACK ... invalid shape" on the shelled body, "PLANNED: At starting face - no change").
"""
import types
import unittest
from pathlib import Path

from Gui import result_text as rt

MODULE = Path(__file__).resolve().parents[1]


def status(value):
    return types.SimpleNamespace(value=value)


class TestDocumentTruth(unittest.TestCase):
    def test_kept_none_unknown(self):
        self.assertEqual(rt.document_truth(("a", 3), ("b", 4)), "kept")
        self.assertEqual(rt.document_truth(("a", 3), ("a", 3)), "none")
        self.assertEqual(rt.document_truth(("a", 3), ("b", 3)), "unknown")
        self.assertEqual(rt.document_truth(None, ("b", 4)), "unknown")
        self.assertEqual(rt.document_truth(("a", None), ("b", 4)), "unknown")


class TestTruthfulText(unittest.TestCase):
    def test_rolled_back_with_a_changed_model_reads_applied(self):
        shown = rt.truthful_text("Not applied: the source is already on the target plane", status("ROLLED_BACK"),
                                 ("s0", 5), ("s1", 6))
        self.assertTrue(shown.startswith("Applied"), shown)
        self.assertIn("the source is already on the target plane", shown)
        self.assertNotIn("Not applied", shown)

    def test_rolled_back_with_an_unchanged_model_stays(self):
        text = "Not applied: Shell001 failed to recompute"
        self.assertEqual(rt.truthful_text(text, status("ROLLED_BACK"), ("s0", 5), ("s0", 5)), text)

    def test_committed_with_nothing_changed_reads_no_change(self):
        shown = rt.truthful_text("Pull planar: done", status("COMMITTED"), ("s0", 5), ("s0", 5))
        self.assertTrue(shown.startswith("No change"), shown)

    def test_committed_and_changed_stays(self):
        self.assertEqual(rt.truthful_text("Shell: done", status("COMMITTED"), ("s0", 5), ("s1", 6)), "Shell: done")

    def test_unreadable_document_keeps_the_report(self):
        self.assertEqual(rt.truthful_text("x", status("ROLLED_BACK"), None, None), "x")


class TestAfterCommit(unittest.TestCase):
    def test_first_preview_refusal_follows_the_commit_report(self):
        carry = ("shell", "Shell: done", 100.0)
        shown = rt.after_commit(carry, "shell", "Not applied: Shell produced an invalid shape", True, 101.0)
        # BUG-4181 (after BUG-4106): the commit report alone, no look-ahead line that reads as a failure of the commit
        self.assertEqual(shown, "Shell: done")

    def test_first_no_change_preview_keeps_the_report(self):
        carry = ("pull", "Pull planar: done", 100.0)
        self.assertEqual(rt.after_commit(carry, "pull", "At starting face - no change", False, 100.5),
                         "Pull planar: done")

    def test_other_tool_or_old_carry_is_ignored(self):
        carry = ("pull", "Pull planar: done", 100.0)
        self.assertEqual(rt.after_commit(carry, "shell", "x", False, 100.5), "x")
        self.assertEqual(rt.after_commit(carry, "pull", "x", False, 100.0 + rt.CARRY_SECONDS + 1), "x")
        self.assertEqual(rt.after_commit(None, "pull", "x", False, 0.0), "x")


class TestOptionsHostWiring(unittest.TestCase):
    """The options host checks a commit's status against the document and carries it into a reopened tool."""

    def test_source_contract(self):
        source = (MODULE / "Gui" / "options_host.py").read_text(encoding="utf-8")
        self.assertIn("commit_before[0] = _document_state(document)\n        result = run(apply)", source)
        self.assertEqual(source.count("_truthful(result, commit_before[0], document)"), 4)
        self.assertIn("_COMMIT_CARRY[0] = (tool_id, kept_open_text(shown_title, _truthful(", source)  # A2 BUG-3618
        # M7 D-B038-4: the form's own carried() wraps _carried (and scrolls the report into view)
        self.assertIn("shown = _carried(tool_id, text, refused, keep=keep, stamp=stamp)", source)
        self.assertEqual(source.count("carried(preview_words(text), new_state == lifecycle.PREVIEW_ERROR"), 2)


if __name__ == "__main__":
    unittest.main()
