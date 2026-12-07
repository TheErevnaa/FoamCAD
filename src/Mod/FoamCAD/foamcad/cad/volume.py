# SPDX-License-Identifier: LGPL-2.1-or-later
"""Volume of a shape that is right on thin B-spline solids (BUG-133).

`Shape.Volume` integrates each face at a fixed number of points. On B-spline
faces with many knots that is off by up to about 1 % per face, and on a thin
skin -- a small difference of two large integrals -- the result can be off by
several percent. `preciseVolume` (a FoamCAD addition to Part) runs OCCT's
adaptive integration to a relative error instead, at a cost of seconds on a
large freeform body, so it is used only where a face is not analytic.

The adaptive integration is itself wrong on offset surfaces (25 % on the
Porsche shell's inward offset, with a claimed error of 1e-6), so any face
that is neither analytic nor B-spline/Bezier is converted to NURBS first.
That conversion can itself fail -- an access violation on the Porsche's
shelled dashboard, Plane + B-spline + offset faces (BUG-167) -- and then the
volume of a fine tessellation is used: within 0.03 % there, where
`Shape.Volume` is 25 % low and per-face conversion is no better.

The conversion runs on a deep copy. A shell's closed skin straight from its
document object can reference more surfaces than it has faces (52 for 36
on the airliner Fus_Tail inward skin); converting that shape as it is left
its 16 B-spline faces with unreadable surfaces, and the volume read 703 mm^3
for 2502 (BUG-216). `copy()` rebuilds it with one surface per face, and
that converts cleanly.

The centre of mass and the matrix of inertia come from the same
integration as the volume (`mass_properties`, BUG-222): the default
`CenterOfMass` of the Porsche's Side_R is 168.7 mm from the right one, for
the same reason `Shape.Volume` there is 3 % low.
"""

from __future__ import annotations

import threading

ANALYTIC = {"Plane", "Cylinder", "Cone", "Sphere", "Toroid"}
SPLINE = {"BSplineSurface", "BezierSurface"}


#: BUG-4131: the measuring pool's turn to run Python (`query.read_models.measure_rows`), per worker thread.
_TURN = threading.local()


def gil_free(call):
    """``call()``, a Part call that releases the GIL (an integral, a box, a NURBS conversion). On a measuring
    pool's worker the pool's Python turn is passed on meanwhile, so one worker at a time competes with the GUI
    thread for the GIL while the integrals run side by side."""
    turn = getattr(_TURN, "lock", None)
    if turn is None:
        return call()
    turn.release()
    try:
        return call()
    finally:
        turn.acquire()


def _kinds(shape) -> set:
    """The surface kinds of `shape`'s faces. BUG-4131: one face at a time (`getElement`), not the `Faces` list,
    whose one call held the GIL 40 ms on a 2336-face pavilion shell, so an inventory measured off the GUI
    thread lets it run between faces."""
    counter = getattr(shape, "countElement", None)
    if not callable(counter):
        return {type(face.Surface).__name__ for face in shape.Faces}
    return {type(shape.getElement("Face%d" % n).Surface).__name__ for n in range(1, counter("Face") + 1)}


def _all_analytic(shape) -> bool:
    """`_kinds(shape) <= ANALYTIC`, stopping at the first freeform face. BUG-4131: the whole set read every face's
    surface, held 34 ms on a pavilion solid; most freeform shapes answer at their first face."""
    counter = getattr(shape, "countElement", None)
    if not callable(counter):
        return _kinds(shape) <= ANALYTIC
    return all(type(shape.getElement("Face%d" % n).Surface).__name__ in ANALYTIC
               for n in range(1, counter("Face") + 1))


def _solids(shape) -> list:
    """`shape.Solids`, one `getElement` at a time. BUG-4131: a solid taken from the `Solids` list builds its element
    map from the compound's on its first use, 60 ms with the GIL held on a pavilion shell; `getElement` gives the
    same solid without that map."""
    counter, element = getattr(shape, "countElement", None), getattr(shape, "getElement", None)
    if not (callable(counter) and callable(element)):
        return shape.Solids
    return [element("Solid%d" % n) for n in range(1, int(counter("Solid")) + 1)]


def _face_count(shape) -> int:
    counter = getattr(shape, "countElement", None)
    return int(counter("Face")) if callable(counter) else len(shape.Faces)


def volume(shape, eps: float = 1e-6) -> float:
    """Signed volume of `shape`, adaptive on freeform faces."""
    precise = getattr(shape, "preciseVolume", None)
    kinds = _kinds(shape)
    if precise is None or kinds <= ANALYTIC:
        return float(shape.Volume)
    if not kinds <= ANALYTIC | SPLINE:
        try:
            copied = shape.copy()
            shape = gil_free(copied.toNurbs)
        except Exception:
            return mesh_volume(shape)
    return float(gil_free(lambda: shape.preciseVolume(eps))[0])


def mesh_volume(shape, relative: float = 2e-5) -> float:
    """Signed volume of a tessellation with deflection `relative` x the box diagonal."""
    points, triangles = shape.tessellate(relative * shape.BoundBox.DiagonalLength)
    total = 0.0
    for i, j, k in triangles:
        total += points[i].dot(points[j].cross(points[k]))
    return total / 6.0


