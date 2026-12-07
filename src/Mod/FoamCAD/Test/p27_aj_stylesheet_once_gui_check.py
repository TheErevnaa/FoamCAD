# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AJ live check: BUG-4099 (Preferences drops the check-box contrast) and BUG-4100 (repolish cost).

Run with ``Distribution/gui_evidence.py --script Test/p27_aj_stylesheet_once_gui_check.py``. The start-up beat gap
is measured from outside by ``Test/p27_aj_startup_gap_probe.py``; this check writes the moment it starts to
``<out>/script_start.txt`` so the probe can tell start-up from the check's own work.

BUG-4099: ``accessibility.apply`` kept the main-window sheet of its first call (inside ``install_ribbon``, before
``dock_style.install_checkbox_contrast`` added its block) and set it back on every later call, so a Preferences OK
dropped the unchecked check-box border of every FoamCAD dock.
BUG-4100: every full-window ``setStyleSheet`` is a repolish of the whole tree (~0.4 s on the GUI thread). Start-up
set the window sheet after the docks were built, and every Preferences OK set it again although nothing changed.

Phases (a 20 ms QTimer heartbeat on the GUI thread):

  startup  the window sheet holds the check-box block once; the sheets and dock grabs are saved to ``<out>/<label>``
           so two builds can be compared byte for byte and pixel for pixel
  prefs    the real Preferences dialog (FoamGui.showPreferences), OK pressed three times: unchanged, high-contrast,
           back to default. After each the block is still there, and a probe check box in a FoamCAD dock draws the
           same pixels as before (a negative control without the block shows that the probe draws the rule)
  cost     what the Preferences path now spends on the GUI thread, against a full-window repolish
