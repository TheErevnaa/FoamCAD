# SPDX-License-Identifier: LGPL-2.1-or-later
# gui_evidence long session: 2700 s -- each crash costs a new FoamCAD window, and one command is tried 30 times
"""BUG-5045, BUG-5046: a view or a document closed while a file dialog of FoamCAD is open.

    python Distribution/gui_evidence.py --script Test/bug5045_closed_under_dialog_gui_check.py

The commands run in a FoamCAD window of their own (two_tabs.py), so a crash ends one try and not the check; after a
crash the next try gets a new window. A try: a document with a box and a sheet, the sheet's view in front, the command;
when its file dialog shows, the sheet's view or the whole document is closed, or the workbench is changed; then the
dialog is cancelled or confirmed. Expected: FoamCAD runs on, no menu stays switched off, File > New from the menu bar
makes a document, no error box shows, and a document that is gone is not written. Each line says how many actions of the menu bar were
deleted under the dialog: with 0 the try could not have shown the crash of BUG-5045. A workbench change and the
closing of the last document rebuild the menu bar; the closing of a sheet's view beside a 3D view may leave it alone.
"""
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

from PySide6 import QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import two_tabs  # noqa: E402

TRIES = 10  # of each kind of closing
WORK = Path(tempfile.mkdtemp(prefix="bug5045"))
counts = {"pass": 0, "fail": 0, "windows": 0}
tabs, stuck = [], []

COMMANDS = ("Std_PrintPdf", "Std_SaveAs", "Std_SaveCopy", "Std_Export", "Std_Import", "Std_Open", "Std_MergeProjects",
            "Std_ExportDependencyGraph")
#: what the confirmed dialog is given: a file to write, or one to read
WRITES = {"Std_PrintPdf": "out.pdf", "Std_SaveAs": "out.foamcad", "Std_SaveCopy": "out.foamcad", "Std_Export": "out.brep",
          "Std_ExportDependencyGraph": "out.gv"}
READS = {"Std_Import": "in.brep", "Std_Open": "in.foamcad", "Std_MergeProjects": "in.foamcad"}

