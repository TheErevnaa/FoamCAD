# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 R3-D BUG-1800 follow-up: "Pattern picked faces" on a pattern COPY and on a non-Body through hole.

Run: bash Plan/artifacts/plan015-W4-20261024/run.sh R3-D gui Test/w4_r3d_hole_pattern_gui_check.py r3d_hole_gui
Oracle: Plan/artifacts/plan015-W4-20261024/R3-D/ORACLE.md section 1 (declared before the run).

Setup (headless facade, recorded as such): plate 100 x 40 x 10, through hole d6.
H1  Body: hole at (15,10), LinearPattern x3 / 20 mm along X; the wall of the copy at x=35 is picked and the Linear
    Pattern tool is run from the ribbon with "Pattern picked faces" ticked, count 2, spacing 20, axis Y, Done.
    Expect six holes: 40000 - 6 * pi * 9 * 10 = 38303.540 mm3, one undo step.
H3  Non-Body Part::Cut hole at (30,20); its wall is picked; Linear Pattern x2 / 40 mm along X from the ribbon.
    Expect two holes: 40000 - 2 * pi * 9 * 10 = 39434.513 mm3, one undo step.
"""
import os
import tempfile
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamApp  # noqa: E402,F401
import FoamGui  # noqa: E402,F401
from PySide6 import QtCore, QtTest, QtWidgets  # noqa: E402

import w4_n9_22_lib as L  # noqa: E402
from w4_n9_22_lib import Invalid, close, mm, record, run_step  # noqa: E402

PLATE = 100 * 40 * 10
HOLE = math.pi * 3 ** 2 * 10
GUI = "GUI real input (ribbon click, ticked/typed fields, Done click; the face is selected with Selection.addSelection + point) + document read-back"
SETUP = "headless facade (setup)"
L.OUT = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_r3d_hole_pattern_gui_check"))


def open_pattern():
    """Click the main area of the Pattern split button, leaving its arrow to the menu."""
    L.window.activateWindow()
    L.window.raise_()
    L.wait(200)
    button = L.ribbon_button("FoamCAD_PatternLinear")
    L.wait(300)  # let the responsive ribbon settle after switching its tab
    option = QtWidgets.QStyleOptionToolButton()
    button.initStyleOption(option)
    area = button.style().subControlRect(QtWidgets.QStyle.CC_ToolButton, option,
                                         QtWidgets.QStyle.SC_ToolButton, button)
    clicked = []
    callback = lambda *_: clicked.append(True)
    button.clicked.connect(callback)
    try:
        L.info("Pattern click: rect=%s main=%s mode=%s selection=%s" % (
            button.rect(), area, button.popupMode(),
            [(e.ObjectName, list(e.SubElementNames)) for e in FoamGui.Selection.getSelectionEx()]))
        # A compact split button can be 27 px wide; its center lies on the
        # arrow strip even when the stylesheet reports the full main rect.
        point = QtCore.QPoint(area.left() + min(5, max(1, area.width() // 4)), area.center().y())
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, point)
        L.wait(300)
        opened = L.wait_for(lambda: L.options_dock() is not None and L.options_dock().isVisible(), 5.0)
        L.info("Pattern click: clicked=%s popup=%s status=%r" % (
            bool(clicked), L.app.activePopupWidget(), L.status_text()))
        if not opened:
            raise Invalid("Pattern main-area click did not open Options; clicked=%s" % bool(clicked))
        dock = L.options_dock()
        faces = next((w for w in dock.findChildren(QtWidgets.QToolButton)
                      if w.text() == "Faces" and w.isCheckable()), None)
        if faces is None:
            raise Invalid("Pattern card has no Faces disclosure")
        if not faces.isChecked():
            QtTest.QTest.mouseClick(faces, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, faces.rect().center())
            L.wait(100)
        return dock
    finally:
        button.clicked.disconnect(callback)


def walls(shape):
    return [(i, f) for i, f in enumerate(shape.Faces, 1)
            if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - 3.0) < 1e-6]


def wall_at(shape, x):
    return next((i, f) for i, f in walls(shape) if abs(f.Surface.Center.x - x) < 1e-6)


def plate_with_hole(doc, position, body):
    r = _settled(L.invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Plate", length=mm(100), width=mm(40), height=mm(10),
                 position=(mm(0), mm(0), mm(0))))
    box = doc.getObject(r.created[0].identifier)
    top = L.face_at_z(box.Shape, 10)
    r = _settled(L.invoke("CAD.HOLE", base=box.Name, face="Face%d" % top, diameter=mm(6), end_condition="through_all",
                 position=(mm(position[0]), mm(position[1]), mm(10)), body=body))
    made = [doc.getObject(c.identifier) for c in r.created]
    return r, made


def h1():
    doc = L.new_doc("R3DH1")
    r, made = plate_with_hole(doc, (15, 10), True)
    body = next(o for o in made if o.TypeId == "PartDesign::Body")
    hole = next(o for o in made if o.TypeId == "PartDesign::Hole")
    r2 = _settled(L.invoke("CAD.PATTERN.LINEAR", base=hole.Name, count=3, spacing=mm(20), axis="X"))
    record("H1 setup: three holes (LinearPattern of the Hole)", SETUP, "volume %.3f" % (PLATE - 3 * HOLE),
           r2.succeeded and close(body.Shape.Volume, PLATE - 3 * HOLE, 1e-6), "volume %.6f" % body.Shape.Volume)
    index, face = wall_at(body.Shape, 35)
    L.select(doc, (body.Name, "Face%d" % index, (35.0, 10.0 + 3.0, 5.0)))
    dock = open_pattern()
    L.tick(L.field(dock, "pattern_faces"), True)
    L.type_number(L.field(dock, "count"), 2)
    L.type_number(L.field(dock, "spacing"), 20)
    L.pick_combo(L.field(dock, "axis"), "Y")
    n = L.commit(doc)
    want = PLATE - 6 * HOLE
    shape = body.Shape
    multi = [o for o in doc.Objects if o.TypeId == "PartDesign::MultiTransform"]
    record("H1 pattern of a pattern: wall of the copy at x=35, Linear x2 / 20 mm along Y", GUI,
           "six holes, volume %.3f, one valid solid, one undo step, no feature in error" % want,
           close(shape.Volume, want, 1e-6) and len(walls(shape)) == 6 and len(shape.Solids) == 1 and shape.isValid()
           and n == 1 and len(multi) == 1 and not any("Invalid" in o.State for o in doc.Objects),
           "volume %.6f, hole faces %d, solids %d, undo steps %d, MultiTransforms %d, status %r"
           % (shape.Volume, len(walls(shape)), len(shape.Solids), n, len(multi), L.status_text()[:200]))
    doc.undo()
    L.pump(10)
    record("H1 one undo removes the whole pattern", GUI, "volume back to %.3f" % (PLATE - 3 * HOLE),
           close(body.Shape.Volume, PLATE - 3 * HOLE, 1e-6), "volume %.6f" % body.Shape.Volume)


def h3():
    doc = L.new_doc("R3DH3")
    r, made = plate_with_hole(doc, (30, 20), False)
    cut = next(o for o in made if o.TypeId == "Part::Cut")
    record("H3 setup: a through hole in a Part solid is a Part::Cut", SETUP, "volume %.3f" % (PLATE - HOLE),
           close(cut.Shape.Volume, PLATE - HOLE, 1e-6), "%s volume %.6f" % (cut.TypeId, cut.Shape.Volume))
    index, face = wall_at(cut.Shape, 30)
    L.select(doc, (cut.Name, "Face%d" % index, (33.0, 20.0, 5.0)))
    dock = open_pattern()
    L.tick(L.field(dock, "pattern_faces"), True)
    L.type_number(L.field(dock, "count"), 2)
    L.type_number(L.field(dock, "spacing"), 40)
    L.pick_combo(L.field(dock, "axis"), "X")
    n = L.commit(doc)
    pats = [o for o in doc.Objects if o.TypeId == "Part::FeaturePython" and "Pattern" in o.Name]
    want = PLATE - 2 * HOLE
    shape = pats[-1].Shape if pats else cut.Shape
    record("H3 non-Body through hole: wall picked, Linear x2 / 40 mm along X", GUI,
           "two holes, volume %.3f, one valid solid, one undo step" % want,
           bool(pats) and close(shape.Volume, want, 1e-6) and len(walls(shape)) == 2 and len(shape.Solids) == 1
           and shape.isValid() and n == 1,
           "pattern objects %d, volume %.6f, hole faces %d, undo steps %d, status %r"
           % (len(pats), shape.Volume, len(walls(shape)), n, L.status_text()[:200]))


run_step("H1", h1)
run_step("H3", h3)
L.finish("w4_r3d_hole_pattern_gui_check")