"""
import os
import statistics
import tempfile
import time

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

OUT = os.environ.get("FOAMCAD_P27AJ_OUT") or os.path.join(tempfile.gettempdir(), "p27aj")
LABEL = os.environ.get("FOAMCAD_P27AJ_LABEL", "run")
os.makedirs(os.path.join(OUT, LABEL), exist_ok=True)
with open(os.path.join(OUT, "script_start.txt"), "w", encoding="utf-8") as handle:
    handle.write("%.6f\n" % time.time())

from Gui import accessibility, dock_style  # noqa: E402

failed = []
app = QtWidgets.QApplication.instance()
window = Gui.getMainWindow()
PREF = App.ParamGet(accessibility.PREF_PATH)
MARKER = "/* foamcad-checkbox-contrast */"


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


class Heartbeat:
    def __init__(self):
        self.timer = QtCore.QTimer()
        self.timer.setInterval(20)
        self.timer.timeout.connect(lambda: self.beats.append(time.perf_counter()))

    def __enter__(self):
        self.beats = [time.perf_counter()]
        self.timer.start()
        return self

    def __exit__(self, *exc):
        QtTest.QTest.qWait(60)
        self.timer.stop()
        self.beats.append(time.perf_counter())

    def max_gap_ms(self):
        return max(((b - a) * 1000.0 for a, b in zip(self.beats, self.beats[1:])), default=0.0)


def measure(work, repeat=3):
    rows = []
    for _ in range(repeat):
        with Heartbeat() as beat:
            started = time.perf_counter()
            work()
            took = (time.perf_counter() - started) * 1000.0
        rows.append((beat.max_gap_ms(), took))
    return tuple(statistics.median(r[i] for r in rows) for i in range(2))


def save(name, text):
    with open(os.path.join(OUT, LABEL, name), "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def ribbon_dock():
    from Gui import ribbon
    return ribbon._SHELL[0]


def phase_startup():
    sheet = window.styleSheet()
    check(sheet.count(MARKER) == 1, "startup: the window sheet holds the check-box contrast block %d time(s)"
          % sheet.count(MARKER))
    save("app.qss", app.styleSheet())
    save("window.qss", sheet)
    dock = ribbon_dock()
    save("ribbon.qss", dock.styleSheet() if dock is not None else "")
    QtTest.QTest.qWait(300)
    grabbed = []
    for widget in [dock] + [d for d in window.findChildren(QtWidgets.QDockWidget) if d is not dock]:
        if widget is not None and widget.isVisible() and widget.objectName():
            widget.grab().save(os.path.join(OUT, LABEL, "dock_%s.png" % widget.objectName()))
            grabbed.append(widget.objectName())
    window.statusBar().grab().save(os.path.join(OUT, LABEL, "statusbar.png"))
    print("  grabbed: %s" % ", ".join(grabbed), flush=True)
    COST["window"] = measure(_repolish)
    COST["ribbon"] = measure(_ribbon_repolish)


COST = {}


def _repolish():
    window.setStyleSheet(window.styleSheet())  # Qt repolishes the whole window tree on every set
    QtWidgets.QApplication.processEvents()


def _ribbon_repolish():
    dock = ribbon_dock()
    dock.setStyleSheet(dock.styleSheet())
    QtWidgets.QApplication.processEvents()


def _probe_dock():
    """A floating dock named after a FoamCAD dock the window does not hold now, with one unchecked check box."""
    present = {d.objectName() for d in window.findChildren(QtWidgets.QDockWidget)}
    name = next(n for n in dock_style.FOAMCAD_DOCKS if n not in present)
    dock = QtWidgets.QDockWidget("BUG-4099 probe", window)
    dock.setObjectName(name)
    box = QtWidgets.QCheckBox("unchecked", dock)
    dock.setWidget(box)
    window.addDockWidget(QtCore.Qt.RightDockWidgetArea, dock)
    dock.setFloating(True)
    dock.setGeometry(60, 60, 200, 60)
    dock.show()
    QtTest.QTest.qWait(200)
    return dock, box


def _grab(box):
    QtTest.QTest.qWait(120)
    box.repaint()
    QtWidgets.QApplication.processEvents()
    return box.grab().toImage()


def _press_ok(mode):
    """Open the real Preferences dialog on FoamCAD's page, choose *mode*, press OK; the heartbeat's gap of the OK."""
    state = {}

    def drive(tries=[0]):
        modal = app.activeModalWidget()
        combo = modal.findChild(QtWidgets.QComboBox, "FoamCADPref_AccessibilityMode") if modal else None
        if combo is None:
            tries[0] += 1
            if tries[0] < 100:
                QtCore.QTimer.singleShot(100, drive)
            elif modal is not None:
                modal.reject()
            return
        combo.setCurrentIndex(accessibility.MODES.index(mode))
        buttons = modal.findChild(QtWidgets.QDialogButtonBox)
        ok = buttons.button(QtWidgets.QDialogButtonBox.Ok) if buttons is not None else None
        state["found"] = True
        beat = Heartbeat()
        beat.__enter__()
        state["beat"] = beat
        state["t0"] = time.perf_counter()
        if ok is not None:
            ok.click()
        else:
            modal.accept()
        state["t1"] = time.perf_counter()

    QtCore.QTimer.singleShot(300, drive)
    Gui.showPreferences("FoamCAD")
    beat = state.get("beat")
    if beat is not None:
        beat.__exit__()
    return state.get("found", False), (beat.max_gap_ms() if beat else -1.0), \
        ((state["t1"] - state["t0"]) * 1000.0 if "t1" in state else -1.0)


def phase_prefs():
    PREF.SetString(accessibility.PREF_KEY, "default")
    dock, box = _probe_dock()
    try:
        before = _grab(box)
        sheet = window.styleSheet()
        window.setStyleSheet(sheet.replace(dock_style.checkbox_qss(), ""))  # the negative control: no block
        bare = _grab(box)
        window.setStyleSheet(sheet)
        check(not before.isNull() and bare != before,
              "prefs: the probe check box draws the contrast border (it differs without the block)")
        for step, mode in (("unchanged OK", "default"), ("high-contrast", "high-contrast"),
                           ("back to default", "default")):
            found, gap, took = _press_ok(mode)
            now = window.styleSheet()
            check(found, "prefs %s: the Preferences dialog showed FoamCAD's accessibility box and OK was pressed"
                  % step)
            check(now.count(MARKER) == 1 and (("#FFFF00" in now)
                                               == (mode == "high-contrast")),
                  "prefs %s: mode %s, window sheet keeps the check-box block %d time(s), high-contrast block %s"
                  " (OK took %.0f ms, longest beat gap %.0f ms)"
                  % (step, accessibility.current_mode(), now.count(MARKER), "#FFFF00" in now, took, gap))
            if mode == "high-contrast":  # a high-contrast start used the other block order: the look is the same
                ribbon = ribbon_dock()
                def shots(sheet):
                    window.setStyleSheet(sheet)
                    QtTest.QTest.qWait(300)
                    return {"probe box": _grab(box), "ribbon": ribbon.grab().toImage(),
                            "structure dock": window.findChild(QtWidgets.QDockWidget, "FoamCADStructure")
                            .grab().toImage(), "main window": window.grab().toImage()}

                ours, again = shots(now), shots(now)
                old = shots("\n" + accessibility._HIGH_CONTRAST_QSS + "\n" + dock_style.checkbox_qss())
                window.setStyleSheet(now)
                for name in ours:
                    if ours[name] != again[name]:  # the same sheet twice differs: this widget is not a fair probe
                        print("  %s: two grabs under the same sheet differ; not compared" % name, flush=True)
                        continue
                    if ours[name] != old[name]:
                        ours[name].save(os.path.join(OUT, LABEL, "hc_new_%s.png" % name.replace(" ", "_")))
                        old[name].save(os.path.join(OUT, LABEL, "hc_old_%s.png" % name.replace(" ", "_")))
                    check(ours[name] == old[name], "prefs high-contrast: the %s is pixel-identical with the old block "
                          "order (high contrast first)" % name)
            if mode == "default":
                after = _grab(box)
                check(after == before, "prefs %s: the probe check box is pixel-identical to before" % step)
        check(window.styleSheet() == sheet, "prefs: after the round trip the window sheet is the start-up sheet")
    finally:
        PREF.SetString(accessibility.PREF_KEY, "default")
        window.removeDockWidget(dock)
        dock.deleteLater()
        QtWidgets.QApplication.processEvents()


def phase_cost():
    def unchanged_apply():
        accessibility.apply()
        QtWidgets.QApplication.processEvents()

    apply_gap, apply_ms = measure(unchanged_apply)
    window_gap, window_ms = COST["window"]
    ribbon_gap, ribbon_ms = COST["ribbon"]
    print("  cost: accessibility.apply() unchanged gap %.0f ms (%.0f ms); start-up sheet: window repolish gap %.0f ms"
          " (%.0f ms), ribbon repolish gap %.0f ms (%.0f ms)" % (apply_gap, apply_ms, window_gap, window_ms,
                                                                ribbon_gap, ribbon_ms), flush=True)
    check(window_gap > 100, "cost: a full-window repolish of the start-up sheet holds the GUI %.0f ms" % window_gap)
    check(apply_gap < 0.25 * min(window_gap, ribbon_gap),
          "cost: an unchanged accessibility.apply() (every Preferences OK) holds the GUI %.0f ms, under a quarter "
          "of a window (%.0f ms) or ribbon (%.0f ms) repolish" % (apply_gap, window_gap, ribbon_gap))


try:
    for phase in (phase_startup, phase_prefs, phase_cost):
        try:
            phase()
        except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
            import traceback
            traceback.print_exc()
            check(False, "%s raised %s" % (phase.__name__, exc))
        QtWidgets.QApplication.processEvents()
finally:
    print("P27 AJ STYLESHEET ONCE GUI: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
