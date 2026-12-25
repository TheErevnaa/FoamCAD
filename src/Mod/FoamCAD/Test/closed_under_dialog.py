# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5047, BUG-5048: run a command whose document or view goes while its dialog is open (used by ``bug5047_*``).

As bug5045_closed_under_dialog_gui_check.py: the commands run in a FoamCAD window of their own (two_tabs.py). A try is
a document "Closed" with a box, a mesh, a sheet and a page; the command; and when its dialog shows, a script closes the
view it was started from (view), closes the document (document), puts another document with objects of the same names in
front (other), or both of the last (swap). Then the dialog is confirmed. Expected: FoamCAD runs on, no error, the other
document is as it was, no file is written of what is gone, and the status bar says why nothing happened.
"""
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

from PySide6 import QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import two_tabs  # noqa: E402

WORK = Path(tempfile.mkdtemp(prefix="bug5047"))
counts = {"pass": 0, "fail": 0, "windows": 0}
tabs = []

PAGE = "show('Page')"
SHEET = "show('Sheet')\nFoamGui.activeView().setCurrentIndex('A1')"
ACTION = """
from PySide6 import QtGui
START = lambda: next(a for a in sub.widget().findChildren(QtGui.QAction) if a.text() == %r).trigger()
"""


def run(command):
    return "START = lambda: FoamGui.runCommand(%r)\n" % command


def ribbon(command):
    """The command as the ribbon runs it: some stock commands are FoamCAD's own there."""
    return "from Gui.native_tasks import run_command\nSTART = lambda: run_command(%r)\n" % command


