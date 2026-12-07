# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2495 live check: Surface > Move / Rotate on a body inside a moved, turned App::Part acts in world axes.

Run with ``Distribution/gui_evidence.py --script Test/g2_transform_turned_part_gui_check.py --timeout 300``.

The App::Part ``Asm`` sits at (100, 50, 20), turned 35 deg about (1, 1, 0) (as in ``body_in_part_check``); a 10 mm
box ``A`` sits inside it at (20, 0, 0). Through the options form (FoamCAD_SurfaceTransform, Copy ticked):

- Move X 10: the copy's world bound box is A's shifted 10 mm along world X, in one undo step;
- Rotate 30 deg about +Z: the copy is A turned 30 deg about the world Z axis through A's centre, in one undo step.
"""
import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

V = App.Vector
failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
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
    widget = getattr(widget, '_foamcad_combo', widget)  # a direction field: its axis combo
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


def world_box(obj):
    shape = obj.Shape.copy()
    shape.Placement = obj.getGlobalPlacement()
    box = shape.BoundBox
    return (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)


def same(a, b, tol=1e-6):
    return a is not None and b is not None and max(abs(x - y) for x, y in zip(a, b)) < tol


def text(box):
    return "(%s)" % ", ".join("%.4f" % c for c in box) if box else None


def run():
    doc = App.newDocument('G2Transform')
    window = Gui.getMainWindow()
    asm = doc.addObject('App::Part', 'Asm')
    asm.Placement = App.Placement(V(100, 50, 20), App.Rotation(V(1, 1, 0), 35))
    box = doc.addObject('Part::Box', 'A')
    box.Length = box.Width = box.Height = 10
    box.Placement = App.Placement(V(20, 0, 0), App.Rotation())
    asm.addObject(box)
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    from Gui.history_observer import install
    install().reconcile(doc, 'BUG-2495 fixture')
    settle(200)
    before = world_box(box)

    def open_tool():
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, 'Asm', 'A.')
        settle()
        Gui.runCommand('FoamCAD_SurfaceTransform', 0)
        settle(300)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None

    def apply_and_wait(dock, names, undo):
        dock._foamcad_apply_button.click()
        for _ in range(200):  # a routed commit arrives as a queued callback
            settle(50)
            if doc.UndoCount > undo and any(o.Name not in names for o in doc.Objects):
                break
        settle(200)
        return [o for o in doc.Objects if o.Name not in names and hasattr(o, 'Shape')]

    def status_of(dock):
        """The panel's status, or 'closed' (the panel may close itself and be deleted on Apply)."""
        try:
            return dock._foamcad_status.text() if dock.isVisible() else 'closed'
        except RuntimeError:
            return 'closed'

    def close(dock):
        try:
            if dock.isVisible():
                dock._foamcad_close()
                settle(150)
        except RuntimeError:
            pass

    try:
        doc.clearUndos()
        # Move X 10, copy
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock = open_tool()
        if check(dock is not None, 'Move / Rotate / Scale opens on Asm/A'):
            set_field(dock, 'mode', 'Move')
            set_field(dock, 'copy', True)
            set_field(dock, 'dx', 10.0, 'mm')
            made = apply_and_wait(dock, names, undo)
            got = world_box(made[0]) if len(made) == 1 else None
            want = (before[0] + 10, before[1], before[2], before[3] + 10, before[4], before[5])
            check(same(got, want) and doc.UndoCount == undo + 1,
                  'BUG-2495 Move X 10 in a turned Part: the copy sits 10 mm along world X (got %s, want %s, '
                  'undo +%d, status %r)' % (text(got), text(want), doc.UndoCount - undo,
                                            status_of(dock)))
            close(dock)

        # Rotate 30 deg about +Z, copy
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock = open_tool()
        if check(dock is not None, 'Move / Rotate / Scale opens again on Asm/A'):
            set_field(dock, 'mode', 'Rotate')
            set_field(dock, 'copy', True)
            set_field(dock, 'angle', 30.0, 'deg')
            set_field(dock, 'axis', '+Z')
            made = apply_and_wait(dock, names, undo)
            got = world_box(made[0]) if len(made) == 1 else None
            world = box.Shape.copy()
            world.Placement = box.getGlobalPlacement()
            world.rotate(world.BoundBox.Center, V(0, 0, 1), 30)
            w = world.BoundBox
            want = (w.XMin, w.YMin, w.ZMin, w.XMax, w.YMax, w.ZMax)
            check(same(got, want) and doc.UndoCount == undo + 1,
                  'BUG-2495 Rotate 30 deg about +Z in a turned Part: the copy is A turned about world Z (got %s, '
                  'want %s, undo +%d, status %r)' % (text(got), text(want), doc.UndoCount - undo,
                                                     status_of(dock)))
            close(dock)
    finally:
        App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    import traceback
    traceback.print_exc()
    check(False, 'check raised %s' % exc)
print('G2 TRANSFORM TURNED PART GUI: %s' % ('FAIL (%d)' % len(failed) if failed else 'PASS'), flush=True)
