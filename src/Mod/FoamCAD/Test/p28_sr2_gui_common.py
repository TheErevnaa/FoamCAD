# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared fixture of the PLAN-028 SR-2 live checks (``Test/p28_sr2_*_gui_check.py``).

Not a check itself: each check imports it (``sys.path`` gets this folder from the check's ``__file__``). Scene
settings and lights go through the facade (``CAD.SCENE.SET`` / ``CAD.SCENE.LIGHT.ADD``) as the GUI does; the
effects are read from the 3D view's own frame (``grabFramebuffer``), i.e. what the user sees.
"""
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
import shiboken6
from PySide6 import QtGui, QtTest, QtWidgets
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from pivy import coin

from foamcad.scene import fx
from Gui.commands import invoke
from Gui.scene_fx import navigation, rig, shadows

OUT = Path(os.environ.get("FOAMCAD_VIEW_CAPTURE_OUT") or tempfile.mkdtemp(prefix="p28sr2_")).resolve()
OUT.mkdir(parents=True, exist_ok=True)
failed = []


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)
    return bool(ok)


def note(text):
    print("[INFO] " + text, flush=True)


def settle(ms=150):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def finish(name):
    if sys.exc_info()[1] is not None:  # called from a finally: the check itself broke off, which is no pass
        failed.append("broke off: %r" % sys.exc_info()[1])
    print("%s: %s" % (name, "FAILED: %s" % failed if failed else "PASSED"), flush=True)
    if failed:
        raise RuntimeError("%s failed: %s" % (name, failed))


def new_doc(name):
    for open_name in list(App.listDocuments()):
        App.closeDocument(open_name)
    settle(200)
    doc = App.newDocument(name)
    App.setActiveDocument(doc.Name)
    return doc


def box(doc, name, x, y, z, dx, dy, dz):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = Part.makeBox(dx, dy, dz, App.Vector(x, y, z))
    return obj


def view_of(doc):
    return Gui.getDocument(doc.Name).activeView()


def top_view(doc, size=None):
    """Orthographic top view fitted to the model; ``size`` sets the visible height (mm) for a known scale."""
    doc.recompute()
    view = view_of(doc)
    view.setAnimationEnabled(False)
    view.setCameraType("Orthographic")
    view.viewTop()
    view.fitAll()
    if size is not None:
        view.getCameraNode().height.setValue(size)
    settle(200)
    return view


def scene_set(**params):
    result = invoke("CAD.SCENE.SET", **params)
    settle(100)
    return result


def add_sun(azimuth=270.0, elevation=45.0, **extra):
    """A directional light that casts; azimuth 270 comes from -X, so shadows fall towards +X."""
    result = invoke("CAD.SCENE.LIGHT.ADD", kind="Directional", azimuth=azimuth, elevation=elevation,
                    cast_shadows=True, label="Sun", **extra)
    settle(100)
    return result


def wait_effects(view, wanted, timeout_s=8.0):
    """Wait (pumping events) until ``view`` draws exactly the set ``wanted`` (bounds land off the GUI thread)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if set(rig.effects_in(view)) == set(wanted):
            settle(250)  # one more frame with the effect built
            return True
        settle(50)
    return set(rig.effects_in(view)) == set(wanted)


def gl_viewport(view):
    """The view's QOpenGLWidget viewport. ``viewport()`` is typed QWidget, and a wrapper made before
    QtOpenGLWidgets was imported stays a plain QWidget, so it is re-wrapped as the GL widget it is."""
    widget = view.graphicsView().viewport()
    if not isinstance(widget, QOpenGLWidget):
        assert widget.inherits("QOpenGLWidget"), widget.metaObject().className()
        widget = shiboken6.wrapInstance(shiboken6.getCppPointer(widget)[0], QOpenGLWidget)
    return widget


def frame(view):
    """The view's own rendered frame (what is on screen, effects included)."""
    settle(50)
    # the core viewer's grab (as Capture's GrabFramebuffer save method): QOpenGLWidget.grabFramebuffer() would run
    # the widget's empty paintGL, since the view paints through QGraphicsView, and returns a black image
    return view.getViewer().grabFramebuffer()


def pixel_of(view, image, point):
    """Pixel of world ``point`` in ``image`` (a frame of ``view``)."""
    camera = view.getCameraNode()
    volume = camera.getViewVolume(image.width() / max(image.height(), 1))
    screen = volume.projectToScreen(coin.SbVec3f(*point))
    return int(round(screen[0] * image.width())), int(round((1.0 - screen[1]) * image.height()))


def grey(image, x, y, r=3):
    """Median grey of a (2r+1)^2 patch."""
    values = sorted(QtGui.QColor(image.pixel(min(max(x + i, 0), image.width() - 1),
                                             min(max(y + j, 0), image.height() - 1))).value()
                    for i in range(-r, r + 1) for j in range(-r, r + 1))
    return values[len(values) // 2]


def probe(view, image, point, r=3):
    x, y = pixel_of(view, image, point)
    return grey(image, x, y, r)


def render_ms(view, frames=30, orbit_deg=0.0):
    """GUI-thread milliseconds per frame: ``frames`` synchronous repaints (each one finished on the GPU), turning
    the camera ``orbit_deg`` about Z between frames (0: a still view)."""
    viewport = gl_viewport(view)
    camera = view.getCameraNode()
    turn = coin.SbRotation(coin.SbVec3f(0, 0, 1), orbit_deg * 3.141592653589793 / 180.0)
    times = []
    for _ in range(frames):
        if orbit_deg:
            camera.orientation.setValue(camera.orientation.getValue() * turn)
        QtWidgets.QApplication.processEvents()  # the camera sensor runs from the event loop, as in real use
        t0 = time.perf_counter()
        viewport.repaint()
        viewport.makeCurrent()
        viewport.context().functions().glFinish()
        viewport.doneCurrent()
        times.append((time.perf_counter() - t0) * 1000.0)
    return {"median_ms": round(statistics.median(times), 2), "max_ms": round(max(times), 2), "frames": frames}


def write_json(name, data):
    path = OUT / name
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    note("wrote %s" % path)
    return path


__all__ = ["App", "Gui", "OUT", "add_sun", "box", "check", "failed", "finish", "frame", "fx", "grey", "navigation",
           "new_doc", "note", "pixel_of", "probe", "render_ms", "rig", "scene_set", "settle", "shadows", "top_view",
           "view_of", "wait_effects", "write_json"]
