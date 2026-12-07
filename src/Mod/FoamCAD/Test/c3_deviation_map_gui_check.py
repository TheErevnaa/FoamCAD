# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A4-07: the Deviation colour map and legend in the live GUI.

Run with ``Distribution/gui_evidence.py --script Test/c3_deviation_map_gui_check.py --timeout 600``.

A box's top face (z = 20) is checked against a slightly tilted plane (0.05 to 0.45 mm above it) with a 0.2 mm
tolerance, through the Deviation panel:

- the panel shows Samples, Tolerance and Show colour map (on by default) and a legend under the status;
- the live reading colours the top face (a FoamCADDeviationMap node on the box) with blue and red bands,
  and the legend gives min / max / tolerance and "fail";
- Show colour map off removes the map and says so; on brings it back;
- nothing in the document changes (no object, no undo step); Esc closes the panel and removes the map.
"""
import time

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtTest, QtWidgets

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


def wait_for(predicate, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        settle(100)
        if predicate():
            return True
    return predicate()


def map_nodes(obj):
    from pivy import coin
    search = coin.SoSearchAction()
    search.setName('FoamCADDeviationMap')
    search.setInterest(coin.SoSearchAction.ALL)
    search.setSearchingAll(True)
    search.apply(obj.ViewObject.RootNode)
    # BUG-2618: one node per entry, not one per path. Part reaches its flat
    # group from both Flat Lines and Shaded, so a single map has two paths.
    nodes = {}
    for path in search.getPaths():
        tail = path.getTail()
        nodes.setdefault(int(tail.this), tail)
    return list(nodes.values())


def colours_of(node):
    from pivy import coin
    for i in range(node.getNumChildren()):
        child = node.getChild(i)
        if child.isOfType(coin.SoMaterial.getClassTypeId()):
            return {tuple(round(c, 3) for c in rgb.getValue()) for rgb in child.diffuseColor.getValues()}
    return set()


def run():
    from Gui import deviation_map as dm
    doc = App.newDocument('DeviationMapGui')
    window = Gui.getMainWindow()
    settle()
    box = doc.addObject('Part::Feature', 'Box')
    box.Shape = Part.makeBox(40, 30, 20)
    ref = doc.addObject('Part::Feature', 'Ref')
    ref.Shape = Part.Face(Part.makePolygon([V(-5, -5, 20.0), V(45, -5, 20.5), V(45, 35, 20.5), V(-5, 35, 20.0),
                                            V(-5, -5, 20.0)]))
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    from Gui.history_observer import install
    install().reconcile(doc, 'Deviation map fixtures')
    settle(200)
    doc.clearUndos()
    names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
    top = next(i for i, f in enumerate(box.Shape.Faces, 1) if abs(f.CenterOfMass.z - 20) < 1e-9)

    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, box.Name, 'Face%d' % top)
    Gui.Selection.addSelection(doc.Name, ref.Name, 'Face1')
    settle()
    Gui.runCommand('FoamCAD_SurfaceDeviation', 0)
    settle(300)
    dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
    try:
        if not check(dock is not None and dock.isVisible(), 'Deviation opens on the top face and the plane'):
            return
        fields = dock._foamcad_fields
        check({'samples', 'tolerance', 'show_map'} <= set(fields), 'the panel shows Samples, Tolerance and '
              'Show colour map (%s)' % sorted(fields))
        check(fields['show_map'][0].isChecked(), 'Show colour map is on by default')
        legend = dock.findChild(QtWidgets.QLabel, 'FoamCADSurfaceDeviationLegend')
        check(legend is not None, 'a legend sits under the options')
        spin, units = fields['tolerance']
        if units is not None:
            units.setCurrentText('mm')
        spin.setValue(0.2)
        got = wait_for(lambda: legend is not None and 'tolerance 0.2 mm' in legend.text() and map_nodes(box))
        text = legend.text() if legend is not None else ''
        check(got and 'min ' in text and 'max ' in text and '(fail)' in text,
              'the legend gives min / max / tolerance and fail (%r)' % text)
        nodes = map_nodes(box)
        check(len(nodes) == 1 and dm.shown(doc.Name), 'one colour map on the box (%d)' % len(nodes))
        colours = colours_of(nodes[0]) if nodes else set()
        blue = any(b > r and b > 0.5 for r, _g, b in colours)
        red = any(r > 0.9 and b < 0.1 and g < 0.6 for r, g, b in colours)
        check(blue and red, 'the map runs from blue (under) to red (over) (%d colours)' % len(colours))

        fields['show_map'][0].setChecked(False)
        check(wait_for(lambda: not map_nodes(box) and 'hidden' in legend.text()),
              'Show colour map off removes the map (%r)' % legend.text().splitlines()[-1:])
        fields['show_map'][0].setChecked(True)
        check(wait_for(lambda: len(map_nodes(box)) == 1), 'Show colour map on brings it back')
        check({o.Name for o in doc.Objects} == names and doc.UndoCount == undo,
              'no object and no undo step from the analysis (%d undo)' % (doc.UndoCount - undo))

        spin.setFocus()
        QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Escape)
        settle(300)
        try:
            closed = not dock.isVisible()
        except RuntimeError:
            closed = True
        check(closed and not map_nodes(box) and not dm.shown(doc.Name), 'Esc closes the panel and removes the map')
        check({o.Name for o in doc.Objects} == names and doc.UndoCount == undo, 'the document is unchanged')
    finally:
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        settle()

    print('SUMMARY: %d failed' % len(failed), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
