# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI check: in-canvas handles sit where they act and read clearly (BUG-4629..4632).

A 20 mm radius, 40 mm tall cylinder in the isometric view, each tool opened from its registered command on a real
selection with a pick point, as a click stores it:

* BUG-4629 Fillet and Chamfer on the top rim, picked on its near side: the arrow sits at the pick (not the far side
  of the circle), points out of the corner along the bisector of the top and the wall (or, M7 O2, along the normal
  of the top or the wall when the bisector reads poorly on screen), and the Fillet chip does not
  name its value twice ("R: R:").
* BUG-4630 Pull on the wall: the selection mini toolbar is shown for the pick before the tool opens, and is hidden
  (or clear of the grip) once the tool is open; Create Cylinder shows none.
* BUG-4631 the same Pull: the radius arrow starts on the surface, points outward and is not an end-on stub: it
  keeps at least 40 px and 60 % of its length on screen.
* BUG-4632 Create Cylinder with the test cylinder's face selected: its handles ride the preview (radius on its
  side, height on its top), ignore the selection, follow the X field, and opening it does not move the camera;
  Create Box with nothing selected puts length, width and height on the faces they move.

Screenshots of each state go to P24_CHECK_EVIDENCE/d1_handles.

    python Distribution/gui_evidence.py --script Test/d1_handles_gui_check.py
"""
import math
import os
import tempfile
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import shiboken6
from PySide6 import QtCore, QtGui, QtWidgets

from Gui import options_host
from Gui.input_context import note_pointer
from Gui.minibar import TOOLBAR_NAME

R, H = 20.0, 40.0
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()) / "d1_handles"
OUT.mkdir(parents=True, exist_ok=True)
V = App.Vector


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)


def pump(seconds, until=None):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        QtWidgets.QApplication.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.005)
    return until is None


def view():
    return Gui.activeDocument().activeView()


def canvas():
    return view().graphicsView().viewport()


def to_widget(point):
    """A 3D point in the viewport's Qt coordinates (getPointOnScreen counts from the bottom, in device pixels)."""
    widget = canvas()
    ratio = widget.devicePixelRatioF()
    x, y = view().getPointOnScreen(float(point.x), float(point.y), float(point.z))
    return QtCore.QPointF(float(x) / ratio, widget.height() - (float(y) + 1.0) / ratio)


def camera_state():
    camera = view().getCameraNode()
    pos = camera.position.getValue()
    height = camera.height.getValue() if hasattr(camera, "height") else camera.heightAngle.getValue()
    return (round(pos[0], 3), round(pos[1], 3), round(pos[2], 3), round(float(height), 3))


def close_tool():
    dock = options_host._find()
    if dock is not None and shiboken6.isValid(dock):
        try:
            dock._foamcad_close()
        except Exception:  # noqa: BLE001
            dock.close()
    pump(0.4)


def open_tool(command):
    Gui.runCommand(command)
    pump(3.0, lambda: options_host._find() is not None and getattr(options_host._find(), "_foamcad_handle", None))
    pump(0.6)
    dock = options_host._find()
    return dock, getattr(dock, "_foamcad_handle", None) if dock is not None else None


def handles_of(handle):
    return [handle] + list(getattr(handle, "companions", ()) or ())


def shot(name):
    Gui.getMainWindow().grab().save(str(OUT / (name + ".png")))


def near_side(view_dir, z):
    """The point of the rim (or the wall at height z) facing the camera."""
    d = V(-view_dir.x, -view_dir.y, 0)
    d.normalize()
    return V(d.x * R, d.y * R, z), d


def minibar():
    return Gui.getMainWindow().findChild(QtWidgets.QToolBar, TOOLBAR_NAME)


def grip_rect(handle):
    """The handle's grip on screen: its anchor and its arrow tip, with 12 px around them (global coordinates)."""
    start = handle.handle_point()
    tip = start + V(handle.direction) * (handle.scale * 2.2)
    a, b = to_widget(start), to_widget(tip)
    rect = QtCore.QRectF(a, b).normalized().adjusted(-12, -12, 12, 12).toRect()
    return QtCore.QRect(canvas().mapToGlobal(rect.topLeft()), rect.size())


