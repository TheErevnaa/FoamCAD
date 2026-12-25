# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-158 live Qt: the startup recovery prompt does not take Esc from an open tool.

A seeded, integrity-checked checkpoint is offered through the production
show_pending_recovery() while Fillet's options are open on a box edge. No
dialog may appear, Esc must still close Fillet with nothing changed, and
the recovery offer must remain accessible without automatically appearing.
A real click on the recovery statusbar button opens the catalog and may take
the focus. An automatic arrival without a tool open stays back as well;
explicit review remains available. Since BUG-4653 (owner, 2026-12-09) an
automatic arrival builds no dialog at all, it only shows the button; before,
it made a hidden one, which this check used to look for (BUG-4981).
Only the store and watermark are injected (as gui_shell_evidence does);
nothing is restored and no profile watermark persists. Run with
FOAMCAD_DISABLE_RECOVERY_PROMPT=1 so the profile's own checkpoints stay out.
"""
import sys
import os
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _qt_live  # noqa: E402 - BUG-4533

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


def shown_dialogs():
    return [w for w in _qt_live.top_level_widgets() if w.objectName() == 'FoamCADRecoveryDialog' and w.isVisible()]


def arrive():
    # the automatic arrival; the dialog it must not show, and the button it must
    recovery_dialog._DIALOG[0] = None
    result = recovery_dialog.show_pending_recovery()
    settle(1.0)
    return result


def review():
    # a real click on the status bar button; the dialog it opened, if any
    prompt = recovery_dialog._PROMPT[0]
    if prompt is not None and prompt.isVisible():
        QtTest.QTest.mouseClick(prompt, QtCore.Qt.LeftButton)
        end = time.time() + 10
        while time.time() < end and not shown_dialogs():
            settle(0.05)
        settle(0.3)
    return recovery_dialog._DIALOG[0]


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
        before = QtWidgets.QApplication.activeWindow()
        check(arrive() is None and recovery_dialog._DIALOG[0] is None and not shown_dialogs(),
              'the prompt stays back while Fillet is open')
        prompt = recovery_dialog._PROMPT[0]
        check(prompt is not None and prompt.isVisible() and '(1)' in prompt.text(), 'the seeded checkpoint is offered')
        active = QtWidgets.QApplication.activeWindow()
        check(active is before and active is not None, 'the prompt does not take the active window (%s)'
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
        check(not shown_dialogs(), 'automatic recovery stays deferred after Fillet ends')
        prompt = recovery_dialog._PROMPT[0]
        check(prompt is not None and prompt.isVisible(), 'deferred recovery stays accessible in the status bar')
        active = QtWidgets.QApplication.activeWindow()
        check(active is before, 'the late prompt does not take the active window (BUG-1500) (%s)'
              % (active.objectName() if active is not None else None))
        dialog = review()
        check(dialog is not None and dialog.isVisible(), 'explicit Recovery statusbar click opens the preserved catalog')
        table = dialog.findChild(QtWidgets.QTreeWidget, 'FoamCADRecoveryCandidates') if dialog else None
        check(table is not None and table.topLevelItemCount() == 1, 'the prompt lists the seeded checkpoint')
        check(dialog is not None and QtWidgets.QApplication.activeWindow() is dialog,
              'explicit review can activate Recovery')
        check(len(store.pending().records) == 1, 'deferral and review retain the checkpoint')
        if dialog is not None:
            dialog.reject()
            settle(0.3)

        # ---- No-tool authoring remains deferred; explicit review can reopen it.
        before = QtWidgets.QApplication.activeWindow()
        check(arrive() is None and not shown_dialogs() and QtWidgets.QApplication.activeWindow() is before,
              'no-tool automatic arrival does not interrupt an authored document (%s, before %s)'
              % (QtWidgets.QApplication.activeWindow(), before))
        dialog = review()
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
