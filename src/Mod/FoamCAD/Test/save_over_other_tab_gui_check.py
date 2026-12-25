# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4937 (live): nothing is saved over a file that is open in another FoamCAD tab of Erevnaa.AI.

Run with ``Distribution/gui_evidence.py --script Test/save_over_other_tab_gui_check.py``. Save As of a saved and of a
new model, and an agent's save, all to the file the first tab has open; then an assembly with a part open there. The
file dialog is answered by the check (its answer, then Cancel); everything after it is the real command. Save a Copy,
and the first save of a new model when it is closed and by Save All, are answered in the stock dialogs themselves; an
ordinary window writes there as ever.
The new model is closed with the close button of its tab: Std_CloseActiveWindow does nothing while another program's
window is the active one, and two tabs and a third window change places here.
"""
import hashlib
import shutil
import sys
import tempfile
import time
from pathlib import Path

import FoamApp as App
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import two_tabs  # noqa: E402

TIMEOUT_S = 1200
WORK = Path(tempfile.mkdtemp(prefix="save over "))
failed, tabs = [], []

SAVE_AS = """
import FoamApp, FoamGui
from PySide6 import QtCore
from Gui import options_host
from Gui.native_tasks import run_command
FoamApp.ParamGet('User parameter:BaseApp/Preferences/Dialog').SetBool('DontUseNativeDialog', True)
FoamApp.setActiveDocument(%r)
FoamGui.setActiveDocument(%r)
FoamGui.activateView('Gui::View3DInventor', False)
ANSWERS = [%r]
options_host.file_dialog = lambda *a, **k: ANSWERS.pop(0) if ANSWERS else ''
QtCore.QTimer.singleShot(0, lambda: run_command('Std_SaveAs'))
"""
MODAL = """
from PySide6 import QtWidgets
m = QtWidgets.QApplication.activeModalWidget()
out['modal'] = [type(m).__name__, m.windowTitle(), getattr(m, 'text', lambda: '')()] if m else None
"""
SHUT = "from PySide6 import QtWidgets\nm = QtWidgets.QApplication.activeModalWidget()\nm and m.reject()"
STATE = """
import os, FoamApp, FoamGui
from Gui import notices
out['docs'] = {d.Name: d.FileName and os.path.normpath(d.FileName) for d in FoamApp.listDocuments().values()}
out['notices'] = [notices.line(n) for n in notices.NOTICES.entries()]
out['status'] = FoamGui.getMainWindow().statusBar().currentMessage()
"""


FRONT = """
import FoamApp, FoamGui
from PySide6 import QtCore
from Gui.native_tasks import run_command
FoamApp.ParamGet('User parameter:BaseApp/Preferences/Dialog').SetBool('DontUseNativeDialog', True)
FoamApp.setActiveDocument(%r)
FoamGui.setActiveDocument(%r)
FoamGui.activateView('Gui::View3DInventor', False)
"""
RUN = FRONT + "QtCore.QTimer.singleShot(0, lambda: run_command(%r))\n"
# the close button of the tab in front, as a user clicks it; the document's own tab, found by its view
CLOSE = FRONT + """
from PySide6 import QtTest, QtWidgets
canvas = FoamGui.getDocument(%r).mdiViewsOfType('Gui::View3DInventor')[0].graphicsView()
area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
index = next(i for i, sub in enumerate(area.subWindowList()) if sub.isAncestorOf(canvas))
bar, sides = area.findChild(QtWidgets.QTabBar, 'mdiAreaTabBar'), QtWidgets.QTabBar.ButtonPosition
button = bar.tabButton(index, sides.RightSide) or bar.tabButton(index, sides.LeftSide)
QtCore.QTimer.singleShot(0, lambda: QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton))
"""
# one dialog answered as a user does: a file dialog with NAME, a question with Save or Yes, a message with OK
ANSWER = """
from PySide6 import QtCore, QtTest, QtWidgets
NAME = %r
m = QtWidgets.QApplication.activeModalWidget()
if isinstance(m, QtWidgets.QFileDialog):
    out['said'] = 'file dialog'
    if NAME:
        m.findChild(QtWidgets.QLineEdit, 'fileNameEdit').setText(NAME)
        QtCore.QTimer.singleShot(0, m.accept)
    else:
        QtCore.QTimer.singleShot(0, m.reject)
elif isinstance(m, QtWidgets.QMessageBox):
    out['said'] = m.text()
    B = QtWidgets.QMessageBox
    button = next((b for b in map(m.button, (B.Save, B.Yes, B.Ok)) if b), None) or m.buttons()[0]
    QtCore.QTimer.singleShot(0, lambda: QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton))