def screen_length(handle):
    """The drawn arrow's length on screen and its share of the length it has seen side-on."""
    start = handle.handle_point()
    direction = V(handle.direction)
    direction.normalize()
    a, b = to_widget(start), to_widget(start + direction * (handle.scale * 2.2))
    px = math.hypot(b.x() - a.x(), b.y() - a.y())
    view_dir = V(*tuple(view().getViewDirection())[:3])
    view_dir.normalize()
    share = math.sqrt(max(0.0, 1.0 - direction.dot(view_dir) ** 2))
    return px, share


def edge_handle(doc, cyl, command, label):
    """BUG-4629: the edge handle at the pick, along the corner's bisector."""
    view_dir = V(*tuple(view().getViewDirection())[:3])
    pick, radial = near_side(view_dir, H)
    rim = next(i for i, e in enumerate(cyl.Shape.Edges, 1)
               if e.Curve.TypeId == "Part::GeomCircle" and abs(e.BoundBox.ZMin - H) < 1e-6)
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, cyl.Name, "Edge%d" % rim, pick.x, pick.y, pick.z)
    pump(0.3)
    dock, handle = open_tool(command)
    check(handle is not None, "BUG-4629 %s: opens with an in-canvas handle on the rim" % label)
    if handle is None:
        close_tool()
        return
    anchor = handle.position
    far = V(-pick.x, -pick.y, H)
    check(anchor.distanceToPoint(pick) < 0.2 * R,
          "BUG-4629 %s: the arrow sits at the pick on the near side (anchor %s, pick %s, %.1f mm off; far side %s)"
          % (label, tuple(round(c, 1) for c in anchor), tuple(round(c, 1) for c in pick),
             anchor.distanceToPoint(pick), tuple(round(c, 1) for c in far)))
    ps, pa = to_widget(pick), to_widget(handle.handle_point())
    check(math.hypot(ps.x() - pa.x(), ps.y() - pa.y()) < 40,
          "BUG-4629 %s: on screen the arrow is at the click (%.0f px away)"
          % (label, math.hypot(ps.x() - pa.x(), ps.y() - pa.y())))
    direction = V(handle.direction)
    direction.normalize()
    outward = V(radial.x, radial.y, 1.0)
    outward.normalize()
    # M7 O2 (d76a77dc33, owner item): where the bisector reads poorly on screen (the iso view), the arrow takes the
    # outward normal of a face beside the edge (the top's +Z or the wall's radial), across the edge.
    face_normals = (V(0, 0, 1), V(radial.x, radial.y, 0))
    along = direction.dot(outward) > 0.85 or any(direction.dot(n) > 0.99 for n in face_normals)
    check(along and direction.dot(outward) > 0.5,
          "BUG-4629 / M7 O2 %s: the arrow points out of the corner along the faces' bisector or a face normal "
          "beside the edge (direction %s, bisector %s, cos %.2f)"
          % (label, tuple(round(c, 2) for c in direction), tuple(round(c, 2) for c in outward),
             direction.dot(outward)))
    chips = [f for f in canvas().parentWidget().findChildren(QtWidgets.QFrame, "FoamCADChip") if f.isVisible()] \
        + [f for f in canvas().findChildren(QtWidgets.QFrame, "FoamCADChip") if f.isVisible()]
    for chip in chips:
        texts = [w.text() for w in chip.findChildren(QtWidgets.QLabel) if w.isVisible() and w.text()]
        words = [t.strip().rstrip(":").lower() for t in texts]
        check(len(words) == len(set(words)) and "R: R:" not in " ".join(texts),
              "BUG-4629 %s: the canvas chip names its value once (%s)" % (label, texts))
        # the chip draws its whole title, label and value: none squeezed to a letter or a sliver ("F R")
        parts = [w for w in chip.findChildren(QtWidgets.QWidget) if w.isVisible() and w.parentWidget() is chip]
        short = ["%s %d<%d" % (w.objectName() or type(w).__name__, w.width(), w.sizeHint().width()) for w in parts
                 if w.width() < w.sizeHint().width() - 1]
        check(bool(parts) and not short, "BUG-4629 %s: the canvas chip is wide enough for its title and value "
              "(%d px; short %s)" % (label, chip.width(), short))
    if label == "Fillet":  # Chamfer has no canvas chips
        check(bool(chips), "BUG-4629 %s: the canvas chip is shown (%d)" % (label, len(chips)))
    shot("%s_rim" % label.lower())
    close_tool()


