# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 A3 (SR-2): FoamCAD overlays draw unshadowed and stay pickable with shadows and AO on.

Run with ``Distribution/gui_evidence.py --script Test/p28_sr2_overlays_gui_check.py``. Only the model is inside the
shadow group; overlays (manipulator handles, dimension labels, the minibar's marks...) are added to the view's root
after it. A stand-in overlay (a small red cube added to the root, as the manipulators add theirs) placed inside the
box's shadow keeps its colour, a ray pick hits it outside the shadow group, the box itself is still picked and
selected through the view.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import (OUT, Gui, add_sun, box, check, finish, frame, new_doc, note,  # noqa: E402
                                pixel_of, scene_set, settle, shadows, top_view, wait_effects)
from PySide6 import QtGui  # noqa: E402
from pivy import coin  # noqa: E402


def overlay(at):
    sep = coin.SoSeparator()
    sep.setName("P28OverlayStandIn")
    light = coin.SoLightModel()
    light.model = coin.SoLightModel.BASE_COLOR
    colour = coin.SoBaseColor()
    colour.rgb = (1.0, 0.0, 0.0)
    move = coin.SoTranslation()
    move.translation = at
    cube = coin.SoCube()
    cube.width = cube.height = cube.depth = 6
    for node in (light, colour, move, cube):
        sep.addChild(node)
    return sep


def rgb(image, view, point):
    x, y = pixel_of(view, image, point)
    return QtGui.QColor(image.pixel(x, y)).getRgb()[:3]


def pick(view, point):
    """Names along the path a ray pick at world ``point``'s pixel hits (the view's whole scene)."""
    viewer = view.getViewer()
    manager = viewer.getSoRenderManager()
    region = manager.getViewportRegion()
    size = region.getViewportSizePixels()
    camera = view.getCameraNode()
    screen = camera.getViewVolume(size[0] / max(size[1], 1)).projectToScreen(coin.SbVec3f(*point))
    action = coin.SoRayPickAction(region)
    action.setPoint(coin.SbVec2s(int(screen[0] * size[0]), int(screen[1] * size[1])))
    action.apply(manager.getSceneGraph())
    hit = action.getPickedPoint()
    if hit is None:
        return []
    path = hit.getPath()
    return [path.getNode(i).getName().getString() for i in range(path.getLength())]


def run():
    doc = new_doc("P28Overlays")
    box(doc, "Ground", -100, -100, -1, 200, 200, 1)
    body = box(doc, "Box", -10, -10, 0, 20, 20, 20)
    add_sun(azimuth=270.0, elevation=45.0)
    view = top_view(doc, size=120)
    root = view.getSceneGraph()
    at = (20.0, 0.0, 3.0)
    stand_in = overlay(at)
    stand_in.ref()
    root.addChild(stand_in)
    settle(200)
    plain = rgb(frame(view), view, at)

    scene_set(shadows=True, ambient_occlusion=True, shadow_darkness=0.9)
    check(wait_effects(view, {"shadows", "ambient_occlusion"}), "shadows and AO on")
    image = frame(view)
    image.save(str(OUT / "overlays_effects_on.png"))
    shaded = rgb(image, view, at)
    note("overlay colour off %s, on %s" % (plain, shaded))
    check(max(abs(a - b) for a, b in zip(plain, shaded)) <= 12, "the overlay is not darkened by shadows or AO")

    names = pick(view, (at[0], at[1], at[2] + 3))
    note("pick path at the overlay: %s" % names)
    check("P28OverlayStandIn" in names, "a ray pick hits the overlay")
    check(shadows.GROUP_NAME not in names, "the overlay is outside the shadow group")
    model_names = pick(view, (0.0, 0.0, 20.0))
    check(shadows.GROUP_NAME in model_names, "the model is inside the shadow group")

    x, y = pixel_of(view, image, (0, 0, 20))
    ratio = image.devicePixelRatio() or 1.0
    info = view.getObjectInfo((int(x / ratio), int(view.getSize()[1] - y / ratio)))
    note("getObjectInfo at the box: %s" % info)
    check(bool(info) and info.get("Object") == body.Name, "the box is still picked through the view")
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, body.Name)
    settle(300)
    check([o.Name for o in Gui.Selection.getSelection(doc.Name)] == [body.Name], "the box can be selected")
    Gui.Selection.clearSelection()
    root.removeChild(stand_in)
    stand_in.unref()
    scene_set(shadows=False, ambient_occlusion=False)
    check(wait_effects(view, set()), "effects off")


try:
    run()
except Exception as exc:
    check(False, "raised %r" % exc)
finally:
    finish("P28 SR-2 OVERLAYS GUI CHECK")
