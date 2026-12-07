# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.SURFACE.THICKEN: faces OCCT cannot offset as they are (BUG-308, ISSUE-50 THICKEN (a)).

Two facts found with the reproducers in Plan/artifacts/thicken-w2-20261013/fix-round-2/topology/:

* A face with a pole (a degenerate edge: a hemisphere about its axis, a revolved profile through the axis) CAN be
  offset by OCCT; `makeOffsetShape(..., fill=True)` returns the closed thick shell, but as a Shell, not a Solid,
  so the "one solid" test refused it. `as_solid` wraps the closed shell.
* A B-spline surface with a C0 knot (an interior knot of multiplicity >= degree: every rational circle, so every
  cylinder, sphere or cone that went through `toNurbs` or `transformGeometry`) cannot be offset by OCCT at all,
  closed or not ("BRepOffsetAPI_MakeOffsetShape not done"). A smooth closed B-spline face (a periodic loft, a seam
  inside the face) offsets fine. `split_c0` cuts such a face along its C0 knot iso-lines and re-bases every piece on
  its own segment of the surface (identical geometry and parameters, no interior knot left), so each piece offsets
  and the pieces thicken as an ordinary shared-edge selection.
"""
from __future__ import annotations

import math

FUZZY = 1e-7          # fuzzy value of the general fuse that cuts the faces
AREA_AGREEMENT = 1e-4  # a re-based piece must have the area of the piece it replaces


def _foamcad():
    import FoamApp  # noqa: PLC0415 - kernel side only
    import Part  # noqa: PLC0415
    return FoamApp, Part


def as_solid(shape):
    """The one solid of an OCCT offset result, or None.

    For a face with a pole OCCT returns the closed thick shell without wrapping it in a Solid.
    """
    _, Part = _foamcad()
    solids = shape.Solids
    if len(solids) == 1:
        return solids[0]
    if solids or len(shape.Shells) != 1 or not shape.Shells[0].isClosed():
        return None
    solid = Part.Solid(shape.Shells[0])
    if solid.Volume < 0:
        solid = solid.reversed()
    return solid if solid.isValid() else None


def c0_isos(face):
    """[('u'|'v', parameter)] of the C0 knot lines of a B-spline face's surface inside the face's parameter range."""
    surface = face.Surface
    if surface.TypeId != "Part::GeomBSplineSurface":
        return []
    u0, u1, v0, v1 = face.ParameterRange
    out = []
    for axis, knots, mults, degree, lo, hi, period in (
            ("u", surface.getUKnots(), surface.getUMultiplicities(), surface.UDegree, u0, u1,
             surface.UPeriod() if surface.isUPeriodic() else 0.0),
            ("v", surface.getVKnots(), surface.getVMultiplicities(), surface.VDegree, v0, v1,
             surface.VPeriod() if surface.isVPeriodic() else 0.0)):
        eps = 1e-9 * max(hi - lo, 1.0)
        for knot, mult in zip(knots, mults):
            if mult < degree:
                continue
            copies = [knot]
            if period:  # a periodic surface lists the knots of one period only
                n = int(math.ceil((hi - lo) / period)) + 1
                copies = [knot + k * period for k in range(-n, n + 1)]
            out += [(axis, k) for k in copies if lo + eps < k < hi - eps]
    return sorted(set(out))


def _iso_edge(face, axis, parameter):
    u0, u1, v0, v1 = face.ParameterRange
    surface = face.Surface
    return surface.uIso(parameter).toShape(v0, v1) if axis == "u" else surface.vIso(parameter).toShape(u0, u1)


def _normal_at(face, point):
    u, v = face.Surface.parameter(point)
    n = face.Surface.normal(u, v)
    return n if face.Orientation == "Forward" else n * -1


def _rebase(piece):
    """`piece` rebuilt on the segment of its B-spline surface that it covers (same geometry and parameters), or
    `piece` itself when that cannot be done."""
    _, Part = _foamcad()
    try:
        segment = piece.Surface.copy()
        segment.segment(*piece.ParameterRange)
        wires = [piece.OuterWire] + [w for w in piece.Wires if not w.isSame(piece.OuterWire)]
        rebuilt = Part.Face(segment, wires[0]) if len(wires) == 1 else Part.Face(segment, wires)
        rebuilt.fix(1e-7, 1e-7, 1e-7)
        if not rebuilt.isValid() or abs(rebuilt.Area - piece.Area) > AREA_AGREEMENT * max(piece.Area, 1.0):
            return piece
        probes = [piece.valueAt(*(((a + b) / 2) for a, b in zip(piece.ParameterRange[0::2],
                                                                   piece.ParameterRange[1::2])))]
        if _normal_at(rebuilt, probes[0]).dot(_normal_at(piece, probes[0])) < 0:
            rebuilt = rebuilt.reversed()
        return rebuilt
    except Exception:  # noqa: BLE001 - OCCT raises plain messages; the piece stays as it is
        return piece


def split_c0(faces):
    """(faces, origin, extra): `faces` with every B-spline face cut along its C0 knot lines and each piece re-based.

    `origin[k]` is the index in the input of the face piece k came from; `extra` is the number of pieces added.
    The input is returned unchanged when no face has a C0 knot line or the cut cannot be done.
    """
    unchanged = (list(faces), list(range(len(faces))), 0)
    cuts = []
    for face in faces:
        for axis, parameter in c0_isos(face):
            try:
                cuts.append(_iso_edge(face, axis, parameter))
            except Exception:  # noqa: BLE001
                return unchanged
    if not cuts:
        return unchanged
    try:
        _, mapping = faces[0].generalFuse(list(faces[1:]) + cuts, FUZZY)
        pieces = [(k, p) for k in range(len(faces)) for p in mapping[k]]
    except Exception:  # noqa: BLE001 - keep the faces as given
        return unchanged
    if len(pieces) < len(faces) or not all(p.isValid() and p.ShapeType == "Face" for _, p in pieces):
        return unchanged
    out = [_rebase(p) for _, p in pieces]
    return out, [k for k, _ in pieces], len(out) - len(faces)
