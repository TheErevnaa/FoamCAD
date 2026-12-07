# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-32: curvature maps and combs in the live GUI and in MCP captures.

Run with ``Distribution/gui_evidence.py --script Test/curvature_map_gui_check.py``.

Every expected colour comes from a closed-form curvature, not from the kernel:

1. Map. Two spheres (R 10 and 5, mean 1/R) and a cylinder (lateral 1/(2r),
   caps 0) on a fixed range: every vertex of every face has the colour of its
   closed-form value, and the cylinder's cap and wall vertices stay apart at
   the seam (no smoothing across faces). A torus moved by its placement:
   every vertex's Gaussian colour matches cos v / (r (R + r cos v)) at that
   vertex. In a capture, the spheres show their hues.
2. Picking. A ray through a sphere still picks the body's own face set.
3. Combs. A line running tangentially into an arc (G1, not G2): an annotation
   with one tooth per sample, zero teeth on the line, 0.1 x scale on the arc,
   the auto scale from the extent; magenta shows in a capture.
4. Restore. Removing a display, or a capture, leaves the scene graph as it was;
   geometry, the modified flag and the undo stack never change. A kept display
   survives a capture; a bad option is refused before anything is drawn.
5. GUI. The ribbon button opens a panel with every option, range fields shown
   only for a manual range and comb fields only with combs; preview shows the
   map and its legend; a manual range is used; selected edges turn combs on;
   Cancel removes, Done keeps, pressing the button again removes.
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

from foamcad.agent.errors import CadApiError
from foamcad.cad import curvature_map as cm
from Gui import curvature_map
from Gui.agent_session import capture_view, prepare_capture

out = Path(os.environ.get('FOAMCAD_VIEW_CAPTURE_OUT') or tempfile.mkdtemp()).resolve()
out.mkdir(parents=True, exist_ok=True)
failed = []
W, H = 960, 720
RANGE = [0.0, 0.25]


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle(request, limit=120.0):
    """Pump the event loop until a worker read lands (BUG-2653/2656/2657: nothing is read on the GUI thread)."""
    import time  # noqa: PLC0415
    end = time.monotonic() + limit
    while not request.done and time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.02)
    return request.done


def display_of(objects, values, edges=None):
    """A CurvatureDisplay once its curvatures and teeth are read (in a worker when scheduled)."""
    missing = curvature_map.reads(objects, values, edges)
    if missing:
        request = curvature_map.MapRequest(missing, lambda _r: None)
        check(settle(request) and not request.failure,
              'worker read for %s landed %s' % ([o.Name for o in objects], request.failure or 'ok'))
    return curvature_map.CurvatureDisplay(objects, values, edges)


def capture(doc, args):
    """capture_view after its worker reads (what SessionService does with view_preparer)."""
    waiter = prepare_capture(doc, args)
    if waiter is not None:
        check(settle(waiter._request) and not waiter._request.failure, 'capture read landed')
    return capture_view(doc, args)


def add(doc, name, shape, placement=None):
    obj = doc.addObject('Part::Feature', name)
    obj.Shape = shape
    if placement is not None:
        obj.Placement = placement
    return obj


def find(root, name):
    search = coin.SoSearchAction()
    search.setName(name)
    search.setInterest(coin.SoSearchAction.ALL)
    search.setSearchingAll(True)
    search.apply(root)
    # Part shares its flat-shading group between display modes, so one node
    # can be reached along two paths: count nodes, not paths.
    nodes = {}
    for i in range(search.getPaths().getLength()):
        tail = search.getPaths()[i].getTail()
        nodes.setdefault(int(tail.this), tail)
    return list(nodes.values())


def fingerprint(node):
    """Node types of the whole graph under *node*, depth first (switch children included)."""
    names = [node.getTypeId().getName().getString()]
    if node.isOfType(coin.SoGroup.getClassTypeId()):
        for i in range(node.getNumChildren()):
            names += fingerprint(node.getChild(i))
    return names


def scene_of(doc):
    return {o.Name: fingerprint(o.ViewObject.RootNode) for o in doc.Objects}


def shape_hashes(doc):
    return {o.Name: o.Shape.hashCode() for o in doc.Objects}


