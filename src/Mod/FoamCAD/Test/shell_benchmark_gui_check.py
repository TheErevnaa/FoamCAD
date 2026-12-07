# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-60 live Qt: Thickness (CAD.SHELL) on the Porsche benchmark body from the GUI.

A copy of the Porsche BODY_OML_Arched (two fused lofts minus four arches,
ISSUE-35), where OCCT's Part::Thickness fails, is shelled from the ribbon:
the rear panel is picked in the 3D selection, FoamCAD_Shell opens its options,
Thickness 2 mm Inward is set, Esc cancels with nothing changed, Done commits
one undo step. The opened wall is gone and the side walls stay (point probes,
ISSUE-35). The Feature Browser's Edit dimension then thickens it to 3 mm as one
undo step, and Undo restores 2 mm.

Run with FOAMCAD_DISABLE_RECOVERY_PROMPT=1 (BUG-158). The benchmark file is
copied first; the Plan artifact is never opened in place.
"""
from job_wait import resolve, wait_idle  # noqa: E402
import os
import shutil
import tempfile
import time
import traceback
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import shiboken6
from PySide6 import QtCore, QtTest, QtWidgets

from foamcad.cad.closed_shell import wall_point
from Gui import options_host

PORSCHE = Path(r"N:\FoamCAD\Plan\artifacts\porsche911-benchmark-20260930\scratch\pre_rb.FCStd")
out = Path(os.environ.get('FOAMCAD_SHELL_BENCHMARK_OUT', os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-shell_benchmark_gui_check"))).resolve()
out.mkdir(parents=True, exist_ok=True)
app = QtWidgets.QApplication.instance()
window = Gui.getMainWindow()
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


def snap(name):
    Gui.activeDocument().activeView().fitAll()
    Gui.activeDocument().activeView().saveImage(str(out / (name + '.png')), 1200, 800, 'Current')


def probes(skin, body, opened, t, kept):
    gone = all(not skin.isInside(wall_point(body.Faces[i - 1], t, True), 1e-6, True) for i in opened)
    stay = all(skin.isInside(wall_point(body.Faces[i - 1], t, True), 1e-6, True) for i in kept)
    return gone, stay


def answer_modal(fill):
    def poll():
        modal = app.activeModalWidget()
        if modal is None:
            QtCore.QTimer.singleShot(50, poll)
            return
        try:
            fill(modal)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            modal.reject()
    QtCore.QTimer.singleShot(50, poll)


if not PORSCHE.exists():
    print('[SKIP] %s is not on this machine' % PORSCHE, flush=True)
    raise SystemExit(0)

folder = tempfile.mkdtemp(prefix='foamcad-sm60-gui-')
doc = App.openDocument(str(shutil.copy(PORSCHE, Path(folder) / PORSCHE.name)))
App.setActiveDocument(doc.Name)
Gui.activeDocument().activeView().viewAxonometric()
body_obj = doc.getObject('BODY_OML_Arched')
body = body_obj.Shape
planes = [i for i, f in enumerate(body.Faces, 1) if f.Surface.TypeId == 'Part::GeomPlane']
rear = min(planes, key=lambda i: body.Faces[i - 1].CenterOfMass.x)
side = [i for i in planes if abs(body.Faces[i - 1].CenterOfMass.y) > 500][:2]
before = {o.Name for o in doc.Objects}


def pick():
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, body_obj.Name, 'Face%d' % rear)
    settle(0.3)
    Gui.runCommand('FoamCAD_Shell')
    settle(0.5)
    return options_host._find()


# ---- Options, then Esc.
dock = pick()
check(dock is not None, 'Shell opens its options on the picked rear panel')
fields = dock._foamcad_fields if dock is not None else {}
check(set(fields) >= {'thickness', 'direction', 'openings'}, 'Thickness, Wall and Openings are in the panel')
check(fields and fields['openings'][0].currentText() == 'Selected faces', 'Openings defaults to the picked faces')
if dock is not None:
    focus = QtWidgets.QApplication.focusWidget()
    QtTest.QTest.keyClick(focus if focus is not None and dock.isAncestorOf(focus) else dock, QtCore.Qt.Key_Escape)
    settle(0.3)
    if shiboken6.isValid(dock) and dock.isVisible():
        focus = QtWidgets.QApplication.focusWidget()
        QtTest.QTest.keyClick(focus if focus is not None and dock.isAncestorOf(focus) else dock, QtCore.Qt.Key_Escape)
        settle(0.3)
check(not shiboken6.isValid(dock) or not dock.isVisible(), 'Esc closes Shell')
check({o.Name for o in doc.Objects} == before, 'Esc leaves the model unchanged')

# ---- Done: 2 mm inward, the rear panel open.
dock = pick()
dock._foamcad_fields['thickness'][0].setValue(2.0)
dock._foamcad_fields['direction'][0].setCurrentText('Inward')
undo_before = len(doc.UndoNames)
started = time.perf_counter()
result = resolve(dock._foamcad_apply())
took = time.perf_counter() - started
settle(0.5)
skin = doc.getObject(result.created[-1].identifier) if result is not None and result.created else None
check(result is not None and result.succeeded, 'Done commits the shell (%.1f s): %s'
      % (took, getattr(result, 'message', None)))
evidence = next((a.payload for a in (result.artifacts if result else ()) if a.kind == 'open_shell_fallback'), {})
print('method: %s' % evidence.get('method'), flush=True)
if skin is not None:
    shape = skin.Shape
    check(shape.isValid() and len(shape.Solids) == 1, 'the skin is one valid solid (%d)' % len(shape.Solids))
    gone, stay = probes(shape, body, [rear], 2.0, side)
    check(gone and stay, "the rear panel's wall is gone and the side walls stay")
    check(abs(skin.ShellThickness.Value - 2.0) < 1e-9, 'ShellThickness records 2 mm')
check(len(doc.UndoNames) == undo_before + 1, 'Done is one undo step (%d -> %d)' % (undo_before, len(doc.UndoNames)))
snap('porsche-shell-2mm')

# ---- Feature Browser: Edit dimension 3 mm, one undo step, Undo restores.
if skin is not None:
    Gui.runCommand('FoamCAD_FeatureBrowser')
    settle(1.0)
    browser = window.findChild(QtWidgets.QDockWidget, 'FoamCADFeatureBrowser')
    tree = browser._foamcad_tree if browser is not None else None
    item = None
    for index in range(tree.topLevelItemCount() if tree is not None else 0):
        node = tree.topLevelItem(index)
        if node.data(0, QtCore.Qt.UserRole) == skin.Name:
            item = next((node.child(i) for i in range(node.childCount())
                         if node.child(i).text(0) == 'ShellThickness'), None)
    check(item is not None, "the Feature Browser lists the skin's ShellThickness")
    if item is not None:
        seen = {}
        tree.setCurrentItem(item)

        def fill(dialog):
            seen['value'] = dialog.doubleValue()
            dialog.setDoubleValue(3.0)
            dialog.accept()

        undo_before = len(doc.UndoNames)
        answer_modal(fill)
        next(b for b in browser.findChildren(QtWidgets.QPushButton) if b.text() == 'Edit dimension').click()
        # W7-X35: the edit runs on the worker (2D.2) and the boolean-tree skin rebuilds for minutes; wait for it.
        check(wait_idle(600.0), 'the ShellThickness edit finishes')
        settle(1.0)
        shape = skin.Shape
        gone, stay = probes(shape, body, [rear], 3.0, side)
        deeper = all(shape.isInside(wall_point(body.Faces[i - 1], 2 * 2.0 + 0.9, True), 1e-6, True) for i in side)
        check(abs(float(seen.get('value', 0)) - 2.0) < 1e-9, 'Edit dimension opens at 2 mm (%s)' % seen.get('value'))
        check(abs(skin.ShellThickness.Value - 3.0) < 1e-9 and shape.isValid() and gone and stay and deeper,
              'ShellThickness 3 mm rebuilds a valid open skin whose walls reach the new depth '
              '(valid %s, opened %s, kept %s, deeper %s)' % (shape.isValid(), gone, stay, deeper))
        check(len(doc.UndoNames) == undo_before + 1, 'the edit is one undo step')
        snap('porsche-shell-3mm')
        Gui.runCommand('Std_Undo', 0)
        settle(1.0)
        check(abs(skin.ShellThickness.Value - 2.0) < 1e-9 and skin.Shape.isValid(), 'one Undo restores 2 mm')

App.closeDocument(doc.Name)
shutil.rmtree(folder, ignore_errors=True)
print('SHELL BENCHMARK GUI: %s failures' % len(failed), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
