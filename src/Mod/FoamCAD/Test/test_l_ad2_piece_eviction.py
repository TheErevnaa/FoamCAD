# SPDX-License-Identifier: LGPL-2.1-or-later
"""open-190 A-D2: closing a document drops the head_state memo (revision.persistence _PIECES / _TEXTS).

The memo is keyed by process-unique parameter stamps, so a closed document's entries are dead; kept until the
20,000-entry cap they pinned pymalloc arenas (live soak +11.2 MiB per stdnew+newdoc+airliner round, bar 4.1).
A hidden preview clone's close keeps the memo (BUG-1651 clones open and close often).
"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.revision import persistence  # noqa: E402


class PieceEvictionOnClose(unittest.TestCase):
    def setUp(self):
        from Gui.history_observer import _HIDDEN_DOCUMENTS, HistoryObserver

        self.hidden = _HIDDEN_DOCUMENTS if isinstance(_HIDDEN_DOCUMENTS, str) else _HIDDEN_DOCUMENTS[0]
        self.observer = HistoryObserver(lambda _doc: None)
        persistence._PIECES[("parameter", ("stamped", -1))] = "{}"
        persistence._TEXTS[("closed-doc",)] = "{}"

    def tearDown(self):
        persistence.forget_closed_pieces()

    def test_document_close_clears_the_memo(self):
        self.observer.slotDeletedDocument(types.SimpleNamespace(Name="Airliner"))
        self.assertEqual(persistence._PIECES, {})
        self.assertEqual(persistence._TEXTS, {})

    def test_document_close_clears_the_dirty_keys_as_a_bulk_change(self):
        from foamcad.param import registry

        registry.DIRTY_KEYS.append("param_closed")
        lost = registry.LOST[0]
        self.observer.slotDeletedDocument(types.SimpleNamespace(Name="Airliner"))
        self.assertEqual(registry.DIRTY_KEYS, [])
        self.assertEqual(registry.LOST[0], lost + 1)  # the next snapshot recopies instead of trusting the empty list

    def test_hidden_preview_close_keeps_the_memo(self):
        self.observer.slotDeletedDocument(types.SimpleNamespace(Name=self.hidden + "1"))
        self.assertIn(("closed-doc",), persistence._TEXTS)


class DiagonalsEvictionOnClose(unittest.TestCase):
    """open-190 L-1: tolerance_health._DIAGONALS kept a closed document's shapes until eight newer ones came."""

    def test_document_close_drops_the_remembered_shapes(self):
        from foamcad.cad import tolerance_health
        from Gui.history_observer import HistoryObserver

        tolerance_health._DIAGONALS.append((object(), 1.0))
        HistoryObserver(lambda _doc: None).slotDeletedDocument(types.SimpleNamespace(Name="Airliner"))
        self.assertEqual(tolerance_health._DIAGONALS, [])


class StallEventsKeepSummaries(unittest.TestCase):
    """open-190 L-2: the stall monitor's events list grew without bound, each event with every thread's stack."""

    def test_old_events_keep_a_summary_and_the_indices(self):
        from Gui import stall_monitor

        monitor = stall_monitor.StallMonitor(threshold_ms=100, interval_ms=20)
        now = 0.0
        monitor.observe(now)
        total = stall_monitor._FULL_EVENTS + 10
        for _ in range(total):
            now += 0.5
            monitor.observe(now, stack="x" * 5000, threads={"main": "y" * 5000})
        self.assertEqual(len(monitor.events), total)  # checks slice events[before:]; nothing is removed
        old, new = monitor.events[0], monitor.events[-1]
        self.assertNotIn("threads", old)
        self.assertEqual(len(old["stack"]), stall_monitor._SUMMARY_STACK_CHARS)
        self.assertGreater(old["blocked_ms"], 0)
        self.assertIn("threads", new)
        self.assertEqual(len(new["stack"]), 5000)
        self.assertIn("threads", monitor.events[-stall_monitor._FULL_EVENTS])
        self.assertEqual(monitor.summary()["stalls"], total)

    def test_bug4507_the_log_is_bounded_and_the_totals_count_every_event(self):
        from Gui import stall_monitor

        monitor = stall_monitor.StallMonitor(threshold_ms=100, interval_ms=20)
        now = 0.0
        monitor.observe(now)
        total = stall_monitor._KEPT_EVENTS + 25
        for i in range(total):
            if i == total - 5:
                mark = len(monitor.events)
            now += 0.5
            monitor.observe(now, stack="x")
        self.assertEqual(len(list(monitor.events)), stall_monitor._KEPT_EVENTS)  # kept: bounded
        self.assertEqual(len(monitor.events), total)                             # numbering: absolute
        self.assertEqual(monitor.events.dropped, 25)
        self.assertEqual(len(monitor.events[mark:]), 5)
        self.assertIs(monitor.events[mark], monitor.events[-5])
        self.assertIs(monitor.events[25], list(monitor.events)[0])
        with self.assertRaises(IndexError):
            monitor.events[0]
        summary = monitor.summary()
        self.assertEqual(summary["stalls"], total)
        self.assertEqual(summary["events_dropped"], 25)
        self.assertEqual(sum(row["count"] for row in summary["by_origin"].values()), total)
        self.assertAlmostEqual(summary["total_ms"], round(total * 480.0, 1))


class QObjectCountWithoutWrappers(unittest.TestCase):
    """open-190 L-4: q19's qt_objects() made a PySide wrapper per child (findChildren/allWidgets) and the wrappers
    of later-deleted C++ objects stayed, so the check's own census grew QAction by ~3 a cycle."""

    def test_counts_match_and_no_wrapper_is_made(self):
        import collections
        import ctypes
        import gc

        try:
            from PySide6 import QtCore, QtWidgets
        except ImportError:
            self.skipTest("PySide6 not available")
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import q19_stats

        app = QtWidgets.QApplication.instance()
        if app is None:  # BUG-3304: never a desktop QApplication from a unit test
            from unittest import mock

            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                app = QtWidgets.QApplication([])
        window = QtWidgets.QMainWindow()
        window.menuBar().addMenu("m")
        window.addToolBar("t")  # C++-made children: a toolbar, its toggle QAction, layout, buttons
        heard = []
        mine = QtCore.qInstallMessageHandler(lambda _k, _c, message: heard.append(message))
        raw = q19_stats._raw_install_message_handler()
        handler_before = raw(None) if raw else None
        if raw:
            raw(handler_before)
        try:
            tree = q19_stats.qobject_tree([window])
            self.assertEqual(tree["qobjects"] - 1, len(window.findChildren(QtCore.QObject)))
            self.assertEqual(tree["widgets"] - 1, len(window.findChildren(QtWidgets.QWidget)))
            gc.collect()
            census = collections.Counter(type(o).__name__ for o in gc.get_objects())
            for _ in range(5):
                q19_stats.qobject_tree([window])
            gc.collect()
            grown = collections.Counter(type(o).__name__ for o in gc.get_objects()) - census
            self.assertEqual({k: v for k, v in grown.items() if k.startswith("Q")}, {})
            QtCore.qWarning("after the count")  # the earlier handler is back
            self.assertIn("after the count", heard)
            if raw:
                current = raw(None)
                raw(current)
                self.assertEqual(ctypes.c_void_p(current).value, ctypes.c_void_p(handler_before).value)
        finally:
            QtCore.qInstallMessageHandler(mine)
            window.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
