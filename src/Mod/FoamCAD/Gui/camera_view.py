# SPDX-License-Identifier: LGPL-2.1-or-later
"""Exact cameras on the live 3D view: `camera.Camera` <-> the Coin camera node, plus the scale-bar stamp.

The Camera panel, the Match Photo tool and ``view_capture`` all go through this module, so an exact camera
means the same thing in each. The conversion maths is pure (`coin_values`, `camera_from_coin`) and unit-tested;
only `apply_exact`, `read_exact` and `stamp_scale_bar` touch Coin / Qt.

Coin's ADJUST_CAMERA mapping puts ``heightAngle`` (``height``) on the narrower image side, so for an image
taller than wide the stored vertical field of view has to be converted both ways.
"""

from __future__ import annotations

import math

from foamcad.cad import camera as cam


def coin_values(camera: cam.Camera, aspect: float) -> dict:
    """What to set on the Coin node for `camera` shown in a viewport of `aspect` (width / height)."""
    right, up, back = camera.basis()
    out = {"position": camera.eye, "right": right, "up": up, "back": back,
           "focal_distance": camera.distance, "projection": camera.projection}
    if camera.projection == "orthographic":
        out["height"] = camera.ortho_height if aspect >= 1.0 else camera.ortho_height * aspect
    else:
        tan_half = math.tan(math.radians(camera.fov) / 2.0)
        out["height_angle"] = math.radians(camera.fov) if aspect >= 1.0 else 2.0 * math.atan(tan_half * aspect)
    return out


def camera_from_coin(position, right, up, back, focal_distance: float, projection: str, *, height_angle: float = 0.0,
                     height: float = 0.0, width_px: int = 1280, height_px: int = 960,
                     sensor_height: float = cam.DEFAULT_SENSOR_HEIGHT) -> cam.Camera:
    """The exact camera a Coin node describes, seen in an image of `width_px` x `height_px`."""
    aspect = width_px / height_px
    target = tuple(position[i] - back[i] * focal_distance for i in range(3))
    common = dict(eye=tuple(position), target=target, up=tuple(up), width=int(width_px), height=int(height_px),
                  sensor_height=sensor_height)
    if projection.lower() == "orthographic":
        return cam.Camera(projection="orthographic", ortho_height=height if aspect >= 1.0 else height / aspect,
                          **common)
    tan_half = math.tan(height_angle / 2.0)
    vertical = height_angle if aspect >= 1.0 else 2.0 * math.atan(tan_half / aspect)
    return cam.Camera(projection="perspective", fov=math.degrees(vertical), **common)


def apply_exact(view, camera: cam.Camera, aspect: float) -> None:  # pragma: no cover - needs Coin
    """Set `view`'s camera to `camera` (the viewport has `aspect`)."""
    import FoamApp
    from pivy import coin

    values = coin_values(camera, aspect)
    wanted = "Orthographic" if camera.projection == "orthographic" else "Perspective"
    if view.getCameraType() != wanted:
        view.setCameraType(wanted)
    rotation = FoamApp.Rotation(FoamApp.Vector(*values["right"]), FoamApp.Vector(*values["up"]),
                                FoamApp.Vector(*values["back"]), "ZYX")
    node = view.getCameraNode()
    # On the node, not view.setCameraOrientation: that starts the navigation animation, whose frames then
    # overwrite the position set below (the preview drifted to an in-between camera).
    node.orientation.setValue(coin.SbRotation(*rotation.Q))
    node.position.setValue(*values["position"])
    node.focalDistance.setValue(values["focal_distance"])
    if camera.projection == "orthographic":
        node.height.setValue(values["height"])
    else:
        node.heightAngle.setValue(values["height_angle"])
    action = coin.SoGetBoundingBoxAction(coin.SbViewportRegion())
    action.apply(view.getSceneGraph())
    scene = action.getBoundingBox()
    if not scene.isEmpty():
        box = (*scene.getMin().getValue(), *scene.getMax().getValue())
        near, far = camera.clip_range(box)
        node.nearDistance.setValue(near)
        node.farDistance.setValue(far)


def read_exact(view, width_px: int, height_px: int,
               sensor_height: float = cam.DEFAULT_SENSOR_HEIGHT) -> cam.Camera:  # pragma: no cover - needs Coin
    """The view's current camera as an exact `Camera` for an image of `width_px` x `height_px`."""
    import FoamApp

    node = view.getCameraNode()
    rotation = view.getCameraOrientation()
    axes = [tuple(rotation.multVec(FoamApp.Vector(*axis))) for axis in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
    orthographic = view.getCameraType() == "Orthographic"
    return camera_from_coin(
        tuple(node.position.getValue().getValue()), *axes, node.focalDistance.getValue(),
        "orthographic" if orthographic else "perspective",
        height_angle=0.0 if orthographic else node.heightAngle.getValue(),
        height=node.height.getValue() if orthographic else 0.0,
        width_px=width_px, height_px=height_px, sensor_height=sensor_height)


def stamp_scale_bar(path: str, bar: dict) -> None:  # pragma: no cover - needs Qt
    """Draw the scale bar (a `camera.scale_bar` result) onto the saved PNG, lower left."""
    from PySide import QtGui

    image = QtGui.QImage(path)
    if image.isNull():
        raise OSError(f"cannot reopen {path} to draw the scale bar")
    painter = QtGui.QPainter(image)
    try:
        length = max(int(round(bar["length_px"])), 1)
        x0, y0 = 16, image.height() - 24
        ink = QtGui.QColor(20, 20, 20)
        painter.fillRect(x0 - 1, y0 - 1, length + 2, 6, QtGui.QColor(255, 255, 255, 200))
        painter.fillRect(x0, y0, length, 4, ink)
        painter.fillRect(x0, y0 - 5, 2, 14, ink)
        painter.fillRect(x0 + length - 2, y0 - 5, 2, 14, ink)
        painter.setPen(ink)
        painter.drawText(x0, y0 - 8, bar["label"])
    finally:
        painter.end()
    if not image.save(path, "PNG"):
        raise OSError(f"cannot write {path} with its scale bar")
