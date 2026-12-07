# SPDX-License-Identifier: LGPL-2.1-or-later
"""Render the live Pull handle end-on and oblique (LIVE-006 acceptance evidence).

Runs under Distribution/gui_evidence.py, so the images come out of the real
View3DInventor with its real GL context -- the only place the label's contrast
and the handle's occlusion can actually be judged.
"""
import os
import sys
import tempfile
import traceback
from pathlib import Path

OUT = (os.environ.get('FOAMCAD_LIVE006_OUT')
       or tempfile.mkdtemp(prefix='foamcad-live006-'))
PASS = 0
FAIL = 0


def ok(label, condition, detail=''):
    global PASS, FAIL
    if condition:
        PASS += 1
        print('[PASS] %s %s' % (label, detail))
    else:
        FAIL += 1
        print('[FAIL] %s %s' % (label, detail))
    sys.stdout.flush()


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    here = Path(__file__).resolve().parents[1]
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))
    from Gui.options_host import DOCK_NAME

    doc = FoamApp.newDocument('Live006')
    FoamApp.setActiveDocument(doc.Name)
    box = doc.addObject('Part::Box', 'Block')
    box.Length = 30.0
    box.Width = 30.0
    box.Height = 20.0
    doc.recompute()
    QtWidgets.QApplication.processEvents()

    view = FoamGui.activeDocument().activeView()
    view.viewTop()          # camera down -Z; the top face's pull axis is end-on
    view.fitAll()
    QtWidgets.QApplication.processEvents()

    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, box.Name, 'Face6')
    QtWidgets.QApplication.processEvents()
    FoamGui.runCommand('FoamCAD_Pull')
    for _ in range(40):
        QtWidgets.QApplication.processEvents()

    window = FoamGui.getMainWindow()
    dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME)
    handle = getattr(dock, '_foamcad_handle', None) if dock else None
    ok('handle attached', handle is not None)
    if handle is None:
        return

    ok('axis is end-on in the top view', handle.end_on(),
       'end_on=%s' % handle.end_on())
    ok('affordance offered while end-on', handle.oblique_button.isVisible())
    print('label text: %r' % ([(key, e.caption.text(), e.edit.text(), e.units.text())
                                for key, e in getattr(handle.layer, 'entries', {}).items()],))
    sys.stdout.flush()

    end_on_png = os.path.join(OUT, 'live006-end-on.png')
    view.saveImage(end_on_png, 1400, 900, 'Current')
    ok('end-on render captured', os.path.exists(end_on_png), end_on_png)

    # Now the affordance's own action, then the settled re-check.
    view.viewIsometric()
    view.fitAll()
    for _ in range(40):
        QtWidgets.QApplication.processEvents()
    handle.refresh_oblique()
    QtWidgets.QApplication.processEvents()

    ok('axis no longer end-on after the switch', not handle.end_on())
    ok('affordance withdrawn once the camera settles (LIVE-006)',
       not handle.oblique_button.isVisible(),
       'visible=%s' % handle.oblique_button.isVisible())

    oblique_png = os.path.join(OUT, 'live006-oblique.png')
    view.saveImage(oblique_png, 1400, 900, 'Current')
    ok('oblique render captured', os.path.exists(oblique_png), oblique_png)

    close = getattr(dock, '_foamcad_close', None)
    if close:
        close()
    QtWidgets.QApplication.processEvents()
    FoamApp.closeDocument(doc.Name)


try:
    main()
except Exception:
    FAIL += 1
    print('[FAIL] render check raised')
    traceback.print_exc()

print('%d passed, %d failed' % (PASS, FAIL))
sys.stdout.flush()

if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(1 if FAIL else 0)
