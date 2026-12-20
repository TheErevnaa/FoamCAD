# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A5-33: BIM points by clicking in the 3D view.

While a BIM options panel with point fields (wall start/end, column position…) is open and
"Click points in the view" is on, each left click in the 3D view fills the next point. The
click is projected along the view direction onto the horizontal plane at the point's Z, so
a wall drawn from an angled view still lands on its level. A two-point tool (Wall, Beam)
commits when its end is clicked and the next segment starts at that end: walls chain until
Esc. A one-point tool (Column, Slab, Stairs, Grid) commits on its click (BUG-3396, D9: a canvas click commits the
values in the panel and the tool stays open). The commit is the panel's own (one operation, one undo step, through the facade).
Middle and right buttons still navigate; Esc in the view stops clicking.
"""

from __future__ import annotations

_XYZ = ("_x", "_y", "_z")

#: Tools whose clicks go to points when the panel opens (the rest have a pick field that takes the clicks).
_CLICK_TOOLS = frozenset({"Wall", "Column", "Beam", "Slab", "Stairs", "Grid"})


def ray_to_plane_z(origin, direction, z0):
    """Where the view ray through *origin* along *direction* meets the plane z = *z0*; None when parallel."""
    dz = float(direction[2])
    if abs(dz) < 1e-9:
        return None
    t = (float(z0) - float(origin[2])) / dz
    return (float(origin[0]) + t * float(direction[0]), float(origin[1]) + t * float(direction[1]), float(z0))


def click_ray(camera_type, eye, focal, view_direction):
    """(origin, direction) of the view ray under a pixel whose focal-plane point is *focal*.

    Orthographic: parallel to the view direction. Perspective: from the eye through *focal* (BUG-3100: going along
    the view axis put every click off the screen centre at the wrong model point)."""
    if camera_type == "Perspective":
        return tuple(float(c) for c in eye), tuple(float(f) - float(e) for f, e in zip(focal, eye))
    return tuple(float(c) for c in focal), tuple(float(c) for c in view_direction)


def next_point(order, filled):
    """The next point name to fill, None when every point is filled."""
    return next((name for name in order if name not in filled), None)


def point_values(name, xyz):
    return {name + suffix: float(value) for suffix, value in zip(_XYZ, xyz)}


def chain_values(order, values):
    """For a two-point tool, the next segment's start is this segment's end; {} otherwise."""
    if len(order) != 2:
        return {}
    first, last = order
    return {first + suffix: values[last + suffix] for suffix in _XYZ}


def esc_stops_clicking(order, filled) -> bool:
    """D-B086-4: Esc first drops a half-clicked segment (a chained wall's start); with none it closes the tool."""
    return bool(filled) and next_point(order, filled) is not None and len(order) > 1


def clicks_by_default(tool_id):
    return tool_id in _CLICK_TOOLS


class PointClicks:  # pragma: no cover - requires a GUI session
    """The view-click side of one BIM panel. ``set_point(name, xyz)`` writes the panel's fields;
    ``z_of(name)`` reads the point's current Z; ``commit()`` applies the panel."""

    def __init__(self, order, set_point, z_of, commit, status):
        self.order = tuple(order)
        self.filled = set()
        self.set_point, self.z_of, self.commit, self.status = set_point, z_of, commit, status
        self.viewport = None
        self.filter = None

    def start(self, start_filled=()):
        import FoamGui
        from PySide6 import QtCore

        self.stop()
        self.filled = set(start_filled)
        try:
            self.viewport = FoamGui.ActiveDocument.ActiveView.graphicsView().viewport()
        except Exception:  # noqa: BLE001 - no 3D view: typed numbers only
            self.status("Open a 3D view to click points.")
            return False
        outer = self

        class _Filter(QtCore.QObject):
            def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                try:
                    return outer._event(watched, event)
                except RuntimeError:  # the panel closed under the event
                    outer.stop()
                    return False

        self.filter = _Filter()
        self.viewport.installEventFilter(self.filter)
        self.prompt()
        return True

    def stop(self):
        viewport, flt = self.viewport, self.filter
        self.viewport = self.filter = None
        if viewport is not None and flt is not None:
            try:
                viewport.removeEventFilter(flt)
            except RuntimeError:  # the view closed first
                pass

    @property
    def active(self):
        return self.viewport is not None

    def prompt(self):
        name = next_point(self.order, self.filled) or self.order[0]
        self.status(f"Click the {name} point in the view (on its Z plane). Esc in the view stops clicking.")

    def chained(self, values):
        """After a two-point commit: the end becomes the next start; the next click is the next end."""
        follow = chain_values(self.order, values)
        if not follow or not self.active:
            return
        self.set_point(self.order[0], [follow[self.order[0] + s] for s in _XYZ])
        self.filled = {self.order[0]}
        self.prompt()

    def _event(self, watched, event):
        from PySide6 import QtCore

        kind = event.type()
        if kind in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress) and event.key() == QtCore.Qt.Key_Escape \
                and not esc_stops_clicking(self.order, self.filled):
            return False  # D-B086-4: no point of a segment is clicked: Esc closes the tool, as on Roof, Window, Door
        if kind == QtCore.QEvent.ShortcutOverride and event.key() == QtCore.Qt.Key_Escape:
            # A window shortcut (the options panel's Esc) claims Esc before its KeyPress reaches the view while
            # the window is active; accepting the override delivers the KeyPress below (as assembly drag does).
            event.accept()
            return True
        if kind == QtCore.QEvent.KeyPress and event.key() == QtCore.Qt.Key_Escape:
            self.stop()
            self.status("Point clicking stopped; the panel keeps the numbers.")
            return True
        if kind not in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease) \
                or event.button() != QtCore.Qt.LeftButton:
            return False
        if kind == QtCore.QEvent.MouseButtonPress:
            return True  # the click is a point, not a selection pick
        point = self._point(watched, event)
        if point is None:
            self.status("Looking along the level plane: turn the view to click a point.")
            return True
        name = next_point(self.order, self.filled)
        if name is None:  # every point is set: start the set again
            self.filled, name = set(), self.order[0]
        self.set_point(name, point)
        self.filled.add(name)
        if next_point(self.order, self.filled) is None:
            # one segment (or one point) = one commit; a two-point chain continues from its end (BUG-3396)
            QtCore.QTimer.singleShot(0, self.commit)
        else:
            self.prompt()
        return True

    def _point(self, widget, event):
        import FoamGui

        view = FoamGui.ActiveDocument.ActiveView
        pos = event.position().toPoint()
        target = view.graphicsView()
        pos = target.mapFromGlobal(widget.mapToGlobal(pos))
        try:
            from .statusbar import _to_coin
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from statusbar import _to_coin  # type: ignore[no-redef]
        # getPointOnFocalPlane reads Coin pixels (origin bottom-left, device pixels); Qt's y-down point
        # landed the click mirrored about the middle of the view
        x, y = _to_coin(view, target, pos.x(), pos.y())
        focal = view.getPointOnFocalPlane(int(round(x)), int(y))
        eye = view.getCameraNode().position.getValue().getValue()
        origin, direction = click_ray(view.getCameraType(), eye, tuple(focal), tuple(view.getViewDirection()))
        name = next_point(self.order, self.filled) or self.order[0]
        return ray_to_plane_z(origin, direction, self.z_of(name))
