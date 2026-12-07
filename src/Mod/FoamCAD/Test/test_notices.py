# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2C.4: refusals and completions are kept with history and an unread count."""
import unittest

from Gui import notices
from Gui.notices import NoticeLog, button_text, line


class NoticeLogTests(unittest.TestCase):
    def test_history_newest_first_with_levels(self):
        log = NoticeLog()
        log.record("[FoamCAD] Pull: applied", "message", stamp=1)
        log.record("Pull: not applied: no solid", "error", "Pull", stamp=2)
        log.record("", "error")  # nothing to say is not recorded
        self.assertEqual([n.text for n in log.entries()], ["Pull: not applied: no solid", "[FoamCAD] Pull: applied"])
        self.assertEqual([n.level for n in log.entries(("error",))], ["error"])

    def test_unread_counts_errors_and_warnings_until_opened(self):
        log = NoticeLog()
        log.record("done", "message")
        log.record("refused", "error")
        log.record("careful", "warning")
        self.assertEqual(log.unread(), 2)
        self.assertEqual(button_text(log.unread()), "Notices (2)")
        log.mark_read()
        self.assertEqual(log.unread(), 0)
        self.assertEqual(button_text(0), "Notices")
        log.record("careful", "warning")  # a repeat is folded, and is news again
        self.assertEqual((len(log.items), log.items[-1].count, log.unread()), (3, 2, 1))

    def test_limit_keeps_the_newest(self):
        log = NoticeLog(limit=3)
        for index in range(5):
            log.record("n%d" % index, "error")
        self.assertEqual([n.text for n in log.items], ["n2", "n3", "n4"])
        self.assertEqual(log.unread(), 3)
        log.clear()
        self.assertEqual((log.items, log.unread()), ([], 0))

    def test_line_and_record_tell_listeners(self):
        notice = NoticeLog().record("Fillet: radius too large", "warning", "Fillet", stamp=0)
        self.assertTrue(line(notice).endswith("warning  Fillet: radius too large"))
        heard = []
        notices._LISTENERS.append(lambda: heard.append(1))
        self.addCleanup(notices._LISTENERS.clear)
        self.addCleanup(notices.NOTICES.clear)
        notices.record("x", "error")
        self.assertEqual(heard, [1])


if __name__ == "__main__":
    unittest.main()
