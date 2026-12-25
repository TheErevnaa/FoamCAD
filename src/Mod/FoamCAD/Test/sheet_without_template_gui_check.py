# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, BUG-4969: a drawing sheet whose template was deleted is refused in words by print and export, no crash.

The sheet's own right-click menu, the print commands of the application and FoamCAD's export operations.
Run: Distribution/gui_evidence.py --script Test/sheet_without_template_gui_check.py
"""
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp as App  # noqa: E402
import FoamGui  # noqa: E402
from PySide6 import QtCore, QtGui, QtTest, QtWidgets  # noqa: E402

from foamcad.cad.units import Quantity  # noqa: E402
from Gui import drawing_sheet_pick  # noqa: E402
from Gui.commands import invoke  # noqa: E402
from job_wait import resolve  # noqa: E402

TIMEOUT_S = 240
WORK = Path(tempfile.mkdtemp(prefix="notemplate"))
App.ParamGet("User parameter:BaseApp/Preferences/Dialog").SetBool("DontUseNativeDialog", True)
VIEW = App.ParamGet("User parameter:BaseApp/Preferences/Mod/TechDraw/View")
MANUAL = 3  # TechDraw's ViewFrameMode in which Toggle Frames works
failed = []


def check(ok, label, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if detail == "" else " -- %s" % (detail,)), flush=True)
    if not ok:
        failed.append(label)


def pump(seconds):
    QtTest.QTest.qWait(int(seconds * 1000))


def run_op(op, **params):
    result = resolve(invoke(op, **params), 60)
    pump(0.5)
    return result


def answered(action, entry=None, name=None):
    """Do ``action``; pick ``entry`` of a menu that opens, press OK on messages, give file dialogs ``name`` or cancel."""
    said = []

    def look():
        popup = QtWidgets.QApplication.activePopupWidget()
        dialog = QtWidgets.QApplication.activeModalWidget()
        if isinstance(popup, QtWidgets.QMenu) and entry:
            pick = next(a for a in popup.actions() if a.text().replace("&", "") == entry)
            print("menu: %s" % entry, flush=True)
            at = popup.actionGeometry(pick).center()  # later: what it opens would keep this timer from firing again
            QtCore.QTimer.singleShot(0, lambda: QtTest.QTest.mouseClick(popup, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, at))
        elif isinstance(dialog, QtWidgets.QMessageBox):
            said.append(dialog.text())
            QtTest.QTest.mouseClick(dialog.buttons()[0], QtCore.Qt.LeftButton)
        elif isinstance(dialog, QtWidgets.QFileDialog) and name and not said:
            said.append("file dialog")
            dialog.findChild(QtWidgets.QLineEdit, "fileNameEdit").setText(str(name))
            QtCore.QTimer.singleShot(0, dialog.accept)
        elif dialog is not None:
            said.append(type(dialog).__name__)
            dialog.reject()

    timer = QtCore.QTimer(interval=300)
    timer.timeout.connect(look)
    timer.start()
    action()
    pump(1.5)
    timer.stop()
    return said


def right_click():
    port = drawing_sheet_pick.page_views()[0].viewport()
    at = QtCore.QPoint(port.width() // 2, 20)
    sheet = port.parentWidget().parentWidget()
    while sheet.metaObject().className() != "TechDrawGui::MDIViewPage":
        sheet = sheet.parentWidget()
    QtWidgets.QApplication.sendEvent(sheet, QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Mouse, at, port.mapToGlobal(at)))


def refused(said):
    return len(said) == 1 and "template" in said[0] and "Drawing A" in said[0]


def run():
    doc = App.newDocument("NoTemplate")
    doc.addObject("Part::Box", "Box")
    doc.recompute()
    run_op("DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape")
    doc.Sheet.Label = "Drawing A"
    doc.Sheet.ViewObject.doubleClicked()
    pump(3)
    run_op("DRAWING.VIEW.BASE", sheet="Sheet", source=["Box"], direction="front", scale=1.0, name="Front",
           x=Quantity(100.0, "mm"), y=Quantity(100.0, "mm"))
    good = run_op("DRAWING.EXPORT.SVG", sheet="Sheet", path=str(WORK / "with.svg"))
    check(good.succeeded and (WORK / "with.svg").stat().st_size > 1000, "4969: with its template the sheet exports", good.message)
    doc.removeObject(doc.Sheet.Template.Name)
    doc.recompute()
    pump(1)
    check(doc.Sheet.Template is None and doc.getObject("Front") is not None, "the template is gone, the view is there")

    for op, end in (("DRAWING.EXPORT.PDF", "pdf"), ("DRAWING.EXPORT.SVG", "svg"), ("DRAWING.PRINT", "pdf")):
        path = WORK / ("%s.%s" % (op, end))
        got = run_op(op, sheet="Sheet", path=str(path))
        check(not got.succeeded and "no template" in str(got.message) and not path.exists(), "4969: %s is refused in words" % op,
              got.message)
    for command in ("Std_PrintPreview", "Std_PrintPdf", "Std_Print"):
        said = answered(lambda command=command: FoamGui.runCommand(command))
        check(refused(said), "4969: %s is refused in words" % command, said)
    for entry in ("Export SVG", "Export PDF"):
        said = answered(right_click, entry)
        check(refused(said), "4969: %s of the sheet's menu is refused in words" % entry, said)
    said = answered(right_click, "Export DXF", WORK / "out.dxf")
    check(said == ["file dialog"] and (WORK / "out.dxf").is_file(), "4969: Export DXF, which needs no paper size, writes the file",
          said)
    mode = VIEW.GetInt("ViewFrameMode", 0)
    VIEW.SetInt("ViewFrameMode", MANUAL)
    try:
        said = answered(right_click, "Toggle Frames")
        check(not said, "4969: Toggle Frames of the sheet's menu goes through", said)
    finally:
        VIEW.SetInt("ViewFrameMode", mode)
    log = Path(App.ConfigGet("LoggingFileName")).read_text(encoding="utf-8", errors="replace")
    check(len(log) > 1000, "the log is there")
    check("Access violation" not in log, "4969: no access violation is in the log", log.count("Access violation read"))


try:
    run()
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    traceback.print_exc()
    check(False, "the check ran to its end", exc)
for name in list(App.listDocuments()):
    App.closeDocument(name)
print("SHEET WITHOUT TEMPLATE: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