def map_data(obj):
    """(coordinates, colours, {face: vertex indices}) of *obj*'s map overlay."""
    parent, face_set, coords = curvature_map._face_site(obj.ViewObject.RootNode)
    node = next(n for n in find(obj.ViewObject.RootNode, 'FoamCADCurvatureMap'))
    material = next(node.getChild(i) for i in range(node.getNumChildren())
                    if node.getChild(i).isOfType(coin.SoMaterial.getClassTypeId()))
    points = [App.Vector(*p.getValue()) for p in coords.point.getValues()]
    colours = [tuple(c.getValue()) for c in material.diffuseColor.getValues()]
    return points, colours, curvature_map.face_vertices(face_set)


def colour_error(colours, indices, expected):
    """Largest channel difference between the drawn colours and the expected ones."""
    return max(max(abs(a - b) for a, b in zip(colours[k], expected(k))) for k in indices)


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


def pixel_of(view, point):
    volume = view.getCameraNode().getViewVolume(W / H)
    screen = volume.projectToScreen(coin.SbVec3f(point.x, point.y, point.z))
    return int(round(screen[0] * W)), int(round((1.0 - screen[1]) * H))


def hue_near(image, view, point, expected_rgb, r=3):
    """(ok, observed hue, expected hue) for a patch around *point* in a W x H capture."""
    x, y = pixel_of(view, point)
    hues = sorted(QtGui.QColor(image.pixel(x + i, y + j)).hsvHue()
                  for i in range(-r, r + 1) for j in range(-r, r + 1))
    hue = hues[len(hues) // 2]
    want = QtGui.QColor.fromRgbF(*expected_rgb).hsvHue()
    gap = min(abs(hue - want), 360 - abs(hue - want))
    return gap <= 20, hue, want


def run():
    Gui.activateWorkbench('FoamCADModel')
    doc = App.newDocument('CurvatureCheck')
    big = add(doc, 'Sphere10', Part.makeSphere(10))
    small = add(doc, 'Sphere5', Part.makeSphere(5, App.Vector(30, 0, 0)))
    tube = add(doc, 'Cylinder', Part.makeCylinder(5, 20, App.Vector(60, 0, -10)))
    torus = add(doc, 'Torus', Part.makeTorus(20, 5), App.Placement(App.Vector(0, 70, 0), App.Rotation(30, 10, 0)))
    line = Part.LineSegment(App.Vector(-30, 10, 0), App.Vector(0, 10, 0)).toShape()
    arc = Part.ArcOfCircle(Part.Circle(App.Vector(0, 0, 0), App.Vector(0, 0, 1), 10), math.pi / 2, math.pi).toShape()
    joint = add(doc, 'Joint', Part.Wire([line, arc]), App.Placement(App.Vector(0, -60, 0), App.Rotation()))
    doc.recompute()
    Gui.updateGui()
    gui_doc = Gui.getDocument(doc.Name)
    view = gui_doc.activeView()
    view.setCameraType('Orthographic')
    view.setAnimationEnabled(False)
    before_scene, before_shapes = scene_of(doc), shape_hashes(doc)
    modified, undo = gui_doc.Modified, doc.UndoCount

    # 1. Map, mean curvature on a fixed range.
    display = display_of([big, small, tube], {'range': RANGE})
    check(display.range == RANGE and display.objects == ['Sphere10', 'Sphere5', 'Cylinder'],
          'map on three bodies, fixed range %s' % display.range)
    for obj, mean in ((big, 0.1), (small, 0.2)):
        points, colours, faces = map_data(obj)
        indices = [k for ks in faces.values() for k in ks]
        error = colour_error(colours, indices, lambda k: cm.colour(mean, *RANGE))
        check(len(indices) > 400 and error < 1e-4,
              '%s: all %d face vertices coloured for mean %.1f, poles too (worst channel %.2g)'
              % (obj.Name, len(indices), mean, error))
    points, colours, faces = map_data(tube)
    lateral = next(i for i, f in enumerate(tube.Shape.Faces, 1) if type(f.Surface).__name__ == 'Cylinder')
    caps = [k for f, ks in faces.items() if f != lateral for k in ks]
    wall_error = colour_error(colours, faces[lateral], lambda k: cm.colour(0.1, *RANGE))
    cap_error = colour_error(colours, caps, lambda k: cm.colour(0.0, *RANGE))
    rim = [k for k in caps if abs(math.hypot(points[k].x - 60, points[k].y) - 5) < 1e-6]
    check(wall_error < 1e-4 and cap_error < 1e-4 and len(rim) >= 16,
          'cylinder: wall at 1/2r, caps at 0, %d rim vertices keep the cap colour (no smoothing across the seam)'
          % len(rim))
    display.remove()
    check(scene_of(doc) == before_scene, 'remove restores every object scene graph exactly')

    gauss_range = [-1 / 75, 1 / 125]
    display = display_of([torus], {'quantity': 'gaussian', 'range': gauss_range})
    points, colours, faces = map_data(torus)

    def torus_colour(k):
        rho = math.hypot(points[k].x, points[k].y)
        cos_v = max(-1.0, min(1.0, (rho - 20) / 5))
        return cm.colour(cos_v / (5 * (20 + 5 * cos_v)), *gauss_range)

    error = colour_error(colours, faces[1], torus_colour)
    check(error < 0.02, 'torus moved by its placement: %d vertices coloured by closed-form Gaussian (worst %.3g)'
          % (len(faces[1]), error))
    display.remove()

    # Capture: the hues on screen.
    for obj in (tube, torus, joint):
        obj.Visibility = False
    set_camera(view, (-0.3, 1, -0.4))
    path = out / 'map_spheres.png'
    result = capture(doc, {'path': str(path), 'view': 'current', 'fit': False, 'width': W, 'height': H,
                                'display': 'curvature', 'curvature': {'range': RANGE}})
    check(result['curvature']['range'] == RANGE and 'Mean curvature' in result['curvature']['legend'],
          'capture reports range and legend: %s' % result['curvature']['legend'])
    image = QtGui.QImage(str(path))
    _position, rotation = view.getCameraNode().position.getValue(), view.getCameraNode().orientation.getValue()
    towards_eye = App.Rotation(*rotation.getValue()).multVec(App.Vector(0, 0, 1))
    side = App.Rotation(*rotation.getValue()).multVec(App.Vector(1, 0, 0))
    for obj, centre, radius, mean in ((big, App.Vector(0, 0, 0), 10, 0.1), (small, App.Vector(30, 0, 0), 5, 0.2)):
        offset = towards_eye * 0.8 + side * 0.6  # off the specular highlight
        ok, hue, want = hue_near(image, view, centre + offset * radius, cm.colour(mean, *RANGE))
        check(ok, '%s in the capture: hue %d, expected %d' % (obj.Name, hue, want))
    check(scene_of(doc) == before_scene, 'capture leaves every scene graph as it was')

    # 2. Picking reaches the body through the overlay.
    display = display_of([big], {'range': RANGE})
    region = view.getViewer().getSoRenderManager().getViewportRegion()
    pick = coin.SoRayPickAction(region)
    eye = towards_eye * 100
    pick.setRay(coin.SbVec3f(eye.x, eye.y, eye.z), coin.SbVec3f(-towards_eye.x, -towards_eye.y, -towards_eye.z))
    pick.apply(view.getSceneGraph())
    picked = pick.getPickedPoint()
    tail = picked.getPath().getTail().getTypeId().getName().getString() if picked is not None else None
    check(tail == 'SoBrepFaceSet', 'a ray through the mapped sphere picks the body face set (%s)' % tail)
    display.remove()

    # 3. Combs on a G1-not-G2 joint.
    joint.Visibility = True
    big.Visibility = small.Visibility = False
    display = display_of([joint], {'combs': True, 'comb_samples': 20})
    nodes = find(joint.ViewObject.RootNode, 'FoamCADCurvatureComb')
    check(len(nodes) == 1 and nodes[0].isOfType(coin.SoAnnotation.getClassTypeId()),
          'comb annotation on the curve (%d)' % len(nodes))
    extent = joint.Shape.copy().BoundBox.DiagonalLength
    check(abs(display.max_curvature - 0.1) < 1e-9 and abs(display.comb_scale - cm.COMB_SHARE * extent / 0.1) < 1e-6,
          'comb peak 1/R = 0.1, auto scale %.4g mm per 1/mm' % display.comb_scale)
    if nodes:
        coords = next(nodes[0].getChild(i) for i in range(nodes[0].getNumChildren())
                      if nodes[0].getChild(i).isOfType(coin.SoCoordinate3.getClassTypeId()))
        points = [App.Vector(*p.getValue()) for p in coords.point.getValues()]
        teeth = [(points[i], points[i + 1]) for i in range(0, 40, 2)], [(points[i], points[i + 1]) for i in range(60, 100, 2)]
        lengths = [[(tip - base).Length for base, tip in row] for row in teeth]
        check(len(points) == 2 * (2 * 20 + 20), '%d comb points: 20 teeth and an envelope per edge' % len(points))
        straight = next(i for i, e in enumerate(joint.Shape.Edges) if type(e.Curve).__name__ == 'Line')
        line_teeth, arc_teeth = lengths[straight], lengths[1 - straight]
        tooth = 0.1 * display.comb_scale
        check(max(line_teeth) < 1e-9 and all(abs(t - tooth) < 1e-6 for t in arc_teeth),
              'line teeth 0, arc teeth %.3f mm: the comb steps at the G1 joint' % tooth)
    set_camera(view, (0, 0, -1), (0, 1, 0))
    display.remove()
    path = out / 'comb_joint.png'
    capture(doc, {'path': str(path), 'view': 'top', 'width': W, 'height': H,
                       'display': 'curvature', 'curvature': {'combs': True, 'comb_samples': 20}})
    image = QtGui.QImage(str(path))
    magenta = sum(1 for x in range(0, W, 2) for y in range(0, H, 2)
                  if (lambda c: c.red() > 150 and c.blue() > 150 and c.green() < 90)(QtGui.QColor(image.pixel(x, y))))
    check(magenta > 100, 'combs show in the capture (%d magenta samples)' % magenta)

    # 4. Restore, kept display, refusal.
    for obj in (big, small, tube, torus):
        obj.Visibility = True
    joint.Visibility = False
    Gui.updateGui()
    check(scene_of(doc) == before_scene, 'scene graph unchanged after comb removal and capture')
    display_of(curvature_map.shape_objects(doc, {'Sphere10'}), {'quantity': 'max'}).remove()
    kept = curvature_map.show(doc, curvature_map.shape_objects(doc, {'Sphere10'}), {'quantity': 'max'})
    capture(doc, {'path': str(out / 'kept.png'), 'view': 'iso', 'display': 'curvature',
                       'curvature': {'quantity': 'gaussian', 'combs': True}})
    root = view.getSceneGraph()
    maps, combs = len(find(root, 'FoamCADCurvatureMap')), len(find(root, 'FoamCADCurvatureComb'))
    check(maps == 1 and curvature_map.kept(doc.Name) is kept and not combs,
          'the kept display is back alone after a capture with other options (%d maps, %d combs, kept %s)'
          % (maps, combs, curvature_map.kept(doc.Name) is kept))
    try:
        capture_view(doc, {'path': str(out / 'bad.png'), 'display': 'curvature', 'curvature': {'quantity': 'torsion'}})
        refused = False
    except CadApiError as exc:
        refused = 'quantity' in str(exc)
        print('   refusal: %s' % exc)
    maps = len(find(root, 'FoamCADCurvatureMap'))
    check(refused and maps == 1, 'quantity "torsion" refused before drawing (%d maps after)' % maps)
    curvature_map.clear(doc.Name)
    check(not find(root, 'FoamCADCurvatureMap') and scene_of(doc) == before_scene, 'clear removes the kept display')
    check(shape_hashes(doc) == before_shapes, 'geometry unchanged')
    check(gui_doc.Modified == modified and doc.UndoCount == undo, 'modified flag and undo stack unchanged')

    # 5. GUI.
    window = Gui.getMainWindow()
    Gui.Selection.clearSelection()
    button = window.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_FoamCAD_CurvatureMap')
    check(button is not None, 'ribbon has Curvature Map')

    def open_panel():
        Gui.runCommand('FoamCAD_CurvatureMap')
        Gui.updateGui()
        return window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')

    def shown(dock, name):
        return dock._foamcad_fields[name][0].isVisibleTo(dock.widget())

    # BUG-2653: the tool reads the vertex curvatures through CAD.CURVATURE (a worker when scheduled), not on the
    # GUI thread; the displays above filled the cache, so forget it and make the panel ask.
    for key in curvature_map._PRINCIPAL.keys():
        curvature_map._PRINCIPAL.pop(key)
    dock = open_panel()
    fields = getattr(dock, '_foamcad_fields', {}) if dock is not None else {}
    check(set(fields) == {'quantity', 'auto_range', 'low', 'high', 'combs', 'comb_samples', 'comb_scale'},
          'panel offers quantity, range, combs and comb options (%s)' % sorted(fields))
    if fields:
        check(not shown(dock, 'low') and not shown(dock, 'comb_scale') and not fields['combs'][0].isChecked(),
              'auto range hides low/high; with no edge selected combs start off and hide their fields')
        fields['auto_range'][0].setChecked(False)
        fields['combs'][0].setChecked(True)
        check(shown(dock, 'low') and shown(dock, 'high') and shown(dock, 'comb_samples'),
              'a manual range shows low/high; combs show their fields')
        fields['low'][0].setValue(0.0)
        fields['high'][0].setValue(0.25)
        fields['combs'][0].setChecked(False)
        dock._foamcad_preview()
        import time  # noqa: PLC0415
        waited = time.monotonic()
        while curvature_map.kept(doc.Name) is None and time.monotonic() - waited < 60.0:
            QtWidgets.QApplication.processEvents()
            time.sleep(0.02)
        Gui.updateGui()
        check(all(curvature_map._PRINCIPAL.get((doc.Name, name)) is not None
                  for name in ('Sphere10', 'Sphere5', 'Cylinder', 'Torus')),
              'the CAD.CURVATURE read landed for every body (%.1f s)' % (time.monotonic() - waited))
        display = curvature_map.kept(doc.Name)
        legend = window.findChild(QtWidgets.QLabel, 'FoamCADCurvatureLegend')
        check(display is not None and display.range == RANGE, 'preview shows the map on the manual range')
        check(legend is not None and 'Mean curvature' in legend.text(), 'legend: %s' % (legend and legend.text()))
        check(display is not None and set(display.objects) == {'Sphere10', 'Sphere5', 'Cylinder', 'Torus'},
              'nothing selected: every visible body is mapped')
        dock._foamcad_close()
        Gui.updateGui()
        check(not curvature_map.active(doc.Name), 'Cancel removes it')

    joint.Visibility = True
    Gui.Selection.addSelection(doc.Name, 'Joint', 'Edge2')
    dock = open_panel()
    if dock is not None:
        check(dock._foamcad_fields['combs'][0].isChecked(), 'a selected edge turns combs on')
        dock._foamcad_apply_button.click()
        # BUG-3037: Done runs the CAD.CURVATURE read in a worker; the comb is kept when the read lands
        from job_wait import _pump_until, wait_idle  # noqa: PLC0415
        _pump_until(lambda: curvature_map.kept(doc.Name) is not None
                    and find(joint.ViewObject.RootNode, 'FoamCADCurvatureComb'), 60.0)
        wait_idle()
        Gui.updateGui()
        display = curvature_map.kept(doc.Name)
        combs = find(joint.ViewObject.RootNode, 'FoamCADCurvatureComb')
        check(display is not None and display.objects == ['Joint'] and len(combs) == 1,
              'Done keeps a comb on the selected curve')
        Gui.Selection.clearSelection()
        Gui.runCommand('FoamCAD_CurvatureMap')
        Gui.updateGui()
        check(not curvature_map.active(doc.Name) and scene_of(doc) == before_scene,
              'pressing the button again removes it; the scene is as it was')
    check(shape_hashes(doc) == before_shapes, 'GUI path leaves geometry alone')
    check(gui_doc.Modified == modified and doc.UndoCount == undo, 'GUI path leaves the modified flag and undo alone')
    App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:
    failed.append('raised %r' % exc)
    raise
finally:
    print('CURVATURE MAP GUI CHECK: %s' % ('FAILED: %s' % failed if failed else 'PASSED'), flush=True)
if failed:
    raise RuntimeError('curvature map GUI check failed: %s' % failed)
