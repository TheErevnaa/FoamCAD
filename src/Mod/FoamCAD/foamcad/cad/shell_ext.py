# SPDX-License-Identifier: LGPL-2.1-or-later
"""Per-face wall thickness for CAD.SHELL (FT-9).

OCCT's thick-solid builder takes one thickness.  Here each remaining (closed) planar
face owns a *column*: the face swept inward by its own thickness.  The skin is the
base intersected with the union of the columns, the core is the base minus the skin,
and the shell is the base minus the core, so an opened face simply has no column and
the cavity runs out through it.  This is exact for a convex solid and for the
footprint-aligned walls of prismatic parts. A curved wall face (cylinder, cone, torus, B-spline...) owns
the slab between it and its own inward offset (BRepOffsetAPI_MakeOffsetShape with fill, BUG-871), so a
round boss or a blended side keeps a wall of its own thickness. A closed face with no boundary (a whole
sphere) has no slab.

Outward (``inward=False``, BUG-871) the base is the cavity and the walls grow out of its faces. When every kept
wall has the same thickness the outer skin is the whole base offset outward with sharp (intersection) joins -- an
offset plus a boolean, exact for non-convex and curved bodies. With per-face thicknesses each face owns the column
swept outward by its own thickness and every straight edge between two planar kept faces is closed with the mitre
wedge of the two offset planes, so convex corners have no gap. Mixed thicknesses on an edge between curved faces,
are left as the step between the two columns (the solid stays valid). A convex polyhedron with mixed thicknesses is
exact everywhere: the outer solid is the intersection of the offset planes, so edges and vertices are mitred.
"""

from __future__ import annotations

import json


class PerFaceShellError(Exception):
    """The per-face shell cannot be built; the message says why."""


def _found_again(face, shape) -> list:
    """The faces of `shape` (1-based) that lie where `face` lay: they share more than half of the smaller one's area."""
    def shared(other):
        try:
            return face.BoundBox.intersect(other.BoundBox) and face.common(other).Area > 0.5 * min(face.Area, other.Area)
        except Exception:  # noqa: BLE001 - OCCT gives up on the pair: not the same face
            return False

    return [k for k, other in enumerate(shape.Faces, 1) if shared(other)]


def _names_hold(base) -> bool:
    """Do the names of the faces of `base` tell which face is which? Not without names, and not when it is built on a
    Part::MultiFuse whose refining merged faces: that one keeps the names of the faces before, more than it has."""
    def named(shape, number):
        name = f"Face{number}"
        return (shape.getElementMappedName(name) or name) != name

    shapes = [s for s in (getattr(o, "Shape", None) for o in base.OutListRecursive) if hasattr(s, "ElementMapSize")]
    return named(base.Shape, 1) and not any(named(s, len(s.Faces) + 1) for s in [base.Shape, *shapes])


def faces_now(obj, base, prop: str, numbers) -> list:
    """BUG-5112: for each of the faces `numbers` that `base` had, the numbers it has now. An edit of the body numbers its
    faces anew, so a shell that knows its faces by number took another one. The hidden link ``<prop>Link`` follows them
    by name, as Part's Thickness does; a face without a name is looked for where it lay (``<prop>Kept``).
    ``<prop>Seen`` are the numbers found last: other `numbers` are a new choice. Called in execute, and when a file
    saved without these properties is opened."""
    import Part  # noqa: PLC0415

    link, kept, seen = f"{prop}Link", f"{prop}Kept", f"{prop}Seen"
    if link not in obj.PropertiesList:
        obj.addProperty("App::PropertyLinkSub", link, "Shell", f"The faces of {prop}, followed by name", 0, False, True)
        obj.addProperty("Part::PropertyPartShape", kept, "Shell", f"The faces of {prop} as they were", 0, False, True)
        obj.addProperty("App::PropertyIntegerList", seen, "Shell", f"The numbers {prop} had last", 0, False, True)
    numbers, shape, hold = [int(i) for i in numbers], base.Shape, _names_hold(base)
    now = [[i] for i in numbers]
    if list(getattr(obj, seen)) == numbers:
        linked = getattr(obj, link)
        names = linked[1] if hold and linked and linked[0] is base else [""] * len(numbers)
        now = [[int(name[4:])] if name.startswith("Face") else _found_again(face, shape)  # "?Face3": the name is gone
               for name, face in zip(names, getattr(obj, kept).Faces)]
        if not all(now):
            raise ValueError(f"{base.Label} no longer has the faces chosen for this shell")
    flat = [i for found in now for i in found]
    faces = Part.Compound([shape.Faces[i - 1] for i in flat])
    faces.ElementMap = {}
    setattr(obj, link, (base, [f"Face{i}" for i in flat]) if hold and flat else None)
    setattr(obj, kept, faces)
    setattr(obj, seen, flat)
    return now