TRY = """
import os
import FoamApp, FoamGui, Part
from PySide6 import QtCore, QtTest, QtWidgets
command, closes, confirm, target, source = %r, %r, %r, %r, %r
QtW, window = QtWidgets, FoamGui.getMainWindow()
FoamApp.ParamGet("User parameter:BaseApp/Preferences/Dialog").SetBool("DontUseNativeDialog", True)
gone = []
out["boxes"], out["dialog"], state = [], False, {"step": 0}
def look():
    modal = QtW.QApplication.activeModalWidget()
    if isinstance(modal, QtW.QMessageBox):
        out["boxes"].append(modal.text()[:120])
        modal.reject()
        return
    if not isinstance(modal, QtW.QFileDialog):
        if modal is not None:  # a box this check does not know: named, and closed so that the rest can run
            out["boxes"].append("%%s '%%s': %%s" %% (type(modal).__name__, modal.windowTitle(),
                                                 [w.text()[:80] for w in modal.findChildren(QtW.QLabel)][:4]))
            modal.close()
        return
    state["step"] += 1
    if state["step"] == 5:
        out["dialog"] = True
        if closes == "view":
            sub.close()
        elif closes == "document":
            FoamApp.closeDocument(name)
        elif closes == "workbench":
            FoamGui.activateWorkbench("PartWorkbench" if out["workbench"] != "PartWorkbench" else "DraftWorkbench")
        elif closes == "other":
            FoamApp.newDocument("Front")
            out["front"] = 1
    elif state["step"] == 15:
        out["gone"] = len(gone)
        if confirm:
            for kind in modal.nameFilters():
                if "*" + os.path.splitext(target or source)[1] in kind:
                    modal.selectNameFilter(kind)
                    break
            modal.findChild(QtW.QLineEdit, "fileNameEdit").setText(target or source)
            QtCore.QMetaObject.invokeMethod(modal, "accept")
        else:
            modal.reject()
    elif state["step"] > 100:
        out["boxes"].append("the file dialog did not go away")
        modal.reject()
timer = QtCore.QTimer()
timer.timeout.connect(look)
timer.start(50)
for name in list(FoamApp.listDocuments()):  # one may still be opening (Std_Open of the last try)
    FoamApp.closeDocument(name)
if source and not os.path.exists(source):
    Part.makeBox(1, 2, 3).exportBrep(source) if source.endswith(".brep") else None
    if source.endswith(".foamcad"):
        other = FoamApp.newDocument("Other")
        other.addObject("Part::Box", "Box")
        other.recompute()
        other.saveAs(source)
        FoamApp.closeDocument(other.Name)
doc = FoamApp.newDocument("Closed")
name = doc.Name
box = doc.addObject("Part::Box", "Box")
sheet = doc.addObject("Spreadsheet::Sheet", "Sheet")
sheet.set("A1", "1")
doc.recompute()
FoamGui.getDocument(name).getObject("Sheet").doubleClicked()
QtTest.QTest.qWait(600)
area = window.findChild(QtW.QMdiArea)
sub = area.currentSubWindow()
out["view"] = sub.widget().metaObject().className() if sub and sub.widget() else None
FoamGui.Selection.clearSelection()
FoamGui.Selection.addSelection(name, "Box")
bar = window.menuBar()
for action in bar.actions():
    action.destroyed.connect(lambda *_a: gone.append(1))
out["actions"], out["workbench"] = len(bar.actions()), FoamGui.activeWorkbench().name()
if closes == "opening":  # the document that Open makes is closed between two slices of the stepped open (BUG-5049)
    class Closer:
        def slotCreatedDocument(self, new):
            opened = new.Name
            def close():
                out["opening"] = active() is not None and opened in FoamApp.listDocuments()
                FoamApp.closeDocument(opened)
            QtCore.QTimer.singleShot(0, close)
    from Gui.open_session import active
    closer = Closer()
    FoamApp.addDocumentObserver(closer)
try:
    FoamGui.runCommand(command)
except Exception as exc:
    out["raised"] = "%%s: %%s" %% (type(exc).__name__, exc)
out["status"] = window.statusBar().currentMessage()
QtTest.QTest.qWait(1200)
timer.stop()
if closes == "opening":
    FoamApp.removeDocumentObserver(closer)
out["open"] = name in FoamApp.listDocuments()
out["objects"] = {d.Name: len(d.Objects) for d in FoamApp.listDocuments().values()}
if out.get("front"):
    out["front"] = ["%%s %%s" %% (o.Name, o.TypeId) for o in FoamApp.getDocument("Front").Objects]
out["off"] = [a.text() for a in bar.actions() if a.isVisible() and not a.isEnabled()]
before = set(FoamApp.listDocuments())
def find(menu):
    for action in menu.actions():
        if action.menu() is not None:
            found = find(action.menu())
            if found is not None:
                return found
        elif action.data() == "Std_New" or action.objectName() == "Std_New":
            return action
new = find(bar)
if new is not None:
    new.trigger()
    QtTest.QTest.qWait(300)
out["new"] = len(set(FoamApp.listDocuments()) - before)
"""


