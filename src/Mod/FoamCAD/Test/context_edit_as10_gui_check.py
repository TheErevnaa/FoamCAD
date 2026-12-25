# SPDX-License-Identifier: LGPL-2.1-or-later
"""D3 / AS-10 live Qt: Update Selected, Break Link and the sketch-start path in an assembly whose
placement and links are NOT the identity.

The assembly is moved and turned, the host and siblings are rotated and offset. Two references are made
from faces of two siblings (manual mode); the siblings move; Update Selected on one row brings only that
row current; the copied plane lies on the sibling's moved face in world space; Break Link on the other row
keeps its geometry and forgets the sibling; the sketch box in the reference card starts a sketch attached
to the copy. Each button is one undo step.

Run with FOAMCAD_DISABLE_RECOVERY_PROMPT=1 (BUG-158).
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtTest, QtWidgets

from Gui import commands_context, context_edit as ctx  # noqa: F401
from Gui.commands import invoke

failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle(ms=250):
    QtTest.QTest.qWait(ms)


def undo_count(doc):
    return len(doc.UndoNames)


def part(doc, name, size):
    p = doc.addObject('App::Part', name)
    s = doc.addObject('Part::Feature', 'Shape' + name)
    s.Shape = Part.makeBox(*size)
    p.addObject(s)
    return p


def find(name):
    return Gui.getMainWindow().findChild(QtCore.QObject, name)


def rotation(axis, angle):
    return App.Rotation(App.Vector(*axis), angle)


def world(link, asm):
    return asm.Placement * link.Placement


doc = App.newDocument('CtxAs10')
doc.UndoMode = 1
Gui.activeDocument().activeView().viewAxonometric()
pa, pb, pc = part(doc, 'PartA', (10, 10, 10)), part(doc, 'PartB', (20, 20, 10)), part(doc, 'PartC', (12, 12, 8))
asm = doc.getObject(_settled(invoke('CAD.ASSEMBLY.CREATE', name='Assembly')).created[0].identifier)
links = {}
for key, src in (('LA', pa), ('LB', pb), ('LC', pc)):
    made = _settled(invoke('CAD.ASSEMBLY.INSERT', assembly=asm.Name, source=src.Name, name=key))
    links[key] = doc.getObject(made.created[0].identifier)
asm.Placement = App.Placement(App.Vector(100, 50, 20), rotation((0, 0, 1), 40))
links['LA'].Placement = App.Placement(App.Vector(5, 0, 0), rotation((0, 1, 0), 90))
links['LB'].Placement = App.Placement(App.Vector(50, 10, 0), rotation((1, 0, 0), 30))
links['LC'].Placement = App.Placement(App.Vector(-40, 30, 5), rotation((0, 0, 1), -20))
doc.recompute()
settle(400)
check(not asm.Placement.isIdentity() and not links['LA'].Placement.isIdentity(),
      'the assembly and the host occurrence have a non-identity placement')

Gui.Selection.clearSelection()
Gui.Selection.addSelection(doc.Name, links['LA'].Name)
Gui.runCommand('FoamCAD_ContextEdit', 0)
settle(400)
check(ctx.active() is not None and ctx.host_object() is links['LA'], 'Edit in Context enters the rotated host')
dock = find('FoamCADContextDock')
table = dock._foamcad_table


def pick_and_reference(key, sketch=False):
    shape = [o for o in {'LB': pb, 'LC': pc}[key].Group if o.TypeId == 'Part::Feature'][0]
    worked = None
    for cand in ('%s.%s.Face6.' % (key, shape.Name), '%s.%s.%s.Face6.' % (key, {'LB': pb, 'LC': pc}[key].Name, shape.Name),
                 '%s.%s.Face6' % (key, shape.Name)):
        Gui.Selection.clearSelection()
        try:
            Gui.Selection.addSelection(doc.Name, asm.Name, cand)
        except Exception:  # noqa: BLE001
            continue
        if Gui.Selection.getSelectionEx('', 0):
            worked = cand
            break
    check(worked is not None, 'face of %s picked in the moved assembly (%s)' % (key, worked))
    before = undo_count(doc)
    card = ctx.reference_card()
    settle(300)
    box = card.findChild(QtWidgets.QCheckBox, 'FoamCADContextSketch')
    box.setChecked(sketch)
    mode = card.findChild(QtWidgets.QComboBox, 'FoamCADContextMode')
    mode.setCurrentIndex(mode.findData('manual'))
    card.findChild(QtWidgets.QPushButton, 'FoamCADCardOk').click()
    _idle()
    settle(500)
    return before


def plane_distance(row):
    """Distance in world space between the copy's centre and the sibling's current top face plane."""
    local = doc.getObject(row['local_object'])
    sib_link = links[row['sibling']] if row['sibling'] in links else doc.getObject(row['sibling'])
    face_owner = [o for o in sib_link.LinkedObject.Group if o.TypeId == 'Part::Feature'][0]
    face = face_owner.Shape.Faces[5]
    sib = world(sib_link, asm)
    p0 = sib.multVec(face.CenterOfMass)  # the face is in the sibling definition frame
    normal = sib.Rotation.multVec(face.normalAt(0, 0))
    host = world(links['LA'], asm)
    centre = local.Placement.Base  # a datum plane: its origin in the host definition frame
    return abs((host.multVec(centre) - p0).dot(normal))


before = pick_and_reference('LB')
check(undo_count(doc) == before + 1, 'reference 1 is one undo step in the moved assembly')
pick_and_reference('LC', sketch=True)
rows = ctx.CE.where_used_report(ctx._ctx(), doc, asm.Name)['references']
check(len(rows) == 2, 'the panel lists two references (%d)' % len(rows))
check(all(r['mode'] == 'manual' for r in rows), 'both are manual')
sketches = [o for o in doc.Objects if o.TypeId == 'Sketcher::SketchObject']
check(len(sketches) >= 1, 'the sketch box started a sketch attached to the copy (%d sketch)' % len(sketches))
if sketches:
    check(getattr(sketches[0], 'AttachmentSupport', None) or getattr(sketches[0], 'Support', None),
          'the sketch has an attachment support')

lb_row = next(r for r in rows if r['sibling'].startswith('LB'))
lc_row = next(r for r in rows if r['sibling'].startswith('LC'))
check(plane_distance(lb_row) < 1e-5, 'the copied plane lies on LB top face in world space (%.2e mm)' % plane_distance(lb_row))

# both siblings move; manual mode does not follow
links['LB'].Placement = App.Placement(App.Vector(60, 25, 3), rotation((0, 1, 0), 15))
links['LC'].Placement = App.Placement(App.Vector(-35, 35, 9), rotation((1, 0, 0), 10))
doc.recompute()
ctx.refresh()
settle(200)
states = {r['sibling']: r['state'] for r in ctx.CE.where_used_report(ctx._ctx(), doc, asm.Name)['references']}
check(len(states) >= 2 and all(s == 'stale' for s in states.values()), 'moved siblings read stale (%s)' % states)

# Update Selected updates only the selected row
names = [table.item(i, 0).text() for i in range(table.rowCount())]
check(len(names) == 2, 'the table has two rows')
target_row = next(i for i in range(table.rowCount()) if lb_row['link'] in table.item(i, 0).text()
                  or table.item(i, 0).text() == lb_row['link'])
table.selectRow(target_row)
settle(150)
before = undo_count(doc)
dock.findChild(QtWidgets.QPushButton, 'FoamCADContext_update_selected').click()
_idle()
settle(500)
after = {r['link']: r for r in ctx.CE.where_used_report(ctx._ctx(), doc, asm.Name)['references']}
check(after[lb_row['link']]['state'] == 'current', 'Update Selected brings the selected row current')
check(after[lc_row['link']]['state'] == 'stale', 'the other row stays stale')
check(undo_count(doc) == before + 1, 'Update Selected is one undo step (%d -> %d)' % (before, undo_count(doc)))
check(plane_distance(after[lb_row['link']]) < 1e-5,
      'after the update the copy lies on LB moved face in world space (%.2e mm)' % plane_distance(after[lb_row['link']]))

# Break Link on the other row
other_row = next(i for i in range(table.rowCount()) if lc_row['link'] in table.item(i, 0).text())
table.selectRow(other_row)
settle(150)
local_name = lc_row['local_object']
before = undo_count(doc)
dock.findChild(QtWidgets.QPushButton, 'FoamCADContext_break').click()
_idle()
settle(500)
rest = ctx.CE.where_used_report(ctx._ctx(), doc, asm.Name)['references']
check(all(r['link'] != lc_row['link'] for r in rest) and len(rest) == 1, 'Break Link removes the row (%d left)' % len(rest))
check(doc.getObject(local_name) is not None, 'Break Link keeps the geometry (%s)' % local_name)
check(undo_count(doc) == before + 1, 'Break Link is one undo step (%d -> %d)' % (before, undo_count(doc)))
doc.undo()
settle(300)
check(len(ctx.CE.where_used_report(ctx._ctx(), doc, asm.Name)['references']) == 2, 'undo restores the link')

if Gui.ActiveDocument is not None and Gui.ActiveDocument.getInEdit() is not None:
    Gui.ActiveDocument.resetEdit()  # leave the sketch the card started: Esc then belongs to the context
    settle(300)
win = Gui.getMainWindow()
win.setFocus()
QtTest.QTest.keyClick(win, QtCore.Qt.Key_Escape)
settle(500)
check(ctx.active() is None, 'Esc returns to the assembly')
App.closeDocument(doc.Name)
print('context_edit_as10_gui_check: %d failed' % len(failed), flush=True)