def plan(shape, open_faces, default, overrides):
    """Per-face thicknesses {1-based face: mm} for every face that keeps a wall, validated."""
    if len(shape.Solids) != 1:
        raise PerFaceShellError(f"a per-face shell needs one solid; the base has {len(shape.Solids)}")
    count = len(shape.Faces)
    for index in [*open_faces, *overrides]:
        if not 1 <= int(index) <= count:
            raise PerFaceShellError(f"face {index} does not exist; the base has {count} faces (1-based)")
    walls = {}
    for index in range(1, count + 1):
        if index in open_faces:
            if index in overrides:
                raise PerFaceShellError(f"Face{index} is open, so it has no wall to give a thickness")
            continue
        walls[index] = float(overrides.get(index, default))
        if walls[index] <= 0:
            raise PerFaceShellError(f"the wall thickness of Face{index} must be positive, got {walls[index]:g}")
    if not walls:
        raise PerFaceShellError("every face is open, so no wall is left")
    return walls


def _slab(face, index, thickness):
    """The solid between a curved face and its inward offset by ``thickness``."""
    try:
        slab = face.copy().makeOffsetShape(-thickness, 1e-6, fill=True)  # BUG-298: `shape` is cut afterwards
    except Exception as exc:  # noqa: BLE001 - the kernel's text is the detail
        raise PerFaceShellError(f"Face{index} cannot be offset inward by {thickness:g} mm ({exc}); a closed face "
                                f"with no boundary (a whole sphere) or a radius smaller than the wall has no "
                                f"slab: open it, or give it a thinner wall") from exc
    solids = slab.Solids
    if not solids or not slab.isValid():
        raise PerFaceShellError(f"the inward offset of Face{index} by {thickness:g} mm is not a valid solid; give it "
                                f"a thinner wall")
    return solids[0] if len(solids) == 1 else slab


def build(shape, open_faces, default, overrides):
    """The shell of ``shape`` with the thicknesses of ``plan``."""
    walls = plan(shape, set(open_faces), default, dict(overrides))
    columns = []
    for index, thickness in walls.items():
        face = shape.Faces[index - 1]
        if type(face.Surface).__name__ == "Plane":
            normal = face.normalAt(*face.Surface.parameter(face.CenterOfMass))
            columns.append(face.extrude(normal * -thickness))
            continue
        columns.append(_slab(face, index, thickness))
    union = columns[0].fuse(columns[1:]) if len(columns) > 1 else columns[0]
    skin = shape.common(union)
    core = shape.cut(skin)
    if not core.Solids:
        raise PerFaceShellError("the walls fill the whole solid; use thinner walls")
    from .safe_solid import InvalidResultError, validate_result  # noqa: PLC0415

    result = shape.cut(core).removeSplitter()
    try:
        validate_result(result, "the per-face shell", min_solids=1)  # N9-06b: names failed faces, refuses inside-out
    except InvalidResultError as exc:
        raise PerFaceShellError(f"{exc}; try thinner walls") from exc
    if result.Volume >= shape.Volume:
        raise PerFaceShellError("the per-face shell removed no material (its volume is not below the base's); "
                                "try thinner walls")
    return result, abs(core.Volume)


