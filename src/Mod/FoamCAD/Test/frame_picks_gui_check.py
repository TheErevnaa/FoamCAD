# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2487 / 2491 / 2493 / 2494 live: the pick paths of tools on objects inside a moved, turned App::Part.

Run with ``Distribution/gui_evidence.py --script Test/frame_picks_gui_check.py --timeout 600``.

The App::Part ``Asm`` sits at (100, 50, 20), turned 35 deg about (1, 1, 0) (as in ``body_in_part_check``, the
headless check of the same fixes). Every pick is made the way a view click makes it: the top-level ``Asm`` with the
sub-element path ``Child.EdgeN`` (and the clicked world point where the tool uses it). Each tool is opened from its
command, its options are set on the form and Done commits; the result is judged in the world:

- BUG-2487 Pad: a 10 x 20 sketch rectangle in ``Asm`` padded 5 mm commits in one undo step, the result sits in
  ``Asm`` and its world box is the rectangle's box taken through ``Asm``'s placement (volume 1000);
- BUG-2491 Move / Rotate / Scale (Move X 10, copy) on a plate in ``Asm`` and a plate at the top level together:
  the copies are both plates moved 10 mm along world X;
- BUG-2493 Extend up to a picked face: a plate in ``Asm`` extended up to a wall face at the top level stops at the
  wall, 30 mm away in the world; Deviation of the plate in ``Asm`` against a plate 3 mm above it at the top level
  reports 3 mm;
- BUG-2494 Offset Curve on a surface: a line in ``Asm`` offset 5 mm on a top-level face lies 5 mm from it in the
  world, on the face; Trim Curve keeping the piece nearest the click: a line in ``Asm`` cut by a top-level line keeps
  the clicked half (world x 0..20).
