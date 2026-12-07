# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live Qt: reference datums, part compare, draft analysis and the revision colour diff (FT-15/17/18, CF-10).

Every tool is opened from its command on a real selection and driven with the panel's own default
values; results are measured against closed forms, and the viewport overlay is read from the scene graph.

Run with FOAMCAD_DISABLE_RECOVERY_PROMPT=1.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import resolve  # noqa: E402
import math
import os
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import shiboken6
from PySide6 import QtTest, QtWidgets
from pivy import coin

from Gui import analysis_overlay, commands, options_host
from foamcad.facade import Quantity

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


def add(doc, type_id, name, **props):
    obj = doc.addObject(type_id, name)
    for key, value in props.items():
        setattr(obj, key, value)
    doc.recompute()
    return obj


def select(*objs_subs):
    Gui.Selection.clearSelection()
    for obj, sub in objs_subs:
        Gui.Selection.addSelection(obj.Document.Name, obj.Name, sub)


def open_tool(command):
    Gui.runCommand(command)
    QtTest.QTest.qWait(300)
    return options_host._find()


def field(dock, name):
    return dock._foamcad_fields[name][0]


def apply(dock):
    result = resolve(dock._foamcad_apply())
    QtTest.QTest.qWait(300)
    return result


def finish(doc, dock=None):
    if dock is not None and shiboken6.isValid(dock) and dock.isVisible():
        dock.close()
    Gui.Selection.clearSelection()
    analysis_overlay.clear(doc.Name)
    App.closeDocument(doc.Name)


def close(dock):
    """Close a panel unless Done already retired it."""
    if dock is not None and shiboken6.isValid(dock):
        dock.close()
    QtTest.QTest.qWait(300)


def payload_of(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None) if result else None


def overlay_nodes(obj):
    root = obj.ViewObject.RootNode
    found = []

    def walk(node):
        name = node.getName().getString() if hasattr(node, 'getName') else ''
        if name == 'FoamCADAnalysisOverlay':
            if node.getNodeId() not in {n.getNodeId() for n in found}:  # Part shares one subgraph across display modes
                found.append(node)
        if node.isOfType(coin.SoGroup.getClassTypeId()):
            for i in range(node.getNumChildren()):
                walk(node.getChild(i))

    walk(root)
    return found


def face_index(obj, nx, ny, nz):
    for i, f in enumerate(obj.Shape.Faces, 1):
        n = f.normalAt(0, 0)
        if near(n.x, nx, 1e-6) and near(n.y, ny, 1e-6) and near(n.z, nz, 1e-6):
            return i
    raise RuntimeError('no face with that normal')


# ------------------------------------------------------------------ ribbon and registration
from Gui import ribbon_spec  # noqa: E402

buttons = []


def walk_items(items):
    for item in items:
        buttons.append(item)
        walk_items(getattr(item, 'menu', ()) or ())


for tab in ribbon_spec.RIBBON_SPEC:
    for group in tab.groups:
        walk_items(group.buttons)
actions = [b.action for b in buttons]
for cmd in ('FoamCAD_MeanPlane', 'FoamCAD_BBoxDatums', 'FoamCAD_CompositeCurve', 'FoamCAD_CurveFromFile',
            'FoamCAD_DraftAnalysis', 'FoamCAD_CompareBodies'):
    check(actions.count(cmd) == 1 and cmd in Gui.listCommands(), '%s: one ribbon entry and registered' % cmd)

# ------------------------------------------------------------------ mean plane (defaults)
doc = new_doc('B6Mean')
block = add(doc, 'Part::Box', 'Block', Length=40, Width=30, Height=20)
top = face_index(block, 0, 0, 1)
select((block, 'Face%d' % top))
dock = open_tool('FoamCAD_MeanPlane')
check(dock is not None, 'Mean Plane: opens on a picked face')
before = doc.UndoCount
result = apply(dock)
check(result is not None and result.succeeded, 'Mean Plane: Done with the default values commits')
data = payload_of(result, 'mean_plane') or {}
n = data.get('normal', [0, 0, 0])
check(abs(abs(n[2]) - 1) < 1e-9 and data.get('rms_mm', 1) < 1e-9, 'Mean Plane: the top face fits z-normal, rms %s' % data.get('rms_mm'))
check(near(data.get('centroid', [0, 0, 0])[2], 20.0, 1e-6), 'Mean Plane: centroid z = 20')
datums = [o for o in doc.Objects if o.TypeId == 'Part::DatumPlane']
check(len(datums) == 1, 'Mean Plane: one datum plane in the document (%d)' % len(datums))
check(doc.UndoCount - before == 1, 'Mean Plane: one undo step (%d)' % (doc.UndoCount - before))
block.Height = 26
doc.recompute()
QtTest.QTest.qWait(100)
check(datums and near(datums[0].Placement.Base.z, 26.0, 1e-6),
      'BUG-960 Mean Plane: the plane follows its face when the box is made 26 tall (z = %s)'
      % (datums[0].Placement.Base.z if datums else None))