def _outward_columns(shape, walls):
    """The solid each kept face sweeps outward by its own thickness."""
    columns = []
    for index, thickness in walls.items():
        face = shape.Faces[index - 1]
        if type(face.Surface).__name__ == "Plane":
            normal = face.normalAt(*face.Surface.parameter(face.CenterOfMass))
            columns.append(face.extrude(normal * thickness))
            continue
        try:
            slab = face.copy().makeOffsetShape(thickness, 1e-6, fill=True)
        except Exception as exc:  # noqa: BLE001
            raise PerFaceShellError(f"Face{index} cannot be offset outward by {thickness:g} mm ({exc}); open it or "
                                    f"give it another wall") from exc
        if not slab.Solids or not slab.isValid():
            raise PerFaceShellError(f"the outward offset of Face{index} by {thickness:g} mm is not a valid solid")
        columns.append(slab.Solids[0] if len(slab.Solids) == 1 else slab)
    return columns


def _mitre_wedges(shape, walls):
    """Prisms closing the gap between the columns of two planar faces that meet at a straight convex edge."""
    import Part  # noqa: PLC0415

    wedges = []
    owner = {}
    for fi, face in enumerate(shape.Faces, 1):
        for edge in face.Edges:
            owner.setdefault(edge.hashCode(), []).append(fi)
    done = set()
    for edge in shape.Edges:
        key = edge.hashCode()
        pair = [i for i in owner.get(key, []) if i in walls]
        if key in done or len(pair) != 2 or type(edge.Curve).__name__ != "Line":
            continue
        done.add(key)
        fa, fb = shape.Faces[pair[0] - 1], shape.Faces[pair[1] - 1]
        if type(fa.Surface).__name__ != "Plane" or type(fb.Surface).__name__ != "Plane":
            continue
        na = fa.normalAt(*fa.Surface.parameter(fa.CenterOfMass))
        nb = fb.normalAt(*fb.Surface.parameter(fb.CenterOfMass))
        c = na.dot(nb)
        if abs(c) > 1 - 1e-9:
            continue
        origin = edge.Vertexes[0].Point
        direction = edge.Vertexes[1].Point - origin
        # convex edge: the outward normals point away from each other across the solid
        probe = shape.Faces[pair[0] - 1].CenterOfMass - origin
        if probe.dot(nb) > 1e-9:
            continue
        ta, tb = walls[pair[0]], walls[pair[1]]
        det = 1.0 - c * c
        alpha = (ta - c * tb) / det
        beta = (tb - c * ta) / det
        corner = origin + na * alpha + nb * beta
        quad = Part.makePolygon([origin, origin + na * ta, corner, origin + nb * tb, origin])
        wedges.append(Part.Face(quad).extrude(direction))
    return wedges


def _convex_planar(shape):
    """True when every face is planar and the whole solid lies behind each face's plane (a convex polyhedron)."""
    points = [v.Point for v in shape.Vertexes]
    for face in shape.Faces:
        if type(face.Surface).__name__ != "Plane":
            return False
        n = face.normalAt(*face.Surface.parameter(face.CenterOfMass))
        p = face.CenterOfMass
        if any((q - p).dot(n) > 1e-7 for q in points):
            return False
    return True


def _mitred_convex(shape, walls, open_set):
    """Outer solid of a convex polyhedron: the intersection of every kept face's plane moved out by its thickness.

    Exact at edges and vertices for any mix of thicknesses (the corner is where the offset planes meet).
    Start from the whole body offset by the thickest wall (sharp joins) and shave each thinner wall back to its plane.
    """
    tmax = max(walls.values())
    outer = shape.makeOffsetShape(tmax, 1e-6, join=2, fill=False)
    outer = outer.Solids[0] if len(outer.Solids) == 1 else outer
    size = 4.0 * max(shape.BoundBox.DiagonalLength, tmax) + 1.0
    for index, thickness in walls.items():
        if thickness >= tmax - 1e-9:
            continue
        face = shape.Faces[index - 1]
        n = face.normalAt(*face.Surface.parameter(face.CenterOfMass))
        import Part  # noqa: PLC0415

        plane = Part.Plane(face.CenterOfMass + n * thickness, n).toShape(-size, size, -size, size)
        outer = outer.cut(plane.extrude(n * size))
    for index in sorted(open_set):
        face = shape.Faces[index - 1]
        n = face.normalAt(*face.Surface.parameter(face.CenterOfMass))
        outer = outer.cut(face.extrude(n * (tmax + 1e-3)))
    return outer


