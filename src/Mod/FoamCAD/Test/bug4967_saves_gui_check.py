# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4967: a Save must write, whatever else is under way; every result here is read back from the file.

One part (a 400-hole plate and a small box whose length is the edit) and one assembly file that links to it. Std_Save as
Ctrl+S runs it: two Saves in one turn, a second Save while the worker writes the first, one after the other, a Save while
the worker copy of the linked file is being made, the save worker ending in the middle, and closing the window directly
after a Save (the stock question, answered with Save).
"""
import re
import sys
import tempfile
import traceback
from pathlib import Path

import FoamApp
import FoamGui
import Part
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent if "__file__" in globals()
                       else Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD" / "Test"))
import w4_n9_22_lib as L  # noqa: E402
from w4_n9_22_lib import Q, wait, wait_for  # noqa: E402

V = FoamApp.Vector
WORK = Path(tempfile.mkdtemp(prefix="bug4967"))
BOXES, SAID = [], []


def answer_box():
    box = QtWidgets.QApplication.activeModalWidget()
    if isinstance(box, QtWidgets.QMessageBox):
        BOXES.append(box.text())
        button = box.button(QtWidgets.QMessageBox.Save) or box.button(QtWidgets.QMessageBox.Yes) or box.buttons()[0]
        QtTest.QTest.mouseClick(button, Q.LeftButton)


def on_disk(path, name="Length", entry="Document.xml"):
    """The length of the box (or another number) in the file itself."""
    from foamcad.publish.foammesh_container import open_document_zip

    with open_document_zip(str(path)) as z:
        text = z.read(entry).decode("utf-8")
    found = re.findall(r'<Property name="%s"[^>]*>\s*<Float value="([^"]*)"' % name, text)
    return [round(float(v), 6) for v in found]


def edit(doc, length):
    doc.openTransaction("Length %d" % length)
    doc.Mark.Length = length
    doc.recompute()
    doc.commitTransaction()


def save(doc):
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.runCommand("Std_Save")


def settle(doc):
    """The save under way, and one it asked for, have ended."""
    from Gui.save_driver import driver

    done = wait_for(lambda: doc.Name not in driver().jobs, 90.0, 20)
    wait(600)
    return done and wait_for(lambda: doc.Name not in driver().jobs, 90.0, 20)


def until_worker_writes(doc):
    from Gui.save_driver import driver

    job = driver().jobs.get(doc.Name)
    app = QtWidgets.QApplication.instance()
    clock = QtCore.QElapsedTimer()
    clock.start()
    while job is not None and job.state not in ("waiting", "finished", "fallback", "dropped") and clock.elapsed() < 60000:
        app.processEvents()
    return job, job.state if job is not None else "no job"


def wrote(label, doc, want):
    ended = settle(doc)
    modified = FoamGui.getDocument(doc.Name).Modified
    L.check("%s: the file holds %s (read %s, still modified %s)" % (label, want, on_disk(doc.FileName), modified),
            ended and on_disk(doc.FileName) == [want] and not modified)


def tab():
    """The title of the document tab in front."""
    sub = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea).currentSubWindow()  # active: None behind another program
    return sub.windowTitle() if sub is not None else ""


def close(label, doc, want):
    """The close of the document's own tab, in the same turn; the stock question is answered with Save."""
    name, path = doc.Name, doc.FileName
    BOXES.clear()
    L.info("%s: tab in front %r, active document %s" % (label, tab(), FoamApp.ActiveDocument.Name))
    FoamGui.getMainWindow().setActiveWindow(FoamGui.getDocument(name).mdiViewsOfType("Gui::View3DInventor")[0])
    L.check("%s: its own tab is in front (%r)" % (label, tab()), tab().startswith(doc.Label))
    # as the close button; Std_CloseActiveWindow does nothing while another program is in front
    FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea).currentSubWindow().close()
    gone = wait_for(lambda: name not in FoamApp.listDocuments(), 60.0)
    wait(300)
    L.check("%s: the file holds %s (read %s, closed %s, asked %d)" % (label, want, on_disk(path), gone, len(BOXES)),
            gone and on_disk(path) == [want])
    wait(1500)
    L.check("%s: nothing writes the file afterwards" % label, on_disk(path) == [want])


