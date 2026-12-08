# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica (live turntable, modified for FoamCAD)
"""Live turntable (PLAN-028 A5): the camera of the active view turns about the vertical axis until stopped.

One full turn takes the document scene's ``TurntablePeriod`` seconds (``CAD.SCENE.SET turntable_period``;
negative turns the other way), read again on every frame so a change applies while it turns; a period under
0.1 s in size pauses it. The axis is Z through the centre of the scene box (``scene_box.box``; the origin before
the first measure), as upstream (parity rows TT03/TT05/TT06). Each frame turns the camera by the time since the
last one, at most ``MAX_STEP_S`` (a stalled frame never jumps), so the user can still zoom or orbit while it
turns. The display effects stay on while it turns (``navigation.hold``). Esc, the command again, closing the
view or the document stops it; the camera stays where the turn left it.
"""

from __future__ import annotations

import math
import time

from foamcad.scene import model as m
from foamcad.scene import objects as so

FRAME_MS = 16
MAX_STEP_S = 0.25   # upstream: a frame never turns more than this much time's worth
MIN_PERIOD_S = 0.1  # upstream: a smaller period (in size) pauses the turn
_state: dict = {"timer": None, "filter": None, "view": None, "start": None, "period": 15.0, "frames": 0}


def coin():
    from pivy import coin as _coin  # noqa: PLC0415 - GUI only

    return _coin


def _qt():
    try:
        from PySide import QtCore
    except ImportError:  # pragma: no cover
        from PySide6 import QtCore  # type: ignore[no-redef]
    return QtCore


def _dispatch():
    from .. import event_dispatch  # noqa: PLC0415 - the one application filter (BUG-2662)

    return event_dispatch


def period_of(doc) -> float:
    """The scene's TurntablePeriod in seconds (the field's default without a scene object)."""
    field = next(f for f in m.SCENE_FIELDS if f.key == "turntable_period")
    scene = so.scene_of(doc) if doc is not None else None
    try:
        value = float(so.read_value(scene, field)) if scene is not None and field.name in scene.PropertiesList \
            else float(field.default)
    except (TypeError, ValueError):
        value = float(field.default)
    return value if value else float(field.default)


def angle_at(seconds: float, period: float) -> float:
    """Radians turned after ``seconds`` at one turn per ``period`` seconds (negative period: clockwise)."""
    return 2.0 * math.pi * seconds / period


def step_angle(elapsed: float, period: float):
    """Radians to turn this frame after ``elapsed`` seconds (clamped to ``MAX_STEP_S``); None to pause."""
    if abs(period) < MIN_PERIOD_S:
        return None
    return angle_at(min(max(elapsed, 0.0), MAX_STEP_S), period)


def center_of(box):
    """(x, y, z) the turn goes round: the middle of the scene box, the origin without one."""
    if box is None:
        return (0.0, 0.0, 0.0)
    return ((box[0] + box[3]) / 2.0, (box[1] + box[4]) / 2.0, (box[2] + box[5]) / 2.0)


def pivot():
    """(x, y, z) the current turn goes round, or None when it is not turning: GUI checks read it."""
    return _state["start"][0] if _state["start"] is not None else None


def running() -> bool:
    return _state["timer"] is not None


def frames() -> int:
    """Frames drawn by the current (or last) turn: GUI checks read it."""
    return _state["frames"]


def _hold(on: bool) -> None:
    try:
        from . import navigation  # noqa: PLC0415 - the effects' navigation pause (PLAN-028 A3)
    except ImportError:
        return
    navigation.hold(on)


def _box(doc):
    try:
        from . import scene_box  # noqa: PLC0415 - the one scene box (INT/NOTES)
    except ImportError:
        return None
    return scene_box.box(doc) if doc is not None else None


def _document(name):
    import FoamApp  # noqa: PLC0415 - GUI only

    return FoamApp.listDocuments().get(name)


def _uid(doc) -> str:
    """BUG-4613: what tells the document the turn started on from a new one given the same name."""
    return str(getattr(doc, "Uid", "") or "") if doc is not None else ""


def start(view, doc) -> None:
    """Turn ``view``'s camera about the world Z axis through the middle of the scene."""
    if running():
        stop()
    QtCore = _qt()
    view.getCameraNode()  # fails now, not on the first frame, when the view has no camera
    _state.update(view=view, start=(center_of(_box(doc)), time.perf_counter()), period=period_of(doc), frames=0,
                  doc=doc.Name if doc is not None else "", uid=_uid(doc))
    timer = QtCore.QTimer()
    timer.setInterval(FRAME_MS)
    timer.timeout.connect(_tick)
    _state["timer"] = timer
    _state["filter"] = _EscFilter()
    _dispatch().install(QtCore.QCoreApplication.instance(), _state["filter"], (QtCore.QEvent.KeyPress,))  # BUG-2662
    _hold(True)
    timer.start()


def _tick() -> None:
    try:
        center, last = _state["start"]
        now = time.perf_counter()
        _state["start"] = (center, now)
        doc = _document(_state["doc"]) if _state["doc"] else None
        if _state["doc"] and (doc is None or _uid(doc) != _state.get("uid", "")):
            # BUG-4613: closed, or closed and a new document made under its name: the view is gone, never read it
            raise RuntimeError("document closed")
        _state["period"] = period = period_of(doc) if doc is not None else _state["period"]
        angle = step_angle(now - last, period)
        if angle is None:
            return
        c = coin()
        camera = _state["view"].getCameraNode()
        pivot = c.SbVec3f(*center)
        turn = c.SbRotation(c.SbVec3f(0, 0, 1), angle)
        # copies: pivy's getValue() returns the field's own value, which the write below changes (BUG-2434)
        position = c.SbVec3f(*camera.position.getValue().getValue())
        orientation = c.SbRotation(*camera.orientation.getValue().getValue())
        camera.position.setValue(pivot + turn.multVec(position - pivot))
        camera.orientation.setValue(orientation * turn)
        _state["frames"] += 1
    except Exception:  # noqa: BLE001 - the view or document closed under it
        stop()


def stop() -> None:
    timer, _state["timer"] = _state["timer"], None
    if timer is None:
        return
    timer.stop()
    event_filter, _state["filter"] = _state["filter"], None
    if event_filter is not None:
        _dispatch().remove(_qt().QCoreApplication.instance(), event_filter)
    _state["view"] = _state["start"] = None
    _hold(False)


def toggle(view, doc) -> bool:
    """Start or stop; True when it turns afterwards."""
    if running():
        stop()
        return False
    start(view, doc)
    return True


def _make_filter_class():
    QtCore = _qt()

    class EscFilter(QtCore.QObject):
        """Esc stops the turn (and still reaches whatever else listens for it)."""

        def eventFilter(self, _watched, event):  # noqa: N802 - Qt API
            if event.type() == QtCore.QEvent.KeyPress and event.key() == QtCore.Qt.Key_Escape:
                QtCore.QTimer.singleShot(0, stop)
            return False

    return EscFilter


_FILTER_CLASS = []


def _EscFilter():  # noqa: N802 - made on first use (Qt is imported late)
    if not _FILTER_CLASS:
        _FILTER_CLASS.append(_make_filter_class())
    return _FILTER_CLASS[0]()
