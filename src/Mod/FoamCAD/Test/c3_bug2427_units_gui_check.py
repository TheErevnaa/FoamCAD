# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2427: Style Spline and Untrim take a length typed in cm as cm, through the options form.

Run with ``Distribution/gui_evidence.py --script Test/c3_bug2427_units_gui_check.py --timeout 600``.

In a throwaway document with a box and a pole spline, each value is typed with the field's unit set to cm:

- Style Spline End tangent: 1.2 cm makes the start handle 12 mm long, in one undo step;
- Style Spline Degree: a 0.01 cm tolerance reaches the payload as 0.1 mm; raising to degree 5 applies;
- Style Spline Match to edge: a 2 cm tension length reaches the payload as 20 mm, and the match applies;
- Untrim All on a planar box face, Reach beyond face 1 cm: the feature's Margin is 10 mm and the face
  grows 10 mm on every side.
"""
import FoamApp as App
import FoamGui as Gui
import Part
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
        units.setCurrentText(unit)  # the unit first: switching it converts the value shown
        settle(20)
    if isinstance(widget, QtWidgets.QComboBox):
        widget.setCurrentText(value)
    elif isinstance(widget, QtWidgets.QLineEdit):
        widget.setText(value)
        widget.textEdited.emit(value)
    else:
        widget.setValue(value)
    settle(20)


def run():
    from Gui import style_session as ss
    doc = App.newDocument('Bug2427Units')
    window = Gui.getMainWindow()
    settle()
    box = doc.addObject('Part::Feature', 'Box')
    box.Shape = Part.makeBox(40, 30, 20)
    arc = doc.addObject('Part::Feature', 'Arc')
    arc.Shape = Part.makeCircle(30, V(0, 130, 0), V(0, 0, 1), 270, 360)
    doc.recompute()
    # CAD.CURVE.STYLE edits only a spline made by CAD.CURVE.CREATE (a plain Part::Feature is refused)
    from Gui.commands import invoke
    from foamcad.facade import Quantity
    invoke('CAD.CURVE.CREATE', kind='spline', name='Curve', closed=False, degree=3,
           poles=[[Quantity(c, 'mm') for c in p] for p in ((60, 90, 0), (70, 90, 0), (80, 98, 0),
                                                           (90, 98, 0), (100, 90, 0), (110, 90, 0))])
    for _ in range(100):  # the facade result may land on a later event-loop turn
        curve = doc.getObject('Curve')
        if curve is not None and not curve.Shape.isNull():
            break
        settle(50)
    check(curve is not None, 'the fixture spline Curve is made by CAD.CURVE.CREATE')
    Gui.SendMsgToActiveView('ViewFit')
    from Gui.history_observer import install
    install().reconcile(doc, 'BUG-2427 fixtures')
    settle(200)

    def open_tool(command, name, sub=''):
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, name, sub)
        settle()
        Gui.runCommand(command, 0)
        settle(250)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None

    def close(dock):
        try:
            if dock.isVisible():
                dock._foamcad_close()
                settle(150)
        except RuntimeError:
            pass

    def poles():
        return [V(p) for p in curve.Shape.Edges[0].Curve.getPoles()]

    def apply(dock):
        dock._foamcad_apply_button.click()
        settle(400)

    try:
        doc.clearUndos()
        # End tangent, 1.2 cm
        undo = doc.UndoCount
        dock = open_tool('FoamCAD_StyleSpline', curve.Name)
        if check(dock is not None, 'Style Spline opens for End tangent'):
            set_field(dock, 'action', 'End tangent')
            set_field(dock, 'end', 'start')
            set_field(dock, 'tangent_length', 1.2, 'cm')
            apply(dock)
            p = poles()
            check(doc.UndoCount == undo + 1 and abs((p[1] - p[0]).Length - 12.0) < 1e-6,
                  'End tangent 1.2 cm: the start handle is 12 mm long (%.9f) in one undo step'
                  % (p[1] - p[0]).Length)
            close(dock)

        # Degree, tolerance 0.01 cm
        undo = doc.UndoCount
        dock = open_tool('FoamCAD_StyleSpline', curve.Name)
        if check(dock is not None, 'Style Spline opens for Degree'):
            set_field(dock, 'action', 'Degree')
            set_field(dock, 'degree', 5)
            set_field(dock, 'tolerance', 0.01, 'cm')
            payload = ss.style_payload(curve.Name, dock._foamcad_values())
            check(abs(float(payload['tolerance']) - 0.1) < 1e-9,
                  'Degree: a 0.01 cm tolerance reaches the payload as %s mm' % float(payload['tolerance']))
            apply(dock)
            check(doc.UndoCount == undo + 1 and curve.Shape.Edges[0].Curve.Degree == 5,
                  'Degree 5 applies in one undo step (degree %d)' % curve.Shape.Edges[0].Curve.Degree)
            close(dock)

        # Match to edge, tension length 2 cm
        undo = doc.UndoCount
        dock = open_tool('FoamCAD_StyleSpline', curve.Name)
        if check(dock is not None, 'Style Spline opens for Match to edge'):
            set_field(dock, 'action', 'Match to edge')
            set_field(dock, 'edge', 'Arc.Edge1')
            set_field(dock, 'continuity', 'G1')
            set_field(dock, 'tension_length', 2.0, 'cm')
            payload = ss.style_payload(curve.Name, dock._foamcad_values())
            length = float(payload['length']) if 'length' in payload else None
            check(length is not None and abs(length - 20.0) < 1e-9,
                  'Match to edge: a 2 cm tension length reaches the payload as %s mm' % length)
            apply(dock)
            try:  # the dock is deleted when the apply closes it
                status = dock._foamcad_status.text() if dock.isVisible() else 'closed'
            except RuntimeError:
                status = 'closed'
            check(doc.UndoCount == undo + 1, 'Match to edge applies in one undo step (%s)' % status)
            close(dock)

        # Untrim All, Reach beyond face 1 cm, on the x = 0 face (y 0..30, z 0..20)
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock = open_tool('FoamCAD_SurfaceUntrim', box.Name, 'Face1')
        if check(dock is not None, 'Untrim opens on Box.Face1'):
            set_field(dock, 'mode', 'All (natural surface)')
            set_field(dock, 'margin', 1.0, 'cm')
            apply(dock)
            made = [o for o in doc.Objects if o.Name not in names]
            obj = made[0] if len(made) == 1 else None
            margin = getattr(obj, 'Margin', None)
            bb = obj.Shape.BoundBox if obj is not None else None
            check(doc.UndoCount == undo + 1 and margin is not None and abs(margin - 10.0) < 1e-9,
                  'Untrim All 1 cm: Margin is %s mm in one undo step' % margin)
            check(bb is not None and abs(bb.YLength - 50.0) < 1e-6 and abs(bb.ZLength - 40.0) < 1e-6,
                  'Untrim All 1 cm: the face grows 10 mm a side (%s x %s)'
                  % ((bb.YLength, bb.ZLength) if bb is not None else (None, None)))
            close(dock)
    finally:
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        settle()

    print('SUMMARY: %d failed' % len(failed), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