TRY = """
import os, threading
import FoamApp, FoamGui, Mesh, Part, MeshGui, PartGui, SpreadsheetGui, TechDrawGui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from Gui.commands_views import save_view, view_names
kind, given, closes, folder = @KIND@, @GIVEN@, @CLOSES@, @FOLDER@
QtW, window = QtWidgets, FoamGui.getMainWindow()
target = os.path.join(folder, given) if kind == "file" else given
if kind == "file" and given.startswith("w.") and os.path.exists(target):
    os.remove(target)
FoamApp.ParamGet("User parameter:BaseApp/Preferences/Dialog").SetBool("DontUseNativeDialog", True)
KINDS = {"file": QtW.QFileDialog, "input": QtW.QInputDialog, "message": QtW.QMessageBox, "dialog": QtW.QDialog}
out["boxes"], out["dialog"], state = [], False, {"step": 0}

def fill(doc, first):
    doc.addObject("Part::Box", "Box")
    doc.addObject("Mesh::Feature", "Mesh").Mesh = Mesh.createBox(1.0, 2.0, 3.0)
    doc.addObject("Spreadsheet::Sheet", "Sheet").set("A1", first)
    for name_ in ("FaceA", "FaceB"):
        doc.addObject("Part::Feature", name_).Shape = Part.makePlane(1, 1)
    page = doc.addObject("TechDraw::DrawPage", "Page")
    template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
    template.Template = os.path.join(FoamApp.getResourceDir(), "Mod", "TechDraw", "Templates",
                                     "Default_Template_A4_Landscape.svg")
    page.Template = template
    doc.recompute()
    FoamApp.setActiveDocument(doc.Name)
    save_view("One")
    for _ in range(100):
        if "One" in view_names(doc):
            break
        QtTest.QTest.qWait(50)

def state_of(doc):
    return {"objects": sorted(o.Name for o in doc.Objects if not o.Name.startswith("FoamCAD")),
            "alias": doc.Sheet.getAlias("A1"), "views": view_names(doc), "label": doc.Box.Label}

def words():
    # what a user can read in the status bar: the native message place has no width there (BUG-5006)
    return " | ".join(w.text() for w in window.statusBar().findChildren(QtW.QLabel)
                      if w.isVisible() and w.width() > 20 and w.text().strip())

def show(what):
    FoamGui.getDocument(name).getObject(what).doubleClicked()
    QtTest.QTest.qWait(600)
    global sub
    sub = area.currentSubWindow()

def select(what):
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(name, what)

def close_it():
    if closes == "view":
        sub.close()
    if closes in ("other", "swap"):
        front = FoamApp.newDocument("Front")
        fill(front, "front")
        out["before"] = state_of(front)
    if closes in ("document", "swap"):
        FoamApp.closeDocument(name)

def confirm(modal):
    if kind == "message":
        roles = ((QtW.QMessageBox.NoRole,) if target == "No"
                 else (QtW.QMessageBox.YesRole, QtW.QMessageBox.AcceptRole))
        next(b for b in modal.buttons() if modal.buttonRole(b) in roles).click()
        return
    if kind == "file":
        for text in modal.nameFilters():
            if "*" + os.path.splitext(target)[1] in text:
                modal.selectNameFilter(text)
                break
        modal.findChild(QtW.QLineEdit, "fileNameEdit").setText(target)
    elif target is not None:
        edit = next(e for e in modal.findChildren(QtW.QLineEdit) if e.isVisible())
        edit.clear()
        QtTest.QTest.keyClicks(edit, target)  # typed: Cell Properties does not hear of a setText
    for listing in modal.findChildren(QtW.QListWidget) if kind == "dialog" else ():
        listing.setCurrentRow(0)
    QtCore.QMetaObject.invokeMethod(modal, "accept")

def look():
    if state.get("busy"):
        return
    modal = QtW.QApplication.activeModalWidget()
    if modal is None:
        return
    if not isinstance(modal, KINDS[kind]) or (kind == "dialog" and isinstance(modal, QtW.QMessageBox)):
        out["boxes"].append("%s '%s': %s" % (type(modal).__name__, modal.windowTitle(),
                                             [w.text()[:120] for w in modal.findChildren(QtW.QLabel)][:4]))
        modal.close()
        return
    state["step"] += 1
    if state["step"] == 5:
        out["dialog"] = state["busy"] = True
        try:
            close_it()
        finally:
            state["busy"] = False
    elif state["step"] == 15:
        confirm(modal)
    elif state["step"] > 100:
        out["boxes"].append("the dialog did not go away")
        modal.reject()

FoamGui.Control.closeDialog()
for name in list(FoamApp.listDocuments()):
    FoamApp.closeDocument(name)
FoamApp.newDocument("Closed")
doc = FoamApp.ActiveDocument
name = doc.Name
fill(doc, "closed")
FoamGui.activeDocument().activeView().viewAxonometric()
QtTest.QTest.qWait(300)
area = window.findChild(QtW.QMdiArea)
sub = area.currentSubWindow()
window.statusBar().clearMessage()
exec(@SETUP@, globals())
# the time limit of a try: a fault that FoamCAD catches at the top of its loop leaves this script unfinished and
# the window without an answer, so the window ends itself
dead = threading.Timer(30, lambda: os._exit(99))
dead.daemon = True
dead.start()
timer = QtCore.QTimer()
timer.timeout.connect(look)
timer.start(50)
try:
    START()
except Exception as exc:
    out["raised"] = "%s: %s" % (type(exc).__name__, exc)
out["status"] = words()
for _ in range(100):  # a command that asks a worker first shows its dialog later
    if out["dialog"] or out["boxes"]:
        break
    QtTest.QTest.qWait(50)
QtTest.QTest.qWait(1500)
timer.stop()
out["status"] += " / " + words()
out["open"] = name in FoamApp.listDocuments()
out["alias"] = doc.Sheet.getAlias("A1") if out["open"] else None
out["old"] = out["open"] and any(o.Label == "Old" for o in doc.Objects)
out["panel"] = bool(FoamGui.Control.activeDialog())
dead.cancel()
if "before" in out:
    out["after"] = state_of(FoamApp.getDocument("Front"))
"""

READ_FILES = """
import os
import FoamApp, Mesh, Part
from PySide6 import QtGui
folder = @FOLDER@
Part.makeBox(1, 2, 3).exportBrep(os.path.join(folder, "r.brep"))
Mesh.createBox(1.0, 2.0, 3.0).write(os.path.join(folder, "r.stl"))
image = QtGui.QImage(8, 8, QtGui.QImage.Format_RGB32)
image.fill(0)
image.save(os.path.join(folder, "r.png"))
open(os.path.join(folder, "r.csv"), "w").write("1,2\\n")
open(os.path.join(folder, "r.svg"), "w").write('<svg xmlns="http://www.w3.org/2000/svg" width="297mm" height="210mm" '
                                               'viewBox="0 0 297 210"><rect width="10" height="10"/></svg>')
"""


