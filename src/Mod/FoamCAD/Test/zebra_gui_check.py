# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-31: zebra and isophote stripes in the live GUI and in MCP captures.

Run with ``Distribution/gui_evidence.py --script Test/zebra_gui_check.py``.

1. Prediction. Tilted plates have known normals. For each style and direction,
   and from more than one camera, the pixel at each plate centre must be as
   dark or light as `foamcad.cad.zebra` predicts from that normal and the eye
   ray. That shows the stripes come from the normals and the view, not from UV.
   On a sphere every pixel is checked, so stripes bent between vertices fail.
2. Seams. A sphere split into two faces (a G2 seam) must render the same as the
   whole sphere. Two plates meeting at a crease (G0) must break the stripes.
3. Restore. After a capture, the draw style, the camera and the scene graph
   are as they were. Geometry, the modified flag and the undo stack are
   unchanged.
4. GUI. The ribbon button opens the options panel, and preview shows the
   stripes. Cancel removes them, Done keeps them, and pressing the button
   again removes them.
"""
import math
import os
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtGui, QtWidgets
from pivy import coin

from foamcad.cad import zebra as stripes
from Gui import zebra
from Gui.agent_session import _draw_style, capture_view

out = Path(os.environ.get('FOAMCAD_VIEW_CAPTURE_OUT') or tempfile.mkdtemp()).resolve()
out.mkdir(parents=True, exist_ok=True)
failed = []
W, H = 960, 720


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def plate(doc, name, x, tilt_deg, about='x', y=0.0):
    """A 30 x 30 mm plate centred at (x, y, 0) whose normal is +z tilted by `tilt_deg`."""
    shape = Part.makeBox(30, 30, 1, App.Vector(-15, -15, -1))
    axis = App.Vector(1, 0, 0) if about == 'x' else App.Vector(0, 1, 0)
    shape.rotate(App.Vector(0, 0, 0), axis, tilt_deg)
    shape.translate(App.Vector(x, y, 0))
    obj = doc.addObject('Part::Feature', name)
    obj.Shape = shape
    top = max((f for f in shape.Faces if f.normalAt(*f.Surface.parameter(f.CenterOfMass)).z > 0),
              key=lambda f: f.Area)
    return obj, top.CenterOfMass, top.normalAt(*top.Surface.parameter(top.CenterOfMass))


def grey(image, x, y, r=2):
    """Median grey of a (2r+1)^2 patch."""
    values = sorted(QtGui.QColor(image.pixel(min(max(x + i, 0), image.width() - 1),
                                             min(max(y + j, 0), image.height() - 1))).value()
                    for i in range(-r, r + 1) for j in range(-r, r + 1))
    return values[len(values) // 2]


def pixel_of(view, point):
    """Image pixel of a world point, for a W x H capture with the current camera."""
    camera = view.getCameraNode()
    volume = camera.getViewVolume(W / H)
    screen = volume.projectToScreen(coin.SbVec3f(point.x, point.y, point.z))
    return int(round(screen[0] * W)), int(round((1.0 - screen[1]) * H))


def eye_frame(view):
    """(camera position, rotation world->eye) of the current camera."""
    camera = view.getCameraNode()
    position = App.Vector(*camera.position.getValue().getValue())
    q = camera.orientation.getValue().getValue()
    rotation = App.Rotation(*q)
    return position, rotation


def predicted(view, opts, point, normal):
    """(dark?, distance of the phase from a stripe edge, in periods) at `point`."""
    position, rotation = eye_frame(view)
    inverse = rotation.inverted()
    n_eye = inverse.multVec(normal)
    if opts['style'] == 'zebra':
        # The eye ray: the view direction for an orthographic camera, the ray
        # from the eye to the point for a perspective one.
        if view.getCameraType() == 'Orthographic':
            u = App.Vector(0, 0, -1)
        else:
            u = inverse.multVec(point - position)
            u.normalize()
        vector = stripes.reflect(tuple(u), tuple(n_eye))
    else:
        vector = tuple(n_eye)
    if stripes.world_fixed(opts):
        vector = tuple(rotation.multVec(App.Vector(*vector)))
    phase = stripes.stripe_phase(vector, opts)
    frac = phase - math.floor(phase)
    margin = min(frac, abs(frac - opts['width']), 1.0 - frac)
    return frac < opts['width'], margin


def sphere_agreement(view, image, opts, radius):
    """(agreeing, called) pixels on a sphere at the origin, every 4th pixel.

    Each pixel's ray is cut with the exact sphere; pixels near the silhouette or
    within 0.06 of a period of a stripe edge are not called.
    """
    volume = view.getCameraNode().getViewVolume(W / H)
    agree = total = 0
    for px in range(0, W, 4):
        for py in range(0, H, 4):
            line = volume.projectPointToLine(coin.SbVec2f((px + 0.5) / W, 1 - (py + 0.5) / H))
            if isinstance(line, coin.SbLine):
                origin = App.Vector(*line.getPosition().getValue())
                ray = App.Vector(*line.getDirection().getValue())
            else:
                origin = App.Vector(*line[0].getValue())
                ray = App.Vector(*line[1].getValue()) - origin
            ray.normalize()
            half = origin.dot(ray)
            disc = half * half - (origin.dot(origin) - radius ** 2)
            if disc <= 0:
                continue
            point = origin + ray * (-half - math.sqrt(disc))
            normal = point * (1.0 / radius)
            if -ray.dot(normal) < 0.3:
                continue
            dark, margin = predicted(view, opts, point, normal)
            if margin < 0.06:
                continue
            total += 1
            agree += (QtGui.QColor(image.pixel(px, py)).value() < 128) == dark
    return agree, total


def set_camera(view, direction, up=(0, 0, 1)):
    d = App.Vector(*direction)
    d.normalize()
    back = d * -1
    right = App.Vector(*up).cross(back)
    right.normalize()
    true_up = back.cross(right)
    view.setCameraOrientation(App.Rotation(right, true_up, back, 'ZYX'))
    view.fitAll()
    Gui.updateGui()


def shape_hashes(doc):
    return {o.Name: (round(o.Shape.Volume, 9), round(o.Shape.Area, 9), len(o.Shape.Faces))
            for o in doc.Objects if hasattr(o, 'Shape')}


def run():
    # The harness starts on the empty workbench, where Std_DrawStyle has no
    # actions and a capture cannot read the draw style to restore it.
    Gui.activateWorkbench('FoamCADModel')
    doc = App.newDocument('ZebraCheck')
    tilts = (0, 12, 24, 36, 48, 60)
    plates = [plate(doc, 'Plate%d' % i, 45 * i, t, about='x') for i, t in enumerate(tilts)]
    plates += [plate(doc, 'Side%d' % i, 45 * i, t, about='y', y=60) for i, t in enumerate((6, 18, 30, 42, 54, 66))]
    doc.recompute()
    Gui.updateGui()
    gui_doc = Gui.getDocument(doc.Name)
    view = gui_doc.activeView()
    view.setCameraType('Orthographic')
    view.setAnimationEnabled(False)
    if view.getCameraType() != 'Orthographic':
        check(False, 'orthographic camera')

    # 1. Prediction.
    cases = [
        ('isophote world z, top', {'style': 'isophote', 'direction': 'z', 'stripes': 4}, (0, 0, -1), (0, 1, 0)),
        ('isophote view, oblique', {'style': 'isophote', 'direction': 'view', 'stripes': 5}, (0.3, 0.8, -1), (0, 0, 1)),
        ('isophote world x, oblique', {'style': 'isophote', 'direction': 'x', 'stripes': 3, 'width': 0.35}, (-0.4, 0.6, -1), (0, 0, 1)),
        ('zebra screen_x, oblique', {'style': 'zebra', 'direction': 'screen_x', 'stripes': 5}, (0.3, 0.2, -1), (0, 1, 0)),
        ('zebra screen_y, oblique', {'style': 'zebra', 'direction': 'screen_y', 'stripes': 6, 'width': 0.6}, (-0.3, 0.5, -1), (0, 0, 1)),
        ('zebra world y, oblique', {'style': 'zebra', 'direction': 'y', 'stripes': 4, 'width': 0.4}, (-0.5, 0.4, -1), (0, 0, 1)),
    ]
    for camera_type in ('Orthographic', 'Perspective'):
        if view.getCameraType() != camera_type:
            view.setCameraType(camera_type)
        for label, values, direction, up in cases:
            opts = stripes.options(values)
            set_camera(view, direction, up)
            path = out / ('predict_%s_%s.png' % (camera_type.lower(), label.replace(' ', '_').replace(',', '')))
            result = capture_view(doc, {'path': str(path), 'view': 'current', 'fit': False, 'width': W, 'height': H,
                                        'display': 'zebra', 'zebra': values})
            image = QtGui.QImage(str(path))
            agree = total = 0
            dark_seen = light_seen = False
            for _obj, centre, normal in plates:
                dark, margin = predicted(view, opts, centre, normal)
                if margin < 0.12:
                    continue  # too close to a stripe edge to call
                position, _rotation = eye_frame(view)
                if camera_type == 'Orthographic':
                    ray = _rotation.multVec(App.Vector(0, 0, -1))
                else:
                    ray = centre - position
                    ray.normalize()
                if -ray.dot(normal) < 0.35:
                    continue  # nearly edge-on: the plate's thin side may be what shows
                x, y = pixel_of(view, centre)
                if not (5 <= x < W - 5 and 5 <= y < H - 5):
                    continue
                g = grey(image, x, y)
                observed_dark = g < 128
                total += 1
                agree += observed_dark == dark
                dark_seen |= observed_dark
                light_seen |= not observed_dark
                if observed_dark != dark:
                    print('   %s: plate at %s grey %d predicted %s' % (label, tuple(round(c, 1) for c in centre),
                                                                     g, 'dark' if dark else 'light'))
            check(result.get('zebra') == opts, '%s %s: capture reports the options' % (camera_type, label))
            check(total >= 4 and agree == total and dark_seen and light_seen,
                  '%s %s: %d/%d plate centres as predicted (both shades seen)' % (camera_type, label, agree, total))
    view.setCameraType('Orthographic')

    # 2. Seams. Pairs of points 1.5 mm either side of a seam, compared in the
    # image: across a G2 seam the stripes run on as they do on an unbroken
    # surface; across a G0 crease they break where the model says they must.
    for obj, *_ in plates:
        obj.Visibility = False
    whole = doc.addObject('Part::Feature', 'Whole')
    whole.Shape = Part.makeSphere(40)
    split = doc.addObject('Part::Feature', 'Split')
    seam_z = 25.0
    halves = Part.makeSphere(40).generalFuse([Part.makePlane(200, 200, App.Vector(-100, -100, seam_z))])[0]
    split.Shape = Part.makeShell([f for f in halves.Faces if f.Surface.__class__.__name__ != 'Plane'])
    doc.recompute()
    check(len(split.Shape.Faces) >= 2 and len(whole.Shape.Faces) == 1, 'split sphere has a seam (%d faces)'
          % len(split.Shape.Faces))
    pairs = []
    for k in range(72):
        phi = 2 * math.pi * k / 72
        side = []
        for z in (seam_z + 1.5, seam_z - 1.5):
            r = math.sqrt(40 ** 2 - z ** 2)
            side.append(App.Vector(r * math.cos(phi), r * math.sin(phi), z))
        pairs.append(side)
    images, same = {}, {}
    for name in ('Whole', 'Split'):
        whole.Visibility, split.Visibility = name == 'Whole', name == 'Split'
        set_camera(view, (0.2, 0.3, -1), (0, 1, 0))
        path = out / ('seam_%s.png' % name.lower())
        capture_view(doc, {'path': str(path), 'view': 'current', 'fit': False, 'width': W, 'height': H,
                           'display': 'zebra', 'zebra': {'stripes': 8}})
        images[name] = image = QtGui.QImage(str(path))
        if name == 'Whole':
            agree, total = sphere_agreement(view, image, stripes.options({'stripes': 8}), 40)
            check(total > 3000 and agree >= 0.97 * total,
                  'sphere: %d/%d pixels as predicted, per pixel, between the vertices too' % (agree, total))
        same[name] = [tuple(grey(image, *pixel_of(view, p), r=0) < 128 for p in pair) for pair in pairs]
    differ = sum(abs(QtGui.QColor(images['Whole'].pixel(x, y)).value()
                     - QtGui.QColor(images['Split'].pixel(x, y)).value()) > 60
                 for x in range(0, W, 3) for y in range(0, H, 3))
    dark = sum(QtGui.QColor(images['Whole'].pixel(x, y)).value() < 60 for x in range(0, W, 3) for y in range(0, H, 3))
    alike = sum(a == b for a, b in zip(same['Split'], same['Whole'])) / len(pairs)
    check(alike >= 0.9, 'G2 seam: stripes either side of it as on the unbroken sphere (%.0f%% of %d pairs)'
          % (100 * alike, len(pairs)))
    # The split sphere tessellates differently, so a stripe edge may move by a
    # pixel or two; the images must otherwise be the same.
    check(dark > 500 and differ < 0.03 * (W // 3) * (H // 3),
          'G2 seam: split and whole sphere images agree (%d of %d samples differ)'
          % (differ, (W // 3) * (H // 3)))
    whole.Visibility = split.Visibility = False

    roof = doc.addObject('Part::Feature', 'Roof')
    left = Part.makePolygon([App.Vector(-40, -30, 0), App.Vector(0, -30, 14), App.Vector(0, 30, 14),
                             App.Vector(-40, 30, 0), App.Vector(-40, -30, 0)])
    right = Part.makePolygon([App.Vector(0, -30, 14), App.Vector(40, -30, 0), App.Vector(40, 30, 0),
                              App.Vector(0, 30, 14), App.Vector(0, -30, 14)])
    roof.Shape = Part.makeShell([Part.Face(left), Part.Face(right)])
    doc.recompute()
    normals = (App.Vector(-14, 0, 40).normalize(), App.Vector(14, 0, 40).normalize())
    for camera_type in ('Orthographic', 'Perspective'):
        view.setCameraType(camera_type)
        set_camera(view, (0, 0, -1), (0, 1, 0))
        path = out / ('seam_crease_%s.png' % camera_type.lower())
        values = {'style': 'zebra', 'direction': 'screen_y', 'stripes': 3}
        opts = stripes.options(values)
        capture_view(doc, {'path': str(path), 'view': 'current', 'fit': False, 'width': W, 'height': H,
                           'display': 'zebra', 'zebra': values})
        image = QtGui.QImage(str(path))
        breaks = predicted_right = total = 0
        for y in range(-25, 26, 5):
            sides = []
            for x, normal in ((-1.5, normals[0]), (1.5, normals[1])):
                p = App.Vector(x, y, 14 - abs(x) * 14 / 40)
                sides.append((grey(image, *pixel_of(view, p), r=0) < 128, predicted(view, opts, p, normal)[0]))
            total += 1
            breaks += sides[0][0] != sides[1][0]
            predicted_right += all(o == q for o, q in sides)
        check(breaks == total and predicted_right == total,
              'G0 crease (%s): stripes break at %d/%d ridge points, %d/%d as predicted'
              % (camera_type.lower(), breaks, total, predicted_right, total))
    view.setCameraType('Orthographic')

    # 3. Restore.
    style = _draw_style()
    camera = view.getCamera()
    before = shape_hashes(doc)
    modified, undo = gui_doc.Modified, doc.UndoCount
    capture_view(doc, {'path': str(out / 'restore.png'), 'view': 'iso', 'display': 'zebra',
                       'zebra': {'style': 'isophote', 'direction': 'z'}})
    check(_draw_style() == style, 'draw style restored (%s)' % style)
    # Near/far are recomputed by auto-clipping at every render; the rest must match.
    pose = lambda text: [line for line in text.splitlines() if 'Distance' not in line or 'focal' in line]
    check(pose(view.getCamera()) == pose(camera), 'camera restored')
    root = view.getSceneGraph()
    search = coin.SoSearchAction()
    search.setName('FoamCADZebra')
    search.setInterest(coin.SoSearchAction.ALL)
    search.apply(root)
    check(search.getPaths().getLength() == 0, 'no zebra node left in the scene')
    check(shape_hashes(doc) == before, 'geometry unchanged')
    check(gui_doc.Modified == modified and doc.UndoCount == undo, 'modified flag and undo stack unchanged')

    # A kept display survives a capture with other options.
    kept = zebra.show(doc, view, zebra.shape_objects(doc, {'Roof'}), {'direction': 'x'})
    capture_view(doc, {'path': str(out / 'kept.png'), 'view': 'top', 'display': 'zebra'})
    search.apply(root)
    check(search.getPaths().getLength() == 1 and zebra.kept(doc.Name) is kept,
          'the kept display is back after a capture (%d groups)' % search.getPaths().getLength())
    zebra.clear(doc.Name)
    search.apply(root)
    check(search.getPaths().getLength() == 0, 'clear removes the kept display')

    # World stripes follow a camera-type switch: the view replaces its camera
    # node, and the kept display must turn with the new one (ISSUE-54).
    values = {'style': 'isophote', 'direction': 'x', 'stripes': 3, 'width': 0.35}
    opts = stripes.options(values)
    for obj, *_ in plates:
        obj.Visibility = True
    roof.Visibility = False
    Gui.updateGui()
    kept = zebra.show(doc, view, zebra.shape_objects(doc, {obj.Name for obj, *_ in plates}), values)
    for camera_type in ('Perspective', 'Orthographic'):
        view.setCameraType(camera_type)
        set_camera(view, (-0.4, 0.6, -1), (0, 0, 1))
        for _ in range(5):
            view.redraw()
            Gui.updateGui()
        bound = kept.rotation.rotation.getValue().getValue()
        current = view.getCameraNode().orientation.getValue().getValue()
        check(max(abs(a - b) for a, b in zip(bound, current)) < 1e-6,
              '%s: world stripes turn with the new camera node' % camera_type)
        path = out / ('kept_world_x_%s.png' % camera_type.lower())
        view.saveImage(str(path), W, H, 'Current')
        image = QtGui.QImage(str(path))
        agree = total = 0
        for _obj, centre, normal in plates:
            dark, margin = predicted(view, opts, centre, normal)
            position, rotation = eye_frame(view)
            ray = rotation.multVec(App.Vector(0, 0, -1)) if camera_type == 'Orthographic' else centre - position
            ray.normalize()
            x, y = pixel_of(view, centre)
            if margin < 0.12 or -ray.dot(normal) < 0.35 or not (5 <= x < W - 5 and 5 <= y < H - 5):
                continue
            total += 1
            agree += (grey(image, x, y) < 128) == dark
        check(total >= 4 and agree == total,
              '%s: kept world x stripes, %d/%d plate centres as predicted' % (camera_type, agree, total))
    check(kept.rebinds == 3, 'the rotation was bound once per camera node (%d)' % kept.rebinds)
    zebra.clear(doc.Name)
    for obj, *_ in plates:
        obj.Visibility = False
    roof.Visibility = True

    # 4. GUI.
    window = Gui.getMainWindow()
    Gui.Selection.clearSelection()
    button = window.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_FoamCAD_Zebra')
    check(button is not None, 'ribbon has Zebra Stripes')

    def open_panel():
        Gui.runCommand('FoamCAD_Zebra')
        Gui.updateGui()
        return window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')

    dock = open_panel()
    fields = getattr(dock, '_foamcad_fields', {}) if dock is not None else {}
    check(set(fields) == {'style', 'direction', 'stripes', 'width'}, 'panel offers style, direction, stripes, width')
    if dock is not None and dock._foamcad_preview is not None:
        dock._foamcad_preview()
        Gui.updateGui()
        check(zebra.active(doc.Name), 'preview shows the stripes')
        dock._foamcad_close()
        Gui.updateGui()
        check(not zebra.active(doc.Name), 'Cancel removes them')
    dock = open_panel()
    if dock is not None:
        dock._foamcad_apply_button.click()
        Gui.updateGui()
        check(zebra.active(doc.Name), 'Done keeps them')
        Gui.runCommand('FoamCAD_Zebra')
        Gui.updateGui()
        check(not zebra.active(doc.Name), 'pressing the button again removes them')
    check(shape_hashes(doc) == before, 'GUI path leaves geometry alone')
    check(gui_doc.Modified == modified, 'GUI path leaves the modified flag alone')
    App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:
    failed.append('raised %r' % exc)
    raise
finally:
    print('ZEBRA GUI CHECK: %s' % ('FAILED: %s' % failed if failed else 'PASSED'), flush=True)
if failed:
    raise RuntimeError('zebra GUI check failed: %s' % failed)
