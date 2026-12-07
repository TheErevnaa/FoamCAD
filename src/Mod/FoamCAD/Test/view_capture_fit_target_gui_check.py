# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-34 / BUG-126: view_capture fit_target frames the named object.

A live MCP capture with fit_target came back as an empty background while the
same capture without it showed the body. This builds two bodies far apart,
captures each with fit_target from several cameras, and checks the target
fills the middle of the frame and the other body is not what is seen.
"""
import os
import tempfile
from pathlib import Path
import FoamApp as App
import FoamGui as Gui
from PySide6 import QtGui
from Gui.agent_session import capture_view

out = Path(os.environ.get('FOAMCAD_VIEW_CAPTURE_OUT') or tempfile.mkdtemp()).resolve()
out.mkdir(parents=True, exist_ok=True)
failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def coverage(path):
    """Bounding rectangle (fractions of the image) of the pixels not the background colour."""
    image = QtGui.QImage(str(path))
    background = image.pixel(0, 0)
    step = 4
    xs, ys = [], []
    for x in range(0, image.width(), step):
        for y in range(0, image.height(), step):
            if image.pixel(x, y) != background:
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    w, h = image.width(), image.height()
    return min(xs) / w, min(ys) / h, max(xs) / w, max(ys) / h


doc = App.newDocument('CaptureFit')
small = doc.addObject('Part::Box', 'Small')
small.Length = small.Width = 20
small.Height = 10
small.Placement.Base = App.Vector(40, 0, 0)
large = doc.addObject('Part::Cylinder', 'Large')
large.Radius, large.Height = 200, 50
large.Placement.Base = App.Vector(-1000, -1000, 0)
doc.recompute()
Gui.updateGui()
Gui.SendMsgToActiveView('ViewFit')
Gui.updateGui()

cases = [
    ('iso', {'fit_target': 'Small'}),
    ('top', {'fit_target': 'Small', 'view': 'top'}),
    ('front', {'fit_target': 'Small', 'view': 'front'}),
    ('direction', {'fit_target': 'Small', 'direction': [-1, -0.5, -0.3], 'up': [0, 0, 1]}),
    ('large', {'fit_target': 'Large'}),
]
view = Gui.getDocument(doc.Name).activeView()
# A window that is not painted (minimised, covered, another desktop) never
# auto-clips, which is how a live MCP capture saw the stale planes.
runs = [(state, camera_type, name, args) for state in ('shown', 'minimised')
        for camera_type in ('Orthographic', 'Perspective') for name, args in cases]
window = Gui.getMainWindow()
for state, camera_type, name, args in runs:
    if state == 'minimised' and not window.isMinimized():
        window.showMinimized()
        Gui.updateGui()
    if view.getCameraType() != camera_type:
        view.setCameraType(camera_type)
        Gui.SendMsgToActiveView('ViewFit')
        Gui.updateGui()
    name = '%s %s %s' % (state, camera_type.lower(), name)
    # The live failure: planes left from an earlier frame that miss the target.
    node = view.getCameraNode()
    node.nearDistance.setValue(1e6)
    node.farDistance.setValue(1e6 + 1)
    png = out / ('fit_%s.png' % name.replace(' ', '_'))
    capture_view(doc, dict(args, path=str(png), width=640, height=480))
    rect = coverage(png)
    print('  %s: covered %s' % (name, rect and tuple(round(v, 3) for v in rect)), flush=True)
    check(rect is not None, '%s: the image is not blank' % name)
    if rect is None:
        continue
    cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    span = max(rect[2] - rect[0], rect[3] - rect[1])
    check(abs(cx - 0.5) < 0.1 and abs(cy - 0.5) < 0.1, '%s: target centred (%.2f, %.2f)' % (name, cx, cy))
    # Perspective frames the bounding sphere, so it fills less than orthographic.
    least = 0.6 if camera_type == 'Orthographic' else 0.4
    check(span > least, '%s: target fills the frame (%.2f of the wider side)' % (name, span))

window.showNormal()
App.closeDocument(doc.Name)
print('VIEW CAPTURE FIT TARGET: %s failures; images in %s' % (len(failed), out), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