def mass_properties(shape, eps: float = 1e-6):
    """(volume, centre of mass, matrix of inertia about it) of `shape`, by the
    same integration `volume` uses, so the three agree with each other."""
    precise = getattr(shape, "preciseMassProperties", None)
    if precise is None:  # a Part built without it: the volume is still adaptive
        return volume(shape, eps), shape.CenterOfMass, shape.MatrixOfInertia
    kinds = _kinds(shape)
    if kinds <= ANALYTIC:
        return float(shape.Volume), shape.CenterOfMass, shape.MatrixOfInertia
    if not kinds <= ANALYTIC | SPLINE:
        try:
            copied = shape.copy()
            shape = gil_free(copied.toNurbs)
        except Exception:
            return mesh_mass_properties(shape)
    value, _error, centre, inertia = gil_free(lambda: shape.preciseMassProperties(eps))
    return float(value), centre, inertia


def solid_mass_properties(shape, eps: float = 1e-6) -> list:
    """`mass_properties` for the solids of `shape`, as a list of one entry per
    integration: one for all of them when they hold every face of a freeform
    shape -- the integration `volume(shape)` does, so the volume agrees with
    it -- else one per solid."""
    solids = _solids(shape)
    if (getattr(shape, "preciseMassProperties", None) is not None
            and sum(_face_count(s) for s in solids) == _face_count(shape)
            and not _all_analytic(shape)):
        return [mass_properties(shape, eps)]
    return [mass_properties(solid, eps) for solid in solids]


def mesh_mass_properties(shape, relative: float = 2e-5):
    """`mass_properties` of a tessellation with deflection `relative` x the box diagonal."""
    import FoamApp  # noqa: PLC0415

    points, triangles = shape.tessellate(relative * shape.BoundBox.DiagonalLength)
    o = shape.BoundBox.Center
    p = [(q.x - o.x, q.y - o.y, q.z - o.z) for q in points]
    total, first = 0.0, [0.0, 0.0, 0.0]
    second = [[0.0] * 3 for _ in range(3)]
    for i, j, k in triangles:
        a, b, c = p[i], p[j], p[k]
        d = (a[0] * (b[1] * c[2] - b[2] * c[1]) + a[1] * (b[2] * c[0] - b[0] * c[2])
             + a[2] * (b[0] * c[1] - b[1] * c[0]))
        s = [a[n] + b[n] + c[n] for n in range(3)]
        total += d / 6.0
        for m in range(3):
            first[m] += d / 24.0 * s[m]
            for n in range(3):
                second[m][n] += d / 120.0 * (a[m] * a[n] + b[m] * b[n] + c[m] * c[n] + s[m] * s[n])
    g = [x / total for x in first] if total else [0.0, 0.0, 0.0]
    cov = [[second[m][n] - total * g[m] * g[n] for n in range(3)] for m in range(3)]
    trace = cov[0][0] + cov[1][1] + cov[2][2]
    inertia = [[(trace if m == n else 0.0) - cov[m][n] for n in range(3)] for m in range(3)]
    matrix = FoamApp.Matrix(*inertia[0], 0.0, *inertia[1], 0.0, *inertia[2], 0.0, 0.0, 0.0, 0.0, 1.0)
    return total, FoamApp.Vector(g[0] + o.x, g[1] + o.y, g[2] + o.z), matrix


def report_volume(shape) -> float:
    """Signed volume for guards and reports: `Shape.Volume`, unless it cannot be trusted.

    BUG-257: on a solid with an OffsetSurface face (a shell, an inward offset) `Shape.Volume` is
    off by several percent and `preciseVolume` is off by more while claiming 1e-9, so such a
    solid is measured by `volume()` (NURBS conversion). Everything else keeps the cheap read.
    """
    try:
        if any(type(face.Surface).__name__ == "OffsetSurface" for face in shape.Faces):
            return volume(shape)
    except Exception:  # noqa: BLE001 - a shape whose faces cannot be read keeps the plain read
        pass
    return float(shape.Volume)


def material_volume(shape) -> float:
    """Signed material volume: a bare Solid's `report_volume`, else the sum over its solids.

    BUG-1860: a compound's own `Volume` is not the sum of its solids' -- a loose face or shell in it
    adds a spurious term even beside one solid -- so a body's material is read solid by solid.
    """
    if shape.ShapeType == "Solid":
        return report_volume(shape)
    return sum(report_volume(solid) for solid in shape.Solids)


def centre_of_mass(shape):
    """The centre of mass of `shape`: a Compound or CompSolid has no `CenterOfMass`, so its solids' centres are
    weighted by their volumes (the box centre when they hold no volume)."""
    if getattr(shape, "ShapeType", None) not in ("Compound", "CompSolid"):
        return shape.CenterOfMass
    solids = [s for s in shape.Solids if float(s.Volume) > 0.0]
    total = sum(float(s.Volume) for s in solids)
    if total <= 0.0:
        return shape.BoundBox.Center
    centre = solids[0].CenterOfMass * (float(solids[0].Volume) / total)
    for solid in solids[1:]:
        centre = centre + solid.CenterOfMass * (float(solid.Volume) / total)
    return centre


def reported_volume(shape) -> float:
    """Signed volume for what a client is shown (document_inspect, QUERY.GEOMETRY_PROPERTIES, the inventory).

    BUG-2270: `Shape.Volume` on trimmed B-spline faces read 14.18 L for a fused airframe whose faces integrate
    to 13.17 L (7.6 % high, more than the operands' own sum), which looked like a flipped face. The shape was
    sound; the fixed-point integration was not. `volume` is adaptive on freeform faces and the plain read
    elsewhere; a shape it cannot integrate keeps the plain read.
    """
    try:
        return volume(shape)
    except Exception:  # noqa: BLE001 - a shape whose faces cannot be integrated keeps the plain read
        return float(shape.Volume)
