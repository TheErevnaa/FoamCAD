# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-8): the planar cross-section that fills the section view's cap.

Kernel half of the section cap (moved out of Gui/section_cap.py so the GUI does
no geometry, Test/test_layering.py 3.5). Read-only: the shape is intersected
with a half-space in memory; no document object is created.
"""

from __future__ import annotations

_TOLERANCE = 1e-6


def _unit(normal):
    length = sum(c * c for c in normal) ** 0.5
    if length == 0:
        raise ValueError("the section normal has zero length")
    return tuple(c / length for c in normal)


def usable_plane(normal, distance) -> bool:
    """BUG-3511: True when a clip plane read back from the view can be followed: finite numbers and a normal of
    non-zero length. A degenerate dragger state (zero or NaN normal) is skipped and the last valid plane kept."""
    try:
        values = [float(c) for c in normal] + [float(distance)]
    except (TypeError, ValueError):
        return False
    if len(values) != 4 or any(v != v or v in (float("inf"), float("-inf")) for v in values):
        return False
    return sum(c * c for c in values[:3]) ** 0.5 > 1e-12


#: The section view's Normal choices along the global axes, in the panel's order.
AXES = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def plane_of(normal, point) -> tuple:
    """(axis index or None, unit normal, offset along it) of the plane through *point* with *normal*.

    A normal along a global axis (either sign) reads as that axis with the offset along +axis, as the
    section panel's Normal combo shows it (BUG-1251); any other plane keeps its own unit normal (PLAN-021
    A4-06: an oblique face seeds the section). Pure.
    """
    n = _unit(tuple(float(c) for c in normal))
    for index, axis in enumerate(AXES):
        if abs(abs(sum(a * b for a, b in zip(n, axis))) - 1.0) < 1e-9:
            return index, axis, sum(a * b for a, b in zip(point, axis))
    return None, n, sum(a * b for a, b in zip(point, n))


def reference_plane(normal, point, offset=0.0, flipped=False) -> tuple:
    """(unit normal, distance from origin) of the clip for a picked plane reference (PLAN-021 A2-25).

    The plane passes through *point* (a picked planar face or datum plane) and is moved *offset* mm along
    the picked *normal*. Flip reverses the normal and negates the distance, so the plane stays where it is
    and only the kept side changes. Pure.
    """
    n = _unit(tuple(float(c) for c in normal))
    distance = sum(a * float(b) for a, b in zip(n, point)) + float(offset)
    if flipped:
        return tuple(-c for c in n), -distance
    return n, distance


def oblique_cut(normal, distance) -> dict:
    """DIRECT.SECTION_EDIT's point + normal form of a clip plane (unit *normal*, *distance* from the origin):
    the plane's point nearest the origin in mm, and the normal as sent (Flip: the reversed one, same point)."""
    n = _unit(tuple(float(c) for c in normal))
    return {"point": [c * float(distance) for c in n], "normal": list(n)}


def reference_offset(normal, point, clip_normal, distance, flipped=False):
    """The panel's offset from a picked plane for a clip read back from the view, or None.

    None means the dragger tilted the plane off the reference's normal: the reference no longer applies.
    """
    n = _unit(tuple(float(c) for c in normal))
    if flipped:
        clip_normal, distance = tuple(-c for c in clip_normal), -distance
    m = _unit(tuple(float(c) for c in clip_normal))
    if abs(sum(a * b for a, b in zip(n, m)) - 1.0) > 1e-6:
        return None
    return float(distance) - sum(a * float(b) for a, b in zip(n, point))


def section_reference(type_id, sub, face=None, placement=None):
    """(normal, point) of a plane pick, or None (PLAN-021 A2-25). Pure apart from the geometry it is handed.

    *face* is the picked sub-element when *sub* names a face: a planar one gives its normal and centre.
    A datum or origin plane picked whole gives the Z axis of its *placement* (``(rotate, base)``: a
    function turning a vector, and the base point) through its base point.
    """
    if sub.split(".")[-1].startswith("Face"):
        if face is None or type(face.Surface).__name__ != "Plane":
            return None
        u0, u1, v0, v1 = face.ParameterRange
        n, c = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2), face.CenterOfMass
        return (n.x, n.y, n.z), (c.x, c.y, c.z)
    if not sub and type_id in DATUM_PLANES and placement is not None:
        rotate, base = placement
        n = rotate((0.0, 0.0, 1.0))
        return (float(n[0]), float(n[1]), float(n[2])), (float(base[0]), float(base[1]), float(base[2]))
    return None


#: Whole-object picks that are planes.
DATUM_PLANES = ("Part::DatumPlane", "PartDesign::Plane", "App::Plane")


def panel_from_view(point, normal) -> tuple:
    """BUG-2781: the section panel's (axis index or None, unit normal, offset, flip) for an MCP view_section plane.

    view_section's *normal* points to the side it hides; the panel's clip keeps the side its normal points to,
    so the clip normal is reversed. A clip along -axis reads as that axis with Flip on and the offset negated
    (Flip keeps the plane and swaps the side). Pure.
    """
    n = tuple(-c for c in _unit(tuple(float(c) for c in normal)))
    distance = sum(a * float(b) for a, b in zip(n, point))
    for index, axis in enumerate(AXES):
        along = sum(a * b for a, b in zip(n, axis))
        if abs(along - 1.0) < 1e-9:
            return index, axis, distance, False
        if abs(along + 1.0) < 1e-9:
            return index, axis, -distance, True
    return None, n, distance, False