def build_outward(shape, open_faces, default, overrides):
    """The shell of ``shape`` whose cavity is ``shape`` and whose walls grow outward (BUG-871)."""
    walls = plan(shape, set(open_faces), default, dict(overrides))
    open_set = set(open_faces)
    uniform = len({round(t, 9) for t in walls.values()}) == 1
    if uniform:
        t = next(iter(walls.values()))
        try:
            outer = shape.makeOffsetShape(t, 1e-6, join=2, fill=False)
        except Exception as exc:  # noqa: BLE001
            raise PerFaceShellError(f"the body cannot be offset outward by {t:g} mm ({exc}); try a thinner wall") from exc
        outer = outer.Solids[0] if len(outer.Solids) == 1 else outer
        for index in sorted(open_set):
            face = shape.Faces[index - 1]
            if type(face.Surface).__name__ != "Plane":
                raise PerFaceShellError(f"Face{index} is open but not planar; an outward shell opens planar faces only")
            normal = face.normalAt(*face.Surface.parameter(face.CenterOfMass))
            outer = outer.cut(face.extrude(normal * (t + 1e-3)))
    elif _convex_planar(shape):
        outer = _mitred_convex(shape, walls, open_set)
    else:
        parts = _outward_columns(shape, walls) + _mitre_wedges(shape, walls)
        outer = shape.fuse(parts)
    result = outer.cut(shape).removeSplitter()
    from .safe_solid import InvalidResultError, validate_result  # noqa: PLC0415

    try:
        validate_result(result, "the outward shell", min_solids=1)
    except InvalidResultError as exc:
        raise PerFaceShellError(f"{exc}; try thinner walls") from exc
    if result.Volume <= 1e-9:
        raise PerFaceShellError("the outward shell added no material")
    return result, abs(shape.Volume)


class PerFaceShellFeature:
    """FeaturePython proxy: Base hollowed with ``Thickness`` (and ``FaceThicknesses`` JSON {face: mm})."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, base, open_faces, default, overrides, inward=True):
        obj.addProperty("App::PropertyLink", "Base", "Shell")
        obj.addProperty("App::PropertyIntegerList", "OpenFaces", "Shell", "1-based faces of Base left open")
        obj.addProperty("App::PropertyLength", "Thickness", "Shell", "Default wall thickness")
        obj.addProperty("App::PropertyString", "FaceThicknesses", "Shell",
                        "Per-face wall thickness overrides, JSON {face number: mm}")
        obj.addProperty("App::PropertyBool", "Inward", "Shell", "Walls grow into the base (true) or out of it (false)")
        obj.Inward = bool(inward)
        obj.Base = base
        obj.OpenFaces = [int(i) for i in open_faces]
        obj.Thickness = default
        obj.FaceThicknesses = json.dumps({str(k): float(v) for k, v in overrides.items()})
        PerFaceShellFeature(obj)

    def execute(self, obj):
        base = getattr(obj, "Base", None)
        if base is None:
            return
        opened, overrides = self._faces(obj)
        make = build if getattr(obj, "Inward", True) else build_outward
        obj.Shape = make(base.Shape, set(opened), float(obj.Thickness.Value), overrides)[0]

    @staticmethod
    def _faces(obj):
        """(the opened faces, {face: wall thickness}) by the numbers the faces of Base have now (BUG-5112)."""
        opened = [i for found in faces_now(obj, obj.Base, "OpenFaces", obj.OpenFaces) for i in found]
        if opened != list(obj.OpenFaces):
            obj.OpenFaces = opened
        overrides = {int(k): float(v) for k, v in json.loads(obj.FaceThicknesses or "{}").items()}
        now = faces_now(obj, obj.Base, "FaceThicknesses", overrides)
        walls = {i: value for found, value in zip(now, overrides.values()) for i in found}
        if walls != overrides:
            obj.FaceThicknesses = json.dumps({str(k): v for k, v in walls.items()})
        return opened, walls

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        if "OpenFacesLink" not in obj.PropertiesList and obj.Base is not None and not obj.Base.Shape.isNull():  # saved up to 1.1.6
            self._faces(obj)

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass
