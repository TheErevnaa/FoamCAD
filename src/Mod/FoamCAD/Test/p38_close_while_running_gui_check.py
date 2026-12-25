# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-17-2: closing a model, all models or FoamCAD while a command still runs asks first; the command's result is not lost
without a word.

    python Distribution/gui_evidence.py --script Test/p38_close_while_running_gui_check.py

Commands take 6 s here (FOAMCAD_TASK_DELAY_S). A box is started, then the tab, all tabs or the main window is closed.
The question that names the running command is answered with Esc, so the model stays open and gets its box. "Save the
changes?" is answered with Save. Control: the command has ended before.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p38_windows  # noqa: E402

TIMEOUT_S = 900
CLOSE = """
import FoamApp, FoamGui, json, time
from pathlib import Path
from PySide6 import QtCore, QtTest, QtWidgets
from Gui import job_host
from Gui.commands import invoke
from foamcad.facade.envelope import Quantity
path, how, dirty, finished = %r, %r, %r, %r
window = FoamGui.getMainWindow()
pool = job_host.host().pool
def until(cond, seconds):
    end = time.monotonic() + seconds
    while not cond() and time.monotonic() < end:
        QtTest.QTest.qWait(20)
    return bool(cond())
def box(name, wait):
    ended = []
    invoke('CAD.PRIMITIVE.CREATE', then=ended.append, kind='box', name=name,
           **{k: Quantity(5.0, 'mm') for k in ('length', 'width', 'height')})
    if wait:
        until(lambda: ended, 90)
        QtTest.QTest.qWait(300)
until(lambda: pool is not None and any(pool.ready(n) for n in pool.usable()), 90)
doc = FoamApp.newDocument(Path(path).stem)
name = doc.Name
box('First', True)
doc.saveAs(path)
FoamGui.getDocument(name).Modified = False
if dirty:
    box('Second', True)
box('Wanted', finished)
QtTest.QTest.qWait(1000)
state = {'running': len(job_host.in_flight(name)), 'boxes': []}
note = Path(path).with_suffix('.json')
def tell():
    note.write_text(json.dumps(state))
def look():
    modal = QtWidgets.QApplication.activeModalWidget()
    if modal is None:
        return
    text = modal.text() if isinstance(modal, QtWidgets.QMessageBox) else modal.windowTitle()
    state['boxes'].append(text)
    tell()
    save = modal.button(QtWidgets.QMessageBox.Save) if isinstance(modal, QtWidgets.QMessageBox) else None
    save.click() if save is not None and 'running' not in text else modal.reject()
timer = QtCore.QTimer()
timer.timeout.connect(look)
timer.start(200)
tell()
if how == 'tab':
    window.findChild(QtWidgets.QMdiArea).currentSubWindow().close()
elif how == 'all':
    FoamGui.runCommand('Std_CloseAllWindows')
else:
    window.close()
until(lambda: name not in FoamApp.listDocuments(), 3)
state['open'] = name in FoamApp.listDocuments()
tell()
if state['open']:
    until(lambda: any(o.Name == 'Wanted' for o in FoamApp.getDocument(name).Objects), 40)
    FoamApp.getDocument(name).save()
timer.stop()
if name in FoamApp.listDocuments():
    FoamApp.closeDocument(name)
"""

with p38_windows.Windows("P38 CLOSE WHILE RUNNING", TIMEOUT_S - 60) as w:
    folder = w.work / "models"
    folder.mkdir()
    slow = {"FOAMCAD_EXECUTION": "scheduled", "FOAMCAD_TASK_DELAY_S": "6"}

    def case(tab, label, how, dirty=False, finished=False):
        path = folder / (label.replace(" ", "") + ".foamcad")
        said = tab.ask(CLOSE % (str(path), how, dirty, finished), 300)
        if how == "quit":
            tab.wait(lambda: not tab.alive(), 20)
        elif "error" in said:
            w.check(False, "%s: %s" % (label, said["error"][-900:]))
        state = json.loads(path.with_suffix(".json").read_text())
        w.check(bool(state["running"]) != finished, "fixture: %s, commands running: %d" % (label, state["running"]))
        asked = [text for text in state["boxes"] if "running" in text]
        held = sorted(p38_windows.objects(path))
        if finished:
            w.check(not asked, "control: %s, no question about a command (%s)" % (label, state["boxes"]))
            w.check("Wanted" in held, "control: %s, the file holds the command's box (%s)" % (label, held))
        else:
            w.check(asked, "%s: asks about the running command (%s)" % (label, state["boxes"]))
            w.check("Wanted" in held, "%s: answered with Esc, the command's box is kept (%s)" % (label, held))

    a = w.start("a", **slow)
    case(a, "command finished", "tab", finished=True)
    case(a, "tab closed", "tab")
    case(a, "changed tab closed", "tab", dirty=True)
    case(a, "all closed", "all")
    case(w.start("b", **slow), "quit after the command", "quit", finished=True)
    case(w.start("c", **slow), "quit", "quit")
    case(w.start("d", **slow), "quit changed", "quit", dirty=True)
