# SPDX-License-Identifier: LGPL-2.1-or-later
"""The cutter of Split Body, Split Face and Imprint (PLAN-021 2A, audit A2-06).

A cutter is a body (today's input), one face of an object (``tool_face``), or a plane (a datum or origin plane, or
a one-face planar object). ``extend`` grows a face or plane cutter through the base: a plane becomes a square
larger than the base, any other surface keeps its whole natural range (a periodic direction one full turn, an
unbounded one widened by the base's size). A body cutter is never changed; Split Face and Imprint use its faces only,
so none of its material comes into the result (PLAN-038 F-2-8).

The side of a piece (DIRECT.SPLIT.BODY ``keep``): for a plane, the sign of the piece's centre against the normal;
for a curved face, the face normal at the face point nearest the piece's centre; for a body, inside or outside it.
``first`` is the side the normal points away from (outside a body cutter), ``second`` the normal side (inside).
"""
from __future__ import annotations

#: DIRECT.SPLIT.BODY `keep`.
KEEP = ("both", "first", "second")
#: Plane objects without a solid of their own.
PLANE_TYPES = ("App::Plane", "PartDesign::Plane", "Part::DatumPlane")
#: A parameter bound at or beyond this is unbounded (OCCT reports 2e100 for an infinite plane/cylinder range).
_UNBOUNDED = 1e50
#: |distance| below which a piece's centre is on the cutter: its side cannot be told.
_ON_CUTTER = 1e-7


class CutterError(ValueError):
    """The cutter cannot be built or used; the text is the refusal."""


class Cutter:
    """`shape` is what the split takes; `plane` (point, normal) or `face` or `body` tells a piece's side."""

    def __init__(self, shape, *, plane=None, face=None, body=None, kind="body"):
        self.shape, self.plane, self.face, self.body, self.kind = shape, plane, face, body, kind

    @property
    def new_kind(self) -> bool:
        """A face or plane cutter (A2-06); Split Body keeps its own path and text for a body cutter."""
        return self.kind in ("plane", "face")

    def side(self, piece) -> int:
        """-1 (first), +1 (second) or 0 (cannot tell) for one solid piece."""
        if self.body is not None:
            share = abs(piece.common(self.body).Volume) / max(abs(piece.Volume), 1e-300)
            return 1 if share > 0.5 else -1
        centre = piece.CenterOfMass
        if self.plane is not None:
            point, normal = self.plane
            return _sign((centre - point).dot(normal))
        # A curved cutter: the centre can sit anywhere (a body around a cylinder has its centre on the axis, like the
        # core), so a point of the piece's own boundary away from the cutter is sided instead.
        probe = _probe(piece, self.face)
        if probe is None:
            return 0
        point, nearest = probe
        u, v = self.face.Surface.parameter(nearest)
        return _sign((point - nearest).dot(self.face.normalAt(u, v)))


#: Samples per face direction when looking for a boundary point of a piece away from a curved cutter.
_SAMPLES = 5
#: Faces of a piece looked at for that point (the first ones suffice; a big body has thousands).
_PROBE_FACES = 24


def _probe(piece, face):
    """(a point on the piece's boundary, its nearest point on `face`), the farthest such point among a few samples;
    None when every sample lies on the cutter."""
    import Part  # noqa: PLC0415

    best = None
    for f in list(piece.Faces)[:_PROBE_FACES]:  # `f`: a face (the BUG-300 scan reads the receiver's name)
        u0, u1, v0, v1 = f.ParameterRange
        for i in range(_SAMPLES):
            for j in range(_SAMPLES):
                u = u0 + (u1 - u0) * (i + 0.5) / _SAMPLES
                v = v0 + (v1 - v0) * (j + 0.5) / _SAMPLES
                point = f.valueAt(u, v)
                if not f.isInside(point, 1e-6, True):
                    continue
                distance, pairs, _ = face.distToShape(Part.Vertex(point))
                if best is None or distance > best[0]:
                    best = (distance, point, pairs[0][0])  # (point on `face`, point on the vertex)
    if best is None or best[0] < 1e-6:
        return None
    return best[1], best[2]


def _sign(value: float) -> int:
    return 0 if abs(value) < _ON_CUTTER else (1 if value > 0 else -1)


def plane_of(face):
    """(point, unit normal) of a planar face, oriented as the face; None for any other face."""
    surface = getattr(face, "Surface", None)
    if surface is None or "Plane" not in getattr(surface, "TypeId", ""):
        return None
    u0, u1, v0, v1 = face.ParameterRange
    u, v = (u0 + u1) / 2.0, (v0 + v1) / 2.0
    return face.valueAt(u, v), face.normalAt(u, v)


def _placement_plane(obj):
    """(point, normal) of a plane object from its global placement (its local Z is the normal)."""
    import FoamApp  # noqa: PLC0415

    getter = getattr(obj, "getGlobalPlacement", None)
    placement = getter() if callable(getter) else obj.Placement
    return placement.Base, placement.Rotation.multVec(FoamApp.Vector(0, 0, 1))


def square(point, normal, base_box):
    """A square planar face on (point, normal) centred on the base box's projection, larger than the box."""
    import Part  # noqa: PLC0415

    centre = base_box.Center
    centre = centre - normal * (centre - point).dot(normal)
    half = max(base_box.DiagonalLength, 1.0)
    return Part.Plane(centre, normal).toShape(-half, half, -half, half)


