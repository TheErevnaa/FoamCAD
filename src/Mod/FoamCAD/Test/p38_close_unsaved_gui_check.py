# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-1-11: a model that could not be saved is not lost by Enter or Esc when FoamCAD or its document closes.

    python Distribution/gui_evidence.py --script Test/p38_close_unsaved_gui_check.py

A model never saved: close FoamCAD, press Save, cancel Save As. The question that follows names the model; Enter and Esc
keep FoamCAD open with it. The same for closing the document alone. Only the button that says so closes; the recovery
then still offers the copy of that model.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p38_windows  # noqa: E402

TIMEOUT_S = 600
MODEL = """
import FoamApp
from Gui import autosave
FoamApp.ParamGet('User parameter:BaseApp/Preferences/Dialog').SetBool('DontUseNativeDialog', True)
doc = FoamApp.newDocument('Never saved')
doc.addObject('Part::Box', 'Box').Length = 321
doc.recompute()
store = autosave.recovery_store()
store.flush(60)
store.checkpoint(doc, reason='autosave')
out['pending'] = len(store.pending().records)
"""
# The way out of each question in turn; `how` is for the last one. The answer is written before FoamCAD ends.
CLOSE = """
import json, os, FoamApp, FoamGui
from PySide6 import QtCore, QtTest, QtWidgets
how, whole = %r, %r
seen = []
Key = QtCore.Qt.Key
def look():
    box = QtWidgets.QApplication.activeModalWidget()
    if isinstance(box, QtWidgets.QFileDialog):
        seen.append('Save As')
        box.reject()
    elif isinstance(box, QtWidgets.QMessageBox):
        if box.objectName() == 'confirmSave':
            seen.append('Save?')
            box.button(QtWidgets.QMessageBox.Save).click()
            return
        text = box.windowTitle() + ' | ' + box.text() + ' | ' + box.informativeText()
        seen.append([text, [b.text().replace('&', '') for b in box.buttons()]])
        Path = __import__('pathlib').Path
        Path(os.environ['TWO_TABS_FOLDER'], 'seen.json').write_text(json.dumps(seen), encoding='utf-8')
        if how == 'click':
            box.button(QtWidgets.QMessageBox.Discard).click()
        else:
            QtTest.QTest.keyClick(box, Key.Key_Return if how == 'enter' else Key.Key_Escape)
    elif box is not None:
        seen.append(type(box).__name__)
        box.reject()
timer = QtCore.QTimer()
timer.timeout.connect(look)
timer.start(300)
main = FoamGui.getMainWindow()
if whole:
    out['closed'] = main.close()
else:
    area = main.centralWidget()    # none is active when another program has the focus
    (area.currentSubWindow() or area.subWindowList()[-1]).close()
QtTest.QTest.qWait(500)
timer.stop()
out['seen'] = seen
out['kept'] = [d.Label for d in FoamApp.listDocuments().values() if d.getObject('Box')]
"""
OFFER = "from Gui import autosave\nout['offer'] = [r.document for r in autosave.recovery_store().pending().records]\n"

with p38_windows.Windows("P38 CLOSE UNSAVED", TIMEOUT_S - 60) as w:
    for name, whole in (("quit", True), ("document", False)):
        for how in ("enter", "esc"):
            tab = w.start(name + how)
            w.ask(tab, MODEL)
            said = tab.ask(CLOSE % (how, whole), 60)
            seen = said.get("seen") or []
            w.check(said.get("kept") == ["Never saved"] and tab.alive(),
                    "close the %s, Save, cancel, %s: the model is still open (%s)" % (name, how, said))
            w.check(seen and "Never saved" in str(seen[-1]) and "Close Without Saving" in str(seen[-1]),
                    "the question names the model and what the button does (%s)" % seen[-1:])
            if tab.alive():
                tab.ask("import FoamApp\nfor n in list(FoamApp.listDocuments()):\n    FoamApp.closeDocument(n)\n")
    tab = w.start("click")
    w.ask(tab, MODEL)
    tab.ask(CLOSE % ("click", True), 60)
    w.check(tab.wait(lambda: not tab.alive(), 60), "Close Without Saving ends FoamCAD")
    after = w.start("after")
    offer = w.ask(after, OFFER).get("offer")
    w.check(offer == ["Never saved"], "the next FoamCAD still offers the recovery copy of the model whose save was "
            "cancelled, and none of a model closed on purpose (%s)" % offer)
