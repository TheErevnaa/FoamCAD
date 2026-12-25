# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-60 live Qt: Thickness (CAD.SHELL) on the Porsche benchmark body from the GUI.

A copy of the Porsche BODY_OML_Arched (two fused lofts minus four arches,
ISSUE-35), where OCCT's Part::Thickness fails, is shelled from the ribbon:
the rear panel is picked in the 3D selection, FoamCAD_Shell opens its options,
Thickness 2 mm Inward is set, Esc cancels with nothing changed, Cancel in the
job bar ends the running shell with nothing changed (BUG-5044), Done commits one
undo step. The opened wall is gone and the side walls stay (point probes,
ISSUE-35). The Feature Browser's Edit dimension then thickens it to 3 mm as one
undo step, and Undo restores 2 mm. Undo and Redo bring the shapes back without
computing them; where they cannot, the rebuild runs in a worker and the window
answers (BUG-5090; more in bug5090_undo_rebuild_gui_check.py).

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
from foamcad.facade.history import forget_states
from Gui import job_host, options_host

ROOT = "C:/N" if os.path.isdir("C:/N/FoamCAD/Plan/artifacts") else "N:"   # C:/N: the copy on the test machines
PORSCHE = Path(os.environ.get("FOAMCAD_PLAN_ARTIFACTS") or ROOT + "/FoamCAD/Plan/artifacts") \
    / "porsche911-benchmark-20260930" / "scratch" / "pre_rb.FCStd"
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
    check(False, 'the model file is there: %s is missing, nothing was measured (BUG-4452)' % PORSCHE)
    raise SystemExit(1)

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


def model():
    """Name, visibility and shape of every object, and the undo list."""
    return ({o.Name: (o.Visibility, o.Shape.hashCode() if hasattr(o, 'Shape') else None) for o in doc.Objects},
            list(doc.UndoNames))


def step(command):
    """Run Undo or Redo; the longest time the window did not answer, until nothing is left to do."""
    beats = []
    beat = QtCore.QTimer()
    beat.setInterval(20)
    beat.timeout.connect(lambda: beats.append(time.perf_counter()))
    beat.start()
    settle(0.2)
    Gui.runCommand(command, 0)
    settle(1.0)
    ended = wait_idle(600.0)
    settle(1.0)
    beat.stop()
    return ended, max(b - a for a, b in zip(beats, beats[1:]))


def differs(now, then):
    return sorted(n for n in set(now[0]) | set(then[0]) if now[0].get(n) != then[0].get(n))


def stale():
    return [o.Name for o in doc.Objects if 'Touched' in o.State or 'Invalid' in o.State]


def brings_back(command, then, label):
    """Undo or Redo: at once, the very same shapes and visibility, nothing left to compute."""
    ended, gap = step(command)
    check(ended and gap < 2.0, '%s: the window answers (longest gap %.0f ms)' % (label, gap * 1000))
    now = model()
    check(not differs(now, then) and now[1] == then[1] and not stale(),
          '%s: the shapes, visibility and undo list of that step (differ %r, undo %r, stale %r)'
          % (label, differs(now, then), now[1] == then[1], stale()))


def sizes():
    return {o.Name: (len(o.Shape.Faces), o.Shape.Volume) for o in doc.Objects if getattr(o, 'Shape', None) is not None
            and not o.Shape.isNull() and o.Shape.Solids}


def as_large(now, then):
    return set(now) == set(then) and all(now[n][0] == then[n][0]
                                         and abs(now[n][1] - then[n][1]) <= 1e-6 * abs(then[n][1]) for n in now)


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

# ---- Done, then Cancel in the job bar while it computes (BUG-5044).
dock = pick()
dock._foamcad_fields['thickness'][0].setValue(2.0)
dock._foamcad_fields['direction'][0].setCurrentText('Inward')
untouched = model()
beats = []
beat = QtCore.QTimer()
beat.setInterval(20)
beat.timeout.connect(lambda: beats.append(time.perf_counter()))
beat.start()
receipt = dock._foamcad_apply()
settle(10.0)
bar = window.findChild(QtWidgets.QWidget, 'FoamCADJobBar')
cancel = window.findChild(QtWidgets.QAbstractButton, 'FoamCADJobBarCancel')
check(bool(job_host.host().jobs()) and bar is not None and bar.isVisible(),
      'the job bar shows the running shell (%r)' % (job_host.host().label.text() if bar is not None else None))
check(cancel is not None and cancel.isVisible() and cancel.isEnabled(), 'the job bar offers Cancel')
snap('porsche-shell-running')
if cancel is not None:
    QtTest.QTest.mouseClick(cancel, QtCore.Qt.LeftButton)
    started = time.perf_counter()
    check(wait_idle(60.0), 'Cancel ends the running shell (%.1f s)' % (time.perf_counter() - started))
settle(1.0)
beat.stop()
longest = max(b - a for a, b in zip(beats, beats[1:]))
check(longest < 2.0, 'the window answered while the shell ran and ended (longest gap %.0f ms)' % (longest * 1000))
now = model()
check(now == untouched, 'Cancel leaves every object, its shape and visibility and the undo list unchanged (%r)'
      % ([n for n in set(now[0]) | set(untouched[0]) if now[0].get(n) != untouched[0].get(n)] + now[1]))
result = getattr(receipt, 'result', None)
check(result is None or not result.succeeded, 'the cancelled shell did not commit (%s)' % getattr(result, 'message', None))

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
            seen['value'] = dialog.findChild(QtWidgets.QDoubleSpinBox).value()
            dialog.findChild(QtWidgets.QDoubleSpinBox).setValue(3.0)
            dialog.accept()

        undo_before = len(doc.UndoNames)
        at2, large2 = model(), sizes()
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
        at3 = model()
        brings_back('Std_Undo', at2, 'Undo')
        check(abs(skin.ShellThickness.Value - 2.0) < 1e-9 and skin.Shape.isValid(), 'one Undo restores 2 mm')
        brings_back('Std_Redo', at3, 'Redo')

        # ---- With no state on record the shapes are computed again: in a worker, with the job bar.
        forget_states(doc)
        undone = len(doc.UndoNames)
        ended, gap = step('Std_Undo')
        check(ended and gap < 2.0, 'a rebuild after Undo leaves the window answering (longest gap %.0f ms)' % (gap * 1000))
        check(as_large(sizes(), large2) and not stale(), 'it ends at the 2 mm shell (stale %r)' % stale())
        check(len(doc.UndoNames) == undone - 1 and len(doc.RedoNames) == 1, 'it adds no undo step and keeps Redo')

App.closeDocument(doc.Name)
shutil.rmtree(folder, ignore_errors=True)
print('SHELL BENCHMARK GUI: %s failures' % len(failed), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
