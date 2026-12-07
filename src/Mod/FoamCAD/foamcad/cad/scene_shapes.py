# SPDX-License-Identifier: LGPL-2.1-or-later
"""The shapes the 3D view shows as the model, where they really are (PLAN-028: the one scene box).

Kernel side (``Part``): ``Gui/scene_fx/scene_box.py`` calls ``shape_of`` on the GUI thread, one object at a time,
for a handle per visible object (bodies, sketches, datums), and measures their boxes on a worker. That box places new lights, sizes the light
gizmos, fits the shadow maps, the catcher and the automatic AO radius, and puts the dynamic grid on the lowest point.
"""

from __future__ import annotations

from foamcad.scene import model as m

CONTAINERS = ("App::Part", "App::DocumentObjectGroup", "PartDesign::Body", "App::LinkGroup")


def _shown(obj, depth: int = 0) -> bool:
    """``obj`` is on screen: its own view object and every folder / Part / Body above it are visible."""
    vobj = getattr(obj, "ViewObject", None)
    if vobj is None or not getattr(vobj, "Visibility", False):
        return False
    if depth > 16:
        return True
    for parent in getattr(obj, "InList", ()) or ():
        if parent.TypeId in CONTAINERS or hasattr(parent, "Group") and obj in (parent.Group or ()):
            if not _shown(parent, depth + 1):
                return False
    return True


#: a coordinate this large is a datum's endless extent, not a place in the model (scene_box drops such boxes)
ENDLESS = 1e8


def finite_corners(bounds, base):
    """(low, high) corners of `bounds` (xmin, ymin, zmin, xmax, ymax, zmax) with every endless axis put at the
    datum's `base` coordinate: an endless datum line or plane counts where it stands (fix-Q, p28_pc_effects INT)."""
    low, high = [], []
    for axis in range(3):
        a, b = float(bounds[axis]), float(bounds[axis + 3])
        if not (abs(a) < ENDLESS and abs(b) < ENDLESS):
            a = b = float(base[axis])
        low.append(a)
        high.append(b)
    return tuple(low), tuple(high)


def _finite_datum(obj, shape):  # pragma: no cover - needs Part
    """A datum's shape, or two vertices at its finite corners when it is endless (a datum line or plane)."""
    import Part  # noqa: PLC0415

    if not obj.isDerivedFrom("Part::Datum"):
        return shape
    bb = shape.BoundBox
    bounds = (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)
    if all(abs(v) < ENDLESS for v in bounds):
        return shape
    import FoamApp  # noqa: PLC0415

    base = tuple(obj.getGlobalPlacement().Base) if hasattr(obj, "getGlobalPlacement") else (0.0, 0.0, 0.0)
    low, high = finite_corners(bounds, base)
    return Part.Compound([Part.Vertex(FoamApp.Vector(*low)), Part.Vertex(FoamApp.Vector(*high))])


def shape_of(obj):
    """The world-placed shape handle of ``obj`` when the view shows it, else None (GUI thread; a handle, no geometry
    copied). Scene objects and containers (they count through their visible children) are left out. Visible
    sketches and datums count, as in the upstream product (PLAN-028 PC: the grid sits under a sketch too)."""
    import Part  # noqa: PLC0415

    if m.scene_type(obj) or obj.TypeId in CONTAINERS:
        return None
    is_link = obj.TypeId == "App::Link"
    if not is_link and not hasattr(obj, "Shape"):
        return None
    if not _shown(obj):
        return None
    try:
        shape = Part.getShape(obj, noElementMap=True)  # with the object's own placement
        if shape.isNull():
            return None
        placement = getattr(obj, "Placement", None)
        if placement is not None and hasattr(obj, "getGlobalPlacement"):
            parents = obj.getGlobalPlacement().multiply(placement.inverse())
            if not parents.isIdentity():
                shape = shape.transformed(parents.toMatrix(), False)  # a location, not a copy
        shape = _finite_datum(obj, shape)
    except Exception:  # noqa: BLE001 - not a shape (a sheet, an annotation)
        return None
    return shape
