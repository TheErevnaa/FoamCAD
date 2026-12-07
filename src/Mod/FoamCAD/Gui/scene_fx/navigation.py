# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica (navigation pause, modified for FoamCAD)
"""Fluid navigation: the viewport effects pause while the camera of a view moves.

Ambient occlusion is recomputed for every frame the camera moves, and real-time shadows re-render
their maps; on a heavy model that is what makes orbiting sluggish. So while a view's camera moves its
effects pause (``WhileNavigating``: Pause all / Pause AO / Keep) and return ``NavigationResumeDelay``
milliseconds after it stops.

* Movement is seen by a sensor on the camera node: it fires whatever moves the camera (mouse,
  SpaceMouse, navigation cube, view presets, animations) and nothing else. Editing the model, dragging
  a manipulator handle or a light gizmo moves no camera, so it is not navigation and keeps the effects
  live. FoamCAD re-fits the clipping planes when the model changes: those fields are left out.
* Pausing flips a switch (AO) and the shadow group's ``isActive``: nothing is rebuilt, resuming is
  instant. The shadow catcher never pauses (it does not depend on the camera).
* ``hold`` keeps the effects on although the camera moves (turntable capture, live turntable).
"""

from __future__ import annotations

from foamcad.scene import fx

from . import nodes

#: id(view) -> _ViewState
_STATES: dict = {}
_HOLD = [0]
_EDITING = [False]


class _ViewState:
    def __init__(self):
        from PySide import QtCore  # noqa: PLC0415

        self.mode = fx.DEFAULT_NAVIGATION_MODE
        self.delay = fx.DEFAULT_RESUME_DELAY_MS
        self.paused = False
        self.ao_root = None
        self.shadow_group = None
        self.camera_address = 0
        self.pose = None
        self.moves = 0  # camera moves seen (GUI checks read it)
        self.sensor = nodes.weak_sensor("SoNodeSensor", self._camera_changed)  # BUG-4455: pivy pins a callback
        self.timer = QtCore.QTimer()
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._stopped)

    def watch(self, camera) -> None:
        address = nodes.node_address(camera)
        if address == self.camera_address:
            return
        self.sensor.detach()
        self.camera_address = address
        self.pose = pose_of(camera)
        if camera is not None:
            self.sensor.attach(camera)

    def _camera_changed(self, _data, _sensor) -> None:
        pose = pose_of(self.sensor.getAttachedNode())
        if pose == self.pose:
            return
        self.pose = pose
        self.moves += 1
        if self.mode == fx.KEEP or _HOLD[0] > 0 or not self.has_effects():
            return
        self.timer.start(max(int(self.delay), 0))
        if not self.paused:
            self.paused = True
            self.apply()

    def _stopped(self) -> None:
        if self.paused:
            self.paused = False
            self.apply()

    def has_effects(self) -> bool:
        return self.ao_root is not None or self.shadow_group is not None

    def apply(self) -> None:
        """Put the effect nodes in the state ``paused`` and ``mode`` call for."""
        from . import ambient_occlusion, shadows  # noqa: PLC0415

        paused = fx.paused_effects(self.mode, self.paused)
        if self.ao_root is not None:
            ambient_occlusion.set_paused(self.ao_root, paused["ao"])
        if self.shadow_group is not None:
            shadows.set_active(self.shadow_group, not paused["shadows"] and not _EDITING[0])

    def set_nodes(self, ao_root, shadow_group) -> None:
        """Remember the effect nodes, holding a reference while we do (a wrapper is not always one)."""
        for name, node in (("ao_root", ao_root), ("shadow_group", shadow_group)):
            old = getattr(self, name)
            if nodes.same_node(old, node):
                continue
            if node is not None:
                node.ref()
            setattr(self, name, node)
            if old is not None:
                old.unref()

    def release(self) -> None:
        self.timer.stop()
        self.sensor.detach()
        self.camera_address = 0
        self.paused = False
        self.set_nodes(None, None)


def pose_of(camera):
    """What navigation changes: position, orientation and zoom (height / heightAngle); not the clip planes."""
    if camera is None:
        return None
    c = nodes.coin()
    pose = list(camera.position.getValue().getValue())
    pose += list(camera.orientation.getValue().getValue())
    for name in ("height", "heightAngle"):
        found = camera.getField(name)
        if found is not None:
            pose.append(c.cast(found, "SoSFFloat").getValue())
    return tuple(round(value, 6) for value in pose)


def update(view, mode: str, delay: int, ao_root, shadow_group) -> None:
    """Tell the watcher what a view holds now (every sync)."""
    state = _STATES.get(id(view))
    if state is None:
        if ao_root is None and shadow_group is None:
            return
        state = _STATES[id(view)] = _ViewState()
    state.mode = mode if mode in fx.NAVIGATION_MODES else fx.DEFAULT_NAVIGATION_MODE
    state.delay = delay
    state.set_nodes(ao_root, shadow_group)
    state.watch(view.getCameraNode())
    if state.mode == fx.KEEP:
        state.paused = False
    state.apply()


def state(view):
    """The watcher of ``view`` (None when it has no effects): ``paused``, ``moves``, ``mode``, ``delay``."""
    return _STATES.get(id(view))


def forget(view) -> None:
    """Drop the watcher of a view that is closing (it holds a reference on the view's shadow group)."""
    item = _STATES.pop(id(view), None)
    if item is not None:
        item.release()


def forget_except(view_ids) -> None:
    for key in [k for k in _STATES if k not in view_ids]:
        _STATES.pop(key).release()


def editing(on: bool) -> None:
    """Shadows off while a sketch is edited (pauses.py)."""
    _EDITING[0] = bool(on)
    for item in _STATES.values():
        item.apply()


def is_editing() -> bool:
    return _EDITING[0]


def hold(on: bool) -> None:
    """Keep the effects on although the camera moves; calls nest."""
    _HOLD[0] = max(0, _HOLD[0] + (1 if on else -1))
    if _HOLD[0]:
        for item in _STATES.values():
            if item.paused:
                item.timer.stop()
                item.paused = False
                item.apply()


class held:
    """``with navigation.held():`` -- the effects stay on for a turntable or a capture."""

    def __enter__(self):
        hold(True)
        return self

    def __exit__(self, *_exc):
        hold(False)


def resume_now(view) -> None:
    """End a pause of ``view`` at once (a capture after a camera move must show the effects)."""
    item = _STATES.get(id(view))
    if item is not None and item.paused:
        item.timer.stop()
        item.paused = False
        item.apply()
