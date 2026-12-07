# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-158 live Qt: the startup recovery prompt does not take Esc from an open tool.

A seeded, integrity-checked checkpoint is offered through the production
show_pending_recovery() while Fillet's options are open on a box edge. The
dialog must stay back, Esc must still close Fillet with nothing changed, and
the recovery offer must remain accessible without automatically appearing.
A real click on the recovery statusbar button explicitly opens the preserved
catalog. With authoring already started, no-tool automatic arrival also stays
back; explicit review remains available.
Only the store and watermark are injected (as gui_shell_evidence does);
nothing is restored and no profile watermark persists. Run with
FOAMCAD_DISABLE_RECOVERY_PROMPT=1 so the profile's own checkpoints stay out.
"""
import tempfile
import time

import FoamApp as App
import FoamGui as Gui
import shiboken6
from PySide6 import QtCore, QtTest, QtWidgets

from foamcad.release import RecoveryStore
from Gui import options_host, recovery_dialog

app = QtWidgets.QApplication.instance()
failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle(seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


doc = App.newDocument('RecoveryToolFocus')
box = doc.addObject('Part::Box', 'Block')
doc.recompute()
Gui.activeDocument().activeView().viewAxonometric()
Gui.activeDocument().activeView().fitAll()

original = (recovery_dialog._store, recovery_dialog._watermark,
            recovery_dialog._set_watermark, recovery_dialog._DIALOG[0])
original_prompt = recovery_dialog._PROMPT[0]
original_used = recovery_dialog._STARTUP_USED[0]
dialog = None
try:
    with tempfile.TemporaryDirectory(prefix='foamcad-bug158-') as folder:
        store = RecoveryStore(folder, clock_ns=lambda: 101)
        store.checkpoint(doc, reason='BUG-158 seeded checkpoint')
        recovery_dialog._store = lambda: store
        recovery_dialog._watermark = lambda: 0
        recovery_dialog._set_watermark = lambda _value: None

        # ---- With Fillet open, the prompt waits and Esc still cancels.
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, box.Name, 'Edge1')
        Gui.runCommand('FoamCAD_Fillet')
        settle(0.5)
        dock = options_host._find()
        check(dock is not None and dock.isVisible(), 'Fillet opens its options')
        recovery_dialog._DIALOG[0] = None
        dialog = recovery_dialog.show_pending_recovery()
        settle(1.0)
        check(dialog is not None, 'the seeded checkpoint is offered')
        check(dialog is not None and not dialog.isVisible(), 'the prompt stays back while Fillet is open')
        active = QtWidgets.QApplication.activeWindow()
        check(active is not dialog, 'the prompt does not take the active window (%s)'
              % (active.objectName() if active is not None else None))
        focus = QtWidgets.QApplication.focusWidget()
        QtTest.QTest.keyClick(focus if focus is not None and dock.isAncestorOf(focus) else dock, QtCore.Qt.Key_Escape)
        settle(0.3)
        if shiboken6.isValid(dock) and dock.isVisible():
            # The first Esc in a field reverts a pending edit; the next closes the tool.
            focus = QtWidgets.QApplication.focusWidget()
            QtTest.QTest.keyClick(focus if focus is not None and dock.isAncestorOf(focus) else dock,
                                  QtCore.Qt.Key_Escape)
            settle(0.3)
        check(not shiboken6.isValid(dock) or not dock.isVisible(), 'Esc closes Fillet')
        check([o.Name for o in doc.Objects] == ['Block'], 'Esc leaves the model unchanged')
        settle(1.0)
        check(dialog is not None and not dialog.isVisible(), 'automatic recovery stays deferred after Fillet ends')
        prompt = recovery_dialog._PROMPT[0]
        check(prompt is not None and prompt.isVisible(), 'deferred recovery stays accessible in the status bar')
        active = QtWidgets.QApplication.activeWindow()
        check(active is not dialog, 'the late prompt does not take the active window (BUG-1500) (%s)'
              % (active.objectName() if active is not None else None))
        table = dialog.findChild(QtWidgets.QTreeWidget, 'FoamCADRecoveryCandidates') if dialog else None
        check(table is not None and table.topLevelItemCount() == 1, 'the prompt lists the seeded checkpoint')
        if prompt is not None and prompt.isVisible():
            QtTest.QTest.mouseClick(prompt, QtCore.Qt.LeftButton)
            settle(0.3)
        check(dialog is not None and dialog.isVisible(), 'explicit Recovery statusbar click opens the preserved catalog')
        check(QtWidgets.QApplication.activeWindow() is dialog, 'explicit review can activate Recovery')
        check(len(store.pending().records) == 1, 'deferral and review retain the checkpoint')
        if dialog is not None:
            dialog.reject()
            settle(0.3)

        # ---- No-tool authoring remains deferred; explicit review can reopen it.
        recovery_dialog._DIALOG[0] = None
        dialog = recovery_dialog.show_pending_recovery()
        settle(0.3)
        check(dialog is not None and not dialog.isVisible(), 'no-tool automatic arrival does not interrupt an authored document')
        prompt = recovery_dialog._PROMPT[0]
        if prompt is not None and prompt.isVisible():
            QtTest.QTest.mouseClick(prompt, QtCore.Qt.LeftButton)
            settle(0.3)
        check(dialog is not None and dialog.isVisible(), 'Later retains explicit recovery review')
        if dialog is not None:
            dialog.reject()
            settle(0.3)
finally:
    if dialog is not None and shiboken6.isValid(dialog):
        dialog.reject()
    prompt = recovery_dialog._PROMPT[0]
    if prompt is not original_prompt and prompt is not None and shiboken6.isValid(prompt):
        Gui.getMainWindow().statusBar().removeWidget(prompt)
        prompt.hide()
        prompt.deleteLater()
    recovery_dialog._PROMPT[0] = original_prompt
    recovery_dialog._STARTUP_USED[0] = original_used
    (recovery_dialog._store, recovery_dialog._watermark,
     recovery_dialog._set_watermark, recovery_dialog._DIALOG[0]) = original

App.closeDocument(doc.Name)
print('RECOVERY TOOL FOCUS GUI: %s failures' % len(failed), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
