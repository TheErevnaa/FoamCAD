# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: one Fit All fits, also from very far out and with marks shown (BUG-5075); no corner is cut off (BUG-5087).

A datum or a labelled axis keeps one size on the screen, so its size in the model follows the zoom. Fit All took the
box with the marks as large as they were before it: from very far out the view needed a third use, and the second one
could leave a corner of a part at the border. The first use must give what further ones give, with everything inside.
In a perspective view the corner of a plain box near the eye was cut off, whatever the zoom was before.
Run: Distribution/gui_evidence.py --script Test/bug5075_fit_all_far_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
import FoamApp as App  # noqa: E402
import FoamGui as Gui  # noqa: E402
from pivy import coin  # noqa: E402
from PySide6 import QtWidgets  # noqa: E402

import p28_sr2_gui_common as C  # noqa: E402

FIRST_ZOOMS = (10.0, 60.0, 220.0, 3000.0, 100000.0)


def margins(view, doc):
    """Per object shown the least distance of its points to the border, in pixels, in the picture on screen."""
    manager = view.getViewer().getSoRenderManager()
    region = manager.getViewportRegion()
    width, height = region.getViewportSizePixels().getValue()
    out = {}
    for obj in doc.Objects:
        if not obj.ViewObject.Visibility:
            continue
        search = coin.SoSearchAction()
        search.setNode(obj.ViewObject.RootNode)
        search.setSearchingAll(True)
        search.apply(manager.getSceneGraph())
        if search.getPath() is None:
            continue
        found = []

        def take(action, *vertices):
            for vertex in vertices:
                point = action.getModelMatrix().multVecMatrix(vertex.getPoint())
                x, y = action.getViewVolume().projectToScreen(point).getValue()[:2]
                found.append(min(x * width, (1 - x) * width, y * height, (1 - y) * height))
        walk = coin.SoCallbackAction()
        walk.setViewportRegion(region)
        shape = coin.SoShape.getClassTypeId()
        walk.addTriangleCallback(shape, lambda _d, a, p, q, r: take(a, p, q, r), None)
        walk.addLineSegmentCallback(shape, lambda _d, a, p, q: take(a, p, q), None)
        walk.addPointCallback(shape, lambda _d, a, p: take(a, p), None)
        walk.apply(search.getPath())
        if found:
            out[obj.Name] = round(min(found))
    return out


def size_of(view):
    camera = view.getCameraNode()
    return camera.height.getValue() if hasattr(camera, "height") else camera.focalDistance.getValue()


def datums(doc):
    for kind, name, x in (("Part::DatumPlane", "Plane", 100), ("Part::DatumLine", "Line", -50),
                          ("Part::DatumPoint", "Point", 150)):
        doc.addObject(kind, name).Placement.Base = App.Vector(x, 0, 0)


def axes(doc):
    system = doc.addObject("Part::LocalCoordinateSystem", "Axes")
    system.Placement.Base = App.Vector(100, 0, 40)
    for part in system.OriginFeatures:
        part.Visibility = True


def main():
    Gui.activateWorkbench("FoamCADModel")
    for what, build in (("a box alone", lambda _doc: None), ("datums", datums), ("labelled axes", axes)):
        doc = C.new_doc("Fit")
        block = doc.addObject("Part::Box", "Block")
        block.Length, block.Width, block.Height = 60, 60, 20
        build(doc)
        doc.recompute()
        view = C.view_of(doc)
        for kind in ("Orthographic", "Perspective"):
            for animated in (False, True):
                for zoom in FIRST_ZOOMS:
                    view.setAnimationEnabled(False)
                    view.setCameraType(kind)
                    view.viewIsometric()
                    view.fitAll()
                    camera = view.getCameraNode()
                    if kind == "Orthographic":
                        camera.height.setValue(zoom)
                    else:  # as far from the same point
                        away = camera.orientation.getValue().multVec(coin.SbVec3f(0, 0, 1))
                        middle = camera.position.getValue() - away * camera.focalDistance.getValue()
                        camera.position.setValue(middle + away * zoom)
                        camera.focalDistance.setValue(zoom)
                    view.setAnimationEnabled(animated)
                    C.settle(300)
                    sizes, least = [], []
                    for _ in range(4):
                        start = time.perf_counter()
                        Gui.runCommand("Std_ViewFitAll", 0)
                        took = time.perf_counter() - start
                        C.settle(300)
                        sizes.append(size_of(view))
                        least.append(min(margins(view, doc).values()))
                    C.check(abs(sizes[0] - sizes[-1]) <= 0.01 * sizes[-1] and min(least) >= 20,
                            "%s, %s, animation %s, from %g: the first Fit All gives what the fourth gives, nothing at the"
                            " border -- sizes %s, margins %s px, %.2f s"
                            % (what, kind, "on" if animated else "off", zoom, [round(s, 1) for s in sizes], least, took))
        view.setAnimationEnabled(False)
    window = view.graphicsView()
    while not isinstance(window, QtWidgets.QMdiSubWindow):
        window = window.parentWidget()
    window.showNormal()
    window.resize(420, 760)
    for kind in ("Orthographic", "Perspective"):
        view.setCameraType(kind)
        view.viewIsometric()
        C.settle(300)
        Gui.runCommand("Std_ViewFitAll", 0)
        C.settle(300)
        wide, high = view.getViewer().getSoRenderManager().getViewportRegion().getViewportSizePixels().getValue()
        least = min(margins(view, doc).values())
        C.check(wide < high and least >= 10, "a window higher than wide, %s: nothing at the border -- %d x %d, margin %d px"
                % (kind, wide, high, least))
    C.finish("bug5075_fit_all_far_gui_check")


try:
    main()
finally:
    for name in list(App.listDocuments()):
        App.closeDocument(name)