elif m:
    out['said'] = type(m).__name__
"""


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle():
    QtWidgets.QApplication.processEvents()
    QtTest.QTest.qWait(50)


def start(name, *files):
    tab = two_tabs.Tab(WORK, name, files, two_tabs.tab_env(WORK, name), settle)
    tabs.append(tab)
    return tab


def model(name, link=None):
    doc = App.newDocument(name)
    if link is None:
        doc.addObject("Part::Box", "Box")
    else:
        part = App.openDocument(str(link))
        doc.saveAs(str(WORK / (name + ".foamcad")))
        doc.addObject("App::Link", "Link").LinkedObject = part.Box
    doc.recompute()
    path = WORK / (name + ".foamcad")
    doc.saveAs(str(path))
    for other in list(App.listDocuments()):
        App.closeDocument(other)
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def answer(ask, names, wait):
    """Answer the dialogs until none is left: the file dialogs with ``names`` in turn. What each of them said."""
    names, said, quiet = list(names), [], 0
    while quiet < 4 and len(said) < 20:
        reply = ask(ANSWER % (names[0] if names else ""))
        got = reply.get("said") or reply.get("error")
        if got == "file dialog" and names:
            names.pop(0)
        if got:
            said.append(got)
        quiet = 0 if got else quiet + 1
        wait(0.5)
    return said


def stock_dialogs(b, one, saved, before):
    """Save a Copy, closing and Save All in tab ``b``: to the first tab's file, then to a free name."""
    wait = lambda seconds: b.wait(lambda: False, seconds)  # noqa: E731
    for command, label in (("Std_SaveCopy", "Save a Copy"), ("Close", "Save when a new model is closed"),
                           ("Std_SaveAll", "Save All of a new model")):
        name, free = saved, WORK / ("Free %s.foamcad" % command)
        if command != "Std_SaveCopy":
            name = b.ask("import FoamApp\nd = FoamApp.newDocument('New')\nd.addObject('Part::Box', 'Box')\n"
                         "d.recompute()\nout['name'] = d.Name").get("name")
        file = b.ask(STATE)["docs"][name]
        b.ask((CLOSE if command == "Close" else RUN) % (name, name, name if command == "Close" else command))
        wait(1.5)
        said = answer(b.ask, [str(one), str(free)], wait)
        refused = [s for s in said if one.name in s and "another FoamCAD tab" in s]
        check(len(refused) == 1 and said.count("file dialog") == 2, "%s: refused in words, then asked again (%s)" % (label, said))
        check(digest(one) == before, "%s: the first tab's file is untouched" % label)
        check(bool(b.wait(free.is_file, 20)), "%s: the free name is written" % label)
        docs = b.ask(STATE)["docs"]
        want = {"Std_SaveCopy": file, "Close": None, "Std_SaveAll": str(free)}[command]
        check(docs.get(name) == want, "%s: the model is %s" % (label, docs.get(name) or "closed"))
        name in docs and name != saved and b.ask("import FoamApp\nFoamApp.closeDocument(%r)" % name)


def ordinary_window(one):
    """This window is no tab of Erevnaa.AI: Save a Copy writes over the file as it always did."""
    said, names = [], [str(one)]

    def look():  # by a timer: the command runs its dialogs inside this window's own event loop
        out = {}
        exec(ANSWER % (names[0] if names else ""), {"out": out})  # noqa: S102 - the same code as in the tabs
        if out.get("said") == "file dialog" and names:
            names.pop(0)
        if out.get("said"):
            said.append(out["said"])

    doc = App.newDocument("Plain")
    doc.addObject("Part::Box", "Box")
    doc.recompute()
    before = digest(one)
    timer = QtCore.QTimer(interval=500)
    timer.timeout.connect(look)
    timer.start()
    exec(RUN % (doc.Name, doc.Name, "Std_SaveCopy"), {})  # noqa: S102
    QtTest.QTest.qWait(5000)
    timer.stop()
    check(said.count("file dialog") == 1 and not any("another FoamCAD tab" in s for s in said) and digest(one) != before,
          "an ordinary window saves its copy there without a word about tabs (%s)" % said)
    App.closeDocument(doc.Name)


