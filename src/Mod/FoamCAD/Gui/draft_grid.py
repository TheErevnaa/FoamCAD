# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2886: one grid at a time, sized to the model.

The Drafting grid (``Draft_ToggleGrid``, Snap > Show Grid) is a fixed square
from the preferences: 1 mm lines, a main line every 10, 100 lines, centred on
the working plane origin. On a 100 m model it is a speck; on a model 10 km from
the origin it is nowhere near it. And while a sketch is edited it is drawn
under the sketch's own grid, two grids with different spacings in one view.

* Each time the Drafting grid is placed (``gridTracker.set``: shown, or a
  Drafting tool starts), its spacing grows in 1-2-5 steps until the grid
  covers one and a half times the model's largest size, never finer than the
  preference spacing, and its centre moves to the main line nearest the
  model's centre. Grid nodes stay on multiples of the spacing from the working
  plane origin, so grid snapping (``getClosestNode``) lands on drawn nodes.
* While a sketch is in edit every Drafting grid is hidden; leaving the sketch
  shows again the ones that were showing.
"""

from __future__ import annotations

import math

#: The spacing steps within each power of ten.
STEPS = (1.0, 2.0, 5.0)
#: How much of the model the grid covers, as a multiple of its largest size.
COVER = 1.5

_HIDDEN = []
_PATCHED = []


def fitted_spacing(extent: float, lines: int, minimum: float) -> float:
    """The smallest 1-2-5 spacing at which ``lines`` lines span ``COVER`` x ``extent``, not below ``minimum``."""
    if extent <= 0 or lines <= 0:
        return minimum
    need = COVER * extent / lines
    power = math.floor(math.log10(need))
    for exponent in (power, power + 1):
        for step in STEPS:
            spacing = step * 10.0 ** exponent
            if spacing >= need * (1 - 1e-9):
                return max(minimum, spacing)
    return max(minimum, need)  # pragma: no cover - the loop always finds one


def fitted_centre(u: float, v: float, step: float) -> tuple[float, float]:
    """The grid centre for a model centred at (``u``, ``v``) on the plane: the nearest multiple of ``step``."""
    if step <= 0:
        return 0.0, 0.0
    return round(u / step) * step, round(v / step) * step


def model_box(document):
    """The bounding box of the shown shapes of ``document``, or None when it shows none."""
    box = None
    for obj in getattr(document, "Objects", ()):
        view = getattr(obj, "ViewObject", None)
        shape = getattr(obj, "Shape", None)
        if shape is None or view is None or not getattr(view, "Visibility", False):
            continue
        try:
            bound = shape.BoundBox
            if not bound.isValid():
                continue
        except Exception:  # noqa: BLE001 - a shape with no geometry has no box
            continue
        if box is None:
            box = bound
        else:
            box = box.united(bound)
    return box


def fit(tracker, document) -> bool:  # pragma: no cover - needs Coin and a working plane
    """Size and centre ``tracker`` (a Drafting grid just placed) for ``document``'s model; True when it changed."""
    box = model_box(document) if document is not None else None
    if box is None:
        return False
    import FoamApp  # noqa: PLC0415

    extent = max(box.XLength, box.YLength, box.ZLength)
    spacing = fitted_spacing(extent, int(tracker.numlines), float(tracker.space))
    if spacing != tracker.space:
        tracker.space = spacing
        tracker.update()
    wp = tracker._get_wp()
    centre = wp.get_local_coords(box.Center)
    u, v = fitted_centre(centre.x, centre.y, spacing * max(1, int(tracker.mainlines)))
    point = wp.get_global_coords(FoamApp.Vector(u, v, 0))
    tracker.trans.translation.setValue([point.x, point.y, point.z])
    place_axes(tracker)
    return True