def main():
    from Gui import job_host
    from Gui.save_driver import driver

    bar = FoamGui.getMainWindow().statusBar()
    bar.messageChanged.connect(SAID.append)
    timer = QtCore.QTimer(FoamGui.getMainWindow())
    timer.timeout.connect(answer_box)
    timer.start(200)
    part = L.new_doc("Plate")
    shape = Part.makeBox(162, 162, 10)
    for i in range(20):
        shape = shape.cut([Part.makeCylinder(2, 10, V(8 * i + 5, 8 * j + 5, 0)) for j in range(20)])
    part.addObject("Part::Feature", "Holes").Shape = shape
    part.addObject("Part::Box", "Mark").Length = 1
    part.recompute()
    part.saveAs(str(WORK / "Plate.foamcad"))
    save(part)
    settle(part)

    edit(part, 11)
    save(part)
    edit(part, 12)
    save(part)
    wrote("S1 two Saves in one turn", part, 12)

    for length in (13, 15):
        edit(part, length)
        save(part)
        job, state = until_worker_writes(part)
        edit(part, length + 1)
        SAID.clear()
        save(part)
        L.info("second Save while the first is %s; said %s" % (state, SAID))
        L.check("S2 the worker was writing at the second Save (%s)" % state, state == "waiting")
        wrote("S2 a second Save while the worker writes the first", part, length + 1)

    # a change of the display only (no change of the model) while the worker writes
    for width, twice in ((7, False), (9, True)):
        edit(part, 16 + width / 100)
        save(part)
        job, state = until_worker_writes(part)
        part.Mark.ViewObject.LineWidth = width
        if twice:
            save(part)
        settle(part)
        modified, widths = FoamGui.getDocument(part.Name).Modified, on_disk(part.FileName, "LineWidth", "GuiDocument.xml")
        L.check("S2 line width %d set while the save is %s%s: in the file or still to be saved (file %s, modified %s)"
                % (width, state, ", Save again" if twice else "", widths, modified),
                state == "waiting" and ((width in widths and not modified) if twice else modified))

    edit(part, 17)
    save(part)
    wrote("S3 one Save", part, 17)
    save(part)
    edit(part, 18)
    save(part)
    wrote("S3 a Save right after it", part, 18)

    # the save worker ends while it writes: the file is written all the same, and by the next Save too
    edit(part, 19)
    save(part)
    job, state = until_worker_writes(part)
    backend = driver().backends[part.Name]
    active = getattr(backend, "_active", None) or backend
    if state == "waiting":
        (active.executor.pool if hasattr(active, "executor") else active.pool).kill(getattr(active, "slot", None) or "p0")
    wrote("S4 the save worker ended (%s) while it wrote" % state, part, 19)
    L.info("S4 history %s" % {k: driver().history[-1].get(k) for k in ("state", "reason")})
    edit(part, 20)
    save(part)
    wrote("S4 the next Save", part, 20)

    # an assembly file that links to the part; the part's worker copy is under way and gives way to the display
    asm = L.new_doc("Asm")
    asm.addObject("Part::Box", "Mark").Length = 1
    link = asm.addObject("App::Link", "Plate1")
    asm.saveAs(str(WORK / "Asm.foamcad"))
    link.LinkedObject = part.Holes
    asm.recompute()
    save(asm)
    settle(asm)
    wait_for(lambda: job_host.links_ready(asm), 30.0)
    for length, owner in ((21, part), (22, asm), (23, part)):
        lane = job_host.host().entries[owner.Name].scheduler.executor
        lane.yield_priming("the check starts its own")
        held, slot = [], next(iter(lane.pool.usable()))
        lane.master.replicas[slot].acked_seq = None
        based, lane.master.file_base = lane.master.file_base, False
        got = lane._prime(slot, held.append)
        lane.master.file_base = based
        open_now = owner.isSavingCopy()
        edit(asm, length)
        copying = owner.isSavingCopy()
        before = len(driver().history)
        save(asm)
        wrote("S5 a Save while the worker copy of %s is made (%s, open %s, after the edit %s)"
              % (owner.Name, got, open_now, copying), asm, length)
        L.check("S5 the copy was under way", got == "sliced" and open_now)
        L.info("S5 tab in front %r" % tab())
        L.info("S5 history %s" % [{k: h.get(k) for k in ("state", "reason")} for h in driver().history[before:]])
        for step in held:
            step()

    # closing directly after a Save
    edit(asm, 31)
    save(asm)
    close("S6 closed in the turn of the Save", asm, 31)
    FoamApp.setActiveDocument(part.Name)
    edit(part, 32)
    save(part)
    job, state = until_worker_writes(part)
    edit(part, 33)
    save(part)
    close("S7 closed after two Saves while the worker writes (%s)" % state, part, 33)
    leftover = [p.name for p in WORK.iterdir() if p.suffix not in (".foamcad", ".bak") and p.is_file()]
    L.check("S8 no temporary file is left beside the model (%s)" % leftover, not leftover)
    again = FoamApp.openDocument(str(WORK / "Plate.foamcad"))
    L.check("S9 the file opens and is whole (%s, %d faces)" % (again.Mark.Length, len(again.Holes.Shape.Faces)),
            again.Mark.Length.Value == 33 and len(again.Holes.Shape.Faces) == 406)
    # the file closed in the turn of its Save, opened again under the same name: its Saves write
    again = FoamApp.openDocument(str(WORK / "Asm.foamcad"))
    wait(1000)
    L.info("S10 opened as %s, saves under way %s" % (again.Name, list(driver().jobs)))
    for length in (41, 42):
        edit(again, length)
        save(again)
        wrote("S10 closed after a Save and opened again, Save", again, length)
    timer.stop()  # it is the main window's, and would answer the boxes of the next check
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)


try:
    main()
except Exception:  # noqa: BLE001
    L.check("the check ran to its end: %s" % traceback.format_exc()[-900:], False)
L.finish("bug4967_saves")
