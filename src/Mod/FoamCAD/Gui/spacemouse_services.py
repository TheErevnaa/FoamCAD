# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica
# Ported from ShowRoom (SpaceNav/spacenav_commands.py, SpaceNav/sketch_lock.py, SpaceNav/orbit_selection.py),
# LGPL-2.1-or-later; modified for FoamCAD: one module, the settings in the FoamCAD preferences (group
# SpaceMouse), the parameter store reached through `_param` so the logic is unit-tested, and no FoamApp, FoamGui
# or pivy import at module level.
"""SpaceMouse axis locks, no rotation in a sketch, and rotate around the selection (PLAN-028 PC: SM01-SM05).

The built-in (legacy, spacenav based) SpaceMouse support reads the Spaceball Motion parameters below at every
motion event, so flipping them takes effect at once; they are the settings of Tools > Customize > Spaceball
Motion. With the 3Dconnexion driver in control (NavLib, "Legacy SpaceMouse devices" off) the driver owns the
axes and these parameters are ignored; `Gui/spacemouse.py` (BUG-1010) chooses that backend and is not touched.

* Locks: ``Rotations`` / ``Translations`` / ``RollEnable`` off = rotation / translation / roll locked.
* Sketch lock: while a sketch is in edit and the option is on, the rotation lock is switched on and given back
  as it was when the sketch closes (a 300 ms timer: there is no Python notification for "edit started").
* Rotate around the selection: the view slides so the selection is in its middle, the focal point goes to its
  depth, and every camera move is corrected so the selection's centre is what stays still (exact with the
  rotation mode "Window center", which is set while the option is on and given back after). While something is
  selected the pan axes are off (zoom stays), unless the user turns that off.
"""

from __future__ import annotations

MOTION_GROUP = "User parameter:BaseApp/Spaceball/Motion"
PREFS = "User parameter:BaseApp/Preferences/Mod/FoamCAD/SpaceMouse"
VIEW_PREFS = "User parameter:BaseApp/Preferences/View"

ROTATIONS, TRANSLATIONS, ROLL = "Rotations", "Translations", "RollEnable"

SKETCH_PARAM = "SpaceMouseSketchNoRotation"
SKETCH_SAVED = "SpaceMouseSketchPreviousRotationLock"  # -1: not in a sketch
SKETCH_INTERVAL_MS = 300

ORBIT_PARAM = "SpaceMouseOrbitSelection"
ORBIT_SAVED_MODE = "SpaceMouseOrbitPreviousRotationMode"
CENTER_PARAM = "SpaceMouseCenterSelection"
LOCK_PAN_PARAM = "SpaceMouseLockPan"
WINDOW_CENTER = 0
ALL_AXES = ("PanLREnable", "PanUDEnable", "ZoomEnable")
SAVED_PREFIX = "SpaceMouseOrbitPrevious"
MIN_DEPTH = 1.0  # mm: closest the camera gets to the selection
CENTER_MS = 250  # how long the view takes to centre the selection

def _param(path):  # unit tests replace this with a stand-in store
    import FoamApp

    return FoamApp.ParamGet(path)


def _log(text):
    try:
        import FoamApp

        FoamApp.Console.PrintLog("[FoamCAD] %s\n" % text)
    except Exception:  # noqa: BLE001 - plain CPython
        pass


# ------------------------------------------------------------------ locks (SM01-SM03)
def is_locked(parameter) -> bool:
    return not _param(MOTION_GROUP).GetBool(parameter, True)


def set_locked(parameter, locked) -> None:
    _param(MOTION_GROUP).SetBool(parameter, not locked)


def toggle(parameter) -> bool:
    locked = not is_locked(parameter)
    set_locked(parameter, locked)
    _log("SpaceMouse %s %s" % (parameter, "locked" if locked else "unlocked"))
    return locked


# ------------------------------------------------------------------ sketch lock (SM05)
_sketch_timer = [None]


def sketch_lock_on() -> bool:
    return _param(PREFS).GetBool(SKETCH_PARAM, False)


def editing_sketch() -> bool:  # pragma: no cover - GUI state
    """The object in edit is a sketch."""
    try:
        import FoamGui

        doc = FoamGui.ActiveDocument
        view = doc.getInEdit() if doc is not None else None
        obj = getattr(view, "Object", None)
        return obj is not None and obj.isDerivedFrom("Sketcher::SketchObject")
    except Exception:  # noqa: BLE001
        return False


