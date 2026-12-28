# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
"""Capture with effects (PLAN-028 A3): Capture, Turntable and MCP ``view_capture`` keep the shadows,
the shadow catcher and ambient occlusion.

The stock offscreen renderer draws the scene again in a context of its own, where the shadow maps and
AO textures of the on-screen frame do not exist. While a view shows effects, a capture with the
current background is therefore taken from the view's own frame: the core's ``GrabFramebuffer`` save
method renders one frame of the view and reads it back (it never blocks for more than that frame),
and the image is cropped to the asked aspect and scaled to the asked size. A transparent, white or
black background needs the offscreen renderer: the capture then falls back to it and the reply says
so (``note``), since the effects in that image are only what Coin's offscreen pass draws.
"""

from __future__ import annotations

import math

SAVE_PICTURE_PATH = "User parameter:BaseApp/Preferences/View"
GRAB = "GrabFramebuffer"

#: BUG-5073: the reply's note when the view's window paints no frame: why ("minimised", "hidden"), the effects.
UNPAINTED_NOTE = ("the window is %s and paints no frame: captured with the offscreen renderer; the view's effects (%s) "
                  "are left out or look different from the view; show the window to keep them")
#: The ``AntiAliasing`` setting of a view by its number of samples (``Gui::AntiAliasing``).
ANTI_ALIASING = {2: 2, 4: 3, 6: 5, 8: 4}

#: The note of the last capture (commands_views.save_image's callers read it for their reply).
LAST = [None]


def crop_box(src_w: int, src_h: int, width: int, height: int) -> tuple[int, int, int, int]:
    """(x, y, w, h) of the centred part of a ``src_w`` x ``src_h`` frame that has the aspect of ``width`` x
    ``height`` (pure)."""
    src_w, src_h = max(int(src_w), 1), max(int(src_h), 1)
    want = max(int(width), 1) / max(int(height), 1)
    if src_w / src_h > want:  # frame too wide: cut the sides
        w = max(int(round(src_h * want)), 1)
        return (src_w - w) // 2, 0, w, src_h
    h = max(int(round(src_w / want)), 1)
    return 0, (src_h - h) // 2, src_w, h


def extent(aspect: float) -> tuple[float, float]:
    """(width, height) a camera of height 1 shows at ``aspect``, as Coin adjusts it (a tall view keeps the width)."""
    aspect = max(float(aspect), 1e-6)
    return (aspect, 1.0) if aspect >= 1.0 else (1.0, 1.0 / aspect)


def frame_scale(view_aspect: float, capture_aspect: float) -> float:
    """How much the camera's height grows for the view's frame to hold all a capture of ``capture_aspect`` shows
    (1.0 when it already does); the capture is then the centred ``crop_box`` of that frame (pure)."""
    vw, vh = extent(view_aspect)
    cw, ch = extent(capture_aspect)
    return max(cw / vw, ch / vh, 1.0)


def plan(effects, background: str) -> dict:
    """How a capture is taken (pure): {"method": "frame" | "offscreen", "effects": [...], "note": str|None}."""
    effects = list(effects)
    if not effects:
        return {"method": "offscreen", "effects": [], "note": None}
    if background == "Current":
        return {"method": "frame", "effects": effects,
                "note": "effects (%s) captured from the view's own frame" % ", ".join(effects)}
    return {"method": "offscreen", "effects": effects,
            "note": ("background %s needs the offscreen renderer, which does not draw the view's effects "
                     "(%s) as the view shows them; capture with background current to keep them"
                     % (background.lower(), ", ".join(effects)))}


def held_effects():  # pragma: no cover - GUI host
    """Entered context: the effects stay on while a turntable orbits the camera (``__exit__`` ends it)."""
    from . import navigation  # noqa: PLC0415

    hold = navigation.held()
    hold.__enter__()
    return hold


