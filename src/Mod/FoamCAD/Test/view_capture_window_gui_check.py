# SPDX-License-Identifier: LGPL-2.1-or-later
"""ISSUE-31: view_capture target="window" grabs the whole main window (tree,
panels, ribbon) through Qt, not only the 3D view."""
import os
import tempfile
from pathlib import Path
import FoamApp as App
import FoamGui as Gui
from PySide6 import QtGui, QtWidgets
from Gui.agent_session import capture_view
from foamcad.agent.errors import CadApiError

out = Path(os.environ.get('FOAMCAD_VIEW_CAPTURE_OUT') or os.environ.get('P24_CHECK_EVIDENCE') or tempfile.mkdtemp()).resolve()
out.mkdir(parents=True, exist_ok=True)
failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def colours(path):
    image = QtGui.QImage(str(path))
    step = max(1, image.width() // 240)  # finer than a letter: a coarse grid falls between the flat areas' icons
    return image, {image.pixel(x, y) for x in range(0, image.width(), step)
                   for y in range(0, image.height(), step)}


doc = App.newDocument('CaptureWindow')
box = doc.addObject('Part::Box', 'Box')
doc.recompute()
Gui.updateGui()
window = Gui.getMainWindow()

view_png = out / 'view.png'
result = capture_view(doc, {'path': str(view_png), 'width': 320, 'height': 240})
image, _ = colours(view_png)
check(result['target'] == 'view' and (image.width(), image.height()) == (320, 240),
      'target=view keeps the 3D-view image at the asked size: %sx%s' % (image.width(), image.height()))

window_png = out / 'window.png'
result = capture_view(doc, {'path': str(window_png), 'target': 'window'})
image, seen = colours(window_png)
check(result['target'] == 'window' and result['view'] == 'current', 'target=window reports itself, camera current')
check((image.width(), image.height()) == (window.width(), window.height()) == (result['width'], result['height']),
      'window image is the main window size: %sx%s (window %sx%s)'
      % (image.width(), image.height(), window.width(), window.height()))
check(len(seen) > 20, 'window image is not blank (%d sampled colours)' % len(seen))
area = window.findChild(QtWidgets.QMdiArea)
# BUG-3039: activeSubWindow() is None while the main window is not the active window (another session in front);
# currentSubWindow() is the view the capture took either way
sub = area.currentSubWindow() or area.activeSubWindow() or area.subWindowList()[-1]
gls = [w for w in sub.widget().findChildren(QtWidgets.QWidget)
       if w.inherits('QOpenGLWidget') and w.isVisible()]
gl = max(gls, key=lambda w: w.width() * w.height())
origin = gl.mapTo(window, gl.rect().topLeft())
ref_png = out / 'viewport_ref.png'
Gui.getDocument(doc.Name).activeView().saveImage(str(ref_png), gl.width(), gl.height(), 'Current')
ref = QtGui.QImage(str(ref_png))
step = max(1, gl.width() // 60)
diffs = []
for x in range(0, gl.width(), step):
    for y in range(0, gl.height(), step):
        a, b = QtGui.QColor(image.pixel(origin.x() + x, origin.y() + y)), QtGui.QColor(ref.pixel(x, y))
        diffs.append(abs(a.red() - b.red()) + abs(a.green() - b.green()) + abs(a.blue() - b.blue()))
mean = sum(diffs) / len(diffs)
check(mean < 10, 'the 3D viewport in the window image matches the view render (mean RGB diff %.2f over %d samples)'
      % (mean, len(diffs)))
docks = [d.objectName() for d in window.findChildren(QtWidgets.QDockWidget) if d.isVisible()]
print('visible docks in the grab: %s' % docks, flush=True)


def drawn(widget):
    """The number of colours of *widget*'s area in the window image."""
    at = widget.mapTo(window, widget.rect().topLeft())
    return len({image.pixel(at.x() + x, at.y() + y) for x in range(0, widget.width(), 4)
                for y in range(0, widget.height(), 4)})


# the ribbon, the tree and the 3D view are each drawn
parts = {name: drawn(window.findChild(QtWidgets.QDockWidget, name)) for name in ('FoamCADRibbon', 'FoamCADStructure')}
parts['3D view'] = drawn(gl)
check(all(count > 4 for count in parts.values()), 'every part of the window image is drawn (colours per part: %s)' % parts)

try:
    capture_view(doc, {'path': str(out / 'bad.png'), 'target': 'desktop'})
    check(False, 'target=desktop is refused')
except CadApiError as exc:
    check('target' in str(exc), 'target=desktop is refused: %s' % exc)

App.closeDocument(doc.Name)
print('VIEW CAPTURE WINDOW: %s failures; images in %s' % (len(failed), out), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
