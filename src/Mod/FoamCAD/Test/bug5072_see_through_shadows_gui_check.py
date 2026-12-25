# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: the shadow maps are drawn once a frame, however many see-through shapes are shown (BUG-5072).

Each see-through shape (a transparent body, a plane or axis of an origin) made the view draw all shadow maps once
more: 40 uses of a part with its planes and axes shown took 26 s a frame. A node in an opaque body counts how often
the model is drawn in one frame; that number must not grow with the see-through shapes, with either setting of
Transparency. And each see-through shape is still seen.
Run: Distribution/gui_evidence.py --script Test/bug5072_see_through_shadows_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
import FoamApp as App  # noqa: E402
import FoamGui as Gui  # noqa: E402
import Part  # noqa: E402
from pivy import coin  # noqa: E402
from PySide6 import QtCore  # noqa: E402

import p28_sr2_gui_common as C  # noqa: E402

VIEW = App.ParamGet("User parameter:BaseApp/Preferences/View")
DRAWN = [0]


def draw(view):
    """One frame; how often the counting body was drawn in it, and the milliseconds."""
    viewport = view.graphicsView().viewport()
    DRAWN[0] = 0
    start = time.perf_counter()
    viewport.update()
    QtCore.QCoreApplication.sendEvent(viewport.window(), QtCore.QEvent(QtCore.QEvent.Type.UpdateRequest))
    return DRAWN[0], round((time.perf_counter() - start) * 1000)


def place(n):
    return App.Vector(30 * (n % 6), 30 * (n // 6), 10)


def bodies(doc, count):
    """Transparent solids, and every third a single face, which "Backface pass" draws from both sides."""
    for n in range(count):
        glass = doc.addObject("Part::Feature", "Glass%d" % n)
        glass.Shape = Part.makePlane(20, 20) if n % 3 == 2 else Part.makeBox(20, 20, 20)
        glass.Placement.Base = place(n)
        glass.ViewObject.Transparency = 60


def marks(doc, count):
    unit = doc.addObject("App::Part", "Unit")
    unit.addObject(doc.addObject("Part::Box", "Body"))
    for n in range(count):
        use = doc.addObject("App::Link", "Glass%d" % n)
        use.LinkedObject = unit
        use.Placement.Base = place(n)
    doc.recompute()
    for part in [unit.Origin, *unit.Origin.OriginFeatures]:
        part.Visibility = True
    unit.Visibility = False


def seen(view, obj):
    """Hiding the shape changes the picture."""
    with_it = C.frame(view)
    obj.ViewObject.Visibility = False
    C.settle(400)
    without = C.frame(view)
    obj.ViewObject.Visibility = True
    C.settle(400)
    return sum(with_it.pixel(x, y) != without.pixel(x, y)
               for y in range(0, with_it.height(), 2) for x in range(0, with_it.width(), 2))


def scene(what, build, count):
    doc = C.new_doc("Glass")
    floor = C.box(doc, "Floor", 0, 0, 0, 180, 180, 5)
    build(doc, count)
    doc.recompute()

    def drawn(_data, action):
        DRAWN[0] += action.isOfType(coin.SoGLRenderAction.getClassTypeId())
    counter = coin.SoCallback()
    counter.setCallback(drawn, None)
    floor.ViewObject.RootNode.addChild(counter)
    view = C.view_of(doc)
    view.setAnimationEnabled(False)
    view.setCameraType("Orthographic")
    view.viewIsometric()
    view.fitAll()
    C.scene_set(shadows=True, ambient_occlusion=False)
    C.check(C.wait_effects(view, ["shadows"]), "%s, %d: shadows are shown" % (what, count))
    found = {}
    for setting, value in (("One pass", 0), ("Backface pass", 1)):
        VIEW.SetInt("TransparentObjectRenderType", value)
        C.settle(500)
        draw(view)
        frames = [draw(view) for _ in range(3)]
        found[setting] = max(n for n, _ms in frames)
        C.note("%s, %d, %s: the body is drawn %d times a frame, %s ms"
               % (what, count, setting, found[setting], [ms for _n, ms in frames]))
        for name in ("Glass0", "Glass2"):
            pixels = seen(view, doc.getObject(name))
            C.check(pixels > 50, "%s, %d, %s: %s is seen, %d sampled pixels" % (what, count, setting, name, pixels))
    App.closeDocument(doc.Name)
    return found


def main():
    Gui.activateWorkbench("FoamCADModel")
    before = VIEW.GetInt("TransparentObjectRenderType", 0)
    try:
        for what, build in (("bodies", bodies), ("marks of an origin", marks)):
            few, many = scene(what, build, 3), scene(what, build, 12)
            for setting in few:
                C.check(1 < few[setting] == many[setting], "%s, %s: the model is drawn as often with 12 as with 3 -- %s"
                        % (what, setting, (few[setting], many[setting])))
    finally:
        VIEW.SetInt("TransparentObjectRenderType", before)
        C.finish("bug5072_see_through_shadows_gui_check")


main()
