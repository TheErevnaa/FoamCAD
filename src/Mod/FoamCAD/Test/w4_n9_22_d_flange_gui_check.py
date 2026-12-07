# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-22 part D (Q05): edits on an imported STEP flange and an imported manifold block, in the live GUI.

Run: bash Plan/artifacts/plan015-W4-20261024/run.sh N9-22 gui Test/w4_n9_22_d_flange_gui_check.py d_flange
Oracle: Plan/artifacts/plan015-W4-20261024/N9-22/ORACLE.md part D. Geometry here is NOT the R60 / 6-hole fixture of
direct_relations_gui_check.py: R50 x 16, bore r8, counterbore r12 x 3, 8 holes r3 on a pitch radius of 34.
"""
import math
import tempfile
from pathlib import Path

import FoamApp
import FoamGui
import Part
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

import _volume_fixtures as fx
import w4_n9_22_lib as L
from w4_n9_22_lib import Invalid, Q, close, record, run_step, wait, wait_for

GUI = "GUI real input (typed fields, Done click; face selected via API; menu entries triggered as QActions)"
Vec = FoamApp.Vector
R, H, BORE, CB_R, CB_D, N, HOLE_R, PITCH = 50.0, 16.0, 8.0, 12.0, 3.0, 8, 3.0, 34.0


def flange_volume():
    return (math.pi * R * R * H - math.pi * BORE ** 2 * H - math.pi * (CB_R ** 2 - BORE ** 2) * CB_D
            - N * math.pi * HOLE_R ** 2 * H)


def make_flange():
    body = Part.makeCylinder(R, H)
    tools = [Part.makeCylinder(BORE, H + 2.0, Vec(0, 0, -1)), Part.makeCylinder(CB_R, CB_D + 1.0, Vec(0, 0, H - CB_D))]
    for k in range(N):
        a = 2.0 * math.pi * k / N
        tools.append(Part.makeCylinder(HOLE_R, H + 2.0, Vec(PITCH * math.cos(a), PITCH * math.sin(a), -1)))
    for tool in tools:
        body = body.cut(tool)
    return body.removeSplitter()


def walls(shape):
    out = []
    for face in shape.Faces:
        s = face.Surface
        if type(s).__name__ != "Cylinder":
            continue
        u0, u1, v0, v1 = face.ParameterRange
        um, vm = (u0 + u1) / 2, (v0 + v1) / 2
        point, normal = face.valueAt(um, vm), face.normalAt(um, vm)
        c, axis = s.Center, s.Axis
        on_axis = Vec(c.x, c.y, c.z) + axis * (point - c).dot(axis)
        out.append((round(float(s.Radius), 9), c.x, c.y, (point - on_axis).dot(normal) < 0))
    return out


def has(shape, r, x, y, tol=1e-6):
    return any(abs(a - r) < tol and abs(b - x) < tol and abs(c - y) < tol for a, b, c, _ in walls(shape))


def holes_at(shape, radius=HOLE_R):
    return sorted((round(x, 6), round(y, 6)) for r, x, y, bore in walls(shape) if abs(r - radius) < 1e-6 and bore)


def wall_index(shape, r, x, y):
    for i, face in enumerate(shape.Faces, start=1):
        s = face.Surface
        if type(s).__name__ == "Cylinder" and abs(s.Radius - r) < 1e-6 and abs(s.Center.x - x) < 1e-6 \
                and abs(s.Center.y - y) < 1e-6:
            return i
    raise Invalid("no wall r=%s at (%s, %s)" % (r, x, y))


def ring(radius, cx=0.0, cy=0.0):
    return sorted((round(cx + radius * math.cos(2 * math.pi * k / N), 6),
                   round(cy + radius * math.sin(2 * math.pi * k / N), 6)) for k in range(N))


def same_points(a, b, tol=1e-5):
    return len(a) == len(b) and all(abs(p[0] - q[0]) < tol and abs(p[1] - q[1]) < tol for p, q in zip(a, b))


def trigger_action(command):
    """Trigger the ribbon drop-down entry as a QAction; returns the route text."""
    actions = [a for a in L.window.findChildren(QtGui.QAction) if a.objectName().endswith(command)]
    if actions:
        actions[0].trigger()
        L.pump(10)
        return "menu action trigger"
    FoamGui.runCommand(command, 0)
    return "Gui.runCommand (no menu action found)"


def open_face_tool(command, obj, face, point=None):
    L.close_tool()
    if point is not None:
        L.select(obj.Document, (obj.Name, "Face%d" % face, point))
    else:
        L.select(obj.Document, "%s.Face%d" % (obj.Name, face))
    route = trigger_action(command)
    if not wait_for(lambda: L.options_dock() is not None and L.options_dock().isVisible(), 8.0):
        raise Invalid("%s did not open its panel (%s)" % (command, route))
    wait(300)
    return L.options_dock(), route


def set_len(dock, name, value):
    widget = L.field(dock, name)
    units = dock._foamcad_fields[name][1]
    if units is not None:
        L.pick_combo(units, "mm")
    L.type_number(widget, value)


def relation_boxes(dock):
    return {c.objectName()[len("FoamCADRelation_"):]: c for c in dock.findChildren(QtWidgets.QCheckBox)
            if c.objectName().startswith("FoamCADRelation_")}


def import_step(doc, shape, name, folder):
    step = str(folder / (name + ".step"))
    Part.Shape.exportStep(shape, step)
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = Part.read(step)
    doc.recompute()
    FoamGui.ActiveDocument.ActiveView.fitAll()
    wait(300)
    return obj


def main():
    folder = Path(tempfile.mkdtemp(prefix="w4n922d_"))
    doc = L.new_doc("W4N922D")
    fl = import_step(doc, make_flange(), "Flange", folder)
    shape0 = fl.Shape.copy()
    n0 = len(doc.Objects)
    record("D0 imported flange fixture", "API STEP export + Part.read (setup)",
           "one solid, volume %.3f, 8 r3 holes on radius 34" % flange_volume(),
           len(shape0.Solids) == 1 and close(shape0.Volume, flange_volume(), 1e-6)
           and same_points(holes_at(shape0), ring(PITCH)),
           "volume %.6f, solids %d, holes %d" % (shape0.Volume, len(shape0.Solids), len(holes_at(shape0))))

    def top(): return doc.Objects[-1]

    def d1():
        dock, route = open_face_tool("FoamCAD_DirectEditRelations", fl, wall_index(shape0, BORE, 0, 0))
        boxes = relation_boxes(dock)
        L.info("relations: %s" % {k: (c.text(), c.isChecked()) for k, c in boxes.items()})
        set_len(dock, "move_x", 1.5)
        wait(800)
        n = L.commit(doc)
        wait(500)
        s = top().Shape
        ok = (has(s, BORE, 1.5, 0) and has(s, CB_R, 1.5, 0) and same_points(holes_at(s), ring(PITCH, 1.5, 0))
              and has(s, R, 0, 0) and close(s.Volume, flange_volume(), 1e-6) and n == 1 and len(doc.Objects) == n0 + 1)
        record("D1 Move with Relations, bore X +1.5 mm", GUI + "; " + route,
               "bore and counterbore at (1.5, 0), 8 holes slid with them, outer wall fixed, volume kept, 1 undo step",
               ok, "bore %s cbore %s holes ok %s outer %s volume %.6f undo %d objects %d (+%d)" % (
                   has(s, BORE, 1.5, 0), has(s, CB_R, 1.5, 0), same_points(holes_at(s), ring(PITCH, 1.5, 0)),
                   has(s, R, 0, 0), s.Volume, n, len(doc.Objects), len(doc.Objects) - n0))
        L.close_tool()
        QtTest.QTest.mouseClick(L.ribbon_button("Std_Undo"), Q.LeftButton)
        wait(700)
        record("D1b ribbon Undo restores the flange", GUI + " (Std_Undo ribbon click)",
               "object count %d and the bore at (0, 0)" % n0,
               len(doc.Objects) == n0 and has(doc.getObject("Flange").Shape, BORE, 0, 0),
               "objects %d" % len(doc.Objects))

    run_step("D1", d1)

    def d2():
        undo0 = doc.UndoCount
        dock, route = open_face_tool("FoamCAD_DirectEditRelations", fl, wall_index(shape0, BORE, 0, 0))
        set_len(dock, "move_x", 1.5)
        wait(500)
        QtTest.QTest.keyClick(dock, Q.Key_Escape)
        wait(500)
        closed = L.options_dock() is None or not L.options_dock().isVisible()
        record("D2 Esc on the panel", GUI, "panel closes, no object, no undo step",
               closed and len(doc.Objects) == n0 and doc.UndoCount == undo0,
               "closed %s, objects %d, undo delta %d" % (closed, len(doc.Objects), doc.UndoCount - undo0))

    run_step("D2", d2)

    def d3():
        hole = wall_index(shape0, HOLE_R, PITCH, 0)
        dock, route = open_face_tool("FoamCAD_DirectEditRelations", fl, hole)
        L.pick_combo(L.field(dock, "mode"), "Resize bolt circle")
        wait(200)
        set_len(dock, "pitch_diameter", 76.0)
        wait(800)
        n = L.commit(doc)
        wait(500)
        s = top().Shape
        ok = (same_points(holes_at(s), ring(38.0)) and has(s, BORE, 0, 0) and has(s, CB_R, 0, 0) and n == 1
              and close(s.Volume, flange_volume(), 1e-6))
        record("D3 resize bolt circle to pitch diameter 76", GUI + "; " + route,
               "8 equal r3 holes on radius 38, bore and counterbore untouched, volume kept, 1 undo step", ok,
               "holes %s, bore %s, volume %.6f, undo %d" % (len(holes_at(s)), has(s, BORE, 0, 0), s.Volume, n))
        L.close_tool()
        QtTest.QTest.mouseClick(L.ribbon_button("Std_Undo"), Q.LeftButton)
        wait(700)

    run_step("D3", d3)

    def d4():
        dock, route = open_face_tool("FoamCAD_DirectEditRelations", fl, wall_index(shape0, BORE, 0, 0))
        boxes = relation_boxes(dock)
        link = [c for c in boxes.values() if "bolt circle" in c.text().lower() and c.isChecked()]
        if not link:
            raise Invalid("no ticked bolt circle relation among %s" % [(c.text(), c.isChecked()) for c in boxes.values()])
        for c in link:
            L.tick(c, False)
        set_len(dock, "move_x", 1.5)
        wait(500)
        n = L.commit(doc)
        wait(500)
        s = top().Shape
        ok = has(s, BORE, 1.5, 0) and has(s, CB_R, 1.5, 0) and same_points(holes_at(s), ring(PITCH)) and n == 1
        record("D4 untick the bolt circle link, move bore X +1.5", GUI + "; " + route,
               "bore and counterbore moved, the 8 holes stayed, 1 undo step", ok,
               "bore %s, holes unchanged %s, undo %d" % (has(s, BORE, 1.5, 0), same_points(holes_at(s), ring(PITCH)), n))
        L.close_tool()
        QtTest.QTest.mouseClick(L.ribbon_button("Std_Undo"), Q.LeftButton)
        wait(700)

    run_step("D4", d4)

    def d5():
        cur = doc.Objects[-1]
        base = doc.getObject("Flange") if len(doc.Objects) == n0 else cur
        sh = base.Shape
        top_face = next(i for i, f in enumerate(sh.Faces, 1) if f.Surface.__class__.__name__ == "Plane"
                        and abs(f.BoundBox.ZMin - H) < 1e-6 and abs(f.BoundBox.ZMax - H) < 1e-6
                        and f.Area > 3000)
        area = sh.Faces[top_face - 1].Area
        dock, route = open_face_tool("FoamCAD_DirectReplaceFace", base, top_face)
        L.pick_combo(L.field(dock, "mode"), "Offset")
        set_len(dock, "offset", -2.0)
        wait(500)
        n = L.commit(doc)
        wait(500)
        s = doc.Objects[-1].Shape
        want_v = flange_volume() - 2.0 * area
        zmax = s.BoundBox.ZMax
        ok = close(zmax, H - 2.0, 1e-6) and close(s.Volume, want_v, 1e-5) and n == 1 and s.isValid()
        record("D5 Replace Face: top face offset -2 mm", GUI + "; " + route,
               "top at z = 14, volume %.3f (= V - 2 * top face area %.3f), 1 undo step" % (want_v, area), ok,
               "zmax %.6f, volume %.6f, valid %s, undo %d, status %r" % (zmax, s.Volume, s.isValid(), n,
                                                                         L.status_text()[:120]))
        L.close_tool()
        QtTest.QTest.mouseClick(L.ribbon_button("Std_Undo"), Q.LeftButton)
        wait(700)

    run_step("D5", d5)

    # ---------------------------------------------------------------- manifold
    doc2 = L.new_doc("W4N922Manifold")
    half = 60.0
    block = Part.makeBox(120, 120, 120, Vec(-half, -half, -half))
    block = block.cut(Part.makeSphere(15.0))
    ports = [(Vec(1, 0, 0), 60.0), (Vec(0, 1, 0), 60.0), (Vec(-1, 0, 0), 60.0), (Vec(0, 0, 1), 40.0)]
    for axis, length in ports:
        block = block.cut(Part.makeCylinder(4.0, length, Vec(0, 0, 0), axis))
    block = block.removeSplitter()
    man = import_step(doc2, block, "Manifold", folder)
    mshape = man.Shape.copy()
    want0 = 120.0 ** 3 - fx.plenum_volume(15.0, 4.0, [60.0, 60.0, 60.0, 40.0])
    record("D6 imported manifold fixture", "API STEP export + Part.read (setup)",
           "one solid, volume %.3f" % want0, len(mshape.Solids) == 1 and close(mshape.Volume, want0, 1e-6),
           "volume %.6f, solids %d" % (mshape.Volume, len(mshape.Solids)))
    nm0 = len(doc2.Objects)

    def d7():
        # the port along +X: a cylindrical wall of radius 4 whose axis is X, centred on the Y/Z origin
        idx = next(i for i, f in enumerate(mshape.Faces, 1) if f.Surface.__class__.__name__ == "Cylinder"
                   and abs(f.Surface.Radius - 4.0) < 1e-6 and abs(abs(f.Surface.Axis.x) - 1.0) < 1e-9
                   and f.BoundBox.XMax > 59.0)
        dock, route = open_face_tool("FoamCAD_PullRadius", man, idx, (30.0, 4.0, 0.0))
        # BUG-1801 added an explicit, enabled-by-default coaxial-wall option.
        # This journey's oracle is a single-port edit, so drive that option off.
        L.tick(L.field(dock, "maintain_relations"), False)
        set_len(dock, "distance", 1.0)
        wait(500)
        n = L.commit(doc2)
        wait(500)
        s = doc2.Objects[-1].Shape
        want = want0 - (fx.port_outside_sphere(15.0, 5.0, 60.0) - fx.port_outside_sphere(15.0, 4.0, 60.0))
        radii = sorted(round(f.Surface.Radius, 6) for f in s.Faces if f.Surface.__class__.__name__ == "Cylinder")
        ok = close(s.Volume, want, 1e-5) and radii.count(5.0) == 1 and radii.count(4.0) == 3 and n == 1 and s.isValid()
        record("D7 Pull Radius on one port, r4 -> r5", GUI + "; coaxial option unticked; " + route,
               "volume %.3f, one wall r5 and three r4, 1 undo step" % want, ok,
               "volume %.6f, wall radii %s, valid %s, undo %d, status %r" % (s.Volume, radii, s.isValid(), n,
                                                                              L.status_text()[:120]))
        L.close_tool()

    run_step("D7", d7)

    def d8():
        cur = doc2.Objects[-1]
        before = len(doc2.Objects)
        undo0 = doc2.UndoCount
        plane = next(i for i, f in enumerate(cur.Shape.Faces, 1) if f.Surface.__class__.__name__ == "Plane")
        L.close_tool()
        L.select(doc2, "%s.Face%d" % (cur.Name, plane))
        route = trigger_action("FoamCAD_PullRadius")
        wait(600)
        dock = L.options_dock()
        opened = dock is not None and dock.isVisible()
        report_ok = len(doc2.Objects) == before and doc2.UndoCount == undo0
        record("D8 Pull Radius on a planar face is refused and nothing changes", GUI + "; " + route,
               "no panel for a non-cylindrical face (an explanation in the report), model and undo unchanged",
               (not opened) and report_ok, "panel opened %s, objects %d -> %d, undo delta %d" % (
                   opened, before, len(doc2.Objects), doc2.UndoCount - undo0))
        L.close_tool()

    run_step("D8", d8)


try:
    main()
except Exception:
    import traceback
    traceback.print_exc()
    L.check("journey D ran to the end", False)
finally:
    L.finish("w4_n9_22_d_flange")
