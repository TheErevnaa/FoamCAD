# SPDX-License-Identifier: LGPL-2.1-or-later
"""A7 live Qt: the feature-option panels (Hole, Chamfer, Shell, Draft, Pattern, Mirror, Measure).

Each tool is opened from its ribbon command on a real selection, its new option fields are set in the
panel and Done commits; the geometry is measured against analytic volumes. Also pins the ribbon
decisions: one Shell entry (Dress-Up) and one Loft/Sweep entry (Design > Create).

Run with FOAMCAD_DISABLE_RECOVERY_PROMPT=1 (BUG-158).
"""
from job_wait import resolve  # noqa: E402
import math
import os
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import shiboken6
from PySide6 import QtTest

from Gui import options_host

out = Path(os.environ.get('FOAMCAD_A7_OUT', os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-a7_options_gui_check"))).resolve()
out.mkdir(parents=True, exist_ok=True)
failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def near(a, b, tol):
    return abs(a - b) <= tol


def new_doc(name):
    doc = App.newDocument(name)
    Gui.activeDocument().activeView().viewAxonometric()
    return doc


def box(doc, name, x, y, z, at=(0, 0, 0)):
    obj = doc.addObject('Part::Box', name)
    obj.Length, obj.Width, obj.Height = x, y, z
    obj.Placement.Base = App.Vector(*at)
    doc.recompute()
    return obj


def face_index(obj, nx, ny, nz):
    for i, f in enumerate(obj.Shape.Faces, 1):
        n = f.normalAt(0, 0)
        if near(n.x, nx, 1e-6) and near(n.y, ny, 1e-6) and near(n.z, nz, 1e-6):
            return i
    raise RuntimeError('no face with that normal')


def pick(obj, sub, point=None):
    if point is None:
        Gui.Selection.addSelection(obj.Document.Name, obj.Name, sub)
    else:
        Gui.Selection.addSelection(obj.Document.Name, obj.Name, sub, *point)


def open_tool(command):
    Gui.runCommand(command)
    QtTest.QTest.qWait(250)
    return options_host._find()


def field(dock, name):
    return dock._foamcad_fields[name][0]


def apply(dock):
    result = resolve(dock._foamcad_apply())
    QtTest.QTest.qWait(250)
    return result


def made(doc, result):
    return doc.getObject(result.created[-1].identifier) if result and result.created else None


def visible(dock, name):
    return field(dock, name).isVisibleTo(dock.widget())


def finish(doc, dock=None):
    if dock is not None and shiboken6.isValid(dock) and dock.isVisible():
        dock.close()
    Gui.Selection.clearSelection()
    App.closeDocument(doc.Name)


# ------------------------------------------------------------------ ribbon decisions
from Gui import ribbon_spec  # noqa: E402

buttons = []


def walk(items):
    for item in items:
        buttons.append(item)
        walk(getattr(item, 'menu', ()) or ())


for tab in ribbon_spec.RIBBON_SPEC:
    for group in tab.groups:
        walk(group.buttons)
commands = [b.action for b in buttons]
if True:
    check(commands.count('FoamCAD_Loft') == 1 and commands.count('FoamCAD_Sweep') == 1,
          'UX-0.6: Loft and Sweep each have one ribbon entry')
    check('FoamCAD_DirectShell' not in commands and commands.count('FoamCAD_Shell') == 1,
          'FT-9: one Shell entry on the ribbon (Shell Faces merged into it)')
    check('FoamCAD_PatternDriven' in commands, 'FT-11: Driven Pattern is on the ribbon')
check('FoamCAD_DirectShell' in Gui.listCommands(), 'FT-9: the Shell Faces command stays registered')

# ------------------------------------------------------------------ Hole: slot, multi-point, pipe tap
doc = new_doc('A7Hole')
block = box(doc, 'Block', 40, 40, 20)
base = block.Shape.Volume
top = face_index(block, 0, 0, 1)
pick(block, 'Face%d' % top, (20, 20, 20))
dock = open_tool('FoamCAD_Hole')
check(dock is not None, 'Hole: opens on a picked face')
check(set(dock._foamcad_fields) >= {'slot_length', 'slot_angle', 'pipe_thread', 'up_to', 'end_offset', 'more_points', 'series'},
      'Hole: Slot, Pipe tap, Up-to, Offset, More centres and Stepped stages are in the panel')
field(dock, 'hole_type').setCurrentText('Slot')
QtTest.QTest.qWait(100)
check(visible(dock, 'slot_length') and not visible(dock, 'pipe_thread'), 'Hole: Slot shows its length and angle')
field(dock, 'diameter').setValue(6.0)
field(dock, 'slot_length').setValue(20.0)
result = apply(dock)
check(result is not None and result.succeeded, 'Hole: a slot commits')
solid = made(doc, result)
if solid is not None:
    removed = base - solid.Shape.Volume
    want = (math.pi * 9 + 20 * 6) * 20
    check(near(removed, want, want * 0.01), 'Hole: the slot removes %.1f mm3 (want %.1f)' % (removed, want))
finish(doc, dock)

doc = new_doc('A7HoleMulti')
block = box(doc, 'Block', 40, 40, 20)
base = block.Shape.Volume
pick(block, 'Face%d' % face_index(block, 0, 0, 1), (10, 10, 20))
dock = open_tool('FoamCAD_Hole')
# BUG-2425: 2C.5 tool memory brings back the Slot type of the run above; this scenario wants plain bores
field(dock, 'hole_type').setCurrentText('Simple')
field(dock, 'diameter').setValue(4.0)
field(dock, 'more_points').setText('20,20,20; 30,30,20')
result = apply(dock)
solid = made(doc, result)
check(result is not None and result.succeeded, 'Hole: three centres commit in one feature')
if solid is not None:
    removed = base - solid.Shape.Volume
    want = 3 * math.pi * 4 * 20
    check(near(removed, want, want * 0.01), 'Hole: three bores remove %.1f mm3 (want %.1f)' % (removed, want))
finish(doc, dock)

doc = new_doc('A7HolePipe')
block = box(doc, 'Block', 40, 40, 30)
base = block.Shape.Volume
pick(block, 'Face%d' % face_index(block, 0, 0, 1), (20, 20, 30))
dock = open_tool('FoamCAD_Hole')
field(dock, 'hole_type').setCurrentText('Pipe tap')
field(dock, 'pipe_thread').setText('G1/4')
result = apply(dock)
solid = made(doc, result)
check(result is not None and result.succeeded, 'Hole: a G1/4 pipe tap commits without a diameter')
check(solid is not None and solid.Shape.Volume < base - 1000, 'Hole: the pipe tap drill removes material')
finish(doc, dock)

# ------------------------------------------------------------------ Chamfer: vertex
doc = new_doc('A7Chamfer')
block = box(doc, 'Block', 40, 40, 20)
base = block.Shape.Volume
corner = next(i for i, v in enumerate(block.Shape.Vertexes, 1)
              if near(v.X, 40, 1e-6) and near(v.Y, 40, 1e-6) and near(v.Z, 20, 1e-6))
pick(block, 'Vertex%d' % corner)
dock = open_tool('FoamCAD_Chamfer')
check(dock is not None and field(dock, 'mode').currentText() == 'Vertex',
      'Chamfer: only vertices picked, so the Vertex method is selected')
check(visible(dock, 'distance2') and visible(dock, 'distance3'), 'Chamfer: Vertex shows Distance 2 and Distance 3')
field(dock, 'distance').setValue(5.0)
field(dock, 'distance2').setValue(5.0)
field(dock, 'distance3').setValue(5.0)
result = apply(dock)
solid = made(doc, result)
check(result is not None and result.succeeded, 'Chamfer: a vertex chamfer commits')
if solid is not None:
    removed = base - solid.Shape.Volume
    check(near(removed, 125 / 6.0, 0.5), 'Chamfer: the corner cut removes %.2f mm3 (want 20.83)' % removed)
finish(doc, dock)

doc = new_doc('A7ChamferOffset')
block = box(doc, 'Block', 40, 40, 20)
edge = next(i for i, e in enumerate(block.Shape.Edges, 1)
            if near(e.BoundBox.ZMin, 20, 1e-6) and near(e.BoundBox.XMin, 0, 1e-6) and near(e.BoundBox.XMax, 40, 1e-6)
            and near(e.BoundBox.YMax, 0, 1e-6))
pick(block, 'Edge%d' % edge)
dock = open_tool('FoamCAD_Chamfer')
check('Offset face' in [field(dock, 'mode').itemText(i) for i in range(field(dock, 'mode').count())],
      'Chamfer: Offset face is a method for edges')
field(dock, 'mode').setCurrentText('Offset face')
field(dock, 'distance').setValue(3.0)
result = apply(dock)
check(result is not None and result.succeeded, 'Chamfer: an offset-face chamfer commits: %s' % (result.message[:80] if result else ''))
finish(doc, dock)

# ------------------------------------------------------------------ Shell: one tool, per-face thickness
doc = new_doc('A7Shell')
block = box(doc, 'Block', 40, 40, 20)
side = face_index(block, 1, 0, 0)
pick(block, 'Face%d' % face_index(block, 0, 0, 1))
dock = open_tool('FoamCAD_Shell')
check(dock is not None and 'face_thickness' in dock._foamcad_fields, 'Shell: the panel has Wall by face')
field(dock, 'thickness').setValue(2.0)
field(dock, 'face_thickness').setText('%d:4' % side)
result = apply(dock)
solid = made(doc, result)
check(result is not None and result.succeeded, 'Shell: per-face thickness commits: %s' % (result.message[:80] if result else ''))
if solid is not None:
    want = 40 * 40 * 20 - (40 - 2 - 4) * (40 - 4) * (20 - 2)
    check(near(solid.Shape.Volume, want, want * 0.005), 'Shell: volume %.1f (want %.1f, +X wall 4 mm, others 2)' % (solid.Shape.Volume, want))
finish(doc, dock)

doc = new_doc('A7ShellRoute')
block = box(doc, 'Block', 40, 40, 20)
pick(block, 'Face%d' % face_index(block, 0, 0, 1))
dock = open_tool('FoamCAD_Shell')
field(dock, 'thickness').setValue(2.0)
result = apply(dock)
check(result is not None and result.succeeded and 'SHELL' in str(getattr(result, 'operation_id', 'DIRECT.SHELL')).upper(),
      'Shell: opening a face of an inward shell commits (picked op: %s)' % getattr(result, 'operation_id', '?'))
finish(doc, dock)

# ------------------------------------------------------------------ Draft: outward and parting line
for label, outward in (('inward', False), ('outward', True)):
    doc = new_doc('A7Draft' + label)
    block = box(doc, 'Block', 40, 40, 20)
    pick(block, 'Face%d' % face_index(block, 1, 0, 0))
    dock = open_tool('FoamCAD_Draft')
    check(dock is not None and set(dock._foamcad_fields) >= {'outward', 'propagation', 'draft_mode', 'parting_height'},
          'Draft (%s): the panel carries Outward, Propagation, Mode and Parting height' % label)
    field(dock, 'angle').setValue(5.0)
    field(dock, 'outward').setChecked(outward)
    result = apply(dock)
    solid = made(doc, result)
    check(result is not None and result.succeeded, 'Draft (%s) commits: %s' % (label, result.message[:80] if result else ''))
    if solid is not None:
        delta = solid.Shape.Volume - 32000.0
        want = 0.5 * 20 * 20 * math.tan(math.radians(5)) * 40
        check(near(abs(delta), want, 2.0) and ((delta > 0) == outward),
              'Draft (%s): volume change %+.1f (want %s%.1f)' % (label, delta, '+' if outward else '-', want))
    finish(doc, dock)

doc = new_doc('A7DraftParting')
# A parting-line draft needs side faces split at the parting plane (a straddling face is refused by
# design), so the fixture is two 40x40x10 boxes fused without refine, split at z=10.
low = box(doc, 'Low', 40, 40, 10)
high = box(doc, 'High', 40, 40, 10, at=(0, 0, 10))
block = doc.addObject('Part::MultiFuse', 'Block')
block.Shapes = [low, high]
block.Refine = False
doc.recompute()
for i, f in enumerate(block.Shape.Faces, 1):
    if abs(f.normalAt(0, 0).z) < 1e-9:
        pick(block, 'Face%d' % i)
dock = open_tool('FoamCAD_Draft')
field(dock, 'angle').setValue(5.0)
field(dock, 'outward').setChecked(False)  # BUG-2426: tool memory brings back Outward from the run above
field(dock, 'draft_mode').setCurrentText('parting_line') if field(dock, 'draft_mode').findText('parting_line') >= 0 \
    else field(dock, 'draft_mode').setCurrentIndex(1)
field(dock, 'parting_height').setValue(10.0)
result = apply(dock)
solid = made(doc, result)
check(result is not None and result.succeeded, 'Draft: a parting-line draft commits: %s' % (result.message[:80] if result else ''))
if solid is not None:
    k = math.tan(math.radians(5))
    want = 2 * (1600 * 10 - 160 * k * 50 + 4 * k * k * 1000 / 3)
    check(near(solid.Shape.Volume, want, 2.0), 'Draft: parting-line volume %.1f (want %.1f)' % (solid.Shape.Volume, want))
finish(doc, dock)

# ------------------------------------------------------------------ Pattern: grid with a skipped instance
doc = new_doc('A7Pattern')
cube = box(doc, 'Cube', 10, 10, 10)
pick(cube, 'Face%d' % face_index(cube, 0, 0, 1)) if False else Gui.Selection.addSelection(doc.Name, cube.Name)
dock = open_tool('FoamCAD_PatternLinear')
check(dock is not None and set(dock._foamcad_fields) >= {'axis2', 'count2', 'spacing2', 'skip', 'up_to', 'spacings'},
      'Pattern: the panel carries the second direction, Skip, Up to and Variable spacing')
field(dock, 'count').setValue(3)
field(dock, 'spacing').setValue(20.0)
field(dock, 'axis2').setCurrentText('Y')
field(dock, 'count2').setValue(2)
field(dock, 'spacing2').setValue(20.0)
field(dock, 'skip').setText('4')
result = apply(dock)
grid = made(doc, result)
check(result is not None and result.succeeded, 'Pattern: a 3 x 2 grid with a skip commits: %s' % (result.message[:80] if result else ''))
if grid is not None:
    check(near(grid.Shape.Volume, 5000.0, 1.0), 'Pattern: five instances of the cube (volume %.1f)' % grid.Shape.Volume)
finish(doc, dock)

doc = new_doc('A7PatternDriven')
cube = box(doc, 'Cube', 10, 10, 10)
Gui.Selection.addSelection(doc.Name, cube.Name)
dock = open_tool('FoamCAD_PatternDriven')
check(dock is not None, 'Driven Pattern: opens on a solid')
field(dock, 'driver').setCurrentText('Table of offsets')
QtTest.QTest.qWait(100)
check(visible(dock, 'table') and not visible(dock, 'margin'), 'Driven Pattern: Table shows only its offsets field')
field(dock, 'table').setText('30,0,0; 60,0,0,45')
result = apply(dock)
driven = made(doc, result)
check(result is not None and result.succeeded, 'Driven Pattern: a table pattern commits: %s' % (result.message[:80] if result else ''))
if driven is not None:
    check(near(driven.Shape.Volume, 3000.0, 1.0), 'Driven Pattern: seed plus two table copies (volume %.1f)' % driven.Shape.Volume)
finish(doc, dock)

# ------------------------------------------------------------------ Mirror: scope
doc = new_doc('A7Mirror')
cube = box(doc, 'Cube', 10, 10, 10, at=(5, 0, 0))
Gui.Selection.addSelection(doc.Name, cube.Name)
dock = open_tool('FoamCAD_Mirror')
check(dock is not None and 'scope' in dock._foamcad_fields, 'Mirror: the panel has a scope choice')
scope = field(dock, 'scope')
check({scope.itemText(i) for i in range(scope.count())} == {'Automatic', 'Whole bodies', 'Picked feature (Body)'},
      'Mirror: scope offers Automatic, Whole bodies and Picked feature')
scope.setCurrentText('Whole bodies')
field(dock, 'plane').setCurrentText('YZ')
result = apply(dock)
mirrored = made(doc, result)
check(result is not None and result.succeeded, 'Mirror: whole-body scope commits: %s' % (result.message[:80] if result else ''))
check(mirrored is not None and mirrored.Shape.Volume > 900.0, 'Mirror: the mirror image has volume')
finish(doc, dock)

# ------------------------------------------------------------------ Measure
doc = new_doc('A7Measure')
a = box(doc, 'A', 10, 10, 10)
b = box(doc, 'B', 10, 10, 10, at=(30, 0, 12))
pick(a, 'Face%d' % face_index(a, 1, 0, 0))
pick(b, 'Face%d' % face_index(b, -1, 0, 0))
dock = open_tool('FoamCAD_Measure')
check(dock is not None and set(dock._foamcad_fields) >= {'project_on', 'mass', 'section_plane', 'section_offset', 'show_com'},
      'Measure: the panel has Project on, Mass, Section and Mark centre of mass')
field(dock, 'project_on').setCurrentText('XY')
result = apply(dock)
payload = result.artifacts[0].payload if result is not None and result.artifacts else {}
check(result is not None and result.succeeded and 'projected' in payload,
      'Measure: two faces report the projected distance')
check(near(payload.get('min_distance_mm', -1), math.sqrt(20.0 ** 2 + 2.0 ** 2), 1e-6) and 'max_distance_mm' in payload
      and len(payload.get('closest_delta_mm', ())) == 3,
      'Measure: closest distance sqrt(20^2 + 2^2) (the boxes are 2 mm apart in Z), with max distance and X/Y/Z deltas (%s)' % payload.get('closest_delta_mm'))
finish(doc, dock)

doc = new_doc('A7MeasureBody')
slab = box(doc, 'Slab', 20, 30, 40)
Gui.Selection.addSelection(doc.Name, slab.Name)
dock = open_tool('FoamCAD_Measure')
field(dock, 'mass').setText('2.5 kg')
field(dock, 'section_plane').setCurrentText('XY')
field(dock, 'section_offset').setValue(10.0)
field(dock, 'show_com').setChecked(True)
result = apply(dock)
payload = result.artifacts[0].payload if result is not None and result.artifacts else {}
check(result is not None and result.succeeded, 'Measure: mass, section and centre of mass commit: %s' % (result.message[:80] if result else ''))
check(near(payload.get('mass_kg', 0), 2.5, 1e-9), 'Measure: the mass override reads %s kg' % payload.get('mass_kg'))
check(near(payload.get('section', {}).get('area_mm2', 0), 600.0, 1e-6), 'Measure: the XY section is 20 x 30 = 600 mm2')
marker = doc.getObject('CenterOfMass') or next((o for o in doc.Objects if o.Name.startswith('CenterOfMass')), None)
check(marker is not None, 'Measure: a centre-of-mass datum point is in the document')
if marker is not None:
    p = marker.Placement.Base
    check(near(p.x, 10, 1e-6) and near(p.y, 15, 1e-6) and near(p.z, 20, 1e-6), 'Measure: the marker sits at (10, 15, 20)')
finish(doc, dock)

print('A7 OPTIONS GUI: %s failures' % len(failed), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