def grab(view, path: str, width: int, height: int, background: str) -> dict:  # pragma: no cover - GUI host
    """Write ``view`` to ``path`` like ``View3DInventorPy.saveImage``, with the effects when the view shows any.

    Returns the ``plan`` of the capture; ``LAST[0]`` holds it too."""
    import FoamApp  # noqa: PLC0415

    from . import navigation, rig  # noqa: PLC0415

    how = plan(rig.effects_in(view), background)
    why = unpainted(view.graphicsView().viewport()) if how["method"] == "frame" else None
    if why:  # BUG-5073: the frame read back would be an old one or garbage
        how = {**how, "method": "offscreen", "note": UNPAINTED_NOTE % (why, ", ".join(how["effects"]))}
    LAST[0] = how
    if how["method"] != "frame":
        view.saveImage(path, width, height, background)
        return how
    navigation.resume_now(view)  # a capture's camera move must not leave the effects paused in the image
    group = FoamApp.ParamGet(SAVE_PICTURE_PATH)
    kept = group.GetString("SavePicture", "")
    smoothing = group.GetInt("AntiAliasing", 0)
    own = ANTI_ALIASING.get(_samples(view), 0) if smoothing == 0 else 0
    group.SetString("SavePicture", GRAB)
    if own:  # opened with anti-aliasing, turned off since: its frame cannot be read directly, the picture was noise
        group.SetInt("AntiAliasing", own)
    size = view.getSize()
    scale = frame_scale(size[0] / max(size[1], 1), width / max(height, 1))
    camera = view.getCameraNode()
    name, zoom = _zoom_field(camera)
    original = zoom.getValue() if zoom is not None else None
    try:
        with navigation.held():
            if zoom is not None and scale > 1.0 + 1e-6:  # a capture wider (or taller) than the view: see all of it
                zoom.setValue(scaled_zoom(name, original, scale))
            view.redraw()
            _render_now(view)
            if smoothing == 0 and not own:  # read as painted: the first frame after a tab switch has half a shadow
                _render_now(view)
            view.saveImage(path, width, height, background)
    finally:
        if zoom is not None and zoom.getValue() != original:
            zoom.setValue(original)
        group.SetString("SavePicture", kept)
        if own:
            group.SetInt("AntiAliasing", smoothing)
    _fit(path, width, height)
    return how


def unpainted(viewport) -> str | None:
    """Why the window of a view's ``viewport`` paints no frame now: "minimised", "hidden" or None (it does paint).

    Another program can hide the window (Erevnaa.AI does, for a tab that is not in front): Qt then still calls it
    visible, and only its native window's ``isExposed()`` tells."""
    window = viewport.window()
    if window.isMinimized():
        return "minimised"
    handle = window.windowHandle()
    if not viewport.isVisible() or handle is None or not handle.isExposed():
        return "hidden"
    return None


def _samples(view) -> int:  # pragma: no cover - GUI host
    """The samples per pixel of the view's own frame (the widget's ``format()`` always says 0)."""
    import shiboken6  # noqa: PLC0415
    from PySide6.QtOpenGLWidgets import QOpenGLWidget  # noqa: PLC0415

    viewport = view.graphicsView().viewport()
    if not isinstance(viewport, QOpenGLWidget):  # wrapped as a plain QWidget before QtOpenGLWidgets was imported
        viewport = shiboken6.wrapInstance(shiboken6.getCppPointer(viewport)[0], QOpenGLWidget)
    viewport.makeCurrent()
    try:
        return int(viewport.context().functions().glGetIntegerv(0x80A9))  # GL_SAMPLES
    finally:
        viewport.doneCurrent()


def _render_now(view) -> None:  # pragma: no cover - GUI host
    """Paint the view's frame now: without anti-aliasing ``GrabFramebuffer`` reads the last painted frame, which
    would not have the camera, the draw style or the zoom a capture just set.

    BUG-5037: ``repaint()`` does not do it. In a window that holds an OpenGL view Qt only queues the paint, and the
    capture read the frame of before. The queued request is delivered here."""
    try:
        from PySide6 import QtCore  # noqa: PLC0415

        viewport = view.graphicsView().viewport()
        viewport.update()
        QtCore.QCoreApplication.sendEvent(viewport.window(), QtCore.QEvent(QtCore.QEvent.Type.UpdateRequest))
    except Exception:  # noqa: BLE001 - a view without a graphics view: the grab renders its own frame
        pass


def _zoom_field(camera):  # pragma: no cover - GUI host
    """(name, field): an orthographic camera's ``height`` or a perspective camera's ``heightAngle``; (None, None)."""
    for name in ("height", "heightAngle"):
        found = camera.getField(name) if camera is not None else None
        if found is not None:
            from pivy import coin  # noqa: PLC0415

            return name, coin.cast(found, "SoSFFloat")
    return None, None


def scaled_zoom(name: str, value: float, scale: float) -> float:
    """``height`` times ``scale``; for ``heightAngle`` the half-angle's tangent times ``scale`` (pure)."""
    if name == "heightAngle":
        return 2.0 * math.atan(math.tan(value / 2.0) * scale)
    return value * scale


def _fit(path: str, width: int, height: int) -> None:  # pragma: no cover - GUI host
    """The frame grab has the view's aspect and is scaled to ``width``: crop to the asked aspect, scale exactly."""
    from PySide import QtCore, QtGui  # noqa: PLC0415

    image = QtGui.QImage(path)
    if image.isNull() or (image.width() == width and image.height() == height):
        return
    x, y, w, h = crop_box(image.width(), image.height(), width, height)
    image = image.copy(x, y, w, h).scaled(width, height, QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation)
    image.save(path)
