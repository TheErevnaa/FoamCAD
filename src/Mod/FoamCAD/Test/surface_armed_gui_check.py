# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-41: the armed list tools (Loft, Sweep, Fill, Network, Blend Surface) in the live GUI.

Run with ``Distribution/gui_evidence.py --script Test/surface_armed_gui_check.py``.

Each tool is opened from the Surface tab with nothing selected. The panel shows
its pick lists and previews WAITING until the lists are complete; picks made
in the canvas (Selection) land on the active list, in order. The check then
reorders and removes rows with the list buttons, checks the in-canvas chips
and that a chip combo drives the dock field, previews, and commits with Enter
in the canvas or Done: one undo step and the panel closes. Esc on an armed
panel with picks listed adds nothing, and later picks no longer reach a list.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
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


def feature(doc, name, shape):
    obj = doc.addObject('Part::Feature', name)
    obj.Shape = shape
    return obj


def edge_index(obj, key):
    edges = obj.Shape.Edges
    best = max(range(len(edges)), key=lambda i: key(edges[i].CenterOfMass))
    return 'Edge%d' % (best + 1)


def run():
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    mm = lambda v: Quantity(float(v), 'mm')  # noqa: E731
    doc = App.newDocument('SurfaceArmedGui')
    window = Gui.getMainWindow()
    settle()
    sections = []
    for k, radius in enumerate((10, 14, 9)):
        name = _settled(invoke('CAD.SKETCH.CREATE', plane='XY', name='Sec%d' % k,
                      position=[mm(0), mm(0), mm(20 * k)])).created[0].identifier
        invoke('CAD.SKETCH.GEOMETRY.CREATE', sketch=name, geometry='circle', center=[mm(0), mm(0)],
               radius=mm(radius))
        sections.append(name)
    feature(doc, 'Prof', Part.Wire(Part.makeCircle(3, V(60, 0, 0))))
    feature(doc, 'Rail', Part.makeLine(V(60, 0, 0), V(60, 0, 40)))
    feature(doc, 'P1', Part.makePlane(10, 10, V(0, 40, 0)))
    feature(doc, 'P2', Part.makePlane(10, 10, V(20, 40, 5)))
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    settle(200)

    tabs = window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    labels = [tabs.tabText(i) for i in range(tabs.count())] if tabs else []
    check('Surface' in labels, 'the ribbon has a Surface tab')
    tabs.setCurrentIndex(labels.index('Surface'))
    settle()
    page = tabs.widget(labels.index('Surface'))

    def click(command):
        # Loft and Sweep live on the Design tab, the rest on Surface: look the control up on every tab
        holders = [page] + [tabs.widget(i) for i in range(tabs.count()) if tabs.widget(i) is not page]
        for holder in holders:
            button = holder.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_' + command)
            if button is not None:
                button.click()
                return True
            action = holder.findChild(QtGui.QAction, 'FoamCADRibbonMenu_' + command)
            if action is not None:
                action.trigger()
                return True
        return False

    def viewport():
        return Gui.activeDocument().activeView().graphicsView().viewport()

    def chips():
        return [c for c in viewport().findChildren(QtWidgets.QFrame, 'FoamCADChip') if c.isVisible()]

    def is_open(dock):
        try:
            return dock.isVisible()
        except RuntimeError:  # deleted on close
            return False

    def status(dock):
        dock._foamcad_request_preview()
        settle(400)
        return dock._foamcad_status.text()

    def pick(name, sub=''):
        Gui.Selection.addSelection(doc.Name, name, sub)
        settle(150)

    def listed(dock, key):
        return dock._foamcad_picks[0].refs(key)

    def child(dock, kind, name):
        return dock.findChild(kind, name)

    def open_armed(label, command):
        Gui.Selection.clearSelection()
        settle()
        doc.clearUndos()
        before = ({o.Name for o in doc.Objects}, doc.UndoCount)
        check(click(command), '%s: the Surface tab has the control' % label)
        settle(200)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        ok = dock is not None and dock.isVisible() and hasattr(dock, '_foamcad_picks')
        check(ok, '%s: opens armed with nothing selected' % label)
        if ok:
            text = status(dock)
            check('waiting' in text.lower(), '%s: previews WAITING with empty lists (%r)' % (label, text))
            prompt = child(dock, QtWidgets.QLabel, 'FoamCADPickPrompt')
            check(prompt is not None and prompt.text().startswith('Pick'),
                  '%s: the prompt says what to pick (%r)' % (label, prompt and prompt.text()))
        return (dock if ok else None), before

    def commit(label, dock, before, enter=False, made=1):
        text = status(dock)
        for _ in range(100):  # the exact preview is computed in the background
            if 'running' not in text.lower():
                break
            settle(200)
            text = dock._foamcad_status.text()
        check('review' in text and not any(word in text.lower() for word in (
                  'running', 'waiting', 'refused', 'failed', 'not applied')),
              '%s: preview shown once the lists are complete (%r)' % (label, text))
        if enter:
            QtTest.QTest.keyClick(viewport(), QtCore.Qt.Key_Return)
        else:
            dock._foamcad_apply_button.click()
        settle(600)
        from job_wait import wait_idle  # noqa: PLC0415 - BUG-3037: the commit runs in a worker
        wait_idle()
        settle(100)
        new = [o.Name for o in doc.Objects if o.Name not in before[0]]
        # BUG-3039 / D9 C14: after an Enter or Done commit the tool may stay open and armed for the next pick, with
        # its form reset; it no longer has to close
        check(len(new) >= made and doc.UndoCount == before[1] + 1,
              '%s: %s commits one undo step (panel open %s, new %s, undo %d -> %d)'
              % (label, 'Enter in the canvas' if enter else 'Done', is_open(dock), new, before[1],
                 doc.UndoCount))
        if is_open(dock):
            left = {key: dock._foamcad_picks[0].refs(key) for key in dock._foamcad_picks[0].rows}
            check(not any(left.values()), '%s: the tool stays armed with its pick lists reset (%s)' % (label, left))
        check(not chips(), '%s: no chip is left in the canvas' % label)
        if is_open(dock):
            dock._foamcad_close()
            settle()
        return new

    try:
        # ------------------------------------------------------------ Loft
        dock, before = open_armed('Loft', 'FoamCAD_Loft')
        if dock is not None:
            for name in (sections[0], sections[2], sections[1]):
                pick(name)
            check(listed(dock, 'sections') == [sections[0], sections[2], sections[1]],
                  'Loft: canvas picks land on Sections in order (%s)' % listed(dock, 'sections'))
            header = child(dock, QtWidgets.QRadioButton, 'FoamCADPickTarget_sections')
            check(header is not None and header.text() == 'Sections (3)' and header.isChecked(),
                  'Loft: the Sections list is the active target (%r)' % (header and header.text()))
            rows = child(dock, QtWidgets.QListWidget, 'FoamCADPickList_sections')
            rows.setCurrentRow(1)
            child(dock, QtWidgets.QPushButton, 'FoamCADPickDown_sections').click()
            settle(150)
            check(listed(dock, 'sections') == sections and rows.currentRow() == 2,
                  'Loft: Down reorders the sections (%s)' % listed(dock, 'sections'))
            rows.setCurrentRow(0)
            child(dock, QtWidgets.QPushButton, 'FoamCADPickRemove_sections').click()
            settle(150)
            check(listed(dock, 'sections') == sections[1:], 'Loft: Remove drops a section (%s)'
                  % listed(dock, 'sections'))
            child(dock, QtWidgets.QPushButton, 'FoamCADPickUp_sections').click()  # row 0 stays put
            settle(150)
            selected = sorted(s.ObjectName for s in Gui.Selection.getSelectionEx(doc.Name))
            check(selected == sorted(sections[1:]),
                  'Loft: the highlight follows the list (%s)' % selected)
            Gui.Selection.removeSelection(doc.Name, sections[2])
            settle(150)
            prompt = child(dock, QtWidgets.QLabel, 'FoamCADPickPrompt').text()
            check(listed(dock, 'sections') == [sections[1]] and prompt.startswith('Pick'),
                  'Loft: unselecting in the canvas removes the row (%s, %r)' % (listed(dock, 'sections'), prompt))
            child(dock, QtWidgets.QRadioButton, 'FoamCADPickTarget_sections').setChecked(True)
            pick(sections[0])
            pick(sections[2])
            rows.setCurrentRow(1)
            child(dock, QtWidgets.QPushButton, 'FoamCADPickUp_sections').click()
            settle(150)
            Gui.Selection.clearSelection()  # an empty click keeps the lists
            settle(150)
            check(listed(dock, 'sections') == sections, 'Loft: an empty click keeps the lists')
            dock._foamcad_request_preview()
            settle(300)
            found = chips()
            names = sorted(c.property('chip') for c in found)
            check(names == ['end', 'start'], 'Loft: Start/End chips sit in the canvas (%s)' % names)
            def start_chip():  # chips are rebuilt as the lists change; look it up each time
                return viewport().findChild(QtWidgets.QComboBox, 'FoamCADChipCombo_start')
            field = dock._foamcad_fields['start'][0]
            if start_chip() is not None:
                start_chip().setCurrentText('Normal')
                settle(150)
                normal = field.currentText()
                field.setCurrentText('G0')
                settle(150)
                back = start_chip().currentText() if start_chip() is not None else None
                check(normal == 'Normal' and back == 'G0',
                      'Loft: the Start chip and the dock field mirror each other (%s, %s)' % (normal, back))
            else:
                check(False, 'Loft: the Start chip has a condition combo')
            new = commit('Loft', dock, before, enter=True)
            if new:
                obj = doc.getObject(new[0])
                check(obj.Shape.isValid() and len(obj.Shape.Solids) == 1,
                      'Loft: the result is one valid solid')

        # ----------------------------------------------------------- Sweep
        dock, before = open_armed('Sweep', 'FoamCAD_Sweep')
        if dock is not None:
            pick('Prof')
            text = status(dock)
            check(listed(dock, 'profiles') == ['Prof'] and 'waiting' in text.lower() and 'path' in text,
                  'Sweep: one profile previews WAITING for the path (%r)' % text)
            child(dock, QtWidgets.QRadioButton, 'FoamCADPickTarget_path').click()
            settle(150)
            pick('Rail')
            check(listed(dock, 'path') == ['Rail'], 'Sweep: the Path target takes the rail (%s)'
                  % listed(dock, 'path'))
            commit('Sweep', dock, before)

        # ------------------------------------------------------------ Fill
        dock, before = open_armed('Fill', 'FoamCAD_SurfaceFill')
        if dock is not None:
            for i in range(1, 5):
                pick('P1', 'Edge%d' % i)
            check(listed(dock, 'boundaries') == ['P1.Edge%d' % i for i in range(1, 5)],
                  'Fill: four boundary edges listed (%s)' % listed(dock, 'boundaries'))
            row = child(dock, QtWidgets.QComboBox, 'FoamCADPick_boundaries_0_continuity')
            check(row is not None and row.currentText() == 'G0', 'Fill: each row has its continuity combo')
            names = sorted(c.property('chip') for c in chips())
            check(names == ['boundaries_%d' % i for i in range(4)],
                  'Fill: a continuity chip at each edge (%s)' % names)
            commit('Fill', dock, before)

        # --------------------------------------------------------- Network
        dock, before = open_armed('Network', 'FoamCAD_SurfaceNetwork')
        if dock is not None:
            for i in range(1, 5):
                pick('P2', 'Edge%d' % i)
            shown = {n for n, (w, _u) in dock._foamcad_fields.items() if w.isVisibleTo(dock)}
            check(shown == {'fill_type'}, 'Network: four boundary edges show Fill type only (%s)'
                  % sorted(shown))
            commit('Network', dock, before, enter=True)

        # ---------------------------------------------------- Blend Surface
        p1, p2 = doc.getObject('P1'), doc.getObject('P2')
        dock, before = open_armed('Blend Surface', 'FoamCAD_SurfaceBlend')
        if dock is not None:
            first, second = edge_index(p1, lambda c: c.x), edge_index(p2, lambda c: -c.x)
            pick('P1', first)
            pick('P2', second)
            check((listed(dock, 'first'), listed(dock, 'second')) == (['P1.' + first], ['P2.' + second]),
                  'Blend Surface: a full First list hands on to Second')
            other = next('Edge%d' % i for i in range(1, 5) if 'Edge%d' % i != second)
            # Since parity wave B/C the blend has optional hold-line slots: a third edge fills the first one,
            # and unselecting it in the canvas takes it out again.
            pick('P2', other)
            check(listed(dock, 'first_hold') == ['P2.' + other] and listed(dock, 'second') == ['P2.' + second],
                  'Blend Surface: a third edge goes to the optional First hold line (%s)' % listed(dock, 'first_hold'))
            Gui.Selection.removeSelection(doc.Name, 'P2', other)
            settle(150)
            check(listed(dock, 'first_hold') == [] and listed(dock, 'second') == ['P2.' + second],
                  'Blend Surface: unselecting the hold line removes only that row (%s)' % listed(dock, 'first_hold'))
            names = sorted(c.property('chip') for c in chips())
            check(len(names) == 2, 'Blend Surface: a tension chip at each edge (%s)' % names)
            commit('Blend Surface', dock, before)

        # ---------------------------------------------------- Esc cancels
        dock, before = open_armed('Esc', 'FoamCAD_Loft')
        if dock is not None:
            model = dock._foamcad_picks[0]
            pick(sections[0])
            pick(sections[1])
            widget = dock._foamcad_fields['solid'][0]
            widget.setFocus()
            QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
            settle(300)
            check(not is_open(dock) and {o.Name for o in doc.Objects} == before[0]
                  and doc.UndoCount == before[1] and not chips(),
                  'Esc closes the armed panel and changes nothing')
            pick(sections[2])
            check(model.refs('sections') == sections[:2], 'after Esc a canvas pick reaches no list')
    finally:
        Gui.Selection.clearSelection()
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        if dock is not None and is_open(dock) and hasattr(dock, '_foamcad_close'):
            dock._foamcad_close()
        App.closeDocument(doc.Name)
        settle()

    print('SUMMARY: %d failed' % len(failed), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