def check_sketch(inside_sketch=None) -> None:
    """Lock the rotation on entering a sketch, give it back on leaving (`inside_sketch`: for the tests)."""
    group = _param(PREFS)
    saved = group.GetInt(SKETCH_SAVED, -1)
    inside = sketch_lock_on() and (editing_sketch() if inside_sketch is None else inside_sketch)
    if inside and saved < 0:
        group.SetInt(SKETCH_SAVED, int(is_locked(ROTATIONS)))
        set_locked(ROTATIONS, True)
        update_pan(inside)
    elif not inside and saved >= 0:
        group.RemInt(SKETCH_SAVED)
        set_locked(ROTATIONS, bool(saved))
        update_pan(inside)


def _apply_sketch_lock() -> None:  # pragma: no cover - GUI
    if sketch_lock_on():
        if _sketch_timer[0] is None:
            from PySide import QtCore

            timer = QtCore.QTimer()
            timer.setInterval(SKETCH_INTERVAL_MS)
            timer.timeout.connect(check_sketch)
            _sketch_timer[0] = timer
        _sketch_timer[0].start()
    elif _sketch_timer[0] is not None:
        _sketch_timer[0].stop()
    check_sketch()  # also gives the lock back after a crash inside a sketch


# ------------------------------------------------------------------ rotate around the selection (SM04)
_service = [None]


def orbit_on() -> bool:
    return _param(PREFS).GetBool(ORBIT_PARAM, False)


def centers() -> bool:
    """Option: selecting something brings it to the middle of the view."""
    return _param(PREFS).GetBool(CENTER_PARAM, True)


def locks_pan() -> bool:
    """Option: no SpaceMouse panning while rotating around the selection."""
    return _param(PREFS).GetBool(LOCK_PAN_PARAM, True)


def set_orbit(on) -> None:
    _param(PREFS).SetBool(ORBIT_PARAM, bool(on))
    _log("SpaceMouse rotate around selection %s" % ("on" if on else "off"))
    apply_prefs()


def pan_axes(motion) -> tuple:
    """The settings that switch off the view's left/right and up/down moves. With "Flip Y/Z" the settings swap
    along with the axes: the one called Zoom then governs up/down and Pan up/down the zoom."""
    if motion.GetBool("FlipYZ", False):
        return ("PanLREnable", "ZoomEnable")
    return ("PanLREnable", "PanUDEnable")


def _disable_pan() -> None:
    motion, saved = _param(MOTION_GROUP), _param(PREFS)
    for name in pan_axes(motion):
        key = SAVED_PREFIX + name
        if saved.GetInt(key, -1) < 0:
            saved.SetInt(key, int(motion.GetBool(name, True)))
        motion.SetBool(name, False)


def _restore_pan() -> None:
    motion, saved = _param(MOTION_GROUP), _param(PREFS)
    for name in ALL_AXES:
        key = SAVED_PREFIX + name
        value = saved.GetInt(key, -1)
        if value >= 0:
            motion.SetBool(name, bool(value))
            saved.RemInt(key)


def update_pan(inside_sketch=None) -> None:
    """Pan axes off only while rotating around something that is selected (never in a sketch)."""
    _restore_pan()  # first: the right axes, should Flip Y/Z have changed
    service = _service[0]
    sketch = editing_sketch() if inside_sketch is None else inside_sketch
    if service is not None and locks_pan() and not sketch and service.current_pivot() is not None:
        _disable_pan()


def rotation_mode() -> int:
    return _param(VIEW_PREFS).GetInt("RotationMode", WINDOW_CENTER)


def force_window_center() -> None:
    mode = rotation_mode()
    if mode != WINDOW_CENTER:
        _param(PREFS).SetInt(ORBIT_SAVED_MODE, mode)
        _param(VIEW_PREFS).SetInt("RotationMode", WINDOW_CENTER)
        _log('rotate around selection needs the rotation mode "Window center"; the previous mode comes back '
             "when the option is switched off")


def restore_rotation_mode() -> None:
    group = _param(PREFS)
    saved = group.GetInt(ORBIT_SAVED_MODE, -1)
    if saved >= 0:
        if rotation_mode() == WINDOW_CENTER:
            _param(VIEW_PREFS).SetInt("RotationMode", saved)
        group.RemInt(ORBIT_SAVED_MODE)


def _start() -> None:  # pragma: no cover - GUI
    if _service[0] is None:
        try:
            _service[0] = _Service()
        except Exception as error:  # noqa: BLE001 - no 3D view or no pivy: the option stays off in effect
            _service[0] = None
            _log("rotate around selection: %s" % error)
            return
    _service[0].watch_active_view()


def _stop() -> None:
    if _service[0] is not None:
        _service[0].close()
        _service[0] = None


def apply_prefs() -> None:
    """Bring everything in line with the settings (a button, the preferences page, startup)."""
    if orbit_on():
        force_window_center()
        _start()
    else:
        _stop()
        restore_rotation_mode()
    update_pan()


def install() -> None:  # pragma: no cover - GUI host (InitGui)
    """At startup: bring the options back if they were left on, and give back what a crash left switched off."""
    apply_prefs()
    _apply_sketch_lock()


