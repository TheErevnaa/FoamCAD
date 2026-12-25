# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2576: a view effect never outlives its document, and a new document of the same name starts clean.

Run with ``Distribution/gui_evidence.py --script Test/doc_reuse_effects_gui_check.py`` and
FOAMCAD_DISABLE_RECOVERY_PROMPT=1.

The b7 crashes (an access violation in _coin.pyd under ``findChild``) came from clearing a display kept for a
closed document whose name a new document had taken. For each effect this check shows it, closes the document
while it is on, opens a new document of the same name, and runs the effect again through its GUI path:

* Zebra and Curvature Map: Done keeps the display; after the close the ribbon command must open its panel on the
  new document (b7 crashed in its first ``clear``), and Done / pressing again work there.
* Draft Analysis: Done keeps the overlay; in the new document a preview then closing the panel takes the
  cancel -> done -> ``clear`` route (b7 crash B13), then Done and clear.
* Surface deviation map: the document closes with the panel and its map up; then the same in the new document.
* Underlay frame: drawn, the document closed, drawn again into the new view.
* Focus through a Link (its unshared face nodes): focused, the document closed, focused again.

A crash shows as a missing summary line in the session record. On b7 the check is expected to crash.
"""
import time

import FoamApp as App
import FoamGui as Gui
import Part
import shiboken6
from PySide6 import QtCore, QtTest, QtWidgets
from pivy import coin

from job_wait import resolve
from Gui import analysis_overlay, curvature_map, deviation_map, doc_scoped, underlay, zebra

failed = []
NAME = 'Bug2576'


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=100):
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


def new_doc():
    doc = App.newDocument(NAME)
    Gui.activeDocument().activeView().viewAxonometric()
    settle()
    return doc


def close_doc(doc):
    Gui.Selection.clearSelection()
    App.closeDocument(doc.Name)
    settle(300)


def dock():
    return Gui.getMainWindow().findChild(QtWidgets.QDockWidget, 'FoamCADOptions')


def close_dock(d):
    if d is not None and shiboken6.isValid(d) and d.isVisible():
        d.close()
    settle(300)


def named(obj, name):
    search = coin.SoSearchAction()
    search.setName(name)
    search.setInterest(coin.SoSearchAction.ALL)
    search.setSearchingAll(True)
    search.apply(obj.ViewObject.RootNode)
    # BUG-2602: Part shares its flat-shading group between Flat Lines and Shaded, so one node is reached along
    # two paths: count nodes, not paths (as curvature_map_gui_check does)
    paths = search.getPaths()
    return len({int(paths[i].getTail().this) for i in range(paths.getLength())})


def box(doc, name='Box'):
    obj = doc.addObject('Part::Box', name)
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    settle()
    return obj


# ------------------------------------------------------------------ Zebra, Curvature Map
def toggle_effect(label, command, module, node_name, held):
    doc = new_doc()
    obj = box(doc)
    Gui.runCommand(command)
    settle(300)
    d = dock()
    if not check(d is not None and d.isVisible(), '%s: the panel opens' % label):
        close_doc(doc)
        return
    d._foamcad_apply_button.click()
    wait_for(lambda: module.active(NAME))  # the Curvature Map's values are read beside the window (BUG-5024)
    settle(300)
    check(module.active(NAME) and named(obj, node_name) >= 1, '%s: Done keeps the display' % label)
    refs = held(module.kept(NAME))
    check(bool(refs) and all(n >= 2 for n in refs),
          '%s: the stored path nodes are held (ref counts %s)' % (label, refs))
    close_doc(doc)
    check(not module.active(NAME) and module.kept(NAME) is None,
          '%s: closing the document drops its display' % label)

    doc = new_doc()
    check(doc.Name == NAME, '%s: the new document reuses the name (%s)' % (label, doc.Name))
    obj = box(doc)
    Gui.runCommand(command)  # b7: clear() of the closed document's display -> findChild on freed nodes
    settle(300)
    d = dock()
    check(d is not None and d.isVisible() and not module.active(NAME),
          '%s: on the new document the command opens its panel (nothing inherited)' % label)
    if d is not None and d.isVisible():
        d._foamcad_apply_button.click()
        wait_for(lambda: module.active(NAME))
        settle(300)
    check(module.active(NAME) and named(obj, node_name) >= 1,
          '%s: Done shows it on the new document\'s body' % label)
    Gui.runCommand(command)
    settle(300)
    check(not module.active(NAME) and named(obj, node_name) == 0, '%s: pressing it again removes it' % label)
    close_dock(dock())
    close_doc(doc)


# ------------------------------------------------------------------ Draft Analysis
def cone(doc):
    import math
    r1, h = 10.0, 20.0
    obj = doc.addObject('Part::Cone', 'Mould')
    obj.Radius1, obj.Radius2, obj.Height = r1, r1 - h * math.tan(math.radians(5)), h
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, obj.Name, '')
    settle()
    return obj


def open_draft():
    Gui.runCommand('FoamCAD_DraftAnalysis')
    QtTest.QTest.qWait(300)
    from Gui import options_host
    return options_host._find()


def draft():
    doc = new_doc()
    obj = cone(doc)
    d = open_draft()
    if not check(d is not None, 'Draft: the panel opens on the cone'):
        close_doc(doc)
        return
    result = resolve(d._foamcad_apply())
    settle(300)
    check(result is not None and result.succeeded and analysis_overlay.kept(NAME, 'draft') is not None
          and named(obj, 'FoamCADAnalysisOverlay') >= 1, 'Draft: Done keeps the overlay')
    close_dock(d)
    close_doc(doc)
    check(analysis_overlay.kept(NAME, 'draft') is None, 'Draft: closing the document drops its overlay')

    doc = new_doc()
    obj = cone(doc)
    d = open_draft()
    if not check(d is not None, 'Draft: the panel opens on the new document'):
        close_doc(doc)
        return
    if d._foamcad_request_preview:
        d._foamcad_request_preview()
    check(wait_for(lambda: analysis_overlay.kept(NAME, 'draft') is not None
                   and named(obj, 'FoamCADAnalysisOverlay') >= 1), 'Draft: the preview paints the new cone')
    close_dock(d)  # cancel -> done(not succeeded) -> analysis_overlay.clear: the b7 crash B13 route
    check(analysis_overlay.kept(NAME, 'draft') is None and named(obj, 'FoamCADAnalysisOverlay') == 0,
          'Draft: closing the panel (cancel -> done -> clear) removes the preview')
    Gui.Selection.addSelection(doc.Name, obj.Name, '')
    d = open_draft()
    result = resolve(d._foamcad_apply()) if d is not None else None
    settle(300)
    check(result is not None and result.succeeded and named(obj, 'FoamCADAnalysisOverlay') >= 1,
          'Draft: Done on the new document keeps its overlay')
    close_dock(d)
    check(analysis_overlay.clear(NAME, 'draft') and named(obj, 'FoamCADAnalysisOverlay') == 0,
          'Draft: clear removes it')
    close_doc(doc)


# ------------------------------------------------------------------ surface deviation map
def deviation(round_label, close_with_panel):
    V = App.Vector
    doc = new_doc()
    obj = doc.addObject('Part::Feature', 'Box')
    obj.Shape = Part.makeBox(40, 30, 20)
    ref = doc.addObject('Part::Feature', 'Ref')
    ref.Shape = Part.Face(Part.makePolygon([V(-5, -5, 20.0), V(45, -5, 20.5), V(45, 35, 20.5), V(-5, 35, 20.0),
                                            V(-5, -5, 20.0)]))
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    top = next(i for i, f in enumerate(obj.Shape.Faces, 1) if abs(f.CenterOfMass.z - 20) < 1e-9)
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, obj.Name, 'Face%d' % top)
    Gui.Selection.addSelection(doc.Name, ref.Name, 'Face1')
    settle()
    Gui.runCommand('FoamCAD_SurfaceDeviation', 0)
    settle(300)
    d = dock()
    if not check(d is not None and d.isVisible(), 'Deviation (%s): the panel opens' % round_label):
        close_doc(doc)
        return
    spin, units = d._foamcad_fields['tolerance']
    if units is not None:
        units.setCurrentText('mm')
    spin.setValue(0.2)
    check(wait_for(lambda: deviation_map.shown(NAME) and named(obj, 'FoamCADDeviationMap') == 1),
          'Deviation (%s): the colour map is on the box' % round_label)
    if close_with_panel:
        close_doc(doc)  # the panel and its map still up
        check(not deviation_map.shown(NAME), 'Deviation (%s): closing the document drops the map' % round_label)
        close_dock(d)
        return
    spin.setFocus()
    QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Escape)
    settle(300)
    check(not deviation_map.shown(NAME) and named(obj, 'FoamCADDeviationMap') == 0,
          'Deviation (%s): Esc closes the panel and removes the map' % round_label)
    close_dock(d)
    close_doc(doc)


# ------------------------------------------------------------------ underlay frame
def underlay_frame():
    points = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0), (0, 0, 0)]
    doc = new_doc()
    underlay.show_frame(doc, Gui.activeDocument().activeView(), points)
    check(underlay.active(NAME) == points, 'Underlay: the frame is drawn')
    close_doc(doc)
    check(underlay.active(NAME) is None, 'Underlay: closing the document drops the frame')
    doc = new_doc()
    view = Gui.activeDocument().activeView()
    underlay.show_frame(doc, view, points)
    root, node, _ = underlay._ACTIVE.get(NAME)
    check(underlay.active(NAME) == points and view.getSceneGraph().findChild(node) >= 0,
          'Underlay: the new document draws its own frame into its own view')
    check(underlay.clear_frame(NAME) and view.getSceneGraph().findChild(node) < 0, 'Underlay: clear removes it')
    close_doc(doc)


# ------------------------------------------------------------------ focus through a Link
def link_focus():
    from Gui import commands_focus, face_focus

    def build():
        doc = new_doc()
        src = doc.addObject('Part::Feature', 'Src')
        src.Shape = Part.makeBox(20, 20, 20)
        comp = doc.addObject('App::Part', 'Comp')
        link = doc.addObject('App::Link', 'Lnk')
        link.LinkedObject = src
        comp.addObject(link)
        doc.recompute()
        src.ViewObject.Visibility = False
        Gui.SendMsgToActiveView('ViewFit')
        settle()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, 'Comp', 'Lnk.Face1')
        settle()
        ok, text = commands_focus.start_focus()
        Gui.Selection.clearSelection()
        settle()
        return doc, ok, text

    # BUG-4623: an occurrence draws its source's shared nodes; swapping them corrupted the heap, so it is refused
    doc, ok, text = build()
    check(not ok and 'occurrence' in text and not face_focus.active(),
          'Link focus: focus on a link face is refused with a message, nothing changes (%s)' % text)
    src = doc.getObject('Src')
    src.ViewObject.Visibility = True
    settle()
    Gui.Selection.addSelection(doc.Name, 'Src', 'Face1')
    settle()
    ok, text = commands_focus.start_focus()
    Gui.Selection.clearSelection()
    settle()
    check(ok and face_focus.active(), 'Link focus: Ghost others on the source in a links document works (%s)' % text)
    check(face_focus.state().exit_focus() and not face_focus.active(), 'Link focus: Esc restores')
    close_doc(doc)


def run():
    for name in list(App.listDocuments()):
        if name == NAME:
            App.closeDocument(name)
    toggle_effect('Zebra', 'FoamCAD_Zebra', zebra, 'FoamCADZebra',
                  lambda display: [n.getRefCount() for site in (display.sites if display else ()) for n in site])
    toggle_effect('CurvatureMap', 'FoamCAD_CurvatureMap', curvature_map, 'FoamCADCurvatureMap',
                  lambda display: [p.getRefCount() for p, _n in (display._maps if display else ())])
    draft()
    deviation('closed with the panel up', True)
    deviation('new document of the same name', False)
    underlay_frame()
    link_focus()
    check(len(doc_scoped._OBSERVER) == 1, 'one close observer serves every store')


try:
    run()
except Exception as exc:
    failed.append('raised %r' % exc)
    raise
finally:
    print('BUG-2576 DOC REUSE EFFECTS: %s' % ('FAILED: %s' % failed if failed else 'PASSED'), flush=True)
if failed:
    raise RuntimeError('BUG-2576 doc reuse check failed: %s' % failed)
