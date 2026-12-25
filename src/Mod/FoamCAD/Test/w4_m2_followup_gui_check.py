"""PLAN-015 remaining M2: Pad merge target, invalid target explanation, DXF guidance.

Fixture geometry is API setup. Ribbon, fields and Done use real QTest input;
selection is supplied by the selection API. The deployed Gui module path is
printed so the pre-fix run does not accidentally exercise edited source.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import os
from pathlib import Path
import sys
import traceback
import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtTest, QtWidgets
sys.path.insert(0, str(Path(App.getHomePath()) / 'Mod/FoamCAD/Test'))
import w4_n9_22_lib as L
from Gui import commands, solid_options
from foamcad.facade import Quantity

print('M2 deployed panel:', solid_options.__file__, flush=True)
passed = failed = 0
docs = []
def check(label, condition, detail=''):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print('[%s] %s -- %s' % ('PASS' if condition else 'FAIL', label, detail), flush=True)

def rectangle(doc, name, x, y, z=0):
    sk = doc.addObject('Sketcher::SketchObject', name)
    p = [App.Vector(0,0,0), App.Vector(x,0,0), App.Vector(x,y,0), App.Vector(0,y,0)]
    sk.addGeometry([Part.LineSegment(p[i], p[(i+1)%4]) for i in range(4)], False)
    sk.Placement.Base = App.Vector(0,0,z)
    doc.recompute()
    return sk

def bodies(doc):
    return [o for o in doc.Objects if o.TypeId == 'PartDesign::Body']

def one_pad(free, merge, invalid_first=False):
    doc = App.newDocument('M2Pad')
    docs.append(doc.Name)
    doc.UndoMode = 1
    plate_sk = rectangle(doc, 'PlateSk', 40, 40)
    result = _settled(commands.invoke('CAD.PAD', profile=plate_sk.Name, length=Quantity(20, 'mm'), name='Plate', body=True))
    check('Pad fixture commits 32000 cubic mm', result.succeeded and len(bodies(doc)) == 1
          and abs(bodies(doc)[0].Shape.Volume - 32000) < 1e-6)
    plate = bodies(doc)[0]
    profile = rectangle(doc, 'BossSk', 10, 10, 20) if free else plate_sk
    L.select(doc, *((plate.Name, profile.Name) if free else (profile.Name,)))
    dock = L.open_tool('FoamCAD_Pad')
    f = dock._foamcad_fields
    if invalid_first:
        before = doc.UndoCount
        L.pick_combo(f['end_condition'][0], 'Up To Vertex')
        L.wait(600)
        message = L.status_text().lower()
        check('missing Up To Vertex explains the target and next action', 'vertex' in message and 'pick' in message
              and 'no active document' not in message, message)
        can_commit = bool(dock._foamcad_can_commit())
        # The shared host keeps Done clickable so it can explain a refusal.
        # Test its normative guard and a real Done click, not button styling.
        L.click_done(dock)
        L.wait(300)
        check('invalid Up To Vertex cannot commit or mutate', not can_commit
              and doc.UndoCount == before and abs(plate.Shape.Volume - 32000) < 1e-6,
              dict(can_commit=can_commit, undo_before=before, undo_after=doc.UndoCount,
                   volume=plate.Shape.Volume, status=L.status_text()))
        L.pick_combo(f['end_condition'][0], 'Dimension')
    L.type_number(f['length'][0], 5 if free else 30)
    L.tick(f['merge'][0], merge)
    L.wait(500)
    before = doc.UndoCount
    refuse = not free and not merge
    if not refuse:
        check('valid Pad enables Done', L.wait_for(lambda: dock._foamcad_apply_button.isEnabled(), 5))
    L.click_done(dock)
    L.wait(700)
    current = bodies(doc)
    volume = sum(o.Shape.Volume for o in current)
    label = 'free=%s merge=%s' % (free, merge)
    if refuse:
        message = L.status_text().lower()
        check(label + ': contained profile refuses a separate body', len(current) == 1 and abs(volume-32000) < 1e-6
              and doc.UndoCount == before and ('body' in message or 'merge' in message), message)
    else:
        wanted = 32500 if free else 48000
        check(label + ': exact body count and closed-form volume', len(current) == (1 if merge else 2)
              and abs(volume-wanted) < 1e-6, (len(current), volume))
        check(label + ': exactly one model undo', doc.UndoCount == before + 1, doc.UndoCount-before)
    L.close_tool()
    App.closeDocument(doc.Name)

try:
    for free, merge, invalid in ((True, True, True), (True, False, False), (False, True, False), (False, False, False)):
        try:
            one_pad(free, merge, invalid)
        except Exception:
            traceback.print_exc()
            check('Pad case completed', False, (free, merge))
            L.close_tool()
    doc = App.newDocument('M2DxfGuide')
    docs.append(doc.Name)
    obj = doc.addObject('Part::Feature', 'Box')
    obj.Shape = Part.makeBox(2,3,4)
    doc.recompute()
    Gui.Selection.clearSelection()
    L.wait(300)
    before = doc.UndoCount
    names_before = sorted(o.Name for o in doc.Objects)
    # Export DXF is a New Sketch split-menu entry, not a top-level tool button.
    button = L.ribbon_button('FoamCAD_CreateSketch')
    menu = button.menu()
    action = next((a for a in menu.actions()
                   if a.objectName() == 'FoamCADRibbonMenu_FoamCAD_ExportDxf'), None) if menu else None
    picked = {}
    def choose_export():
        try:
            picked['menu_visible'] = menu is not None and menu.isVisible()
            picked['entry_enabled'] = action is not None and action.isEnabled()
            if picked['menu_visible'] and picked['entry_enabled']:
                rect = menu.actionGeometry(action)
                picked['rect'] = (rect.x(), rect.y(), rect.width(), rect.height())
                QtTest.QTest.mouseClick(menu, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, rect.center())
                picked['clicked'] = True
            elif menu is not None:
                menu.close()  # contain the old disabled baseline; never bypass it
        except Exception as exc:
            picked['error'] = str(exc)
            if menu is not None:
                menu.close()
    if menu is not None:
        option = QtWidgets.QStyleOptionToolButton()
        option.initFrom(button)
        option.rect = button.rect()
        option.features = (QtWidgets.QStyleOptionToolButton.MenuButtonPopup
                           | QtWidgets.QStyleOptionToolButton.HasMenu)
        arrow = button.style().subControlRect(QtWidgets.QStyle.CC_ToolButton, option,
                                               QtWidgets.QStyle.SC_ToolButtonMenu, button)
        for _attempt in range(5):  # another program's window coming to the front closes a menu: open it again
            QtCore.QTimer.singleShot(150, choose_export)
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, arrow.center())
            L.wait(400)
            if picked.get('menu_visible'):
                break
            print('NOTE the menu was not open 150 ms after the click; application state %s'
                  % QtWidgets.QApplication.applicationState(), flush=True)
            L.wait(1000)
    # BUG-2845 (PLAN-024 wave 6): without a sketch the entry is off, and the reason a click only refused with before is
    # its tooltip
    check('Export DXF is in the open menu, off without a sketch', bool(
        picked.get('menu_visible')) and picked.get('entry_enabled') is False, picked)
    reason = action.toolTip().lower() if action is not None else ''
    check('Export DXF explains selecting a sketch', 'select a sketch' in reason, reason)
    check('DXF guidance does not mutate the model', doc.UndoCount == before and sorted(o.Name for o in doc.Objects) == names_before
          and abs(obj.Shape.Volume-24) < 1e-8)
finally:
    L.close_tool()
    for name in docs:
        if name in App.listDocuments():
            App.closeDocument(name)
print('M2 followup: %d pass / %d fail' % (passed, failed), flush=True)
if failed:
    raise RuntimeError('M2 followup assertions failed')