def grid_bound(numlines: int, mainlines: int, space: float) -> float:
    """Half the side of the drawn grid, as Draft's ``gridTracker.update`` sizes it."""
    if not mainlines:
        return 0.0
    numlines = int(numlines) // int(mainlines) // 2 * 2 * int(mainlines)
    return (numlines // 2) * float(space)


def axis_points(bound: float, u: float, v: float) -> list:
    """Draft's two axis lines (``coords3``: the u axis, then the v axis) in the grid's own frame, for a grid whose
    centre sits at (``u``, ``v``) on the working plane: through the plane origin (BUG-3184), not the grid centre.
    An axis that falls outside the grid is collapsed to a point (not drawn)."""
    x_axis = ([[-bound, -v, 0.0], [bound, -v, 0.0]] if abs(v) <= bound + 1e-9
              else [[-bound, -v, 0.0], [-bound, -v, 0.0]])
    y_axis = ([[-u, -bound, 0.0], [-u, bound, 0.0]] if abs(u) <= bound + 1e-9
              else [[-u, -bound, 0.0], [-u, -bound, 0.0]])
    return x_axis + y_axis


def centre_lines(bound: float) -> list:
    """The grid's own centre lines, drawn as main lines once the coloured axes moved off them (BUG-3184)."""
    return [[-bound, 0.0, 0.0], [bound, 0.0, 0.0], [0.0, -bound, 0.0], [0.0, bound, 0.0]]


def place_axes(tracker):  # pragma: no cover - needs Coin and a working plane
    """BUG-3184: draw ``tracker``'s coloured axes through the working-plane origin, wherever the grid was moved.

    Draft draws the axes as the grid's centre lines; `fit` moves the whole grid (its ``trans``) to the model, which
    took the axes with it. They are put back through the plane origin, and the grid's centre lines are drawn as
    main lines instead."""
    import FoamApp  # noqa: PLC0415

    wp = tracker._get_wp()
    t = tracker.trans.translation.getValue()
    centre = wp.get_local_coords(FoamApp.Vector(float(t[0]), float(t[1]), float(t[2])))
    u, v = round(centre.x, 9), round(centre.y, 9)
    bound = grid_bound(tracker.numlines, tracker.mainlines, tracker.space)
    tracker.coords3.point.setValues(axis_points(bound, u, v))
    points = [tuple(p.getValue()) for p in tracker.coords2.point.getValues()]
    counts = list(tracker.lines2.numVertices.getValues())
    added = getattr(tracker, "_foamcad_centre_lines", None)
    if added and len(points) >= 4 and points[-4:] == added and counts[-2:] == [2, 2]:
        points, counts = points[:-4], counts[:-2]  # this function's own centre lines from the last placement
    added = None
    if u or v:
        added = [tuple(p) for p in centre_lines(bound)]
        points, counts = points + added, counts + [2, 2]
    tracker._foamcad_centre_lines = added
    tracker.lines2.numVertices.deleteValues(0)
    tracker.coords2.point.setValues(points)
    tracker.lines2.numVertices.setValues(counts)


def _placing_axes(original):
    def update(self):
        original(self)
        try:
            place_axes(self)
        except Exception:  # noqa: BLE001 - before the tracker is placed (no working plane yet)
            pass

    update._foamcad_axes = True
    return update


def _fitting(original):
    def set(self):  # noqa: A001 - the tracker's own method name
        original(self)
        try:
            import FoamApp  # noqa: PLC0415

            if not fit(self, FoamApp.ActiveDocument):
                place_axes(self)  # BUG-3184: back at the plane origin, the axes from an earlier fit go too
        except Exception:  # noqa: BLE001 - the grid as Drafting placed it is still a grid
            pass

    set._foamcad_fitted = True
    return set


def hide_for_sketch():  # pragma: no cover - GUI
    """A sketch went into edit: hide every Drafting grid that shows, remembering which."""
    import FoamGui  # noqa: PLC0415

    snapper = getattr(FoamGui, "Snapper", None)
    grids = getattr(snapper, "trackers", ((), ()))[1] if snapper is not None else ()
    for grid in grids:
        try:
            if grid.Visible:
                grid.off()
                _HIDDEN.append(grid)
        except Exception:  # noqa: BLE001 - the grid's view closed
            pass


def restore_after_sketch():  # pragma: no cover - GUI
    """The sketch left edit: show again the grids `hide_for_sketch` hid."""
    while _HIDDEN:
        grid = _HIDDEN.pop()
        try:
            grid.on()
        except Exception:  # noqa: BLE001 - the grid's view closed meanwhile
            pass


def install():  # pragma: no cover - GUI
    """Once per session: every Drafting grid placed from now on is fitted to the model."""
    if _PATCHED:
        return
    try:
        from draftguitools import gui_trackers  # noqa: PLC0415
    except ImportError:
        return
    current = gui_trackers.gridTracker.set
    if not getattr(current, "_foamcad_fitted", False):
        gui_trackers.gridTracker.set = _fitting(current)
    current = gui_trackers.gridTracker.update
    if not getattr(current, "_foamcad_axes", False):  # BUG-3184: a redraw puts the axes back on the centre
        gui_trackers.gridTracker.update = _placing_axes(current)
    _PATCHED.append(True)