def run():
    one, two = model("Fan One"), model("Duct Two")
    rotor = model("Rotor", link=one)
    before = digest(one)
    a, b = start("a", one), start("b", two)
    if not check(all([a.ready(), b.ready()]), "two tabs, each with its own file"):
        return
    b.wait(lambda: str(two) in map(str, b.ask(STATE).get("docs", {}).values()), 30)
    b.wait(lambda: False, 3)
    new = b.ask("import FoamApp\nd = FoamApp.newDocument('Fresh')\nd.addObject('Part::Box', 'Box')\nd.recompute()\n"
                "out['name'] = d.Name").get("name")
    saved = next(n for n, f in b.ask(STATE)["docs"].items() if f)
    for name, what in ((saved, "a saved model"), (new, "a new model")):
        file = b.ask(STATE)["docs"][name]
        b.ask(SAVE_AS % (name, name, str(one)))
        b.wait(lambda: b.ask(MODAL).get("modal"), 10)
        said = b.ask(MODAL).get("modal")
        check(bool(said) and one.name in said[2] and "another FoamCAD tab" in said[2],
              "Save As of %s onto it is refused in words (%s)" % (what, said))
        for _ in range(4):
            b.ask(SHUT)
            b.wait(lambda: False, 0.5)
        b.wait(lambda: False, 5)  # a save that did start has ended
        check(b.ask(STATE)["docs"][name] == file and digest(one) == before,
              "%s keeps its name and the file is untouched" % what)
    for name, target in ((saved, WORK / "Duct Three.foamcad"), (new, WORK / "Fresh Two.foamcad")):
        b.ask(SAVE_AS % (name, name, str(target)))
        done = b.wait(lambda: target.is_file() and not b.ask("import FoamGui\nout['m'] = FoamGui.getDocument(%r).Modified"
                                                            % name).get("m"), 60)
        check(done and b.ask(STATE)["docs"][name] == str(target) and not b.ask(MODAL).get("modal"),
              "Save As to a free name writes it and the model follows (%s, %s)" % (target.name, b.ask(MODAL)))
        doc = App.openDocument(str(target))
        check(doc.getObject("Box") is not None, "the file opens with its model")
        App.closeDocument(doc.Name)
    by_host = "from Gui.agent_session import _GuiAppHost\n_GuiAppHost().save_document(%r, %r)"
    by_facade = ("import FoamApp\nfrom Gui.commands import invoke\nFoamApp.setActiveDocument(%r)\n"
                 "r = invoke('DOC.SAVE_AS', path=%r, overwrite=True)\nout['r'] = str(r and r.message)")
    for label, code in (("document_save", by_host), ("DOC.SAVE_AS", by_facade)):
        said = b.ask("try:\n    " + (code % (saved, str(one))).replace("\n", "\n    ") + "\n    out['said'] = "
                     "str(out.get('r', 'saved'))\nexcept Exception as e:\n    out['said'] = str(e)")
        b.ask(SHUT)
        check("another FoamCAD tab" in str(said.get("said")) and one.name in str(said.get("said"))
              and digest(one) == before, "an agent's %s is refused (%s)" % (label, said))
    stock_dialogs(b, one, saved, before)
    ok = b.ask("from Gui.agent_session import _GuiAppHost\nout['f'] = _GuiAppHost().save_document(%r, %r)"
               % (saved, str(WORK / "Free.foamcad")))
    check((WORK / "Free.foamcad").is_file(), "a name nobody has open is still saved (%s)" % ok)

    b.ask("from Gui.open_router import open_paths\nopen_paths([%r])" % str(rotor))
    check(b.wait(lambda: str(rotor) in b.ask(STATE)["docs"].values(), 30), "an assembly with that part opens (%s)"
          % b.ask(STATE)["docs"])
    b.wait(lambda: False, 7)  # three looks
    said = [n for n in b.ask(STATE)["notices"] if one.name in n and "is open in another FoamCAD tab too" in n]
    check(len(said) == 1, "that the part is open in another tab is said once (%s)" % said)
    check(digest(one) == before, "the file is untouched at the end")
    ordinary_window(one)


try:
    run()
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    import traceback
    traceback.print_exc()
    check(False, "check raised %r" % exc)
finally:
    for tab in tabs:
        for _ in range(4):
            tab.alive() and tab.ask(SHUT)
    left = [t.pid for t in tabs if t.close() is None]
    if left:
        check(False, "still running: %s" % left)
    if failed:
        for tab in tabs:
            print("--- output of", tab.name,
                  (tab.folder / "output.txt").read_text(encoding="utf-8", errors="replace")[-1500:])
    shutil.rmtree(WORK, ignore_errors=True)
print("BUG-4937 SAVE OVER OTHER TAB: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
