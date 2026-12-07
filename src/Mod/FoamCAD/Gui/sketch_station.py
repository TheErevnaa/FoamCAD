# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-43 Sketch at Station: what the station control offers and where it puts the plane.

The sketch itself is made by ``CAD.SKETCH.CREATE`` with ``station=``; this
module only feeds the options panel and slides a view-only clip plane to the
same plane while the offset is typed or dragged, so the user sees the body's
section at the station before the sketch exists. The clip plane is a view
effect: nothing in the document changes until Done.
"""

from __future__ import annotations

import math
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
try:
    from . import doc_scoped as _ds
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import doc_scoped as _ds  # type: ignore[no-redef]

#: Origin axes, in the order the control lists them.
AXES = ("X", "Y", "Z")
#: Whole objects the handler accepts as a station axis (handlers.DATUM_LINE_TYPES).
LINE_TYPES = ("App::Line", "Part::DatumLine", "PartDesign::Line")
_UNIT = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}

# Document name -> the clip plane's placement while the tool is open; dropped with its document (BUG-2576), so a
# new document of the same name does not inherit the old tool's state.
_ACTIVE = _ds.KeyedStore()


def station_choices(lines, pick=None):
    """The station control's entries: the picked line or edge first, then X/Y/Z, then datum lines.

    `lines` are the document's datum line names; `pick` is an "Obj" or
    "Obj.EdgeN" the user selected before pressing the tool. The pick leads
    because the caller seeds the field from ``choices[0]``.
    """
    choices = ([pick] if pick else []) + list(AXES) + [name for name in lines if name != pick]
    return tuple(choices)


def station_point(origin, direction, offset):
    """(point, unit normal) `offset` along `direction` from `origin` -- pure."""
    length = math.sqrt(sum(c * c for c in direction))
    if length == 0.0:
        raise ValueError(tr("station axis has no direction"))
    normal = tuple(c / length for c in direction)
    return tuple(o + n * offset for o, n in zip(origin, normal)), normal


def axis_line(document, axis):
    """(origin, direction) of a station axis, the way NormalToEdge reads it.

    An origin axis is the global axis through (0, 0, 0). A datum line or a
    straight edge starts at its first parameter point (a datum line's shape is
    infinite, so its curve's location is used instead) and runs along its
    tangent there -- the handler's attachment puts the sketch at the same place.
    """
    if axis.upper() in _UNIT:
        return (0.0, 0.0, 0.0), _UNIT[axis.upper()]
    name, _, sub = axis.partition(".")
    obj = document.getObject(name)
    if obj is None:
        raise ValueError(tr("no object %r in the document") % name)
    edge = obj.Shape.getElement(sub) if sub else obj.Shape.Edges[0]
    first = edge.FirstParameter
    if abs(first) > 1.0e90:  # an infinite datum line
        origin, direction = edge.Curve.Location, edge.Curve.Direction
    else:
        origin, direction = edge.valueAt(first), edge.tangentAt(first)
    return tuple(origin), tuple(direction)


def station_placement(document, axis, offset):
    """FoamCAD Placement of the station plane: base on the axis, Z along it."""
    import FoamApp  # noqa: PLC0415

    origin, direction = axis_line(document, axis)
    point, normal = station_point(origin, direction, offset)
    return FoamApp.Placement(FoamApp.Vector(*point),
                             FoamApp.Rotation(FoamApp.Vector(0, 0, 1), FoamApp.Vector(*normal)))


def document_lines(document):
    """Datum lines in `document` the handler accepts, by name."""
    return [obj.Name for obj in document.Objects if obj.TypeId in LINE_TYPES]


def selection_pick(selection_ex):
    """A selected datum line ("Obj") or straight edge ("Obj.EdgeN"), else None."""
    if len(selection_ex) != 1:
        return None
    item = selection_ex[0]
    obj = item.Object
    names = tuple(item.SubElementNames or ())
    if not names and obj.TypeId in LINE_TYPES:
        return obj.Name
    if len(names) == 1 and names[0].startswith("Edge"):
        curve = type(obj.Shape.getElement(names[0]).Curve).__name__
        if curve in ("Line", "LineSegment"):
            return "%s.%s" % (obj.Name, names[0])
    return None


def show_clip(document, view, placement):
    """Put the view's clip plane at `placement`.

    The view has one clip plane: any already on (this tool's last one, or the
    user's own Std_ToggleClipPlane) is replaced, and is gone after the tool.
    """
    view.toggleClippingPlane(0)
    view.toggleClippingPlane(1, False, True, placement)
    _ACTIVE[document.Name] = placement


def clear_clip(document_name, view):
    """Remove this tool's clip plane; True if there was one."""
    if _ACTIVE.pop(document_name, None) is None:
        return False
    try:
        view.toggleClippingPlane(0)
    except Exception:  # noqa: BLE001 - the view may have closed with the document
        pass
    return True


def active(document_name):
    """The clip plane's placement while the tool is open, else None (for checks)."""
    return _ACTIVE.get(document_name)