def apply_all() -> None:  # pragma: no cover - GUI (the preferences page's Apply)
    apply_prefs()
    _apply_sketch_lock()


def _same_node(a, b) -> bool:
    def address(node):
        if node is None:
            return 0
        try:
            return int(node.this)
        except Exception:  # noqa: BLE001
            return id(node)

    return address(a) == address(b)


def _shape_box(obj, sub):  # pragma: no cover - GUI
    """Global bounding box of a selected object or sub-element (None if no shape). Deviation: the document
    object's own getSubObject instead of Part.getShape (the GUI never imports Part, test_layering)."""
    try:
        shape = obj.getSubObject(sub or "", retType=0)
    except Exception:  # noqa: BLE001
        return None
    if shape is None or not hasattr(shape, "isNull") or shape.isNull():
        return None
    box = shape.BoundBox
    return box if box.isValid() else None


def selection_center():  # pragma: no cover - GUI
    """Centre of the bounding box of what is selected, as an SbVec3f (None: nothing)."""
    import FoamApp
    import FoamGui
    from pivy import coin

    box = None
    points = []
    for sel in FoamGui.Selection.getSelectionEx("", 0):
        found = False
        for sub in (sel.SubElementNames or ("",)):
            found_box = _shape_box(sel.Object, sub)
            if found_box is None:
                continue
            found = True
            if box is None:
                box = FoamApp.BoundBox(found_box)
            else:
                box.add(found_box)
        if not found:
            points += list(sel.PickedPoints)
    for point in points:
        if box is None:
            box = FoamApp.BoundBox(point, point)
        else:
            box.add(point)
    if box is None:
        return None
    centre = box.Center
    return coin.SbVec3f(centre.x, centre.y, centre.z)


class _SelectionObserver:  # pragma: no cover - GUI
    def __init__(self, service):
        self.service = service

    def addSelection(self, doc, obj, sub, pos):  # noqa: N802 - FoamCAD API
        self.service.selection_changed()

    def removeSelection(self, doc, obj, sub):  # noqa: N802 - FoamCAD API
        self.service.selection_changed()

    def setSelection(self, doc):  # noqa: N802 - FoamCAD API
        self.service.selection_changed()

    def clearSelection(self, doc):  # noqa: N802 - FoamCAD API
        self.service.selection_changed()


def _pose(camera):  # pragma: no cover - GUI
    from pivy import coin

    return (coin.SbVec3f(*camera.position.getValue().getValue()),
            coin.SbRotation(*camera.orientation.getValue().getValue()),
            camera.focalDistance.getValue())


