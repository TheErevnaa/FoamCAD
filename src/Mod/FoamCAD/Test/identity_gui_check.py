# SPDX-License-Identifier: LGPL-2.1-or-later
"""Check References in the live GUI (CR-03 / Q14, BUG-651).

Run with ``Distribution/gui_evidence.py --script Test/identity_gui_check.py``.

Fixture: a 40 x 20 x 10 mm box with its +X face tagged as the region "Inlet"; the body is then replaced
by one with a 15 x 4 mm slot through that face, which splits it into two fragments.

1. The ribbon button and the command exist.
2. Untouched model: the panel lists the member as SAME; Esc leaves the undo stack and the revision alone.
3. After the slot: the panel lists SPLIT with 2 candidates, a candidate picker and Accept / Reject / Keep dangling.
   Selecting the row draws the old-location box and the candidate outlines in the 3D view.
4. Done with nothing decided is refused and changes nothing; the panel stays open.
5. Esc with a decision chosen changes nothing (the member is still SPLIT afterwards).
6. Accept + Done: ONE undo step; the region now holds the two fragments (a fresh check shows both SAME);
   DOC.HISTORY.UNDO restores the old member (SPLIT again).
7. Enter in the list applies the same way (one undo step).
8. The read-only check adds no undo step and no revision.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle  # noqa: E402
import sys
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtTest, QtWidgets

failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle():
    QtWidgets.QApplication.processEvents()
    wait_idle()
    Gui.updateGui()


def run():
    for candidate in (Path(__file__).resolve().parent if '__file__' in globals() else None,
                      Path(App.getHomePath()) / 'Mod' / 'FoamCAD'):
        if candidate is not None and (candidate / 'foamcad').exists():
            sys.path.insert(0, str(candidate))
            break
    from foamcad.facade import ExecutionMode
    from Gui import commands

    doc = App.newDocument('IdentityGui')
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    window = Gui.getMainWindow()
    settle()

    def option_dock():
        return window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')

    def tree():
        dock = option_dock()
        return None if dock is None else dock.findChild(QtWidgets.QTreeWidget, 'FoamCADIdentityList')

    def preview():
        result = _settled(commands.invoke('SEMANTIC.REFERENCES.CHECK', mode=ExecutionMode.DRY_RUN))
        for art in result.artifacts:
            if art.kind == 'reference_identity':
                return art.payload
        return {'regions': []}

    def statuses():
        return [m['status'] for r in preview()['regions'] for m in r['members']]

    def members():
        return sorted(m['key'] for r in preview()['regions'] for m in r['members'])

    def open_panel():
        Gui.runCommand('FoamCAD_CheckReferences')
        settle()
        settle()
        return option_dock()

    def status_text():
        label = window.findChild(QtWidgets.QLabel, 'FoamCADOptionsStatus')
        return label.text() if label is not None else ''

    def choose(widget, text):
        index = widget.findText(text)
        widget.setCurrentIndex(index)
        settle()
        return index

    # 1. Ribbon and command.
    buttons = window.findChildren(QtWidgets.QToolButton, 'FoamCADRibbon_FoamCAD_CheckReferences')
    check(len(buttons) == 1, 'ribbon has the Check References button (%d)' % len(buttons))
    check(Gui.listCommands().count('FoamCAD_CheckReferences') == 1, 'FoamCAD_CheckReferences is a registered command')

    # Fixture.
    # A shape without a history, as an import has: the names of a modelled body follow a cut by themselves (PLAN-038)
    def plain(shape):
        bare = Part.Shape()
        bare.importBrepFromString(shape.exportBrepToString())
        return bare

    box = doc.addObject('Part::Feature', 'Box')
    box.Shape = plain(Part.makeBox(40, 20, 10))
    doc.recompute()
    face = next('Box.Face%d' % i for i, f in enumerate(box.Shape.Faces, 1)
                if abs(f.CenterOfMass.x - 40.0) < 1e-9 and abs(abs(f.normalAt(0, 0).x) - 1) < 1e-9)
    tagged = _settled(commands.invoke('SEM.SURFACE.CREATE', name='Inlet', role='inlet', members=[face]))
    check(tagged is not None and tagged.succeeded, 'the +X face is tagged Inlet (%s)' % getattr(tagged, 'message', ''))
    settle()

    # 2. Untouched model: SAME, Esc changes nothing.
    undo = doc.UndoCount
    dock = open_panel()
    check(dock is not None and tree() is not None, 'the Check References dock opens with its list')
    check(tree() is not None and tree().topLevelItemCount() == 1 and tree().topLevelItem(0).text(2) == 'SAME',
          'untouched model: one member, SAME (%s)' % (tree().topLevelItem(0).text(2) if tree() and tree().topLevelItemCount() else None))
    tree().setFocus()
    settle()
    QtTest.QTest.keyClick(tree(), QtCore.Qt.Key_Escape)
    settle()
    check(option_dock() is None or not option_dock().isVisible(), 'Esc closes the panel')
    check(doc.UndoCount == undo, 'opening and cancelling the panel adds no undo step (%d -> %d)' % (undo, doc.UndoCount))

    # The slot: the body comes back with a slot through the tagged face. PLAN-038: the window lets the name follow to
    # both pieces by itself and leaves an inlet for review; the split list is for what was changed without it.
    facade = commands.session(doc)

    def slot():
        box.Shape = plain(box.Shape.cut(Part.makeBox(15, 4, 12, App.Vector(30, 8, -1))))
        doc.recompute()
        settle()

    whole = plain(box.Shape)
    slot()
    review = [r.review_state.value for r in facade._regions.regions.values()]
    check(statuses() == ['same', 'same'] and review == ['pending_review'],
          'the name follows to both pieces and waits for review (%s, %s)' % (statuses(), review))
    box.Shape = whole
    doc.recompute()
    settle()
    for r in list(facade._regions.regions.values()):
        _settled(commands.invoke('SEM.REGION.DELETE', regions=[str(r.sem_id)], force=True))
    face = next('Box.Face%d' % i for i, f in enumerate(box.Shape.Faces, 1) if abs(f.CenterOfMass.x - 40.0) < 1e-9)
    _settled(commands.invoke('SEM.SURFACE.CREATE', name='Inlet', role='inlet', members=[face]))
    settle()
    facade.follow_names = lambda: None
    slot()

    # 3. SPLIT with two candidates.
    undo_open = None
    dock = open_panel()
    undo_open = doc.UndoCount  # any "native changes" checkpoint has been taken by now
    t = tree()
    row_status = t.topLevelItem(0).text(2) if t is not None and t.topLevelItemCount() else None
    check(row_status == 'SPLIT', 'after the slot the member is SPLIT (%s)' % row_status)
    panel = getattr(dock, '_foamcad_identity_panel', None)
    row = panel.rows[0] if panel and panel.rows else None
    check(row is not None and len(row.candidates) == 2, 'SPLIT lists two candidate faces (%s)' % (len(row.candidates) if row else None))
    check(row is not None,
          'candidate areas: %s' % ([round(c['area'], 6) for c in row.candidates] if row else None))
    picker = t.itemWidget(t.topLevelItem(0), 4)
    decision = t.itemWidget(t.topLevelItem(0), 5)
    check(picker is not None and picker.count() == 3 and picker.itemText(0).startswith('all 2 fragments'),
          'the candidate picker offers all fragments and each one (%s)' % ([picker.itemText(i) for i in range(picker.count())] if picker else None))
    check(decision is not None and [decision.itemText(i) for i in range(decision.count())] == ['Undecided', 'Accept', 'Reject', 'Keep dangling'],
          'the decision list is Undecided / Accept / Reject / Keep dangling')
    check(panel is not None and panel.overlay._node is not None, 'selecting the row draws the old location and the candidates in the 3D view')
    detail = window.findChild(QtWidgets.QLabel, 'FoamCADIdentityDetail')
    check(detail is not None and 'SPLIT' in detail.text() and 'candidate' in detail.text(), 'the detail text names the status and candidates')

    # 4. Done with nothing decided is refused.
    before = members()
    option_dock()._foamcad_apply_button.click()
    settle()
    check(option_dock() is not None and option_dock().isVisible(), 'Done with nothing decided keeps the panel open')
    check(doc.UndoCount == undo_open and members() == before, 'and changes nothing (undo %d -> %d)' % (undo_open, doc.UndoCount))

    # 5. Esc with a decision chosen.
    choose(decision, 'Accept')
    t.setFocus()
    settle()
    QtTest.QTest.keyClick(t, QtCore.Qt.Key_Escape)
    settle()
    check(option_dock() is None or not option_dock().isVisible(), 'Esc closes the panel with a decision chosen')
    check(doc.UndoCount == undo_open and statuses() == ['split'],
          'Esc applied nothing: still SPLIT, undo %d -> %d (%s)' % (undo_open, doc.UndoCount, statuses()))
    check(panel.overlay._node is None, 'the 3D markers are gone after Esc')

    # 6. Accept + Done.
    dock = open_panel()
    t = tree()
    decision = t.itemWidget(t.topLevelItem(0), 5)
    choose(decision, 'Accept')
    undo_before = doc.UndoCount
    keep = next((b for b in option_dock().findChildren(QtWidgets.QCheckBox) if b.text() == 'Keep tool open'), None)
    keep_open = keep is not None and keep.isChecked()
    option_dock()._foamcad_apply_button.click()
    settle()
    check(doc.UndoCount == undo_before + 1, 'Accept + Done is ONE undo step (%d -> %d)' % (undo_before, doc.UndoCount))
    after = statuses()
    check(after == ['same', 'same'], 'the region now holds the two fragments, both SAME (%s)' % after)
    # D9 (owner, 2026-11-19) C14: with Keep tool open ticked (every tool's default) the panel stays after Done
    shown = option_dock() is not None and option_dock().isVisible()
    check(keep is not None and shown == keep_open,
          'Done follows Keep tool open (ticked %s): the panel %s' % (keep_open, 'stays open' if shown else 'closed'))
    result = _settled(commands.invoke('DOC.HISTORY.UNDO'))
    settle()
    check(result is not None and result.succeeded and statuses() == ['split'],
          'one undo restores the old member (SPLIT again): %s' % statuses())

    # 7. Enter applies the same way.
    dock = open_panel()
    t = tree()
    choose(t.itemWidget(t.topLevelItem(0), 5), 'Accept')
    undo_before = doc.UndoCount
    t.setFocus()
    settle()
    QtTest.QTest.keyClick(t, QtCore.Qt.Key_Return)
    for _ in range(5):
        settle()
    check(doc.UndoCount == undo_before + 1 and statuses() == ['same', 'same'],
          'Enter applies the decision as one undo step (%d -> %d, %s)' % (undo_before, doc.UndoCount, statuses()))

    # 8. The read-only check adds nothing.
    undo_before = doc.UndoCount
    head = commands.session(doc).head
    statuses()
    check(doc.UndoCount == undo_before and commands.session(doc).head == head,
          'the read-only check adds no undo step and no revision')

    if option_dock() is not None:
        option_dock()._foamcad_close()
    App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:
    import traceback
    traceback.print_exc()
    failed.append('raised %r' % exc)
finally:
    print('IDENTITY GUI CHECK: %s' % ('FAILED: %s' % failed if failed else 'PASSED'), flush=True)
if failed:
    raise RuntimeError('identity GUI check failed: %s' % failed)
