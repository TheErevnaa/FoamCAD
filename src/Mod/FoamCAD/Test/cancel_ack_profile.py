# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1763: profiling harness for the Esc/Cancel acknowledge of an Options dock.

``python Test/cancel_ack_profile.py [--rounds N] [--children N]`` (plain CPython + PySide6,
offscreen) builds a main window and a populated dock like ``options_host`` does, then times the
stages of ``_retire`` on the GUI thread only, once with the old ``setParent(None)`` step and once
with the current hide + clear-object-name step. It prints a median / max table and exits 1 when
the current retire is not faster than the old one at the median or exceeds ``--budget-ms``.

Why not ``cProfile``: since Python 3.12 it observes every thread, so the earlier profile of the
cancel mixed in the worker supervisor's polling (``limits.violation``, ``read_progress``,
``threading.wait``) and made a 67 ms handler look 80% I/O. Stage timers on the calling thread do
not have that problem. The live GUI path is covered by ``w3_pending_cancel_gui_check.py``.
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _build(QtWidgets, children):
    window = QtWidgets.QMainWindow()
    window.resize(1200, 800)
    window.show()
    return window


def _dock(QtWidgets, window, children):
    dock = QtWidgets.QDockWidget("Options", window)
    dock.setObjectName("FoamCADOptions")
    body = QtWidgets.QWidget()
    layout = QtWidgets.QFormLayout(body)
    for index in range(children):
        layout.addRow(QtWidgets.QLabel("Field %d" % index), QtWidgets.QLineEdit("1.0"))
    dock.setWidget(body)
    from PySide6 import QtCore
    window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, dock)
    dock.show()
    return dock


def _retire(window, dock, old, app):
    stages = {}

    def stage(name, call):
        t = time.perf_counter()
        call()
        stages[name] = (time.perf_counter() - t) * 1000.0

    stage("close", dock.close)
    stage("removeDockWidget", lambda: window.removeDockWidget(dock))
    if old:
        stage("setParent(None)", lambda: dock.setParent(None))
    else:
        def _hide_and_rename():
            dock.hide()
            dock.setObjectName("")
        stage("hide+rename", _hide_and_rename)
    stage("deleteLater", dock.deleteLater)
    stage("processEvents", app.processEvents)
    return stages


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=30)
    parser.add_argument("--children", type=int, default=60)
    parser.add_argument("--budget-ms", type=float, default=50.0)
    args = parser.parse_args(argv)
    from PySide6 import QtWidgets

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = _build(QtWidgets, args.children)
    totals = {}
    for old in (True, False):
        samples = []
        for _ in range(args.rounds):
            dock = _dock(QtWidgets, window, args.children)
            app.processEvents()
            stages = _retire(window, dock, old, app)
            samples.append(stages)
        label = "old (setParent None)" if old else "current (hide+rename)"
        names = list(samples[0])
        totals[old] = [sum(s.values()) for s in samples]
        print(label)
        for name in names:
            values = [s[name] for s in samples]
            print("  %-18s median %7.2f ms   max %7.2f ms" % (name, statistics.median(values), max(values)))
        print("  %-18s median %7.2f ms   max %7.2f ms" % ("TOTAL", statistics.median(totals[old]), max(totals[old])))
    now, before = statistics.median(totals[False]), statistics.median(totals[True])
    print("median: old %.2f ms, current %.2f ms" % (before, now))
    ok = now <= before and max(totals[False]) <= args.budget_ms
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