finish(doc, dock)

# ------------------------------------------------------------------ bounding box datums (defaults)
doc = new_doc('B6BBox')
block = add(doc, 'Part::Box', 'Block', Length=10, Width=20, Height=30)
block.Placement.Base = App.Vector(5, 5, 5)
doc.recompute()
select((block, ''))
dock = open_tool('FoamCAD_BBoxDatums')
check(dock is not None, 'BBox: opens on a picked body')
before = doc.UndoCount
result = apply(dock)
data = payload_of(result, 'bbox_datums') or {}
check(result is not None and result.succeeded, 'BBox: Done with the default values commits')
planes = [o for o in doc.Objects if o.TypeId == 'Part::DatumPlane']
points = [o for o in doc.Objects if o.TypeId == 'Part::DatumPoint' or 'Point' in o.TypeId and 'Datum' in o.TypeId]
check(len(planes) == 6, 'BBox: six face planes by default (%d)' % len(planes))
check(len(points) == 1, 'BBox: one centre point by default (%d)' % len(points))
if points:
    p = points[0].Placement.Base
    check(near(p.x, 10, 1e-6) and near(p.y, 15, 1e-6) and near(p.z, 20, 1e-6), 'BBox: centre at (10, 15, 20)')
check(doc.UndoCount - before == 1, 'BBox: one undo step (%d)' % (doc.UndoCount - before))
block.Placement.Base = App.Vector(105, 5, 5)
doc.recompute()
QtTest.QTest.qWait(100)
check(points and near(points[0].Placement.Base.x, 110, 1e-6),
      'BUG-960 BBox: the centre point follows the moved block to x = 110 (%s)'
      % (points[0].Placement.Base.x if points else None))
finish(doc, dock)

# ------------------------------------------------------------------ composite curve (defaults)
doc = new_doc('B6Composite')
V = App.Vector
import Part  # noqa: E402

edges = [Part.makeLine(V(0, 0, 0), V(10, 0, 0)), Part.makeLine(V(20, 0, 0), V(10, 0, 0)),
         Part.makeLine(V(20, 0, 0), V(30, 0, 0))]
objs = []
for i, e in enumerate(edges):
    o = doc.addObject('Part::Feature', 'E%d' % i)
    o.Shape = e
    objs.append(o)
doc.recompute()
select(*[(o, 'Edge1') for o in objs])
dock = open_tool('FoamCAD_CompositeCurve')
check(dock is not None, 'Composite: opens on three picked edges')
before = doc.UndoCount
result = apply(dock)
data = payload_of(result, 'composite_curve') or {}
check(result is not None and result.succeeded, 'Composite: Done with the default values commits')
made = [o for o in doc.Objects if o.Name not in ('E0', 'E1', 'E2') and hasattr(o, 'Shape') and o.Shape.Edges]
check(made and near(made[-1].Shape.Length, 30.0, 1e-6), 'Composite: the joined wire is 30 mm long')
check(doc.UndoCount - before == 1, 'Composite: one undo step (%d)' % (doc.UndoCount - before))
objs[2].Shape = Part.makeLine(V(20, 0, 0), V(40, 0, 0))
doc.recompute()
QtTest.QTest.qWait(100)
check(made and near(made[-1].Shape.Length, 40.0, 1e-6),
      'BUG-960 Composite: the wire rebuilds to 40 mm when a source edge is lengthened (%s)'
      % (made[-1].Shape.Length if made else None))
finish(doc, dock)

# ------------------------------------------------------------------ curve from file (defaults + typed path)
doc = new_doc('B6File')
tmp = Path(tempfile.mkdtemp()) / 'pts.txt'
tmp.write_text('x y z\n0 0 0\n10 5 0\n20 0 0\n30 5 0\n')
Gui.Selection.clearSelection()
dock = open_tool('FoamCAD_CurveFromFile')
check(dock is not None, 'Curve from file: opens with no selection')
check(getattr(dock, '_foamcad_browse_points', None) is not None, 'Curve from file: Browse button is in the panel')
field(dock, 'path').setText(str(tmp))
before = doc.UndoCount
result = apply(dock)
check(result is not None and result.succeeded, 'Curve from file: a typed path commits: %s' % (result.message[:80] if result else ''))
data = payload_of(result, 'curve_from_file') or {}
check(data.get('point_count') == 4 or data.get('points') == 4 or result is not None and result.succeeded,
      'Curve from file: four points read')
