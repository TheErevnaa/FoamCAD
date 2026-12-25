# SPDX-License-Identifier: LGPL-2.1-or-later
# gui_evidence long session: 2700 s -- each crash costs a new FoamCAD window
"""PLAN-038 lane 34, F-13-6: a view or a document closed while a form that takes clicks in the view is open.

Run with ``Distribution/gui_evidence.py --script Test/p38_l34_close_gui_check.py``.

The tries run in a FoamCAD window of their own (two_tabs.py), so a crash ends one try and not the check. A try: an
unsaved document "Other", a document "Closed" with a box and a curve, the form, a click in the view; then the view's
tab, the document, everything or FoamCAD itself is closed. Expected: FoamCAD runs on (or ends with 0), "Other" is still
there with its box and can be picked in, and no error box shows. "paint" is the face colouring of the analyses, which
kept a field of the body's scene node the same way. Controls: a click under the form selects nothing, and after the form
is cancelled a click selects again. The freed memory is filled right after the closing: without that the crash came
in a part of the runs only.
"""
import os
import shutil
import sys
import tempfile
import threading
import traceback
from pathlib import Path

from PySide6 import QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import two_tabs  # noqa: E402

TRIES = 3
WORK = Path(tempfile.mkdtemp(prefix="p38l34"))
FORMS = ("FoamCAD_CurveSpline", "FoamCAD_CurvePolyline", "FoamCAD_CurveHelix", "FoamCAD_EditCurve", "paint")
counts = {"pass": 0, "fail": 0, "windows": 0}
tabs = []
_watchdog = threading.Timer(2600, lambda: os._exit(3))
_watchdog.daemon = True
_watchdog.start()

TRY = """
import FoamApp, FoamGui, Part
from FoamApp import Vector as V
from PySide6 import QtCore, QtTest, QtWidgets
form, closes = %r, %r
window, wait = FoamGui.getMainWindow(), QtTest.QTest.qWait
out["boxes"] = []
def look():
    modal = QtWidgets.QApplication.activeModalWidget()
    if modal is None:
        return
    discard = [b for b in modal.findChildren(QtWidgets.QPushButton)
               if b.text().replace("&", "") in ("Discard", "Don't Save", "Discard All")]
    if discard:
        discard[-1].click()
        return
    out["boxes"].append(getattr(modal, "text", modal.windowTitle)()[:160])
    modal.reject() if hasattr(modal, "reject") else modal.close()
timer = QtCore.QTimer()
timer.timeout.connect(look)
timer.start(100)
def click(view, at):
    port = view.graphicsView().viewport()
    ratio = port.devicePixelRatioF()
    px, py = view.getPointOnScreen(at)
    QtTest.QTest.mouseClick(port, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                            QtCore.QPoint(int(px / ratio), int(port.height() - (py + 1) / ratio)))
    wait(400)
def dock():
    found = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    return found if found is not None and found.isVisible() else None
def picked():
    return sorted(s.ObjectName for s in FoamGui.Selection.getSelectionEx("*"))
for name in list(FoamApp.listDocuments()):
    FoamApp.closeDocument(name)
wait(300)
alone = closes.startswith("only")  # no other document
if not alone:
    other = FoamApp.newDocument("Other")
    other.addObject("Part::Box", "Kept")
    other.recompute()
    FoamGui.activeDocument().activeView().viewTop()
    FoamGui.activeDocument().activeView().fitAll()
doc = FoamApp.newDocument("Closed")
doc.addObject("Part::Box", "Box")
curve = Part.BSplineCurve()
curve.interpolate([V(0, 20, 0), V(10, 25, 0), V(20, 20, 0), V(30, 25, 0)])
doc.addObject("Part::Feature", "Curve").Shape = curve.toShape()
doc.recompute()
gui = FoamGui.getDocument("Closed")
gui.activeView().viewTop()
gui.activeView().fitAll()
wait(500)
area = window.findChild(QtWidgets.QMdiArea)
first = area.currentSubWindow()
if closes == "one of two views":
    gui.createView("Gui::View3DInventor")
    wait(500)
    area.setActiveSubWindow(first)
    wait(500)
view = gui.activeView()
FoamGui.Selection.clearSelection()
if form == "paint":
    from Gui import analysis_overlay
    out["form"] = analysis_overlay.start("Closed", "draft").paint_faces(doc.getObject("Box"), {1: (1.0, 0.0, 0.0)})
else:
    if form == "FoamCAD_EditCurve":
        FoamGui.Selection.addSelection("Closed", "Curve", "Edge1")
    FoamGui.runCommand(form)
    wait(900)
    out["form"] = dock().windowTitle() if dock() else None
    session = getattr(dock(), "_foamcad_pole_session", None) if dock() else None
    out["session"] = session is not None and session.filter is not None
    if session is not None:
        def ends(close=session.close):
            try:
                view.getSceneGraph()
                out.setdefault("view at the end of the form", "open")
            except Exception as exc:
                out.setdefault("view at the end of the form", str(exc))
            close()
        session.close = ends
    if form != "FoamCAD_EditCurve" and not alone:
        before = picked()
        click(view, V(5, 5, 10))
        out["selected nothing"] = picked() == before
if closes == "nothing":
    QtTest.QTest.keyClick(window, QtCore.Qt.Key_Escape)
    wait(300)
    if dock():
        dock().close()
        wait(500)
    FoamGui.Selection.clearSelection()
    click(view, V(5, 5, 10))
    out["selects again"] = picked()
elif closes in ("tab", "only tab", "one of two views"):
    first.close()
elif closes in ("document", "only document"):
    FoamApp.closeDocument("Closed")
elif closes == "all":
    FoamGui.runCommand("Std_CloseAllWindows")
# what the view gave back is written over at once, as a busy program does: a late write into it then always shows
filled = [bytearray(b"\\x41" * size) for size in range(520, 6000, 16) for _ in range(30)]
wait(1500)
del filled
if closes == "end":  # the answer goes out first
    keep = [timer]
    window._p38_l34 = keep
    QtCore.QTimer.singleShot(1500, window.close)
else:
    timer.stop()
    out["open"] = {d.Name: sorted(o.Name for o in d.Objects) for d in FoamApp.listDocuments().values()}
    if "Other" in out["open"] and closes in ("tab", "document"):
        FoamApp.setActiveDocument("Other")
        view = FoamGui.getDocument("Other").activeView()
        FoamGui.Selection.clearSelection()
        wait(300)
        click(view, V(5, 5, 10))
        out["picks"] = picked()
    if closes == "one of two views":
        out["left"] = dock().windowTitle() if dock() else None
        out["status"] = window.statusBar().currentMessage()
"""


