# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live Qt: BUG-2498 feature relations from the ribbon (Design > Create > Relation, List, Delete).

Each tool is opened from its command on a real selection: the panel shows only the kind's fields, Done commits
one undo step, the dependent follows its master after an edit, List reports the relation holding, Delete frees
the input. Run with FOAMCAD_DISABLE_RECOVERY_PROMPT=1 through Distribution/gui_evidence.py.
"""
from job_wait import resolve  # noqa: E402

import FoamApp as App
import FoamGui as Gui
import Part
import shiboken6
from PySide6 import QtTest

from Gui import options_host, ribbon_spec

failed = []
V = App.Vector


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def near(a, b, tol=1e-6):
    return abs(a - b) <= tol


def open_tool(command, *objs):
    Gui.Selection.clearSelection()
    for obj in objs:
        Gui.Selection.addSelection(obj.Document.Name, obj.Name, '')
    Gui.runCommand(command)
    QtTest.QTest.qWait(300)
    return options_host._find()


def field(dock, name):
    return dock._foamcad_fields[name][0]


def apply(dock):
    result = resolve(dock._foamcad_apply())
    QtTest.QTest.qWait(300)
    return result


def close(dock):
    if dock is not None and shiboken6.isValid(dock):
        dock.close()
    QtTest.QTest.qWait(200)


def revolve(doc, name, x0, base):
    profile = doc.addObject('Part::Feature', name + 'Profile')
    pts = [V(x0, 0, 0), V(x0 + 10, 0, 0), V(x0 + 10, 0, 10), V(x0, 0, 10), V(x0, 0, 0)]
    profile.Shape = Part.Face(Part.makePolygon(pts))
    obj = doc.addObject('Part::Revolution', name)
    obj.Source, obj.Axis, obj.Base, obj.Angle, obj.Solid = profile, V(0, 0, 1), V(*base), 360.0, True
    return obj


def axis_through(obj, x, y):
    centres = [e.Curve.Center for e in obj.Shape.Edges if type(e.Curve).__name__ == 'Circle']
    return bool(centres) and all(near(c.x, x) and near(c.y, y) for c in centres)


# ------------------------------------------------------------------ ribbon entries
buttons = []


def walk(items):
    for item in items:
        buttons.append(item)
        walk(getattr(item, 'menu', ()) or ())


for tab in ribbon_spec.RIBBON_SPEC:
    for group in tab.groups:
        walk(group.buttons)
actions = [b.action for b in buttons]
for cmd in ('FoamCAD_FeatureRelation', 'FoamCAD_FeatureRelationList', 'FoamCAD_FeatureRelationDelete'):
    check(actions.count(cmd) == 1 and cmd in Gui.listCommands(), '%s: one ribbon entry and registered' % cmd)

# ------------------------------------------------------------------ concentric from two picks
doc = App.newDocument('RelGui')
Gui.activeDocument().activeView().viewAxonometric()
rev_a = revolve(doc, 'RevA', 20, (0, 0, 0))
rev_b = revolve(doc, 'RevB', 40, (3, 4, 0))
doc.recompute()
dock = open_tool('FoamCAD_FeatureRelation', rev_a, rev_b)
check(dock is not None, 'Relation: opens on two picked features')
check(not field(dock, 'sizes').isVisible() and not field(dock, 'plane').isVisible(),
      'Relation: concentric shows no sizes / plane fields')
field(dock, 'kind').setCurrentText('symmetric')
QtTest.QTest.qWait(200)
check(field(dock, 'plane').isVisible() and not field(dock, 'sizes').isVisible(), 'Relation: symmetric shows Plane only')
field(dock, 'kind').setCurrentText('concentric')
field(dock, 'name').setText('Coaxial')
QtTest.QTest.qWait(200)
before = doc.UndoCount
result = apply(dock)
check(result is not None and result.succeeded, 'Relation: Done commits (%s)' % getattr(result, 'message', None))
check(doc.UndoCount - before == 1, 'Relation: one undo step (%d)' % (doc.UndoCount - before))
check(axis_through(rev_b, 0, 0), 'Relation: RevB is put on RevA\'s axis')
close(dock)
rev_a.Base = V(2, 1, 0)
doc.recompute()
check(axis_through(rev_b, 2, 1), 'Relation: RevB follows RevA moved to (2, 1)')
record = next((o for o in doc.Objects if 'RelationKind' in o.PropertiesList), None)
check(record is not None and record.RelationKind == 'concentric', 'Relation: the record is in the tree')

# ------------------------------------------------------------------ list
dock = open_tool('FoamCAD_FeatureRelationList')
result = apply(dock) if dock is not None else None
rows = next((a.payload for a in result.artifacts if a.kind == 'feature_relations'), {}) if result else {}
check(any(r['relation'] == 'Coaxial' and r['holds'] for r in rows.get('relations', [])),
      'List: Coaxial is listed and holds (%s)' % rows)
close(dock)

# ------------------------------------------------------------------ delete
dock = open_tool('FoamCAD_FeatureRelationDelete', record) if record is not None else None
result = apply(dock) if dock is not None else None
check(result is not None and result.succeeded and doc.getObject('Coaxial') is None,
      'Delete: the relation is removed (%s)' % getattr(result, 'message', None))
check(not [p for p, _ in (rev_b.ExpressionEngine or ())], 'Delete: RevB has no expressions left')
close(dock)
rev_a.Base = V(9, 9, 0)
doc.recompute()
check(axis_through(rev_b, 2, 1), 'Delete: RevB stays where it was when RevA moves again')
Gui.Selection.clearSelection()
App.closeDocument(doc.Name)

print('FEATURE RELATION GUI: %s failures' % len(failed), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
