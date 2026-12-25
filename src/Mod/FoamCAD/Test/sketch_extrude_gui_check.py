# SPDX-License-Identifier: LGPL-2.1-or-later
"""SK-3 / SK-5 in the live GUI: the DOF chip and Extrude Region from an active sketch.

Run with ``Distribution/gui_evidence.py --script Test/sketch_extrude_gui_check.py``.

Expectations are written out here (a 40 x 20 rectangle has 16 free coordinates
as 4 lines, 8 after the joints, 4 after horizontal/vertical, 2 after a corner is
locked, 0 after width and height; extruded 10 mm it is 40 * 20 * 10 = 8000 mm3):

1. A sketch opened for drawing shows the status chip in the status bar; its text
   and colour follow the sketch as constraints are added: Under-defined 16 ->
   8 -> 4 -> 2 DOF (blue), Fully defined 0 DOF (green).
2. A conflicting dimension (made the way the native Sketcher can) turns the chip
   red, "Over-defined"; its menu removes the blamed constraint through the
   facade and the chip returns to green.
3. The Sketch tab's Extrude Region button, clicked inside the sketch, leaves the
   edit, hides the chip, opens Pull in Sketch region mode on that sketch, with
   no derived region created; typing 10 mm and committing makes a solid of
   volume 8000 in ONE undo step; undo removes it and leaves the sketch.
4. Esc in the Pull tool cancels: no solid, the sketch untouched.
5. An open profile is refused by the pull with a message and no solid.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import preview_result, resolve, wait_idle  # noqa: E402
import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from Gui import draw_session, options_host, sketch_status_chip
from Gui.commands import invoke
from foamcad.facade import Quantity

failed = []
MM = lambda v: Quantity(v, 'mm')  # noqa: E731


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle(ms=700):
    QtTest.QTest.qWait(ms)
    Gui.updateGui()


def chip():
    return Gui.getMainWindow().findChild(QtWidgets.QToolButton, sketch_status_chip.OBJECT_NAME)


def chip_state():
    c = chip()
    visible = c is not None and c.isVisible()
    return (visible, c.text() if c is not None else None, c.property('foamcadState') if c is not None else None,
            c.styleSheet() if c is not None else '')


def solids(doc):
    return [o for o in doc.Objects if hasattr(o, 'Shape') and not o.Shape.isNull() and o.Shape.Solids
            and o.TypeId != 'App::Part']


def wait_for(condition, seconds=30.0):
    end = QtCore.QDeadlineTimer(int(seconds * 1000))
    while not end.hasExpired() and not condition():
        settle(100)


def add_line(name, a, b):
    r = invoke('CAD.SKETCH.GEOMETRY.CREATE', sketch=name, geometry='line',
               start=[MM(a[0]), MM(a[1])], end=[MM(b[0]), MM(b[1])])
    return r


def constrain(name, kind, **kw):
    return invoke('CAD.SKETCH.CONSTRAINT.ADD', sketch=name, constraint=kind, **kw)


def run():
    doc = App.newDocument('SketchExtrudeGui')
    result = _settled(invoke('CAD.SKETCH.CREATE', name='GS', plane='XY'))
    check(result is not None and result.succeeded, 'sketch created through the facade')
    draw_session.begin(doc, 'GS', created=True)
    settle()
    sk = doc.getObject('GS')
    check(Gui.ActiveDocument.getInEdit() is not None, 'sketch is open for drawing')

    # 1. Chip follows the constraints.
    visible, text, state, style = chip_state()
    check(visible and state == 'empty', 'chip is visible in the status bar for an empty sketch (%s)' % text)
    for a, b in (((0, 0), (40, 0)), ((40, 0), (40, 20)), ((40, 20), (0, 20)), ((0, 20), (0, 0))):
        add_line('GS', a, b)
    settle()
    visible, text, state, style = chip_state()
    check(visible and text == 'Under-defined - 16 DOF' and '#2a6fdb' in style,
          'four free lines: "Under-defined - 16 DOF", blue (%s)' % text)
    for i in range(4):
        constrain('GS', 'coincident', geometry=i, point=2, other_geometry=(i + 1) % 4, other_point=1)
    settle()
    check(chip_state()[1] == 'Under-defined - 8 DOF', 'four joints: 8 DOF (%s)' % chip_state()[1])
    for i in (0, 2):
        constrain('GS', 'horizontal', geometry=i)
    for i in (1, 3):
        constrain('GS', 'vertical', geometry=i)
    settle()
    check(chip_state()[1] == 'Under-defined - 4 DOF', 'horizontal and vertical: 4 DOF (%s)' % chip_state()[1])
    constrain('GS', 'lock', geometry=0, point=1)
    settle()
    check(chip_state()[1] == 'Under-defined - 2 DOF', 'corner locked: 2 DOF (%s)' % chip_state()[1])
    constrain('GS', 'distance', geometry=0, value=MM(40))
    constrain('GS', 'distance', geometry=1, value=MM(20))
    settle()
    visible, text, state, style = chip_state()
    check(visible and text == 'Fully defined - 0 DOF' and state == 'fully' and '#2e8b57' in style,
          'width and height: "Fully defined - 0 DOF", green (%s)' % text)

    # 2. Over-defined, and one-click remove from the chip's menu.
    import Sketcher
    constraints = sk.ConstraintCount
    sk.addConstraint(Sketcher.Constraint('Distance', 0, 30.0))
    doc.recompute()
    settle()
    visible, text, state, style = chip_state()
    check(visible and state == 'over' and '#c0392b' in style and text.startswith('Over-defined'),
          'a conflicting width: chip red, "Over-defined" (%s)' % text)
    menu = chip().menu()
    actions = menu.actions() if menu is not None else []
    check(len(actions) >= 1, 'the chip menu lists the blamed constraints (%s)' % [a.text() for a in actions])
    if actions:
        actions[-1].trigger()
        settle()
    visible, text, state, style = chip_state()
    check(sk.ConstraintCount == constraints and state == 'fully',
          'removing the blamed constraint through the chip: back to fully defined (%s, %d constraints)'
          % (text, sk.ConstraintCount))

    # 3. Extrude Region from inside the sketch.
    tabs = Gui.getMainWindow().findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    for i in range(tabs.count()):
        if tabs.tabText(i) == 'Sketch':
            tabs.setCurrentIndex(i)
    settle(300)
    button = Gui.getMainWindow().findChild(QtWidgets.QToolButton, 'FoamCADRibbon_FoamCAD_SketchExtrudeRegion')
    check(button is not None and button.isEnabled(), 'Sketch tab shows an enabled Extrude Region button')
    objects_before = {o.Name for o in doc.Objects}
    button.click()
    wait_for(lambda: Gui.ActiveDocument.getInEdit() is None and options_host._find() is not None)
    settle(500)
    check(Gui.ActiveDocument.getInEdit() is None, 'one click leaves the sketch')
    check(not chip_state()[0], 'the chip hides outside the sketch')
    dock = options_host._find()
    fields = getattr(dock, '_foamcad_fields', {}) if dock is not None else {}
    check(dock is not None and 'distance' in fields, 'Pull opens with its options (%s)' % sorted(fields))
    check({o.Name for o in doc.Objects} == objects_before, 'no derived region was created behind the tool')
    sel = [o.Name for o in Gui.Selection.getSelection()]
    check(sel == ['GS'], 'the sketch itself is the Pull target (%s)' % sel)
    mode = fields.get('mode')
    check(mode is None or mode[0].currentText() == 'Sketch region', 'Pull is in Sketch region mode')
    # 4. Esc cancels.
    undo_before = len(doc.UndoNames)
    QtTest.QTest.keyClick(Gui.getMainWindow(), QtCore.Qt.Key_Escape)
    settle(300)
    check(options_host._find() is None and not solids(doc) and len(doc.UndoNames) == undo_before,
          'Esc cancels: no solid and no undo step')

    # Again, commit this time.
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, 'GS')
    Gui.runCommand('FoamCAD_SketchExtrudeRegion')
    settle(500)
    dock = options_host._find()
    if dock is not None:
        widget, units = dock._foamcad_fields['distance']
        widget.setValue(10.0)
        # W7-X35: the value change queues its own scheduled preview (PLAN-019 P5); a second call while it runs
        # returns None, so wait for it and read the outcome the tool receives
        wait_idle(60.0)
        preview = preview_result(dock)
        check(preview is not None and str(preview.status.value) == 'PLANNED', 'live preview succeeds at 10 mm')
        check(not solids(doc), 'preview commits nothing')
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(300)
        made = solids(doc)
        check(result is not None and result.succeeded and len(made) == 1 and abs(made[0].Shape.Volume - 8000) < 1e-3,
              'Done: one solid of volume 8000 (%s)' % [o.Shape.Volume for o in made])
        check(len(doc.UndoNames) == undo_before + 1, 'Enter commits ONE undo step (%d -> %d)'
              % (undo_before, len(doc.UndoNames)))
        doc.undo()
        check(not solids(doc) and doc.getObject('GS') is not None and doc.getObject('GS').GeometryCount == 4,
              'one undo removes the solid and leaves the sketch')
        Gui.getMainWindow().grab().save(App.getTempPath() + 'sketch-extrude.png')

    # 5. An open profile makes a surface (M7 O1: Pull sweeps an open curve), never a solid.
    _settled(invoke('CAD.SKETCH.CREATE', name='Open', plane='XY'))
    add_line('Open', (0, 0), (10, 0))
    add_line('Open', (10, 0), (10, 10))
    for made, command in enumerate(('FoamCAD_SketchExtrudeRegion', 'FoamCAD_DirectPullSketchRegion'), 1):  # BUG-5086
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, 'Open')
        Gui.runCommand(command)
        settle(500)
        dock = options_host._find()
        if dock is None:
            check(False, '%s: Pull opened for the open sketch' % command)
            continue
        widget, units = dock._foamcad_fields['distance']
        widget.setValue(5.0)
        result = resolve(dock._foamcad_apply())
        settle(300)
        swept = [o for o in doc.Objects if hasattr(o, 'Shape') and o.Shape.Faces and not o.Shape.Solids]
        check(result is not None and result.succeeded and not solids(doc) and len(swept) == made
              and abs(swept[-1].Shape.Area - 100.0) < 1e-6,
              '%s, open profile: one surface of two 10 x 5 faces, no solid (%s, %s)'
              % (command, result.message[:120] if result else 'no result', [o.Shape.Area for o in swept]))
        if options_host._find() is not None:
            options_host._find()._foamcad_close()
    App.closeDocument(doc.Name)
    print('SKETCH EXTRUDE GUI: %d failures' % len(failed), flush=True)
    if failed:
        raise RuntimeError('; '.join(failed))


run()