def main():
    doc = App.newDocument("D1Handles")
    cyl = doc.addObject("Part::Cylinder", "TestCyl")
    cyl.Radius, cyl.Height = R, H
    doc.recompute()
    view().viewIsometric()
    view().fitAll()
    pump(0.8)
    window = Gui.getMainWindow()
    try:
        edge_handle(doc, cyl, "FoamCAD_Fillet", "Fillet")
        edge_handle(doc, cyl, "FoamCAD_Chamfer", "Chamfer")

        # ---- Pull on the wall, picked at its front (BUG-4630, BUG-4631)
        view_dir = V(*tuple(view().getViewDirection())[:3])
        pick, radial = near_side(view_dir, H / 2)
        wall = next(i for i, f in enumerate(cyl.Shape.Faces, 1) if f.Surface.TypeId == "Part::GeomCylinder")
        Gui.Selection.clearSelection()
        at = canvas().mapToGlobal(to_widget(pick).toPoint())
        note_pointer(at, QtGui.QCursor.pos())  # the pointer at the click, as the input tools leave it
        Gui.Selection.addSelection(doc.Name, cyl.Name, "Face%d" % wall, pick.x, pick.y, pick.z)
        pump(1.0, lambda: minibar() is not None and minibar().isVisible())
        bar = minibar()
        check(bar is not None and bar.isVisible(), "BUG-4630 control: the mini toolbar shows for the picked face")
        shot("pull_before_open")
        dock, handle = open_tool("FoamCAD_Pull")
        check(handle is not None, "BUG-4631 Pull: opens with an in-canvas handle on the wall")
        if handle is not None:
            pump(0.6)
            grip = grip_rect(handle)
            hidden = bar is None or not bar.isVisible()
            clear = hidden or not bar.geometry().intersects(grip)
            check(clear, "BUG-4630 Pull: the mini toolbar is hidden or clear of the grip (shown %s, bar %s, grip %s)"
                  % (not hidden, bar.geometry().getRect() if bar else None, grip.getRect()))
            anchor = handle.handle_point()
            off_axis = math.hypot(anchor.x, anchor.y)
            check(abs(off_axis - R) < 0.5,
                  "BUG-4631 Pull: the arrow starts on the cylinder's surface (%.2f mm from the axis, R %g)"
                  % (off_axis, R))
            direction = V(handle.direction)
            direction.normalize()
            out = V(anchor.x, anchor.y, 0)
            out.normalize()
            check(direction.dot(out) > 0.95, "BUG-4631 Pull: the radius arrow points outward (cos %.2f)"
                  % direction.dot(out))
            px, share = screen_length(handle)
            check(px >= 40 and share >= 0.6,
                  "BUG-4631 Pull: the arrow reads clearly, not as an end-on stub (%.0f px on screen, %.0f %% of its "
                  "length)" % (px, share * 100))
            shot("pull_open")
            # the mini toolbar must stay away while the tool is open, also after a further selection event
            pump(1.0)
            check(bar is None or not bar.isVisible() or not bar.geometry().intersects(grip_rect(handle)),
                  "BUG-4630 Pull: one second later the mini toolbar is still clear of the grip")
        close_tool()

        # ---- Create Cylinder with the test cylinder's face selected (BUG-4632, BUG-4630)
        Gui.Selection.clearSelection()
        top = next(i for i, f in enumerate(cyl.Shape.Faces, 1)
                   if f.Surface.TypeId == "Part::GeomPlane" and abs(f.BoundBox.ZMin - H) < 1e-6)
        Gui.Selection.addSelection(doc.Name, cyl.Name, "Face%d" % top, 0, 0, H)
        pump(0.5)
        before = camera_state()
        dock, handle = open_tool("FoamCAD_CreateCylinder")
        check(handle is not None, "BUG-4632 Create Cylinder: opens with in-canvas handles")
        if handle is not None:
            after = camera_state()
            check(before == after, "BUG-4632 Create Cylinder: opening it does not move the camera (%s -> %s)"
                  % (before, after))
            texts = " ".join(w.text() for w in dock.findChildren(QtWidgets.QLabel) if w.isVisible())
            check("TestCyl" not in texts, "BUG-4632 Create Cylinder: the panel does not name the selection as its "
                  "target (%s)" % texts[:160])
            fields = dock._foamcad_fields
            radius = float(fields["radius"][0].value())
            height = float(fields["height"][0].value())
            by_name = {h.name: h for h in handles_of(handle)}
            check({"radius", "height"} <= set(by_name), "BUG-4632 Create Cylinder: radius and height handles (%s)"
                  % sorted(by_name))
            if {"radius", "height"} <= set(by_name):
                r, h = by_name["radius"], by_name["height"]
                rp, hp = r.handle_point(), h.handle_point()
                check(abs(math.hypot(rp.x, rp.y) - radius) < 0.5 and -0.5 <= rp.z <= height + 0.5,
                      "BUG-4632 Create Cylinder: the radius handle is on the preview's side (%s, radius %g)"
                      % (tuple(round(c, 1) for c in rp), radius))
                rd = V(r.direction)
                check(abs(rd.z) < 0.1 and rd.Length > 0, "BUG-4632 Create Cylinder: the radius arrow is radial (%s)"
                      % (tuple(round(c, 2) for c in rd),))
                check(abs(hp.z - height) < 0.5 and math.hypot(hp.x, hp.y) <= radius + 0.5,
                      "BUG-4632 Create Cylinder: the height handle is on the preview's top (%s, height %g)"
                      % (tuple(round(c, 1) for c in hp), height))
                check(rp.distanceToPoint(hp) > 1.0, "BUG-4632 Create Cylinder: radius and height arrows are apart")
                not_on_selection = abs(rp.z - H) > 0.5 or abs(math.hypot(rp.x, rp.y) - R) > 0.5 or radius == R
                check(not_on_selection, "BUG-4632 Create Cylinder: the radius handle is not on the selected face")
                fields["x"][0].setValue(50.0)
                pump(1.0)
                moved = by_name["radius"].handle_point()
                check(abs(moved.x - rp.x - 50.0) < 0.5, "BUG-4632 Create Cylinder: the handles follow X = 50 "
                      "(radius handle x %.1f -> %.1f)" % (rp.x, moved.x))
            bar = minibar()
            check(bar is None or not bar.isVisible(), "BUG-4630 Create Cylinder: no mini toolbar floats beside it")
            shot("create_cylinder")
        close_tool()

        # ---- Create Box with nothing selected (BUG-4632)
        Gui.Selection.clearSelection()
        pump(0.3)
        dock, handle = open_tool("FoamCAD_CreateBox")
        check(handle is not None, "BUG-4632 Create Box: opens with in-canvas handles")
        if handle is not None:
            fields = dock._foamcad_fields
            size = {k: float(fields[k][0].value()) for k in ("length", "width", "height")}
            by_name = {h.name: h for h in handles_of(handle)}
            axis = {"length": 0, "width": 1, "height": 2}
            for name, index in axis.items():
                h = by_name.get(name)
                if h is None:
                    check(False, "BUG-4632 Create Box: a %s handle" % name)
                    continue
                p = h.handle_point()
                coords = (p.x, p.y, p.z)
                others = [coords[i] for i in range(3) if i != index]
                limits = [size[k] for k, i in axis.items() if i != index]
                on_face = abs(coords[index] - size[name]) < 0.5 and all(
                    -0.5 <= c <= lim + 0.5 for c, lim in zip(others, limits))
                check(on_face, "BUG-4632 Create Box: the %s handle is on the face it moves (%s, size %s)"
                      % (name, tuple(round(c, 1) for c in coords), size))
            shot("create_box")
        close_tool()
    finally:
        close_tool()
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
    print("screenshots: %s" % OUT, flush=True)


if __name__ in ("__main__", "d1_handles_gui_check") or globals().get("__spec__") is None:
    main()