def view_from_panel(normal, distance) -> tuple:
    """BUG-2781: (point, normal) in view_section's terms for the panel's clip (kept-side *normal*, *distance*).

    The point is the plane's point nearest the origin; the normal points to the hidden side. Pure.
    """
    n = _unit(tuple(float(c) for c in normal))
    return tuple(c * float(distance) for c in n), tuple(-c for c in n)


def plane_from_coin(normal, distance, flipped=False):
    """The panel's (axis index or None, normal, offset, flip) for a clip plane read back from the view.

    The clip stores (normal, distance from origin) and keeps the side its normal points to. A normal along
    -axis reads as +axis with the offset negated and Flip on, so the panel's plane (Flip reverses both) is the
    clip itself (BUG-3207: the panel's Flip used to be kept whatever the dragger left, which swapped the kept
    side on the next Apply). A tilted plane keeps its normal; with *flipped* (the panel's Flip) it stays on,
    with the normal and offset turned back. Pure.
    """
    n = _unit(tuple(float(c) for c in normal))
    d = float(distance)
    for index, axis in enumerate(AXES):
        along = sum(a * b for a, b in zip(n, axis))
        if abs(along - 1.0) < 1e-6:
            return index, axis, d, False
        if abs(along + 1.0) < 1e-6:
            return index, axis, -d, True
    if flipped:
        return None, tuple(-c for c in n), -d, True
    return None, n, d, False


#: Bodies with more faces than this are not capped unless the user ticks the cap on (BUG-2404).
CAP_FACE_LIMIT = 400


def plane_misses(box, normal, offset) -> bool:
    """Whether the plane ``normal . x = offset`` passes clear of the box (*box*: an object with XMin..ZMax). Pure.

    BUG-2377: a slice of a body the plane misses still cost 0.2 s on an 812-face airliner body; every corner of
    its bounding box on one side means the slice is empty.
    """
    n = _unit(tuple(float(c) for c in normal))
    sides = [sum(a * b for a, b in zip(n, (x, y, z))) - float(offset)
             for x in (box.XMin, box.XMax) for y in (box.YMin, box.YMax) for z in (box.ZMin, box.ZMax)]
    tolerance = 1e-7 * max(1.0, abs(float(offset)), max(abs(s) for s in sides))
    return min(sides) > tolerance or max(sides) < -tolerance


def cap_faces(shape, normal, offset) -> list:
    """Planar faces of *shape* lying in the plane ``normal . x = offset``, filled.

    BUG-2404: the section of the solid by the plane (``Shape.slice``: closed wires, no Boolean), filled with
    the bullseye face maker so a hole stays open. It used to be a ``common`` with a half-space box, a full
    Boolean per body on every plane change. A shape with no solids, or a plane that misses it, gives no cap.
    """
    import FoamApp
    import Part

    if shape is None or shape.isNull() or not shape.Solids:
        return []
    n = _unit(normal)
    if plane_misses(shape.BoundBox, n, offset):
        return []
    wires = [w for w in shape.slice(FoamApp.Vector(*n), float(offset)) if w.isClosed()]
    if not wires:
        return []
    made = Part.makeFace(wires, "Part::FaceMakerBullseye")
    return [face for face in made.Faces if face.Area > _TOLERANCE]


def cap_brep(shape, normal, offset) -> str:
    """The cap of *shape* at the plane ``normal . x = offset`` as BREP text of a compound, or "" for no cap.

    BUG-2377: a preview worker computes the section view's cap off the GUI thread (Host/preview_entry.py,
    request kind ``section_cap``); one pavilion slice took 3.5-38.7 s on the GUI thread.
    """
    import Part

    faces = cap_faces(shape, normal, offset)
    return Part.makeCompound(faces).exportBrepToString() if faces else ""


def faces_from_brep(text) -> list:
    """The faces of a `cap_brep` answer (BREP text), for the section view to draw."""
    import Part

    shape = Part.Shape()
    shape.importBrepFromString(text)
    return list(shape.Faces)


def boolean_cap_faces(shape, normal, offset) -> list:
    """The earlier Boolean cap, kept only so a check can compare the slice cap with it."""
    import FoamApp
    import Part

    if shape is None or shape.isNull() or not shape.Solids:
        return []
    n = _unit(normal)
    box = shape.BoundBox
    size = 2.0 * box.DiagonalLength + abs(offset) + 10.0
    half = Part.makeBox(size, size, size, FoamApp.Vector(-size / 2, -size / 2, 0), FoamApp.Vector(0, 0, 1))
    half.Placement = FoamApp.Placement(FoamApp.Vector(*n) * offset,
                                       FoamApp.Rotation(FoamApp.Vector(0, 0, 1), FoamApp.Vector(*n)))
    kept = shape.common(half)
    found = []
    for face in kept.Faces:
        surface = face.Surface
        if not hasattr(surface, "Axis"):
            continue
        axis = surface.Axis
        if type(surface).__name__ != "Plane" or abs(abs(axis.dot(FoamApp.Vector(*n))) - 1.0) > 1e-6:
            continue
        point = face.CenterOfMass
        if abs(point.dot(FoamApp.Vector(*n)) - offset) <= 1e-4 * max(1.0, size):
            found.append(face)
    return found


def manip_centre(centre, normal, distance) -> tuple:
    """*centre* moved onto the plane ``normal . x = distance`` (BUG-1251).

    The view's clip-plane manipulator puts its plane through the centre of the box it is given; given the
    scene's centre it starts on a different plane than the panel's, and its dragger can write that plane back.
    """
    n = _unit(tuple(float(c) for c in normal))
    off = sum(a * float(b) for a, b in zip(n, centre)) - float(distance)
    return tuple(float(c) - off * a for c, a in zip(centre, n))


__all__ = ["cap_faces"]
