# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: a sheet's window draws views, note frames and detail circles where the drawing says (PLAN-037 lane e).

BUG-4947: a view or note a program places is not snapped level with its neighbour; one the user drags still is.
BUG-4948: the frame of a note is around the middle of its text.
BUG-4949: the circle of a detail is around the point it was made for, also on a turned view of an unsymmetrical part.
Run: Distribution/gui_evidence.py --script Test/drawing_window_places_gui_check.py
"""
import math
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp as App  # noqa: E402
import Part  # noqa: E402
from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.drawing import dims_ext, text_size  # noqa: E402
from Gui import drawing_sheet_pick  # noqa: E402
from Gui.commands import invoke  # noqa: E402
from job_wait import resolve  # noqa: E402

TIMEOUT_S = 300
LABEL, RECT, TEXT = 65536 + 3, 65536 + 4, 65536 + 6  # TechDraw's item types (QGIUserTypes.h)
failed = []


def check(ok, label, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if detail == "" else " -- %s" % (detail,)), flush=True)
    if not ok:
        failed.append(label)


def pump(seconds):
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.01)


def mm(value):
    return Quantity(float(value), "mm")


def must(op, **params):
    result = resolve(invoke(op, **params), 60)
    if not (result and result.succeeded):
        raise RuntimeError("%s: %s" % (op, result and result.message))
    pump(1.0)


def item(name):
    """The scene item of a drawing object."""
    return next(i for i in drawing_sheet_pick.page_views()[0].scene().items() if i.data(0) == "QGIV" and i.data(1) == name)


def place(name):
    """Sheet point (mm) at which the window draws an object."""
    at = item(name).scenePos()
    return round(at.x() / 10.0, 3), round(-at.y() / 10.0, 3)


def near(a, b, tol=0.02):
    return math.hypot(a[0] - b[0], a[1] - b[1]) <= tol


def stored(obj):
    return round(obj.X.Value, 3), round(obj.Y.Value, 3)


def drag(name, up):
    """A view taken by its name under the frame, as a user does, moved up by ``up`` mm in steps and let go."""
    page = drawing_sheet_pick.page_views()[0]
    port = page.viewport()

    def send(kind, point, button, buttons):
        at = QtCore.QPointF(page.mapFromScene(QtCore.QPointF(point[0] * 10.0, -point[1] * 10.0)))
        QtWidgets.QApplication.sendEvent(port, QtGui.QMouseEvent(
            kind, at, QtCore.QPointF(port.mapToGlobal(at.toPoint())), button, buttons, QtCore.Qt.NoModifier))
        pump(0.05)

    left, none = QtCore.Qt.LeftButton, QtCore.Qt.NoButton
    send(QtCore.QEvent.MouseMove, place(name), none, none)  # frame and name show with the mouse over the view
    label = next(i for i in item(name).childItems() if i.type() == LABEL)
    check(label.isVisible(), "4947: the name of the view shows under the mouse")
    at = label.mapToScene(label.boundingRect().center())
    start = at.x() / 10.0, -at.y() / 10.0
    end = start[0], start[1] + up
    send(QtCore.QEvent.MouseMove, start, none, none)
    send(QtCore.QEvent.MouseButtonPress, start, left, left)
    for k in range(1, 9):
        send(QtCore.QEvent.MouseMove, [a + (b - a) * k / 8.0 for a, b in zip(start, end)], none, left)
    send(QtCore.QEvent.MouseButtonRelease, end, left, none)
    pump(1.0)


def run():
    doc = App.newDocument("Places")
    points = [App.Vector(x, 0, z) for x, z in ((0, 0), (60, 0), (60, 12), (40, 12), (40, 30), (0, 30), (0, 0))]
    step = doc.addObject("Part::Feature", "Step")  # 60 x 30, the step on the right
    step.Shape = Part.Face(Part.makePolygon(points)).extrude(App.Vector(0, 20, 0))
    doc.recompute()
    must("DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape")
    doc.Sheet.ViewObject.doubleClicked()
    pump(3.0)
    for name, x, y in (("Front", 110, 210), ("Right", 260, 210), ("Low", 110, 110), ("Beside", 275, 111)):
        must("DRAWING.VIEW.BASE", sheet="Sheet", source=["Step"], direction="front", scale=1.0, name=name, x=mm(x), y=mm(y))
    pump(1.0)
    page = drawing_sheet_pick.page_views()[0]
    page.fitInView(page.scene().sceneRect(), QtCore.Qt.KeepAspectRatio)
    pump(1.0)

    # ---- BUG-4947
    check(near(place("Beside"), (275, 111)), "4947: a new view 1 mm off its neighbour's level is drawn there", place("Beside"))
    doc.Beside.Y = 109.2
    doc.recompute()
    pump(1.0)
    check(near(place("Beside"), (275, 109.2)), "4947: so is one a program moves", place("Beside"))
    side = next(i for i, e in enumerate(step.Shape.Edges, 1) if (e.CenterOfMass - App.Vector(60, 0, 6)).Length < 1e-6)
    must("DRAWING.ANNOTATE", kind="note", view="Right", edge="Step.Edge%d" % side, text="Deburr", name="Note", x=mm(330),
         y=mm(211))
    tip = dims_ext.leader_drawn(doc.Note.AnnoParent)[0]
    want = tip[0] + doc.Note.X.Value, tip[1] + doc.Note.Y.Value
    check(near(want, (330, 211)) and near(place("Note"), want), "4947: a new note is drawn at its stored place",
          (place("Note"), want))

    drag("Beside", 10)
    check(near(place("Beside"), (275, 119.2), 0.7) and near(stored(doc.Beside), place("Beside")),
          "4947: a drag away from every level moves the view with the mouse", (place("Beside"), stored(doc.Beside)))
    drag("Beside", 110.8 - place("Beside")[1])
    check(abs(place("Beside")[1] - 110) < 1e-3 and near(stored(doc.Beside), place("Beside")),
          "4947: a view dragged to 0.8 mm off its neighbour's level still snaps to it, and is stored there",
          (place("Beside"), stored(doc.Beside)))

    # ---- BUG-4948
    kids = {k.type(): k for k in item("Note").childItems()}
    text = kids[TEXT].mapRectToScene(kids[TEXT].boundingRect()).center()
    box = kids[RECT].mapRectToScene(kids[RECT].rect())
    check(near((box.center().x() / 10, box.center().y() / 10), (text.x() / 10, text.y() / 10)),
          "4948: the frame of a note is around the middle of its text (mm right, down of it)",
          (round((box.center().x() - text.x()) / 10, 2), round((box.center().y() - text.y()) / 10, 2)))
    at = item("Note").scenePos()
    window = [(at.x() - box.left()) / 10, (box.right() - at.x()) / 10, (box.bottom() - at.y()) / 10, (at.y() - box.top()) / 10]
    model = text_size.note_box(doc.Note.AnnoText)
    check(max(abs(a - b) for a, b in zip(window, model)) < 0.35,
          "4948: it is the box that leaders stop at and print draws (left, right, down, up)",
          ([round(v, 2) for v in window], [round(v, 2) for v in model]))

    # ---- BUG-4949
    must("DRAWING.VIEW.DETAIL", base="Front", at=[mm(40), mm(0), mm(12)], radius=mm(8), name="Detail")
    for degrees in (0.0, 30.0, 90.0, -135.0):
        doc.Front.Rotation = degrees
        doc.recompute()
        pump(1.5)
        must("DRAWING.REFRESH")
        pump(1.5)
        a = math.radians(degrees)  # the corner (40, 12) lies 10 right of and 3 below the middle of the part (30, 15)
        corner = 110 + 10 * math.cos(a) + 3 * math.sin(a), 210 + 10 * math.sin(a) - 3 * math.cos(a)
        rings = [i for i in page.scene().items() if isinstance(i, QtWidgets.QGraphicsEllipseItem) and i.isVisible()
                 and abs(i.rect().width() - 160) < 0.5]
        at = [i.mapToScene(i.rect().center()) for i in rings]
        at = [(round(p.x() / 10, 3), round(-p.y() / 10, 3)) for p in at]
        check(len(at) == 1 and near(at[0], corner), "4949: view turned %g: the circle of the detail is around its point"
              % degrees, (at, [round(c, 3) for c in corner]))


try:
    run()
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    traceback.print_exc()
    check(False, "the check ran to its end", exc)
for name in list(App.listDocuments()):
    App.closeDocument(name)
print("DRAWING WINDOW PLACES: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
