# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4773 / BUG-4781: working on a document that links to other files stopped the window for every command.

Three files: the assembly in asm/, the parts in parts/ and parts/small/. Its cuts are made of a 400-hole plate and the pin
of another file, so moving that pin takes a second or more. Real input: Move Body from its command with typed values, Enter,
Escape, Undo, Ctrl+S's command, close and open again. Expected: the window answers (preview, command and save), the
right parts are there after the reopen, the file keeps relative links, and a linked file with changes that are not
saved is said in the status bar while the command still works.
"""
import re
import sys
import tempfile
import time
from pathlib import Path

import FoamApp
import FoamGui
import Part
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent if "__file__" in globals()
                       else Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD" / "Test"))
import w4_n9_22_lib as L  # noqa: E402
from w4_n9_22_lib import Q, mm, wait, wait_for  # noqa: E402
from job_wait import resolve, wait_idle  # noqa: E402

V = FoamApp.Vector
LIMIT = 0.5
WORK = Path(tempfile.mkdtemp(prefix="bug4773g"))


class Gaps(QtCore.QObject):
    """The longest time the event loop did not turn."""

    def __init__(self):
        super().__init__()
        self.last, self.worst = time.perf_counter(), 0.0
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(10)

    def tick(self):
        now = time.perf_counter()
        self.worst, self.last = max(self.worst, now - self.last), now

    def end(self):
        self.tick()
        self.timer.stop()
        return self.worst


def build():
    for folder in ("asm", "parts/small"):
        (WORK / folder).mkdir(parents=True)
    pin = L.new_doc("Pin")
    pin.addObject("Part::Cylinder", "PinBody").Radius = 3
    pin.PinBody.Height = 30
    pin.recompute()
    pin.saveAs(str(WORK / "parts/small/Pin.foamcad"))
    plate = L.new_doc("Plate")
    box = plate.addObject("Part::Box", "PlateBody")
    box.Length, box.Width, box.Height = 60, 40, 10
    plate.recompute()
    plate.saveAs(str(WORK / "parts/Plate.foamcad"))
    asm = L.new_doc("Asm")
    asm.saveAs(str(WORK / "asm/Asm.foamcad"))
    resolve(L.invoke("CAD.ASSEMBLY.CREATE", name="Asm"))
    for source, document, name in (("PlateBody", "Plate", "P1"), ("PinBody", "Pin", "B1")):
        resolve(L.invoke("CAD.ASSEMBLY.INSERT", assembly="Asm", source=source, source_document=document, name=name))
    base = asm.addObject("Part::Feature", "Holes")
    shape = Part.makeBox(162, 162, 10)
    for i in range(20):     # row by row (0.1 GB): one Boolean with 2025 tools took 29 GB
        shape = shape.cut([Part.makeCylinder(2, 10, V(8 * i + 5, 8 * j + 5, 0)) for j in range(20)])
    base.Shape = shape
    tool = asm.addObject("App::Link", "Tool")
    tool.LinkedObject = pin.PinBody
    tool.Placement.Base = V(9, 9, 0)
    for name in ("Cut", "Cut2", "Cut3", "Cut4", "Cut5", "Cut6"):      # 0.2 s each
        cut = asm.addObject("Part::Cut", name)
        cut.Base, cut.Tool = base, tool
    asm.recompute()
    return asm, pin


def links_of(path):
    from foamcad.publish.foammesh_container import open_document_zip

    with open_document_zip(path) as z:
        found = re.findall(r'<XLink file="([^"]*)"', z.read("Document.xml").decode("utf-8"))
    return sorted({f for f in found if f})


def move(doc, x, key):
    """Move Body on the pin: a typed X, the live preview, then `key` in the field."""
    L.select(doc, "Tool")
    L.trigger_action("FoamCAD_DirectMoveBody")
    if not wait_for(lambda: L.options_dock() is not None and L.options_dock().isVisible(), 5.0):
        raise RuntimeError("the Move card did not open")
    gaps, began = Gaps(), time.perf_counter()
    L.type_number(L.field(L.options_dock(), "position_x"), x)
    wait(2500)
    wait_idle()
    shown = gaps.end()
    gaps = Gaps()
    QtTest.QTest.keyClick(L.field(L.options_dock(), "position_x").lineEdit(), key)
    wait(100)
    wait_idle()
    worst = gaps.end()
    wait(500)
    L.close_tool()
    return shown, worst, time.perf_counter() - began


BOXES = []


def answer_box():
    """Yes to the stock question whether changed linked files are saved too; the text is kept."""
    box = QtWidgets.QApplication.activeModalWidget()
    if isinstance(box, QtWidgets.QMessageBox):
        BOXES.append(box.text())
        button = box.button(QtWidgets.QMessageBox.Yes) or box.defaultButton() or box.buttons()[0]
        QtTest.QTest.mouseClick(button, Q.LeftButton)


def main():
    from Gui import job_host
    from Gui.save_driver import driver

    timer = QtCore.QTimer(FoamGui.getMainWindow())
    timer.timeout.connect(answer_box)
    timer.start(500)
    doc, pin = build()
    L.info("before the first save: %s, linked files %s" % (
        [(d.Name, FoamGui.getDocument(d.Name).Modified, d.ChangeSeq) for d in FoamApp.listDocuments().values()],
        job_host.host().entries[doc.Name].scheduler.executor.link_state()))
    FoamGui.runCommand("Std_Save")
    wait(300)
    wait_for(lambda: not FoamGui.getDocument(doc.Name).Modified, 60.0)
    ready = wait_for(lambda: job_host.links_ready(doc), 20.0)
    L.check("L0 after a save workers stand for the document (%s, boxes %s)"
            % (job_host.host().entries[doc.Name].scheduler.executor.link_state(), BOXES), ready)
    BOXES.clear()
    entry = job_host.host().entries[doc.Name]
    kinds = []
    classify = entry.scheduler.classify
    entry.scheduler.classify = lambda command: kinds.append((command.command_id, classify(command))) or kinds[-1][1]

    undo, volume, x = doc.UndoCount, doc.Cut.Shape.Volume, doc.Tool.Placement.Base.x
    shown, worst, took = move(doc, 60, Q.Key_Escape)
    L.check("L1 the window answers while the preview runs (longest stop %.2f s)" % shown, shown < LIMIT)
    L.check("L2 Escape changes nothing (undo %d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo
            and doc.Tool.Placement.Base.x == x and abs(doc.Cut.Shape.Volume - volume) < 1e-3)
    shown, worst, took = move(doc, 61, Q.Key_Return)
    L.check("L3 the window answers while the command runs (longest stop %.2f s of %.2f s)" % (worst, took), worst < LIMIT)
    moved = doc.Cut.Shape.Volume
    direct = doc.Holes.Shape.cut(doc.Tool.Shape).Volume
    L.check("L4 Enter is one undo step and the cut follows (undo %d -> %d, %.3f, cut here %.3f)"
            % (undo, doc.UndoCount, moved, direct),
            doc.UndoCount == undo + 1 and abs(moved - volume) > 1e-3 and abs(moved - direct) < 1e-3)
    L.check("L5 the move ran in a worker (%s)" % kinds, ("DIRECT.MOVE.BODY", "routed") in kinds)
    FoamGui.runCommand("Std_Undo")
    wait(200)
    wait_idle()
    L.check("L6 one Undo brings the cut back", abs(doc.Cut.Shape.Volume - volume) < 1e-3)
    FoamGui.runCommand("Std_Redo")
    wait(200)
    wait_idle()

    gaps = Gaps()
    FoamGui.runCommand("Std_Save")
    wait_for(lambda: not FoamGui.getDocument(doc.Name).Modified and not driver().jobs, 60.0)
    wait(300)
    worst = gaps.end()
    links = links_of(doc.FileName)
    L.check("L7 the file keeps relative links (%s)" % links,
            links == ["../parts/Plate.foamcad", "../parts/small/Pin.foamcad"])
    last = driver().history[-1] if driver().history else {}
    L.check("L7b a worker wrote it (longest stop %.2f s; %s)" % (worst, {k: last.get(k) for k in ("state", "reason")}),
            last.get("state") == "finished" and worst < LIMIT)

    undo, volume = doc.UndoCount, doc.Cut.Shape.Volume
    from Gui.commands import invoke

    invoke("DIRECT.MOVE.BODY", base="Tool", position=[mm(70), mm(9), mm(0)])     # not waited for
    button = FoamGui.getMainWindow().findChild(QtWidgets.QAbstractButton, "FoamCADJobBarCancel")
    shown = wait_for(lambda: button is not None and button.isVisible(), 5.0)
    if shown:
        QtTest.QTest.mouseClick(button, Q.LeftButton)
    wait_idle()
    wait(300)
    L.check("L7c Cancel in the job bar ends the command and nothing changed (button %s)" % shown,
            shown and doc.UndoCount == undo and abs(doc.Cut.Shape.Volume - volume) < 1e-3)

    undo, volume = doc.UndoCount, doc.Cut.Shape.Volume
    gaps, began = Gaps(), time.perf_counter()
    invoke("DIRECT.MOVE.BODY", base="Tool", position=[mm(82), mm(11), mm(0)])
    wait(100)
    wait_idle()
    wait(300)
    worst, took = gaps.end(), time.perf_counter() - began
    L.check("L7e the window answers during a move without a preview before it (longest stop %.2f s of %.2f s, undo %d "
            "-> %d, volume %.3f -> %.3f)" % (worst, took, undo, doc.UndoCount, volume, doc.Cut.Shape.Volume),
            worst < LIMIT and took < 30 and doc.UndoCount == undo + 1 and abs(doc.Cut.Shape.Volume - volume) > 1e-3)
    L.check("L7d no box came up (%s)" % BOXES, not BOXES)
    pin.PinBody.Radius = 5
    pin.recompute()
    FoamGui.getDocument(pin.Name).Modified = True
    FoamApp.setActiveDocument(doc.Name)
    said = []
    bar = FoamGui.getMainWindow().statusBar()
    bar.messageChanged.connect(said.append)
    kinds.clear()
    undo = doc.UndoCount
    move(doc, 62, Q.Key_Return)
    L.check("L8 a linked file with unsaved changes: the command runs in the window, says so, one step (%s)"
            % [s for s in said if "Pin" in s][:1],
            any("not saved" in s for s in said) and ("DIRECT.MOVE.BODY", "pinned") in kinds
            and doc.UndoCount == undo + 1)
    want = doc.Cut.Shape.Volume
    pin.save()
    doc.save()
    path = doc.FileName
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    wait(500)
    doc = FoamApp.openDocument(path)
    wait(1500)
    L.check("L9 opened again, the parts are the right ones (%.3f, %.3f)" % (doc.Cut.Shape.Volume, want),
            abs(doc.Cut.Shape.Volume - want) < 1e-3
            and doc.P1.LinkedObject.Name == "PlateBody" and doc.B1.LinkedObject.Document.Name == "Pin"
            and abs(doc.B1.Shape.Volume - doc.B1.LinkedObject.Shape.Volume) < 1e-6)
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)


try:
    main()
except Exception:  # noqa: BLE001
    import traceback

    L.check("the check ran to its end: %s" % traceback.format_exc()[-700:], False)
L.finish("bug4773_linked_files")
