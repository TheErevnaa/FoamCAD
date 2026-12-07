# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1630: a preview-less tool's own refusal blocks Done until a value changes (pure gate rules)."""

import sys
import types
import unittest

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import preview_jobs, toolmode
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class CommitGateInvalidTest(unittest.TestCase):
    def test_invalid_blocks_without_a_preview(self):
        allowed, reason = toolmode.commit_gate(toolmode.PREVIEW_ERROR, has_preview=False, invalid=True)
        self.assertFalse(allowed)
        self.assertTrue(reason)

    def test_invalid_keeps_the_tools_own_reason(self):
        """W7-X24 (D9 C11): the second Done on a refused preview-less form said only "These values were refused"."""
        allowed, reason = toolmode.commit_gate(toolmode.PREVIEW_ERROR, has_preview=False, invalid=True,
                                               detail="Value must be positive")
        self.assertFalse(allowed)
        self.assertIn("Value must be positive", reason)

    def test_not_invalid_keeps_the_old_rules(self):
        # a tool without a preview has no preview state to fail (test_options_lifecycle)
        self.assertTrue(toolmode.commit_gate(toolmode.PREVIEW_ERROR, has_preview=False)[0])
        self.assertTrue(toolmode.commit_gate(toolmode.PREVIEW_NONE, has_preview=False, invalid=False)[0])
        self.assertFalse(toolmode.commit_gate(toolmode.PREVIEW_ERROR, has_preview=True)[0])

    def test_in_flight_wins(self):
        self.assertEqual(toolmode.commit_gate(toolmode.PREVIEW_READY, in_flight=True, invalid=True)[1],
                         "A commit is already running.")


class PendingCueRulesTest(unittest.TestCase):
    class _Doc:
        def __init__(self, name, count):
            self.Name, self.Objects = name, [object()] * count

    def test_heavy_by_object_count_or_history(self):
        self.assertFalse(preview_jobs.likely_heavy(self._Doc("light", 3)))
        self.assertTrue(preview_jobs.likely_heavy(self._Doc("big", preview_jobs.HEAVY_OBJECT_HINT)))
        preview_jobs._WAS_BACKGROUND.add("earlier")
        try:
            self.assertTrue(preview_jobs.likely_heavy(self._Doc("earlier", 1)))
        finally:
            preview_jobs._WAS_BACKGROUND.discard("earlier")

    def test_announce_runs_the_hook_only_for_heavy_documents(self):
        seen = []
        with preview_jobs.asynchronous(lambda result: None, seen.append):
            preview_jobs.announce_pending(self._Doc("light", 3))
            self.assertEqual(seen, [])
            preview_jobs.announce_pending(self._Doc("big", 500))
        self.assertEqual(seen, [preview_jobs.PENDING_TEXT])

    def test_a_failing_hook_does_not_stop_the_preview(self):
        def broken(text):
            raise RuntimeError("widget gone")
        with preview_jobs.asynchronous(lambda result: None, broken):
            preview_jobs.announce_pending(self._Doc("big", 500))  # must not raise


if __name__ == "__main__":
    unittest.main()