def extended(face, base_box):
    """`face`'s surface over its whole natural range, an unbounded direction widened by the base's size."""
    surface = face.Surface
    reach = max(base_box.DiagonalLength, 1.0)
    u0, u1, v0, v1 = face.ParameterRange
    su0, su1, sv0, sv1 = surface.bounds()

    def span(a, b, lo, hi, periodic, period):
        if periodic:
            return a, a + period
        return (lo if lo > -_UNBOUNDED else a - reach), (hi if hi < _UNBOUNDED else b + reach)

    ua, ub = span(u0, u1, su0, su1, surface.isUPeriodic(), surface.UPeriod() if surface.isUPeriodic() else 0.0)
    va, vb = span(v0, v1, sv0, sv1, surface.isVPeriodic(), surface.VPeriod() if surface.isVPeriodic() else 0.0)
    shape = surface.toShape(ua, ub, va, vb)
    return shape.Faces[0] if shape.Faces else shape


def build(tool, tool_face, extend: bool, base_box) -> Cutter:
    """The cutter for `tool` (an object), its sub-element `tool_face` ("FaceN" or None), and `extend`."""
    shape = getattr(tool, "Shape", None)
    if tool_face:
        try:
            face = shape.getElement(str(tool_face))
        except Exception as exc:  # noqa: BLE001 - OCCT/FoamCAD raise several types for a missing element
            raise CutterError(f"{tool.Name} has no {tool_face}") from exc
        if getattr(face, "ShapeType", "") != "Face":
            raise CutterError(f"{tool.Name}.{tool_face} is not a face")
        plane = plane_of(face)
        if plane is not None:
            return Cutter(square(*plane, base_box) if extend else face, plane=plane, kind="plane")
        cut = extended(face, base_box) if extend else face
        return Cutter(cut, face=cut, kind="face")
    faces = list(getattr(shape, "Faces", ()) or ()) if shape is not None and not shape.isNull() else []
    if tool.TypeId in PLANE_TYPES:
        if len(faces) == 1 and plane_of(faces[0]) is not None:
            plane = plane_of(faces[0])
            if not extend:  # the datum's own face, as split today
                return Cutter(shape, plane=plane, kind="body_plane")
            return Cutter(square(*plane, base_box), plane=plane, kind="plane")
        # An origin plane has no face of its own: it is unbounded, so it is always a full square.
        plane = _placement_plane(tool)
        return Cutter(square(*plane, base_box), plane=plane, kind="plane")
    if extend:
        if len(faces) == 1 and not getattr(shape, "Solids", None):
            plane = plane_of(faces[0])
            if plane is not None:
                return Cutter(square(*plane, base_box), plane=plane, kind="plane")
            cut = extended(faces[0], base_box)
            return Cutter(cut, face=cut, kind="face")
        # BUG-3829: named as the panel names it (the internal key read "tool_face", then "tool face")
        raise CutterError(f"Extend applies to a face or plane cutter; {tool.Name} is a body: pick one of its "
                          f"faces in Cutter face (optional)")
    if len(faces) == 1 and not getattr(shape, "Solids", None) and plane_of(faces[0]) is not None:
        # A one-face planar object (CAD.DATUM.CREATE's Part::Plane): the shape split today, sided as a plane.
        return Cutter(shape, plane=plane_of(faces[0]), kind="body_plane")
    return Cutter(shape, body=shape if getattr(shape, "Solids", None) else None, kind="body")


def kept(cutter: Cutter, pieces: list, keep: str) -> list:
    """The pieces `keep` asks for; raises CutterError when a side cannot be told or holds nothing."""
    if keep == "both":
        return list(pieces)
    if cutter.body is None and cutter.plane is None and cutter.face is None:
        raise CutterError("keep needs a body, face or plane cutter whose sides can be told; keep both")
    want = -1 if keep == "first" else 1
    sides = [cutter.side(piece) for piece in pieces]
    if 0 in sides:
        raise CutterError("a piece lies on the cutter, so its side cannot be told; extend the cutter or keep both")
    chosen = [piece for piece, side in zip(pieces, sides) if side == want]
    if not chosen:
        raise CutterError(f"no piece lies on the {keep} side of the cutter")
    if len(chosen) == len(pieces):
        raise CutterError(f"every piece lies on the {keep} side: the body lies on one side of the cutter")
    return chosen


def imprinted(base_shape, pieces):
    """`base_shape` as one solid carrying the cutter's section edges: the pieces' faces, less the faces two pieces
    share (the cutter's own, inside the body). None when they do not close into a valid solid."""
    import Part  # noqa: PLC0415

    seen = {}
    for piece in pieces:
        for face in piece.Faces:
            bucket = seen.setdefault(face.hashCode(), [])
            for entry in bucket:
                if entry[0].isSame(face):
                    entry[1] += 1
                    break
            else:
                bucket.append([face, 1])
    outer = [face for bucket in seen.values() for face, count in bucket if count == 1]
    try:
        solid = Part.Solid(Part.Shell(outer))
    except Exception:  # noqa: BLE001 - the faces do not close
        return None
    if solid.isNull() or not solid.isValid():
        return None
    if solid.Volume < 0:
        solid.reverse()
    return solid