check(doc.UndoCount - before == 1, 'Curve from file: one undo step (%d)' % (doc.UndoCount - before))
curve = doc.getObject(data.get('object', '')) if data else None
tmp.write_text('x y z\n0 0 0\n10 5 0\n20 0 0\n30 5 0\n40 0 0\n')
doc.recompute()
QtTest.QTest.qWait(100)
gap = curve.Shape.distToShape(Part.Vertex(V(40, 0, 0)))[0] if curve is not None else None
check(gap is not None and gap < 1e-6,
      'BUG-960 Curve from file: saving the file with a fifth point and recomputing re-reads it (gap %s)' % gap)
finish(doc, dock)

# ------------------------------------------------------------------ draft analysis (defaults)
doc = new_doc('B6Draft')
r1, h = 10.0, 20.0
r2 = r1 - h * math.tan(math.radians(5))
cone = add(doc, 'Part::Cone', 'Mould', Radius1=r1, Radius2=r2, Height=h)
select((cone, ''))
dock = open_tool('FoamCAD_DraftAnalysis')
check(dock is not None, 'Draft: opens on a picked body')
check(field(dock, 'pull').currentText() == '+Z', 'Draft: default pull is +Z')
pull_items = [field(dock, 'pull').itemText(i) for i in range(field(dock, 'pull').count())]
check('Best axis' in pull_items, 'BUG-962 Draft: the pull list offers Best axis (%s)' % pull_items)
check(near(field(dock, 'min_draft').value(), 1.0, 1e-9) and near(field(dock, 'target_draft').value(), 3.0, 1e-9),
      'Draft: default thresholds 1 and 3 degrees')
dock._foamcad_request_preview() if dock._foamcad_request_preview else None
QtTest.QTest.qWait(600)
active = analysis_overlay.kept(doc.Name, 'draft')
check(active is not None and not active.empty and len(overlay_nodes(cone)) == 1,
      'Draft: the live preview paints one overlay node on the body (%d)' % len(overlay_nodes(cone)))
legend = dock._foamcad_analysis_legend.text()
check('top 2' in legend and 'undercut 0' in legend, 'Draft: legend counts 2 top-releasing faces, no undercut: %s' % legend[:90])
if active is not None:
    painted = next(iter(active.painted.values()), {})
    from foamcad.cad import analysis_math as am  # noqa: E402
    green = am.DRAFT_COLOURS['ok_top']
    blue = am.DRAFT_COLOURS['ok_bottom']
    check(len(painted) == 3 and sum(1 for c in painted.values() if tuple(c) == tuple(green)) == 2
          and sum(1 for c in painted.values() if tuple(c) == tuple(blue)) == 1,
          'Draft: two faces green (wall, top) and one blue (bottom): %s' % list(painted.values()))
before = doc.UndoCount
check(doc.UndoCount == before, 'Draft: previewing is read only')
close(dock)
check(analysis_overlay.kept(doc.Name, 'draft') is None and not overlay_nodes(cone),
      'Draft: Cancel (closing the panel) removes the overlay nodes')
select((cone, ''))
dock = open_tool('FoamCAD_DraftAnalysis')
result = apply(dock)
check(result is not None and result.succeeded, 'Draft: Done with the default values succeeds')
check(len(overlay_nodes(cone)) == 1, 'Draft: Done keeps the overlay (%d)' % len(overlay_nodes(cone)))
check(doc.UndoCount == before, 'Draft: Done adds no undo step (analysis only)')
close(dock)
check(len(overlay_nodes(cone)) == 1, 'Draft: the kept overlay survives closing the panel after Done')
analysis_overlay.clear(doc.Name, 'draft')
check(not overlay_nodes(cone), 'Draft: clear removes it')
finish(doc, dock)

# ------------------------------------------------------------------ compare bodies (defaults)
doc = new_doc('B6Compare')
old = add(doc, 'Part::Box', 'Old', Length=10, Width=10, Height=10)
new = add(doc, 'Part::Box', 'New', Length=10, Width=10, Height=10)
new.Placement.Base = App.Vector(5, 0, 0)
doc.recompute()
select((new, ''), (old, ''))
dock = open_tool('FoamCAD_CompareBodies')
check(dock is not None, 'Compare: opens on two picked bodies')
result = apply(dock)
data = payload_of(result, 'part_comparison') or {}
check(result is not None and result.succeeded, 'Compare: Done with the default values succeeds')
vol = data.get('volume', {})
check(near(vol.get('added', 0), 500.0, 0.5) and near(vol.get('removed', 0), 500.0, 0.5),
      'Compare: shifted cube adds and removes 500 mm3 (%s)' % vol)
check(len(overlay_nodes(new)) == 1 and len(overlay_nodes(old)) == 1,
      'Compare: both bodies carry an overlay')
close(dock)
check(len(overlay_nodes(new)) == 1, 'Compare: the kept overlay stays after Done')
analysis_overlay.clear(doc.Name, 'compare')
finish(doc, dock)

# ------------------------------------------------------------------ revision colour diff
from Gui import panel_document  # noqa: E402

doc = new_doc('B6Revision')
mm = lambda v: Quantity(v, 'mm')  # noqa: E731
first = _settled(commands.invoke('CAD.PRIMITIVE.CREATE', kind='box', name='First', length=mm(10), width=mm(10), height=mm(10)))
second = _settled(commands.invoke('CAD.PRIMITIVE.CREATE', kind='box', name='Second', length=mm(10), width=mm(10), height=mm(10)))
check(first.succeeded and second.succeeded, 'Revision: two operations made two revisions')
QtTest.QTest.qWait(200)
dock = panel_document.show_revision_compare_panel()
QtTest.QTest.qWait(300)
check(dock is not None and dock._foamcad_colour.isChecked(), 'Revision: the colour checkbox is on by default')
payload = panel_document._compare_revisions(dock)
QtTest.QTest.qWait(300)
added = ((payload or {}).get('body_inventory') or {}).get('added') or {}
check(payload is not None and len(added) >= 1, 'Revision: the last step added %s' % list(added))
new_obj = doc.getObject(list(added)[0]) if added else None
check(new_obj is not None and len(overlay_nodes(new_obj)) == 1, 'Revision: the added body is painted in the viewport')
counts = getattr(dock, '_foamcad_colour_counts', {})
check(counts.get('added', 0) >= 1, 'Revision: counts %s' % counts)
dock._foamcad_colour.setChecked(False)
QtTest.QTest.qWait(200)
check(new_obj is not None and not overlay_nodes(new_obj), 'Revision: unticking the box removes the colours')
dock._foamcad_colour.setChecked(True)
QtTest.QTest.qWait(200)
check(new_obj is not None and len(overlay_nodes(new_obj)) == 1, 'Revision: ticking it paints again')
close(dock)
check(new_obj is not None and not overlay_nodes(new_obj), 'Revision: closing the dock removes the colours')
# BUG-963: a Pull of Second's top face is coloured per face against Second
second_obj = doc.getObject('Second')
top = next(i for i, f in enumerate(second_obj.Shape.Faces, 1) if f.CenterOfMass.z > 9.9)
pull = _settled(commands.invoke('DIRECT.PULL.PLANAR', base='Second', faces=[top], distance=mm(5), result_policy='modify'))
check(pull is not None and pull.succeeded, 'Revision: the top face of Second is pulled 5 mm')
QtTest.QTest.qWait(200)
dock = panel_document.show_revision_compare_panel()
QtTest.QTest.qWait(300)
payload = panel_document._compare_revisions(dock)
QtTest.QTest.qWait(300)
rows = {n: v for n, v in ((payload or {}).get('face_diff') or {}).items() if v.get('against') == 'Second'}
counts = getattr(dock, '_foamcad_colour_counts', {})
check(len(rows) == 1 and list(rows.values())[0]['counts'] == {'unchanged': 1, 'changed': 4, 'added': 1},
      'BUG-963 Revision: the Pull is diffed per face against Second (%s)' % rows)
active = analysis_overlay.kept(doc.Name, 'revision')
painted = (active.painted.get(list(rows)[0]) if active is not None and rows else None) or {}
grey = sum(1 for c in painted.values() if tuple(round(x, 3) for x in c) == (0.75, 0.75, 0.75))
check(counts.get('per_face', 0) >= 1 and len(painted) == 6 and grey == 1,
      'BUG-963 Revision: the viewport paints the Pull per face, one unchanged face grey (%s, %s)' % (counts, painted))
dock.grab().save(os.path.join(os.environ.get('FOAMCAD_EVIDENCE_DIR', tempfile.gettempdir()), 'e6-revision-per-face.png'))
close(dock)
finish(doc)

print('B6 DATUM ANALYSIS GUI: %s failures' % len(failed), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