"""
import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtTest, QtWidgets

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from job_wait import resolve  # noqa: E402

V = App.Vector
FRAME = App.Placement(V(100, 50, 20), App.Rotation(V(1, 1, 0), 35))
failed = []
passed = [0]


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if ok:
        passed[0] += 1
    else:
        failed.append(label)
    return ok


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def set_field(dock, name, value, unit=None):
    widget, units = dock._foamcad_fields[name]
    if units is not None and unit is not None:
        units.setCurrentText(unit)
        settle(20)
    if isinstance(widget, QtWidgets.QComboBox):
        index = widget.findData(value)
        widget.setCurrentIndex(index if index >= 0 else widget.findText(value))
    elif isinstance(widget, QtWidgets.QCheckBox):
        widget.setChecked(bool(value))
    elif isinstance(widget, QtWidgets.QLineEdit):
        widget.setText(value)
        widget.textEdited.emit(value)
    else:
        widget.setValue(value)
    settle(20)


def world_shape(obj):
    from foamcad.cad.partdesign import container_frame

    shape = obj.Shape.copy()
    frame = container_frame(obj)
    if not frame.isIdentity():
        shape.transformShape(frame.toMatrix(), True)
    return shape


def six(box):
    return (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)


def same(a, b, tol=1e-6):
    return a is not None and b is not None and max(abs(x - y) for x, y in zip(a, b)) < tol


def text(box):
    return "(%s)" % ", ".join("%.4f" % c for c in box) if box else None


def in_asm(obj):
    parent = obj.getParentGeoFeatureGroup()
    while parent is not None:
        if parent.Name == 'Asm':
            return True
        parent = parent.getParentGeoFeatureGroup()
    return False


def placed(doc, type_id, name, world_placement, part=None):
    obj = doc.addObject(type_id, name)
    if part is not None:
        part.addObject(obj)
        obj.Placement = FRAME.inverse().multiply(world_placement)
    else:
        obj.Placement = world_placement
    return obj


def plate(doc, name, corner, part=None, size=40):
    obj = placed(doc, 'Part::Plane', name, App.Placement(corner, App.Rotation()), part)
    obj.Length, obj.Width = size, size
    return obj


def line(doc, name, start, end, part=None):
    obj = doc.addObject('Part::Line', name)
    if part is not None:
        start, end = FRAME.inverse().multVec(start), FRAME.inverse().multVec(end)
        part.addObject(obj)
    obj.X1, obj.Y1, obj.Z1 = start.x, start.y, start.z
    obj.X2, obj.Y2, obj.Z2 = end.x, end.y, end.z
    return obj


def edge_at(obj, x):
    from foamcad.cad.partdesign import container_frame

    frame = container_frame(obj)
    for i, e in enumerate(obj.Shape.Edges, 1):
        if abs(frame.multVec(e.valueAt(0.5 * (e.FirstParameter + e.LastParameter))).x - x) < 1e-6:
            return 'Edge%d' % i
    return None


def artifact(result, kind):
    return next((a.payload for a in getattr(result, 'artifacts', ()) if a.kind == kind), {})


class Scene:
    def __init__(self, name):
        self.doc = App.newDocument(name)
        App.setActiveDocument(self.doc.Name)
        self.asm = self.doc.addObject('App::Part', 'Asm')
        self.asm.Placement = FRAME
        self.window = Gui.getMainWindow()

    def ready(self):
        self.doc.recompute()
        Gui.SendMsgToActiveView('ViewFit')
        from Gui.history_observer import install
        install().reconcile(self.doc, 'frame picks fixture')
        self.doc.clearUndos()
        settle(200)

    def open(self, command, picks):
        """`picks`: (top object, sub path[, world point]) as a view click gives them, in pick order."""
        Gui.Selection.clearSelection()
        for pick in picks:
            if len(pick) == 3:
                Gui.Selection.addSelection(self.doc.Name, pick[0], pick[1], *pick[2])
            else:
                Gui.Selection.addSelection(self.doc.Name, pick[0], pick[1])
        settle()
        Gui.runCommand(command, 0)
        settle(300)
        dock = self.window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None

    def done(self, dock):
        """Done; (final result, new objects with a shape, undo steps added)."""
        names, undo = {o.Name for o in self.doc.Objects}, self.doc.UndoCount
        result = resolve(dock._foamcad_apply())
        settle(200)
        made = [o for o in self.doc.Objects if o.Name not in names and hasattr(o, 'Shape') and not o.Shape.isNull()]
        try:
            if dock.isVisible():
                dock._foamcad_close()
                settle(150)
        except RuntimeError:
            pass
        return result, made, self.doc.UndoCount - undo

    def close(self):
        Gui.Selection.clearSelection()
        App.closeDocument(self.doc.Name)
        settle()


def message(result):
    return getattr(result, 'message', result)


def pad():
    se = Scene('FramePicksPad')
    try:
        sketch = se.doc.addObject('Sketcher::SketchObject', 'Prof')
        se.asm.addObject(sketch)
        corners = [V(0, 0, 0), V(10, 0, 0), V(10, 20, 0), V(0, 20, 0)]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            sketch.addGeometry(Part.LineSegment(a, b))
        se.ready()
        dock = se.open('FoamCAD_Pad', [('Asm', 'Prof.')])
        if not check(dock is not None, 'BUG-2487 Pad opens on the sketch Asm/Prof picked in the view'):
            return
        set_field(dock, 'length', 5.0, 'mm')
        result, made, steps = se.done(dock)
        solids = [o for o in made if o.Shape.Volume > 1e-6]
        out = max(solids, key=lambda o: o.Shape.Volume) if solids else None
        want = [FRAME.multVec(V(x, y, z)) for x in (0, 10) for y in (0, 20) for z in (0, 5)]
        want = (min(p.x for p in want), min(p.y for p in want), min(p.z for p in want),
                max(p.x for p in want), max(p.y for p in want), max(p.z for p in want))
        got = six(world_shape(out).BoundBox) if out is not None else None
        check(out is not None and steps == 1 and in_asm(out) and same(got, want, 1e-5)
              and abs(out.Shape.Volume - 1000.0) < 1e-6,
              'BUG-2487 Pad 5 mm of a sketch in the moved, turned Part (%s): one undo step (%d), %s sits in Asm (%s), '
              'world box %s is the analytic %s, volume %s'
              % (message(result), steps, out.Name if out else None, in_asm(out) if out else None, text(got),
                 text(want), round(out.Shape.Volume, 6) if out else None))
    finally:
        se.close()


def transform_mixed():
    se = Scene('FramePicksMove')
    try:
        a = plate(se.doc, 'A', V(-20, -20, 0), se.asm)
        t = plate(se.doc, 'T', V(60, -20, 5))
        se.ready()
        before = [world_shape(o).BoundBox for o in (a, t)]
        dock = se.open('FoamCAD_SurfaceTransform', [('Asm', 'A.'), ('T', '')])
        if not check(dock is not None, 'BUG-2491 Move / Rotate / Scale opens on Asm/A and T picked in the view'):
            return
        set_field(dock, 'mode', 'Move')
        set_field(dock, 'copy', True)
        set_field(dock, 'dx', 10.0, 'mm')
        result, made, steps = se.done(dock)
        # one Transform feature holds the faces of every target (a surface op makes one result): compare per face
        got = sorted(six(f.BoundBox) for o in made for f in world_shape(o).Faces)
        want = sorted((b.XMin + 10, b.YMin, b.ZMin, b.XMax + 10, b.YMax, b.ZMax) for b in before)
        check(len(got) == len(want) and all(same(g, w, 1e-6) for g, w in zip(got, want)) and steps == 1,
              'BUG-2491 Move X 10 (copy) of a plate in Asm and a plate at the top level (%s): both copies sit 10 mm '
              'along world X (got %s, want %s), one undo step (%d)'
              % (message(result), [text(g) for g in got], [text(w) for w in want], steps))
    finally:
        se.close()


def extend_and_deviation():
    se = Scene('FramePicksExtend')
    try:
        a = plate(se.doc, 'A', V(-20, -20, 0), se.asm)
        wall = placed(se.doc, 'Part::Box', 'Wall', App.Placement(V(50, -60, -60), App.Rotation()))
        wall.Length, wall.Width, wall.Height = 10, 120, 120
        plate(se.doc, 'R', V(-20, -20, 3))
        se.ready()
        wall_face = next('Face%d' % i for i, f in enumerate(wall.Shape.Faces, 1) if abs(f.CenterOfMass.x - 50) < 1e-6)
        edge = edge_at(a, 20)
        dock = se.open('FoamCAD_SurfaceExtend', [('Asm', 'A.' + edge), ('Asm', 'A.Face1'), ('Wall', wall_face)])
        if check(dock is not None, 'BUG-2493 Extend opens on Asm/A.%s, Asm/A.Face1 and Wall.%s picked in the view'
                 % (edge, wall_face)):
            set_field(dock, 'until', 'Picked face')
            result, made, steps = se.done(dock)
            solved = artifact(result, 'extend_report').get('solved_length_mm')
            reach = max((world_shape(o).BoundBox.XMax for o in made), default=None)
            check(solved is not None and abs(solved - 30.0) < 1e-3 and reach is not None and abs(reach - 50.0) < 1e-3
                  and steps == 1,
                  'BUG-2493 Extend a plate in Asm up to a wall face at the top level (%s): solved length %s mm (30 in '
                  'the world), the extended face reaches world x %s (the wall at 50), one undo step (%d)'
                  % (message(result), solved, reach, steps))
        dock = se.open('FoamCAD_SurfaceDeviation', [('Asm', 'A.'), ('R', '')])
        if check(dock is not None, 'BUG-2493 Deviation opens on Asm/A and R picked in the view'):
            set_field(dock, 'show_map', False)
            result, made, steps = se.done(dock)
            report = artifact(result, 'surface_deviation_report')
            check(report.get('max_mm') is not None and abs(report['max_mm'] - 3.0) < 1e-6 and not made,
                  'BUG-2493 Deviation of the plate in Asm against a plate 3 mm above it at the top level (%s): max %s '
                  'mm (3 in the world), frame %s, nothing created' % (message(result), report.get('max_mm'),
                                                                       report.get('frame')))
    finally:
        se.close()


def curves():
    se = Scene('FramePicksCurves')
    try:
        line(se.doc, 'Src', V(-10, 0, 0), V(10, 0, 0), se.asm)
        plate(se.doc, 'P', V(-20, -20, 0))
        line(se.doc, 'Cut', V(-20, -30, 0), V(20, -30, 0), se.asm)
        line(se.doc, 'Bnd', V(0, -50, 0), V(0, -10, 0))
        se.ready()
        dock = se.open('FoamCAD_CurveOffset', [('Asm', 'Src.Edge1'), ('P', 'Face1')])
        if check(dock is not None, 'BUG-2494 Offset Curve opens on Asm/Src.Edge1 and P.Face1 picked in the view'):
            set_field(dock, 'mode', 'On surface')
            set_field(dock, 'distance', 5.0, 'mm')
            result, made, steps = se.done(dock)
            box = six(world_shape(made[0]).BoundBox) if len(made) == 1 else None
            check(box is not None and abs(abs(box[1]) - 5.0) < 1e-4 and abs(box[4] - box[1]) < 1e-4
                  and abs(box[2]) < 1e-6 and abs(box[5]) < 1e-6 and steps == 1,
                  'BUG-2494 Offset Curve 5 mm of a line in Asm on a top-level face (%s): the curve lies on the face '
                  '5 mm from the line in the world (box %s), one undo step (%d)' % (message(result), text(box), steps))
        dock = se.open('FoamCAD_CurveTrim', [('Asm', 'Cut.Edge1', (10.0, -30.0, 0.0)), ('Bnd', 'Edge1')])
        if check(dock is not None, 'BUG-2494 Trim Curve opens on Asm/Cut.Edge1 (clicked at world x 10) and Bnd.Edge1'):
            set_field(dock, 'keep', 'Nearest the picked point')
            result, made, steps = se.done(dock)
            box = six(world_shape(made[0]).BoundBox) if len(made) == 1 else None
            check(box is not None and abs(box[0]) < 1e-5 and abs(box[3] - 20.0) < 1e-5 and abs(box[1] + 30) < 1e-5
                  and steps == 1,
                  'BUG-2494 Trim Curve of a line in Asm cut by a top-level line, keeping the clicked piece (%s): world '
                  'x 0..20 at y -30 (box %s), one undo step (%d)' % (message(result), text(box), steps))
    finally:
        se.close()


for section in (pad, transform_mixed, extend_and_deviation, curves):
    try:
        section()
    except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
        import traceback
        traceback.print_exc()
        check(False, '%s raised %r' % (section.__name__, exc))
print('SUMMARY: %d passed, %d failed' % (passed[0], len(failed)), flush=True)
for label in failed:
    print('  - ' + label, flush=True)
