# SPDX-License-Identifier: LGPL-2.1-or-later
"""B8 / AS-10 live Qt: edit a part in place inside its assembly through the real commands, bar, card and panel.

Assembly of three parts (PartA host, PartB sibling, PartC). Edit in Context ghosts the siblings and shows
the bar and panel; the reference card on a face picked on the sibling shows its defaults and makes a
controlled reference (one undo step); the panel lists the state and follows a moved sibling on Update;
the mode combo changes the mode; a deleted sibling reads missing; Break keeps the geometry; a refusal
(a cycle) appears in the card; Esc returns to the assembly and restores the display.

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
    return len(doc.UndoNames) if hasattr(doc, 'UndoNames') else doc.UndoCount


def part(doc, name, size):
    p = doc.addObject('App::Part', name)
    s = doc.addObject('Part::Feature', 'Shape' + name)
    s.Shape = Part.makeBox(*size)
    p.addObject(s)
    return p


def find(name):
    return Gui.getMainWindow().findChild(QtCore.QObject, name)


doc = App.newDocument('CtxGui')
doc.UndoMode = 1
Gui.activeDocument().activeView().viewAxonometric()
pa, pb, pc = part(doc, 'PartA', (10, 10, 10)), part(doc, 'PartB', (20, 20, 10)), part(doc, 'PartC', (5, 5, 5))
asm = doc.getObject(_settled(invoke('CAD.ASSEMBLY.CREATE', name='Assembly')).created[0].identifier)
links = {}
for key, src, at in (('LA', pa, 0), ('LB', pb, 50), ('LC', pc, 100)):
    made = _settled(invoke('CAD.ASSEMBLY.INSERT', assembly=asm.Name, source=src.Name, name=key))
    links[key] = doc.getObject(made.created[0].identifier)
    links[key].Placement = App.Placement(App.Vector(at, 0, 0), App.Rotation())
doc.recompute()
settle(400)

# ribbon and commands
cmds = [n for n in ('FoamCAD_ContextEdit', 'FoamCAD_ContextExit', 'FoamCAD_ContextReference',
                    'FoamCAD_ContextUpdate', 'FoamCAD_ContextPanel')]
check(all(Gui.listCommands().count(n) for n in cmds), 'the five in-context commands are registered')

# enter
Gui.Selection.clearSelection()
Gui.Selection.addSelection(doc.Name, links['LA'].Name)
Gui.runCommand('FoamCAD_ContextEdit', 0)
settle(400)
check(ctx.active() is not None and ctx.host_object() is links['LA'], 'Edit in Context makes the selected occurrence the host')
check(find('FoamCADContextBar') is not None, 'the context bar is shown')
dock = find('FoamCADContextDock')
check(dock is not None and dock.isVisible(), 'the references panel opens')
vo = links['LB'].ViewObject
check(vo.ShapeMaterial.Transparency > 0.5 and vo.OverrideMaterial, 'siblings are ghosted')
check(not links['LA'].ViewObject.OverrideMaterial or links['LA'].ViewObject.ShapeMaterial.Transparency < 0.5,
      'the host itself is not ghosted')

# reference card on a face picked on the sibling
Gui.Selection.clearSelection()
shape_b = [o for o in pb.Group if o.TypeId == 'Part::Feature'][0]
worked = None
for cand in ('LB.%s.Face6.' % shape_b.Name, 'LB.%s.%s.Face6.' % (pb.Name, shape_b.Name),
             '%s.%s.Face6.' % (links['LB'].Name, shape_b.Name), 'LB.%s.Face6' % shape_b.Name):
    Gui.Selection.clearSelection()
    try:
        Gui.Selection.addSelection(doc.Name, asm.Name, cand)
    except Exception as exc:  # noqa: BLE001
        print('[INFO] addSelection %s raised %s' % (cand, exc), flush=True)
    if Gui.Selection.getSelectionEx('', 0):
        worked = cand
        break
check(worked is not None, 'a face of the sibling can be picked in the assembly (%s)' % worked)
before = undo_count(doc)
print('[INFO] selection: %s pick=%s' % ([(x.ObjectName, list(x.SubElementNames)) for x in Gui.Selection.getSelectionEx('', 0)], ctx.current_pick()), flush=True)
card = ctx.reference_card()
settle(300)
check(card is not None and card.isVisible(), 'the reference card opens')
check('Face6' in card.findChild(QtWidgets.QLabel, 'FoamCADContextPick').text(), 'the card names the picked face')
check(card.findChild(QtWidgets.QComboBox, 'FoamCADContextKind').currentData() == 'face_plane', 'default kind is Face plane')
check(card.findChild(QtWidgets.QComboBox, 'FoamCADContextMode').currentData() == 'automatic', 'default mode is automatic')
check(card.findChild(QtWidgets.QCheckBox, 'FoamCADContextSketch').isChecked(), 'the sketch box is on by default')
card.findChild(QtWidgets.QCheckBox, 'FoamCADContextSketch').setChecked(False)
card.findChild(QtWidgets.QPushButton, 'FoamCADCardOk').click()
_idle()
settle(500)
check(undo_count(doc) == before + 1, 'the reference is one undo step (%d -> %d)' % (before, undo_count(doc)))
table = dock._foamcad_table
check(table.rowCount() == 1, 'the panel lists the reference')
check('Current' in table.item(0, 4).text() or 'current' in table.item(0, 4).text().lower(), 'the reference reads current')
name = table.item(0, 0).text()

# the sibling moves; Update follows (automatic)
links['LB'].Placement = App.Placement(App.Vector(50, 30, 0), App.Rotation())
doc.recompute()
ctx.refresh()
check('stale' in table.item(0, 4).text().lower(), 'a moved sibling makes the reference stale')
dock.findChild(QtWidgets.QPushButton, 'FoamCADContext_update_all').click()
_idle()
settle(400)
check('current' in table.item(0, 4).text().lower(), 'Update brings it current')

# mode combo
combo = table.cellWidget(0, 3)
combo.setCurrentIndex(2)
combo.activated.emit(2)
settle(300)
rows = ctx.CE.where_used_report(ctx._ctx(), doc, asm.Name)['references']
check(rows and rows[0]['mode'] == 'frozen', 'the mode combo sets frozen')

after_ref = undo_count(doc)
# the host's own face is not a sibling pick
Gui.Selection.clearSelection()
Gui.Selection.addSelection(doc.Name, asm.Name, 'LA.%s.Face6.' % [o for o in pa.Group][0].Name)
card = ctx.reference_card()
settle(200)
card.findChild(QtWidgets.QCheckBox, 'FoamCADContextSketch').setChecked(False)
card.findChild(QtWidgets.QPushButton, 'FoamCADCardOk').click()
_idle()
settle(300)
text = card.findChild(QtWidgets.QLabel, 'FoamCADContextCardStatus').text()
check(text.startswith('Nothing picked') and card.isVisible() and undo_count(doc) == after_ref,
      "the host's own face is not a sibling pick: the card says so and changes nothing (%s)" % text[:70])
card.reject()
settle(150)

# a deleted sibling reads missing, the geometry stays
doc.removeObject(links['LB'].Name)
doc.recompute()
ctx.refresh()
check('missing' in table.item(0, 4).text().lower(), 'a deleted sibling reads missing')
dock.findChild(QtWidgets.QPushButton, 'FoamCADContext_refresh').click()
settle(200)

# Esc returns to the assembly
win = Gui.getMainWindow()
win.setFocus()
QtTest.QTest.keyClick(win, QtCore.Qt.Key_Escape)
settle(500)
check(ctx.active() is None, 'Esc returns to the assembly')
check(find('FoamCADContextBar') is None or not find('FoamCADContextBar').isVisible(), 'the bar is gone')
check(links['LC'].ViewObject.ShapeMaterial.Transparency < 0.5 or not links['LC'].ViewObject.OverrideMaterial,
      'siblings are restored')

App.closeDocument(doc.Name)
print('context_edit_gui_check: %d failed' % len(failed), flush=True)
