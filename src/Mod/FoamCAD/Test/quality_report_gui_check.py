# SPDX-License-Identifier: LGPL-2.1-or-later
"""CR-09: the Quality Report tool and dock in the live GUI.

Run with ``Distribution/gui_evidence.py --script Test/quality_report_gui_check.py``.

On a throwaway document (a box, two cylinder faces 0.1 mm apart, a bow-tie face) the
check drives the ribbon button on real selections and checks:

- the Surface > Analyse group has Quality Report; its panel offers the thresholds,
  the required class and the validity switch with their defaults;
- Esc cancels with nothing stored; Done on the gapped pair stores the report on the
  document, adds no object and no Undo entry, and opens the Quality Report dock;
- the dock lists the 0.1 mm gap, and selecting its row selects the edge in the model
  and marks the worst point in the view; Zoom moves the camera;
- two box edges with the default class G1 are flagged, with G0 they pass;
- the invalid face is listed as a located fault;
- after save, close and reopen, the command with nothing selected reopens the stored report;
- a changed model raises the out-of-date banner; Refresh clears it.
"""
import os
import tempfile

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

V = App.Vector
failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)
    from job_wait import wait_idle  # 2D.4: the analysis is routed to a worker; let it end before reading
    wait_idle()


def feature(doc, name, shape):
    obj = doc.addObject('Part::Feature', name)
    obj.Shape = shape
    return obj


def lateral(radius, height, z):
    return Part.makeCylinder(radius, height, V(0, 0, z)).Faces[0]