def check(label, ok):
    counts["pass" if ok else "fail"] += 1
    print("[%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)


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
        said = tabs[-1].ask(READ_FILES.replace("@FOLDER@", repr(str(WORK))), 60)
        if "error" in said:
            raise RuntimeError(said["error"])
    return tabs[-1]


def case(label, kind, given, setup, closes):
    tab = window()
    code = TRY.replace("@KIND@", repr(kind)).replace("@GIVEN@", repr(given)).replace("@CLOSES@", repr(closes))
    output = tab.folder / "output.txt"
    before = output.stat().st_size
    said = tab.ask(code.replace("@FOLDER@", repr(str(WORK))).replace("@SETUP@", repr(setup)), 45)
    if "error" in said:
        tab.wait(lambda: not tab.alive(), 60)  # a crash report is written first
        print("--- its output:", output.read_text(encoding="utf-8", errors="replace")[-600:], flush=True)
    ended = tab.process.poll()
    label = "%s, %s" % (label, closes)
    if ended is not None or "error" in said:
        how = ("still runs" if ended is None else "lost the command in a fault" if ended == 99
               else "ENDED with 0x%08X" % (ended & 0xFFFFFFFF))
        check("%s: FoamCAD %s (%s)" % (label, how, said.get("error")), False)
        if ended is None and "no answer" in said["error"]:
            raise RuntimeError("the window hangs, the other tries would only wait for it")
        return
    check("%s: FoamCAD still runs, the dialog showed" % label,
          bool(said.get("dialog")) and said["open"] == (closes not in ("document", "swap")))
    check("%s: no error (%s, %s)" % (label, said.get("raised"), said["boxes"]),
          not said.get("raised") and not said["boxes"])
    faults = [line for line in output.read_bytes()[before:].decode("utf-8", "replace").splitlines()
              if "Access violation" in line]
    check("%s: no access violation, caught or not" % label, not faults)
    if faults:
        print("--- its output:", "\n".join(faults)[:3000], flush=True)
    if "before" in said:
        check("%s: the other document is as it was (%s)" % (label, "same" if said["before"] == said.get("after") else (
            said["before"], said.get("after"))), said["before"] == said.get("after"))
    written = kind == "file" and given.startswith("w.") and (WORK / given).is_file()
    if closes == "nothing" or "kept" in label:
        if kind == "file":
            check("%s: the file is written" % label, written and (WORK / given).stat().st_size > 0)
        elif kind == "message":
            check("%s: %s (old one there: %s, panel open: %s)" % (
                label, "nothing is replaced" if given == "No" else "the old one goes, the panel opens",
                said["old"], said["panel"]), (said["old"], said["panel"]) == (given == "No", given != "No"))
        else:
            check("%s: the cell has the alias (%s)" % (label, said["alias"]), said["alias"] == given)
        return
    check("%s: no file is written" % label, not written)
    check("%s: the status bar says so (%s)" % (label, said["status"][:200]),
          any(word in said["status"] for word in ("Cancelled:", "cancelled:", "Not changed:", "Not exported:",
                                                  "Not saved:")))


def main(cases, more=None):
    """Try *cases*: (label, dialog (file, input, message, dialog), what it is given, setup and start, closings), then
    call *more*, if given, with a FoamCAD window."""
    try:
        for label, kind, given, setup, closings in cases:
            for closes in closings:
                case(label, kind, given, setup, closes)
        if more is not None:
            more(window())
    except Exception:  # noqa: BLE001 - the record says so
        check("the check ran to its end\n" + traceback.format_exc(), False)
    finally:
        for tab in tabs:
            tab.close()
        shutil.rmtree(WORK, ignore_errors=True)
    print("BUG5047 %d pass, %d fail, %d windows" % (counts["pass"], counts["fail"], counts["windows"]), flush=True)
