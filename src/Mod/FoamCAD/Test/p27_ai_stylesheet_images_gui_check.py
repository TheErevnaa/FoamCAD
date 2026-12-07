# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AI live check, BUG-4097: a style-sheet polish reads no stock image from disk; the look is the same.

Run with ``Distribution/gui_evidence.py --script Test/p27_ai_stylesheet_images_gui_check.py``.

The fault: Qt re-reads every ``image: url()`` of the application style sheet whenever a widget is polished
(``QCss::ValueExtractor::extractImage`` -> ``QImageReader::size``, no cache), on the GUI thread, and a ``qss:`` url
also probes each search path first. On a saturated disk a new dock's first show or a ``setStyleSheet`` held
start-up ~5 s (hang-89684, hang-108356). The fix serves the same stock files from ``:/stylesheets`` (compiled into
FoamCADGui); ``Application::replaceVariablesInQss`` rewrites the urls once, when the sheet is loaded.

Phases (a 20 ms QTimer heartbeat on the GUI thread; disk reads from ``GetProcessIoCounters``):

  sheet    the live application sheet has no ``qss:`` url left that resolves to the stock folder, and has
           ``:/stylesheets/`` urls; every compiled image has the same bytes as the file on disk
  polish   A/B in this session: the pre-fix sheet (the same text with ``url(qss:`` put back) against the live
           one, for (1) ``QApplication.setStyleSheet``, (2) a main-window repolish, (3) a new dock's first show.
           (median of three). The live sheet must read at most a tenth of the pre-fix sheet's file reads
  look     a panel of check boxes, radio buttons, combo/spin boxes, a tree, scroll bars, a scrolling tab bar and
           a menu button, grabbed under both sheets: the pixels are identical; with the images removed the
           grab differs, so the panel does show the images
  ifc      ``ArchIFCSchema`` parsed nothing at start-up; ``ArchIFC.IfcTypes`` loads on first use
"""
import ctypes
import os
import re
import statistics
import sys
import time

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

failed = []
STOCK = os.path.normcase(os.path.normpath(os.path.join(App.getResourceDir(), "Gui", "Stylesheets")))


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


class _Io(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


_k32 = ctypes.windll.kernel32
_k32.GetCurrentProcess.restype = ctypes.c_void_p
_k32.GetProcessIoCounters.argtypes = (ctypes.c_void_p, ctypes.POINTER(_Io))


def io_ops():
    counters = _Io()
    _k32.GetProcessIoCounters(_k32.GetCurrentProcess(), ctypes.byref(counters))
    return counters.ReadOperationCount, counters.OtherOperationCount


class Heartbeat:
    def __init__(self):
        self.timer = QtCore.QTimer()
        self.timer.setInterval(20)
        self.timer.timeout.connect(lambda: self.beats.append(time.perf_counter()))

    def __enter__(self):
        self.beats = [time.perf_counter()]
        self.io = io_ops()
        self.timer.start()
        return self

    def __exit__(self, *exc):
        QtTest.QTest.qWait(60)  # one beat after the work, so a blocked stretch closes with a beat
        self.timer.stop()
        self.beats.append(time.perf_counter())
        after = io_ops()
        self.reads, self.other = after[0] - self.io[0], after[1] - self.io[1]

    def max_gap_ms(self):
        return max(((b - a) * 1000.0 for a, b in zip(self.beats, self.beats[1:])), default=0.0)


def measure(work, repeat=3, prepare=None):
    """Median (reads, other ops, longest beat gap ms, work ms) of *work* run *repeat* times (*prepare* unmeasured)."""
    rows = []
    for _ in range(repeat):
        if prepare is not None:
            prepare()
        with Heartbeat() as beat:
            started = time.perf_counter()
            work()
            took = (time.perf_counter() - started) * 1000.0
        rows.append((beat.reads, beat.other, beat.max_gap_ms(), took))
    return tuple(statistics.median(r[i] for r in rows) for i in range(4))


def _stock(file):
    """Whether a qss: *file* is first found in the stock Stylesheets folder (what the fix serves from memory)."""
    for base in QtCore.QDir.searchPaths("qss"):
        if os.path.exists(os.path.join(base, file)):
            return os.path.normcase(os.path.normpath(base)) == STOCK or base.startswith(":")
    return False


app = QtWidgets.QApplication.instance()
window = Gui.getMainWindow()
LIVE = app.styleSheet()
PRE_FIX = LIVE.replace("url(:/stylesheets/", "url(qss:")


def phase_sheet():
    left = sorted(set(f for f in re.findall(r"url\(qss:([^)\s]+)\)", LIVE) if _stock(f)))
    served = sorted(set(re.findall(r"url\(:/stylesheets/([^)\s]+)\)", LIVE)))
    check(not left and served, "sheet: %d stock images served from :/stylesheets, %d stock qss: urls left %s"
          % (len(served), len(left), left[:3]))
    differ = []
    for name in served:
        handle = QtCore.QFile(":/stylesheets/" + name)
        handle.open(QtCore.QIODevice.ReadOnly)
        compiled = bytes(handle.readAll())
        handle.close()
        with open(os.path.join(STOCK, name), "rb") as disk:
            if disk.read() != compiled:
                differ.append(name)
    check(served and not differ, "sheet: every compiled image has the bytes of the stock file (%d checked, %d "
          "differ %s)" % (len(served), len(differ), differ[:3]))


def _repolish():
    sheet = window.styleSheet()
    if sheet:
        window.setStyleSheet(sheet)  # Qt repolishes the whole window tree on every set
    else:
        app.setStyleSheet(app.styleSheet())
    QtWidgets.QApplication.processEvents()


def _new_dock():
    dock = QtWidgets.QDockWidget("BUG-4097 probe", window)
    dock.setObjectName("FoamCADBug4097Probe")
    body = QtWidgets.QWidget(dock)
    form = QtWidgets.QFormLayout(body)
    for i in range(6):
        form.addRow(QtWidgets.QCheckBox("option %d" % i), QtWidgets.QComboBox())
    form.addRow(QtWidgets.QSpinBox(), QtWidgets.QDoubleSpinBox())
    dock.setWidget(body)
    window.addDockWidget(QtCore.Qt.RightDockWidgetArea, dock)
    dock.show()
    QtWidgets.QApplication.processEvents()
    window.removeDockWidget(dock)
    dock.deleteLater()
    QtWidgets.QApplication.processEvents()


def _use(sheet):
    def run():
        app.setStyleSheet(sheet)
        QtWidgets.QApplication.processEvents()
    return run


def phase_polish():
    results = {}
    for label, sheet in (("pre-fix", PRE_FIX), ("fixed", LIVE), ("pre-fix", PRE_FIX), ("fixed", LIVE)):
        results[label] = {
            # from the other sheet to this one, as a theme change or the start-up sheet is applied
            "setStyleSheet": measure(_use(sheet), prepare=_use(LIVE if sheet is PRE_FIX else PRE_FIX)),
            "repolish": measure(_repolish, prepare=_use(sheet)),
            "dock": measure(_new_dock, prepare=_use(sheet)),
        }
    app.setStyleSheet(LIVE)
    QtWidgets.QApplication.processEvents()
    for kind in ("setStyleSheet", "repolish", "dock"):
        before, after = results["pre-fix"][kind], results["fixed"][kind]
        line = ("polish %s: pre-fix %d reads / %d other ops, gap %.0f ms, %.0f ms; fixed %d reads / %d other ops, "
                "gap %.0f ms, %.0f ms" % ((kind,) + tuple(before) + tuple(after)))
        check(before[0] > 0 and after[0] * 10 <= before[0], line)


def _panel():
    panel = QtWidgets.QWidget(None, QtCore.Qt.Tool)
    panel.setObjectName("FoamCADBug4097Look")
    grid = QtWidgets.QGridLayout(panel)
    on, off, part = QtWidgets.QCheckBox("on"), QtWidgets.QCheckBox("off"), QtWidgets.QCheckBox("part")
    on.setChecked(True)
    part.setTristate(True)
    part.setCheckState(QtCore.Qt.PartiallyChecked)
    radio = QtWidgets.QRadioButton("radio")
    radio.setChecked(True)
    combo = QtWidgets.QComboBox()
    combo.addItems(["one", "two"])
    spin = QtWidgets.QSpinBox()
    tree = QtWidgets.QTreeWidget()
    tree.setHeaderLabels(["Name"])
    for i in range(3):
        top = QtWidgets.QTreeWidgetItem(tree, ["item %d" % i])
        QtWidgets.QTreeWidgetItem(top, ["child"])
        top.setExpanded(i == 0)
    tree.setFixedHeight(90)
    tabs = QtWidgets.QTabWidget()
    for i in range(12):
        tabs.addTab(QtWidgets.QWidget(), "tab %d" % i)
    tabs.setFixedWidth(220)
    button = QtWidgets.QToolButton()
    button.setText("menu")
    button.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
    button.setMenu(QtWidgets.QMenu(button))
    vbar = QtWidgets.QScrollBar(QtCore.Qt.Vertical)
    hbar = QtWidgets.QScrollBar(QtCore.Qt.Horizontal)
    for row, widgets in enumerate(((on, off, part), (radio, combo, spin), (tree, tabs, button), (vbar, hbar))):
        for column, widget in enumerate(widgets):
            grid.addWidget(widget, row, column)
    panel.setGeometry(40, 40, 520, 300)
    return panel


def _grab(panel, sheet):
    app.setStyleSheet(sheet)
    panel.show()
    QtTest.QTest.qWait(150)
    panel.repaint()
    QtWidgets.QApplication.processEvents()
    return panel.grab().toImage()


def phase_look():
    panel = _panel()
    try:
        pre_fix = _grab(panel, PRE_FIX)
        fixed = _grab(panel, LIVE)
        bare = _grab(panel, re.sub(r"url\(:/stylesheets/[^)]+\)", "url(:/no-such-image.svg)", LIVE))
        check(not pre_fix.isNull() and pre_fix == fixed,
              "look: the panel (%dx%d) is pixel-identical under the pre-fix and the fixed sheet"
              % (fixed.width(), fixed.height()))
        check(bare != fixed, "look: without the images the panel differs (the panel does show the images)")
    finally:
        panel.close()
        panel.deleteLater()
        app.setStyleSheet(LIVE)
        QtWidgets.QApplication.processEvents()


def phase_ifc():
    schema = sys.modules.get("ArchIFCSchema")
    parsed = [n for n in ("IfcContexts", "IfcProducts", "IfcTypes") if schema is not None and n in vars(schema)]
    check(not parsed, "ifc: ArchIFCSchema imported at start-up: %s; schema files parsed: %s"
          % (schema is not None, parsed or "none"))
    import ArchIFC
    with Heartbeat() as beat:
        started = time.perf_counter()
        types = ArchIFC.IfcTypes
        took = (time.perf_counter() - started) * 1000.0
    check(len(types) > 100 and "Wall" in types,
          "ifc: ArchIFC.IfcTypes loaded on first use, %d types in %.0f ms (gap %.0f ms)"
          % (len(types), took, beat.max_gap_ms()))


try:
    for phase in (phase_sheet, phase_polish, phase_look, phase_ifc):
        try:
            phase()
        except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
            import traceback
            traceback.print_exc()
            check(False, "%s raised %s" % (phase.__name__, exc))
        QtWidgets.QApplication.processEvents()
finally:
    app.setStyleSheet(LIVE)
    print("P27 AI STYLESHEET IMAGES GUI: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
