# SPDX-License-Identifier: LGPL-2.1-or-later
"""World bounding boxes of the visible bodies of a document (read-only).

PLAN-015 M4: the 3D view draws these as one batch of boxes while the camera moves in a very large
model (``Gui/interaction_lod.py``). The geometry query lives here, not in the GUI, so the GUI does
no geometry of its own. Nothing is modified and no transaction is opened.
"""

from __future__ import annotations


_NOT_BODY_PREFIXES = ("Sketcher::", "Part::Datum", "PartDesign::Plane", "PartDesign::Line", "PartDesign::Point", "PartDesign::CoordinateSystem", "App::Origin", "App::Plane", "App::Line", "App::Point")


def _is_flat_or_datum(obj) -> bool:
    return obj.TypeId.startswith(_NOT_BODY_PREFIXES) or obj.isDerivedFrom("Part::Part2DObject")


def visible_bodies(document) -> list:
    """The visible objects that draw a solid: shape features and links (not containers).

    Sketches, datums and other flat or reference objects are not bodies and are not counted."""
    found = []
    for obj in document.Objects:
        try:
            if not obj.Visibility:
                continue
            if obj.TypeId == "App::Link":
                found.append(obj)
            elif hasattr(obj, "Shape") and not hasattr(obj, "Group") and not _is_flat_or_datum(obj):
                found.append(obj)
        except Exception:  # noqa: BLE001 - a half-built object is simply not drawn as a box
            continue
    return found


def body_bounds(obj):
    """World box ``(xmin, ymin, zmin, xmax, ymax, zmax)`` of *obj*, or None when it has no geometry."""
    import Part  # noqa: PLC0415

    try:
        shape = Part.getShape(obj)
        if shape.isNull():
            return None
        box = shape.BoundBox
        if not box.isValid():
            return None
        return (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)
    except Exception:  # noqa: BLE001
        return None