def check(label, ok):
    counts["pass" if ok else "fail"] += 1
    print("[%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)


def settle():
    QtWidgets.QApplication.processEvents()
    QtTest.QTest.qWait(50)


def window():
    """The FoamCAD window of the last try, or a new one when that is gone."""
    if not tabs or not tabs[-1].alive() or tabs[-1] in stuck:
        counts["windows"] += 1
        tabs.append(two_tabs.Tab(WORK, "w%d" % counts["windows"], settle=settle))
        if not tabs[-1].ready():
            raise RuntimeError("the FoamCAD window %d does not come up" % counts["windows"])
    return tabs[-1]


def stands_still(tab):
    """Print where the window *tab* stands (its own stall reports) and take it out of use."""
    reports = sorted(WORK.joinpath("home").rglob("hang-*.txt"), key=lambda p: p.stat().st_mtime)
    reports += WORK.joinpath("home").rglob("fault.log")
    for path in reports[-3:]:
        print("--- the window stands still, %s:\n%s" % (
            path.name, path.read_text(encoding="utf-8", errors="replace")[:5000]), flush=True)
    print("--- its output:", (tab.folder / "output.txt").read_text(encoding="utf-8", errors="replace")[-1500:], flush=True)
    stuck.append(tab)


def attempt(command, closes, confirm):
    """One try: (what the window said, its exit code or None while it runs, whether the file was written)."""
    tab = window()
    target = WORK / WRITES[command] if command in WRITES else None
    source = WORK / READS[command] if command in READS else None
    if target is not None and target.exists():
        target.unlink()
    said = tab.ask(TRY % (command, closes, confirm, str(target or ""), str(source or "")), 120)
    if "error" in said:
        tab.wait(lambda: not tab.alive(), 60)  # a crash report is written first
        if tab.alive():  # stands still: where, then a new window for the next try
            stands_still(tab)
    return said, tab.process.poll(), target is not None and target.is_file() and target.stat().st_size > 0


def ended(code):
    return "still runs" if code is None else "ENDED with 0x%08X" % (code & 0xFFFFFFFF)


def case(command, closes, confirm):
    said, code, written = attempt(command, closes, confirm)
    label = "%s, %s closed, dialog %s" % (command, closes, "confirmed" if confirm else "cancelled")
    fair = said.get("dialog") and said.get("open") == (closes != "document")
    info = {k: said.get(k) for k in ("gone", "actions", "view", "boxes", "raised", "status", "off", "new")}
    check("%s: FoamCAD %s (%s)" % (label, ended(code), said.get("error") or info), code is None and bool(fair))
    if code is not None:
        return
    check("%s: no menu stays switched off, File > New works" % label, said.get("off") == [] and said.get("new") == 1)
    check("%s: no error box (%s)" % (label, said.get("boxes")), said.get("boxes") == [])
    if command in WRITES:
        may = confirm and closes != "document" and not (command == "Std_PrintPdf" and closes == "view")
        check("%s: file written %s" % (label, written), written == may)


def main():
    try:
        for closes in ("view", "workbench", "document"):
            crashes = deleted = 0
            for number in range(TRIES):
                said, code, _written = attempt("Std_PrintPdf", closes, False)
                crashes += code is not None
                deleted += bool(said.get("gone"))
                print("  %s, try %d: FoamCAD %s, %s of %s actions deleted, %s" % (
                    closes, number + 1, ended(code), said.get("gone"), said.get("actions"),
                    (said.get("error") or "")[-200:]), flush=True)
            check("Std_PrintPdf, %s closed under the dialog, %d tries: %d crashes" % (closes, TRIES, crashes),
                  crashes == 0)
            if closes != "view":
                check("Std_PrintPdf, %s: %d of the %d tries that ran on had deleted actions" % (
                    closes, deleted, TRIES - crashes), deleted == TRIES - crashes)
        still, boxes = 0, []
        for number in range(TRIES):  # one run stood still here (24 December, r14)
            said, code, _written = attempt("Std_Open", "document", True)
            still += "error" in said
            boxes += said.get("boxes") or []
            print("  open, try %d: FoamCAD %s, %s" % (
                number + 1, ended(code), said.get("error") or (said.get("gone"), said.get("boxes"), said.get("objects"))),
                flush=True)
        check("Std_Open, document closed, dialog confirmed, %d tries: %d without an answer" % (TRIES, still), still == 0)
        check("Std_Open, the document that opens is closed by the next try: no error box (%s)" % boxes, not boxes)
        for confirm in (False, True):
            case("Std_PrintPdf", "workbench", confirm)
            for command in COMMANDS:
                for closes in ("view", "document"):
                    case(command, closes, confirm)
        said, code, _written = attempt("Std_Open", "opening", True)
        check("Std_Open, its document closed while it opens: ends quietly (FoamCAD %s, %s)" % (ended(code), said.get(
            "error") or {k: said.get(k) for k in ("opening", "boxes", "objects", "off", "new")}),
            said.get("opening") is True and said.get("boxes") == [] and list(said["objects"]) == ["Closed"]
            and said.get("off") == [] and said.get("new") == 1)
        for command in ("Std_Import", "Std_MergeProjects"):  # another document becomes active under the dialog
            said, code, _written = attempt(command, "other", True)
            found = said.get("objects") or {}
            check("%s, another document in front meanwhile: goes into the document it was started in (FoamCAD %s, %s)"
                  % (command, ended(code), said.get("error") or (found, said.get("front"))),
                  found.get("Closed") == 3
                  and bool(said["front"]) and all(o.startswith("FoamCAD") for o in said["front"]))  # its own scene, lights and grid only
    except Exception:  # noqa: BLE001 - the record says so
        check("the check ran to its end\n" + traceback.format_exc(), False)
    finally:
        for tab in tabs:
            tab.close()
        shutil.rmtree(WORK, ignore_errors=True)
    print("BUG5045 %d pass, %d fail, %d windows" % (counts["pass"], counts["fail"], counts["windows"]), flush=True)


main()