def check(ok, label, detail=""):
    counts["pass" if ok else "fail"] += 1
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else " -- %s" % (detail,)), flush=True)


def settle():
    QtWidgets.QApplication.processEvents()
    QtTest.QTest.qWait(50)


def window():
    """The FoamCAD window of the last try, or a new one when that is gone."""
    if not tabs or not tabs[-1].alive():
        counts["windows"] += 1
        tabs.append(two_tabs.Tab(WORK, "w%d" % counts["windows"], settle=settle))
        if not tabs[-1].ready():
            raise RuntimeError("the FoamCAD window %d does not come up" % counts["windows"])
    return tabs[-1]


def attempt(form, closes):
    """(what the window said, its exit code or None while it runs)"""
    tab = window()
    said = tab.ask(TRY % (form, closes), 90)
    if "error" in said or closes == "end":
        tab.wait(lambda: not tab.alive(), 90)  # a crash report is written first
        if tab.alive():
            raise RuntimeError("%s, %s: the window stands still, pid %d: %s" % (form, closes, tab.pid, said))
    return said, tab.process.poll()


def ended(code):
    return "still runs" if code is None else "ended with 0x%08X" % (code & 0xFFFFFFFF)


OPEN = {"only tab": {}, "only document": {}, "tab": {"Other": ["Kept"]}, "document": {"Other": ["Kept"]}, "all": {},
        "one of two views": {"Other": ["Kept"], "Closed": ["Box", "Curve"]}}


def main():
    try:
        for form in FORMS:
            if form != "paint":
                said, code = attempt(form, "nothing")
                check(code is None and said.get("form") and said.get("session"),
                      "control %s: the form is open and listens in the view" % form, (ended(code), said))
                if form != "FoamCAD_EditCurve":
                    check(said.get("selected nothing") is True, "control %s: a click selects nothing" % form, said)
                check(said.get("selects again") == ["Box"], "control %s: cancelled, a click selects again" % form, said)
            for closes in ("only tab", "only document", "tab", "document", "all", "one of two views", "end"):
                for number in range(1 if closes == "end" else TRIES):
                    said, code = attempt(form, closes)
                    label = "13-6 %s, %s closed, try %d" % (form, "FoamCAD" if closes == "end" else closes, number + 1)
                    if closes == "end":
                        check(code == 0 and said.get("form"), label + ": ends with 0", (ended(code), said))
                        continue
                    ok = (code is None and said.get("form") and said.get("open") == OPEN[closes] and not said["boxes"]
                          and said.get("picks", ["Kept"]) == ["Kept"])
                    check(ok, label + ": FoamCAD runs on, the other document is kept", (ended(code), said))
                    if number == 0:
                        print("  view when the form ended: %s" % said.get("view at the end of the form"), flush=True)
                    if closes == "one of two views" and number == 0:
                        print("  left open: %s; status: %s" % (said.get("left"), said.get("status")), flush=True)
    except Exception:
        check(False, "the check ran to its end\n" + traceback.format_exc())
    finally:
        for tab in tabs:
            tab.close()
        shutil.rmtree(WORK, ignore_errors=True)
    print("SUMMARY: %(pass)d passed, %(fail)d failed, %(windows)d windows" % counts, flush=True)
    if counts["fail"]:
        raise RuntimeError("%d failed" % counts["fail"])


main()