class _Service:  # pragma: no cover - GUI (Test/p28_pc_spacemouse_gui_check.py)
    """A sensor on the active camera, a selection observer and the centring slide."""

    def __init__(self):
        import FoamGui
        from pivy import coin
        from PySide import QtCore, QtWidgets

        self.coin = coin
        self.QtWidgets = QtWidgets
        self.pivot = None
        self.pivot_dirty = True
        self.camera = None
        self.pose = None  # camera pose after the last move seen
        self.busy = False
        self.sensor = coin.SoNodeSensor(self._camera_changed, None)
        self.sensor.setPriority(0)  # immediate: right after the camera moved
        self.slide = None
        self.slide_clock = QtCore.QElapsedTimer()
        self.slide_timer = QtCore.QTimer()
        self.slide_timer.setInterval(15)
        self.slide_timer.timeout.connect(self._slide_step)
        self.settle_timer = QtCore.QTimer()
        self.settle_timer.setSingleShot(True)
        self.settle_timer.setInterval(0)
        self.settle_timer.timeout.connect(self._selection_settled)
        self.observer = _SelectionObserver(self)
        FoamGui.Selection.addObserver(self.observer)
        self.mdi = None
        try:
            self.mdi = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
            if self.mdi is not None:
                self.mdi.subWindowActivated.connect(self._view_activated)
        except Exception:  # noqa: BLE001
            self.mdi = None

    def close(self):
        import FoamGui

        self.settle_timer.stop()
        self.slide_timer.stop()
        self.slide = None
        self.sensor.detach()
        self.camera = None
        try:
            FoamGui.Selection.removeObserver(self.observer)
        except Exception:  # noqa: BLE001
            pass
        if self.mdi is not None:
            try:
                self.mdi.subWindowActivated.disconnect(self._view_activated)
            except Exception:  # noqa: BLE001
                pass

    def _view_activated(self, *_args):
        self.watch_active_view()

    def _active_view(self):
        import FoamGui

        try:
            view = FoamGui.ActiveDocument.ActiveView
            if view.getCameraNode() is not None:
                return view
        except Exception:  # noqa: BLE001
            pass
        return None

    def watch_active_view(self):
        """Keep the sensor on the camera of the active 3D view."""
        view = self._active_view()
        camera = view.getCameraNode() if view is not None else None
        if _same_node(camera, self.camera):
            return camera
        self.sensor.detach()
        self.camera = camera
        self.pose = None
        if camera is not None:
            self.pose = _pose(camera)
            self.sensor.attach(camera)
        return camera

    def selection_changed(self):
        self.pivot_dirty = True
        self.settle_timer.start()  # several notifications come for one click: act once, afterwards

    def _selection_settled(self):
        update_pan()
        if centers() and not editing_sketch():
            self._center_selection()

    def current_pivot(self):
        if self.pivot_dirty:
            try:
                self.pivot = selection_center()
            except Exception as error:  # noqa: BLE001
                _log("selection centre: %s" % error)
                self.pivot = None
            self.pivot_dirty = False
        return self.pivot

    def _center_selection(self):
        """Slide the active view so that the selection is in the middle of it."""
        coin = self.coin
        camera = self.watch_active_view()
        pivot = self.current_pivot()
        if pivot is None or camera is None:
            return
        direction = camera.orientation.getValue().multVec(coin.SbVec3f(0, 0, -1))
        to_pivot = pivot - camera.position.getValue()
        depth = to_pivot.dot(direction)
        if depth < MIN_DEPTH:
            return  # behind the camera or too close: leave the view alone
        self._move(camera, None, depth)
        self.slide = (camera, to_pivot - direction * depth, 0.0)  # sideways only: the distance stays
        self.slide_clock.restart()
        self.slide_timer.start()

    def _slide_step(self):
        if self.slide is None:
            self.slide_timer.stop()
            return
        camera, shift, done = self.slide
        t = min(self.slide_clock.elapsed() / float(CENTER_MS), 1.0)
        eased = 1.0 - (1.0 - t) ** 3
        try:  # small steps added to wherever the camera is: a SpaceMouse moving it meanwhile is not fought
            self._move(camera, camera.position.getValue() + shift * (eased - done), None)
        except Exception:  # noqa: BLE001
            t = 1.0
        self.slide = None if t >= 1.0 else (camera, shift, eased)

    def _move(self, camera, position, focal_distance):
        """Change the camera without reacting to it."""
        self.busy = True
        try:
            if position is not None:
                camera.position.setValue(position)
            if focal_distance is not None:
                camera.focalDistance.setValue(focal_distance)
        finally:
            self.busy = False
        if _same_node(camera, self.camera):
            self.pose = _pose(camera)

    def _mouse_down(self):
        buttons = self.QtWidgets.QApplication.mouseButtons()
        try:
            return int(buttons) != 0
        except TypeError:  # PySide6 flags without int()
            return bool(buttons)

    def _camera_changed(self, _data, _sensor):
        coin = self.coin
        if self.busy or self.camera is None:
            return
        camera = self.camera
        previous, self.pose = self.pose, _pose(camera)
        if previous is None or self.slide is not None:
            return
        p0, r0, fd0 = previous
        p1, r1, _fd1 = self.pose
        if p1.equals(p0, 1e-9) and r1.equals(r0, 1e-9):
            return  # clipping planes and the like: not a move
        if rotation_mode() != WINDOW_CENTER or self._mouse_down() or editing_sketch():
            return
        pivot = self.current_pivot()
        if pivot is None:
            return
        new_position = coin.SbVec3f(*p1.getValue())
        if not r1.equals(r0, 1e-9):
            # the old focal point C stayed still; keep the pivot P still instead: p' = p1 + (P - C) - M (P - C)
            focal = p0 + r0.multVec(coin.SbVec3f(0, 0, -1)) * fd0
            offset = pivot - focal
            turned = r1.multVec(r0.inverse().multVec(offset))
            new_position = new_position + offset - turned
        direction = r1.multVec(coin.SbVec3f(0, 0, -1))
        depth = (pivot - new_position).dot(direction)
        if not locks_pan():
            self._move(camera, new_position, depth if depth > MIN_DEPTH else None)
            return
        depth = max(depth, MIN_DEPTH)  # zooming in stops just short of the selection
        # no sideways or up/down movement: the selection stays in the middle, only the zoom is left
        self._move(camera, pivot - direction * depth, depth)


def state() -> dict:
    """What the GUI checks and the MCP tool read: the locks, the options and whether the service runs."""
    return {"lock_rotation": is_locked(ROTATIONS), "lock_translation": is_locked(TRANSLATIONS),
            "lock_horizon": is_locked(ROLL), "orbit_selection": orbit_on(), "center_selection": centers(),
            "lock_pan": locks_pan(), "sketch_no_rotation": sketch_lock_on(),
            "service": _service[0] is not None, "rotation_mode": rotation_mode()}
