# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4779 / BUG-4812: short commands that turned long on a large model stopped the window.

"Instant" commands ran on the window's thread whatever the model: a dimension of the sketch under 30 holes, the mass
of an assembly. Real input: Edit Dimension with a typed value and Enter, the Mass card from its command and a click on
Recalculate, Escape, Undo. Expected: the window answers while they run, one edit is one undo step, and the face
readings of an unchanged link are used again (moved, it is read as moved).
"""
import sys
import time
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent if "__file__" in globals()
                       else Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD" / "Test"))
import w4_n9_22_lib as L  # noqa: E402
from w4_n9_22_lib import Q, mm, wait, wait_for  # noqa: E402
from job_wait import resolve, wait_idle  # noqa: E402

V = FoamApp.Vector
LIMIT = 0.5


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


def block_with_holes(doc):
    """A pad of a dimensioned sketch and 30 pockets, one after the other: each edit of the sketch builds them all."""
    import Part

    made = resolve(L.invoke("CAD.SKETCH.CONSTRAIN", name="BaseSk", width=mm(100), height=mm(100), plane="XY"))
    sketch = doc.getObject(made.created[0].identifier)
    pad = resolve(L.invoke("CAD.PAD", profile=sketch.Name, length=mm(10), name="Base", body=True))
    body = next(o for o in (doc.getObject(x.identifier) for x in list(pad.created) + list(pad.modified))
                if o is not None and o.isDerivedFrom("PartDesign::Body"))
    for i in range(30):
        hole = body.newObject("Sketcher::SketchObject", "Hole%d" % i)
        hole.addGeometry(Part.Circle(V(-36 + 8 * (i % 10), -20 + 8 * (i // 10), 0), V(0, 0, 1), 2.0), False)
        cut = body.newObject("PartDesign::Pocket", "Cut%d" % i)
        cut.Profile, cut.Type, cut.Midplane = hole, 1, True
    doc.recompute()
    return sketch, body


def dimension():
    from Gui import draw_session

    doc = L.new_doc("Bug4779")
    sketch, body = block_with_holes(doc)
    index = next(i for i, c in enumerate(sketch.Constraints)
                 if c.Type in ("Distance", "DistanceX") and abs(abs(c.Value) - 100) < 1e-6)
    volume, faces = body.Shape.Volume, len(body.Shape.Faces)
    draw_session.begin(doc, sketch.Name)
    wait(900)

    def open_card(value):
        L.select(doc, "%s.Constraint%d" % (sketch.Name, index + 1))
        L.trigger_action("FoamCAD_SketchEditDimension")
        if not wait_for(lambda: L.options_dock() is not None and L.options_dock().isVisible(), 5.0):
            raise RuntimeError("the Edit Dimension card did not open")
        L.type_number(L.field(L.options_dock(), "value"), value)

    undo = doc.UndoCount
    open_card(130.0)
    QtTest.QTest.keyClick(L.field(L.options_dock(), "value").lineEdit(), Q.Key_Escape)
    wait(500)
    wait_idle()
    L.check("D1 Escape leaves the dimension and the undo list (%d -> %d)" % (undo, doc.UndoCount),
            doc.UndoCount == undo and abs(body.Shape.Volume - volume) < 1e-3)
    L.close_tool()
    open_card(120.0)
    wait(3000)      # the preview is not what is measured
    wait_idle()
    gaps, began = Gaps(), time.perf_counter()
    QtTest.QTest.keyClick(L.field(L.options_dock(), "value").lineEdit(), Q.Key_Return)
    wait(100)
    wait_idle()
    took, worst = time.perf_counter() - began, gaps.end()
    L.check("D2 the window answers while the dimension edit of a %d-face body runs (longest stop %.2f s of %.2f s)"
            % (faces, worst, took), worst < LIMIT)
    wait(500)
    L.check("D3 Enter is one undo step and the body follows (undo %d -> %d, volume %.0f -> %.0f)"
            % (undo, doc.UndoCount, volume, body.Shape.Volume),
            doc.UndoCount == undo + 1 and abs(body.Shape.Volume - volume - 20 * 100 * 10) < 1.0)
    L.close_tool()
    if FoamGui.getDocument(doc.Name).getInEdit() is not None:
        FoamGui.getDocument(doc.Name).resetEdit()
    wait(500)
    FoamGui.runCommand("Std_Undo")
    wait(300)
    wait_idle()
    L.check("D4 one Undo brings the old width back (undo %d, %.3f, was %.3f)"
            % (doc.UndoCount, body.Shape.Volume, volume), doc.UndoCount == undo
            and abs(body.Shape.Volume - volume) < 1e-3)
    FoamApp.closeDocument(doc.Name)


def mass_and_token():
    import Part
    from foamcad.direct.handlers import part_hashes

    doc = L.new_doc("Bug4812")
    plate = doc.addObject("Part::Feature", "Plate")
    shape = Part.makeBox(162, 162, 10)
    for i in range(20):     # row by row (0.1 GB): one Boolean with 2025 tools took 29 GB
        shape = shape.cut([Part.makeCylinder(2, 10, V(8 * i + 5, 8 * j + 5, 0)) for j in range(20)])
    plate.Shape = shape
    doc.recompute()
    assembly = resolve(L.invoke("CAD.ASSEMBLY.CREATE", name="Asm")).created[0].identifier
    for name in ("One", "Two", "Three", "Four", "Five"):
        resolve(L.invoke("CAD.ASSEMBLY.INSERT", assembly=assembly, source="Plate", name=name))
    link = doc.getObject("One")
    first = part_hashes(link.Shape)
    L.check("T1 an unchanged link is known again", first == part_hashes(link.Shape))
    place = link.Placement
    link.Placement = FoamApp.Placement(V(7, 0, 0), FoamApp.Rotation(V(0, 0, 1), 30)).multiply(place)
    moved = part_hashes(link.Shape)
    L.check("T2 a moved link is read again, and known once it stands", moved != first and moved == part_hashes(link.Shape))
    link.Placement = place
    doc.recompute()
    wait_idle()

    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, assembly)
    undo = doc.UndoCount
    gaps, began = Gaps(), time.perf_counter()
    FoamGui.runCommand("FoamCAD_AssemblyMass")
    window = FoamGui.getMainWindow()
    card = lambda: next((d for d in window.findChildren(QtWidgets.QDialog, "FoamCADAssemblyMassCard")
                         if d.isVisible()), None)  # noqa: E731
    if not wait_for(lambda: card() is not None, 30.0):
        raise RuntimeError("the Mass card did not open")
    summary = card().findChild(QtWidgets.QLabel, "FoamCADMassSummary")
    button = card().findChild(QtWidgets.QPushButton, "FoamCADMassCalculate")
    wait(50)
    wait_idle()
    wait(100)
    card().findChild(QtWidgets.QDoubleSpinBox, "FoamCADMassDefaultDensity").setValue(7850.0)
    QtTest.QTest.mouseClick(button, Q.LeftButton)
    wait(50)
    wait_idle()
    wait(100)
    took, worst = time.perf_counter() - began, gaps.end()
    L.check("M1 the window answers while the mass of %d faces is worked out (longest stop %.2f s of %.2f s)"
            % (5 * len(plate.Shape.Faces), worst, took), worst < LIMIT)
    L.check("M2 the card shows the total and nothing changed (%s)" % summary.text()[:90],
            summary.text().startswith("Total") and button.isEnabled() and doc.UndoCount == undo)
    QtTest.QTest.mouseClick(button, Q.LeftButton)
    QtTest.QTest.keyClick(card(), Q.Key_Escape)
    wait(200)
    wait_idle()
    L.check("M3 Escape during the calculation closes the card without a fault", card() is None)
    FoamApp.closeDocument(doc.Name)


try:
    dimension()
    mass_and_token()
except Exception:  # noqa: BLE001
    import traceback

    traceback.print_exc()
    L.check("the check ran to its end", False)
finally:
    L.finish("bug4779_instant_heavy")
