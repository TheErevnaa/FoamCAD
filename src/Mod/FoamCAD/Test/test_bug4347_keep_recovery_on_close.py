# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4347 (b), replay support: a test-only switch keeps a closed document's recovery checkpoints.

A close in the live window retires that window's checkpoints of the document (BUG-4132), so R25 could not show the
recovery offer after ``app_quit discard_unsaved`` without an unclean exit. With FOAMCAD_TEST_KEEP_RECOVERY_ON_CLOSE=1
set at launch the close only releases ownership (``forget``), as a crash leaves it; once the window has exited the
next launch on the same profile offers the checkpoint. Unset (the default), the close retires as before.
"""
import types
import unittest
from unittest.mock import patch

from Gui import history_observer
from Gui.history_observer import HistoryObserver
from foamcad.observer import DocumentSnapshot


class KeepRecoveryOnCloseTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict("os.environ", {"FOAMCAD_NATIVE_TASKS": "0"})
        env.start()
        self.addCleanup(env.stop)
        self.document = types.SimpleNamespace(Name="Doc", Restoring=False)
        facade = types.SimpleNamespace()
        self.observer = HistoryObserver(lambda _doc: facade, lambda _doc: DocumentSnapshot(), lambda _f: None)
        self.calls = []
        self.observer.recovery_store = types.SimpleNamespace(
            retire_closed=lambda document: self.calls.append(("retire_closed", document)) or 1,
            forget=lambda document: self.calls.append(("forget", document)))

    def test_default_close_retires(self):
        with patch.dict("os.environ", {}, clear=False) as env:
            env.pop(history_observer.KEEP_RECOVERY_ENV, None)
            self.assertFalse(history_observer.keeps_recovery_on_close())
            self.observer.slotDeletedDocument(self.document)
        self.assertEqual(self.calls, [("retire_closed", self.document)])

    def test_switch_keeps_checkpoints_and_only_forgets(self):
        with patch.dict("os.environ", {history_observer.KEEP_RECOVERY_ENV: "1"}):
            self.assertTrue(history_observer.keeps_recovery_on_close())
            self.observer.slotDeletedDocument(self.document)
        self.assertEqual(self.calls, [("forget", self.document)])

    def test_a_close_after_a_save_that_failed_keeps_them_once(self):
        """F-1-11: the user wanted this model saved; the next close, of a model of the same name, retires again."""
        history_observer.keep_recovery(self.document)
        self.observer.slotDeletedDocument(self.document)
        self.observer.slotDeletedDocument(self.document)
        self.assertEqual(self.calls, [("forget", self.document), ("retire_closed", self.document)])

    def test_only_the_value_1_turns_it_on(self):
        for value in ("", "0", "true", "yes"):
            with patch.dict("os.environ", {history_observer.KEEP_RECOVERY_ENV: value}):
                self.assertFalse(history_observer.keeps_recovery_on_close(), value)


if __name__ == "__main__":
    unittest.main()
