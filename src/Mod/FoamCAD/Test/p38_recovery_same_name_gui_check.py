# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-1-1 / F-1-2 in windows: the unsaved work of two crashed sessions, both Design_00, is offered until each is dealt with.

    python Distribution/gui_evidence.py --script Test/p38_recovery_same_name_gui_check.py

Window a crashes with an unsaved Design_00 (111) and, as a control, an unsaved Bracket (333); window b with its own
Design_00 (222). Window c sees both models as rows of the recovery dialog and restores the first: the others stay on
offer. Window d draws the next Design_00 (444), ten recovery copies long, and crashes: 111 is still on offer.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p38_windows  # noqa: E402

TIMEOUT_S = 900
WORK = """
import FoamApp
from Gui import autosave
label, copies, size = %r, %d, %d
doc = FoamApp.newDocument(label) if label else (FoamApp.ActiveDocument or FoamApp.newDocument())
box = doc.addObject('Part::Box', 'Box')
store = autosave.recovery_store()
store.flush(60)
for i in range(copies):
    box.Length = size
    box.Height = 10 + i
    doc.recompute()
    store.checkpoint(doc, reason='autosave')
out['label'], out['keep'] = doc.Label, store.keep
"""
LOOK = """
import FoamApp
from PySide6 import QtCore, QtWidgets
from Gui import autosave, options_host, recovery_dialog
restore = %r
store = autosave.recovery_store()
store.flush(60)
def offered():
    sizes = set()
    for record in store.pending().records:
        doc = FoamApp.openDocument(str(store.verify(record)), True)
        sizes.add(round(doc.Box.Length.Value))
        FoamApp.closeDocument(doc.Name)
    return sorted(sizes)
out['offered'] = offered()
dialog = recovery_dialog._dialog_class()(store, store.pending())
table = dialog.table
out['rows'] = sorted(table.topLevelItem(i).text(0) for i in range(table.topLevelItemCount()))
if restore:
    options_host.file_dialog = lambda *a, **k: restore
    def press():
        box = QtWidgets.QApplication.activeModalWidget()
        if isinstance(box, QtWidgets.QMessageBox):
            box.accept()
    timer = QtCore.QTimer()
    timer.timeout.connect(press)
    timer.start(200)
    table.setCurrentItem(table.topLevelItem(0))
    dialog.restore_selected()
    timer.stop()
    out['restored'] = round(FoamApp.ActiveDocument.Box.Length.Value)
    out['after'] = offered()
dialog.close()
"""

with p38_windows.Windows("P38 RECOVERY SAME NAME", TIMEOUT_S - 60) as w:
    a = w.start("a")
    said = w.ask(a, WORK % ("", 2, 111))
    w.ask(a, WORK % ("Bracket", 2, 333))
    w.crash(a)
    b = w.start("b")
    again = w.ask(b, WORK % ("", 2, 222))
    w.check(said.get("label") == again.get("label"), "fixture: both sessions call their model %s" % said.get("label"))
    w.crash(b)
    c = w.start("c")
    seen = w.ask(c, LOOK % str(w.work / "back.foamcad"), 200)
    w.check(seen.get("offered") == [111, 222, 333], "control: all three are on offer first (%s)" % seen.get("offered"))
    w.check(len(seen.get("rows", ())) == 3, "the dialog has a row for each model (%s)" % seen.get("rows"))
    left = [size for size in (111, 222, 333) if size != seen.get("restored")]
    w.check(333 in seen.get("after", ()), "control: the model of another name is on offer after a restore")
    w.check(seen.get("after") == left, "restoring %s leaves the others on offer (%s)"
            % (seen.get("restored"), seen.get("after")))
    w.crash(c)
    d = w.start("d")
    said = w.ask(d, WORK % ("", 10, 444), 200)
    w.crash(d)
    e = w.start("e")
    seen = w.ask(e, LOOK % "", 200)
    w.check(444 in seen.get("offered", ()), "control: the newest crash is on offer (%s)" % seen.get("offered"))
    w.check(111 in seen.get("offered", ()), "ten copies of the next %s do not push out the first one (%s)"
            % (said.get("label"), seen.get("offered")))