def run():
    from foamcad.cad import quality_report as qr
    doc = App.newDocument('QualityReportGui')
    window = Gui.getMainWindow()
    settle()
    feature(doc, 'Box', Part.makeBox(10, 10, 10))
    feature(doc, 'GappedCyls', Part.Compound([lateral(10, 20, 0), lateral(10, 20, 20.1)]))
    feature(doc, 'Bowtie', Part.Face(Part.makePolygon([V(30, 0, 0), V(40, 10, 0), V(40, 0, 0), V(30, 10, 0),
                                                       V(30, 0, 0)])))
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    from Gui.history_observer import install
    install().reconcile(doc, 'Quality report fixtures')
    settle()

    tabs = window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    labels = [tabs.tabText(i) for i in range(tabs.count())] if tabs else []
    check('Surface' in labels, 'the ribbon has a Surface tab')
    if 'Surface' not in labels:
        return
    tabs.setCurrentIndex(labels.index('Surface'))
    settle()
    page = tabs.widget(labels.index('Surface'))

    def control(command):
        button = page.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_' + command)
        if button is not None:
            return button.click
        action = page.findChild(QtGui.QAction, 'FoamCADRibbonMenu_' + command)
        return action.trigger if action is not None else None

    def quality_dock():
        found = window.findChild(QtWidgets.QDockWidget, 'FoamCADQualityReportDock')
        return found if found is not None and found.isVisible() else None

    def open_tool(picks):
        Gui.Selection.clearSelection()
        for name, sub in picks:
            Gui.Selection.addSelection(doc.Name, name, sub)
        settle()
        click = control('FoamCAD_QualityReport')
        if click is None:
            return None
        click()
        settle(200)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None

    def tree_rows():
        tree = quality_dock().findChild(QtWidgets.QTreeWidget, 'FoamCADQualityTree')
        return tree, [[item.text(c) for c in range(tree.columnCount())]
                      for item in (tree.topLevelItem(i) for i in range(tree.topLevelItemCount()))]

    def done(dock):
        dock._foamcad_apply_button.click()
        settle(600)

    try:
        check(control('FoamCAD_QualityReport') is not None, 'Surface > Analyse has a Quality Report button')

        # -- the panel and Esc ---------------------------------------------
        undo0, objs0 = doc.UndoCount, [o.Name for o in doc.Objects]
        dock = open_tool([('GappedCyls', '')])
        check(dock is not None, 'Quality Report: the options panel opens on a picked body')
        if dock is None:
            return
        have = set(dock._foamcad_fields)
        wanted = {'g0_tolerance', 'g1_tolerance', 'min_class', 'validity', 'g2_absolute_per_mm', 'g2_relative',
                  'search_tolerance', 'stations', 'refine_levels', 'worst', 'max_edges'}
        check(wanted <= have, 'panel offers every option (missing %s)' % sorted(wanted - have))
        values = dock._foamcad_values()
        check(values['min_class'] == 'G1' and values['validity'] is True and int(values['stations']) == 33,
              'defaults: required class G1, validity on, 33 stations (%s)' % {k: values[k] for k in
                                                                              ('min_class', 'validity', 'stations')})
        QtTest.QTest.keyClick(dock, QtCore.Qt.Key_Escape)
        settle(200)
        gone = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        check(gone is None or not gone.isVisible(), 'Esc closes the panel')
        check(not qr.load_reports(doc) and quality_dock() is None, 'Esc stores nothing and opens no report')

        # -- Done on the gapped pair ----------------------------------------
        dock = open_tool([('GappedCyls', '')])
        done(dock)
        check(len(qr.load_reports(doc)) == 1, 'Done stores one report on the document')
        check([o.Name for o in doc.Objects] == objs0 and doc.UndoCount == undo0,
              'Done adds no object and no Undo entry (undo %d -> %d)' % (undo0, doc.UndoCount))
        qd = quality_dock()
        check(qd is not None, 'the Quality Report dock opens')
        if qd is None:
            return
        tree, rows = tree_rows()
        gap_rows = [r for r in rows if r[0].startswith('GappedCyls.Edge') and r[2] == '0.1']
        check(len(gap_rows) == 1, 'the dock lists the 0.1 mm gap (%s)' % rows[:3])
        summary = qd.findChild(QtWidgets.QLabel, 'FoamCADQualitySummary').text()
        check(summary.startswith('FAIL') and 'below G1' in summary, 'summary line says FAIL (%s)' % summary[:80])

        # -- click to locate -------------------------------------------------
        panel = __import__('Gui.quality_panel', fromlist=['x'])._DOCK[0]
        row_index = next(i for i, r in enumerate(rows) if r == gap_rows[0])
        item = tree.topLevelItem(row_index)
        tree.scrollToItem(item)
        Gui.Selection.clearSelection()
        QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                                tree.visualItemRect(item).center())
        settle(200)
        selected = [(s.ObjectName, sub) for s in Gui.Selection.getSelectionEx() for sub in s.SubElementNames]
        check(selected == [('GappedCyls', gap_rows[0][0].split('.')[1])],
              'selecting the row selects the edge in the model (%s)' % selected)
        check(panel.marker.active, 'the worst point is marked in the 3D view')
        cam = Gui.ActiveDocument.ActiveView.getCameraNode()
        before = tuple(cam.position.getValue().getValue())
        qd.findChild(QtWidgets.QPushButton, 'FoamCADQualityZoom').click()
        settle(200)
        after = tuple(cam.position.getValue().getValue())
        check(before != after, 'Zoom moves the camera to the point')
        qd.findChild(QtWidgets.QPushButton, 'FoamCADQualityClearMark').click()
        check(not panel.marker.active, 'Clear mark removes the cross')

        # -- required class ---------------------------------------------------
        dock = open_tool([('Box', 'Edge1'), ('Box', 'Edge2')])
        done(dock)
        _t, rows = tree_rows()
        check(len([r for r in rows if r[0].startswith('Box.Edge')]) == 2
              and all('below G1' in r[5] for r in rows if r[0].startswith('Box.Edge')),
              'two box edges at the default class G1 are flagged (%s)' % rows[:2])
        dock = open_tool([('Box', 'Edge1'), ('Box', 'Edge2')])
        dock._foamcad_fields['min_class'][0].setCurrentText('G0')
        settle()
        done(dock)
        _t, rows = tree_rows()
        summary = quality_dock().findChild(QtWidgets.QLabel, 'FoamCADQualitySummary').text()
        check(summary.startswith('PASS'), 'with required class G0 the same edges pass (%s)' % summary[:60])

        # -- located fault ------------------------------------------------------
        dock = open_tool([('Bowtie', '')])
        done(dock)
        _t, rows = tree_rows()
        check(any(r[0] == 'Bowtie.Face1' and 'not valid' in r[5] for r in rows),
              'the invalid face is listed as a located fault (%s)' % rows[-1:])

        # -- save, close, reopen -------------------------------------------------
        dock = open_tool([('GappedCyls', '')])
        done(dock)
        stored_id = qr.load_reports(doc)[0]['id']
        path = os.path.join(tempfile.mkdtemp(), 'quality_gui.FCStd')
        doc.saveAs(path)
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        settle()
        doc = App.openDocument(path)
        settle(300)
        App.setActiveDocument(doc.Name)
        Gui.Selection.clearSelection()
        qd = quality_dock()
        if qd is not None:
            qd.hide()
        control('FoamCAD_QualityReport')()
        settle(300)
        qd = quality_dock()
        check(qd is not None, 'with nothing selected the command reopens the stored report')
        if qd is not None:
            _t, rows = tree_rows()
            check(any(r[0].startswith('GappedCyls.Edge') and r[2] == '0.1' for r in rows),
                  'the reopened report still lists the 0.1 mm gap')
            check(not qd.findChild(QtWidgets.QLabel, 'FoamCADQualityStale').text(),
                  'a freshly reopened model is not reported out of date')

            # -- stale and refresh ---------------------------------------------------
            obj = doc.getObject('GappedCyls')
            obj.Shape = Part.Compound([lateral(10, 20, 0), lateral(10, 20, 20.2)])
            doc.recompute()
            panel = __import__('Gui.quality_panel', fromlist=['x'])._DOCK[0]
            panel.update_stale()
            check('changed' in qd.findChild(QtWidgets.QLabel, 'FoamCADQualityStale').text(),
                  'a changed model raises the out-of-date banner')
            qd.findChild(QtWidgets.QPushButton, 'FoamCADQualityRefresh').click()
            settle(600)
            _t, rows = tree_rows()
            check(any(r[0].startswith('GappedCyls.Edge') and r[2] == '0.2' for r in rows)
                  and not qd.findChild(QtWidgets.QLabel, 'FoamCADQualityStale').text(),
                  'Refresh measures the new 0.2 mm gap and clears the banner (%s)' % rows[:1])
    finally:
        Gui.Selection.clearSelection()
        for d in list(App.listDocuments().values()):
            App.closeDocument(d.Name)
        settle()

    print('SUMMARY: %d failed' % len(failed), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
