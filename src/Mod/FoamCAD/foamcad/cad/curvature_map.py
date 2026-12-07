# SPDX-License-Identifier: LGPL-2.1-or-later
"""Curvature maps, combs and grid statistics (SM-32). Read-only.

Three views of the same principal curvatures:

* **map**: a value per tessellation vertex (Gaussian, mean, or the larger or
  smaller principal curvature), coloured on a blue-green-red scale. The GUI
  (`Gui/curvature_map.py`) paints it over Part's own triangles;
* **comb**: teeth along an edge, each the edge's curvature at that point times
  a scale, drawn away from the centre of curvature. A G2 break shows as a
  step in the comb envelope, a G1 break as a gap in direction;
* **grid**: per-face extremes on an n x n parameter grid, for
  ``CAD.CURVATURE``.

Sign convention: a surface curving away from its outward side (the outside of
a sphere or a cylinder) is positive. OCC reports curvature against the
surface normal, which a reversed face flips; `principal` corrects for both, so
Gaussian, mean, max and min mean the same on every face.

Nothing here writes; every function takes shapes and returns plain values.
"""

from __future__ import annotations

import math

QUANTITIES = ("mean", "gaussian", "max", "min")
DEFAULTS = {"quantity": "mean", "range": None, "combs": False, "comb_samples": 40, "comb_scale": None}
COMB_SAMPLES_RANGE = (2, 500)
GRID_SAMPLES_RANGE = (1, 50)
#: Auto comb scale: the longest tooth is this share of the combed edges' extent.
COMB_SHARE = 0.15
#: Auto map range: these percentiles of the values, so one spike does not wash
#: the rest of the map out.
RANGE_PERCENTILES = (2.0, 98.0)
#: Colour of a vertex with no curvature (a singular point such as a pole).
NO_VALUE = (0.5, 0.5, 0.5)


def options(values=None) -> dict:
    """The validated options, defaults filled in; ValueError names the bad one."""
    values = dict(values or {})
    unknown = sorted(set(values) - set(DEFAULTS))
    if unknown:
        raise ValueError(f"unknown curvature option(s) {unknown}; use {sorted(DEFAULTS)}")
    result = {**DEFAULTS, **values}
    if result["quantity"] not in QUANTITIES:
        raise ValueError(f"curvature quantity must be one of {list(QUANTITIES)}")
    span = result["range"]
    if span is not None:
        if (not isinstance(span, (list, tuple)) or len(span) != 2
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                       for v in span) or not span[0] < span[1]):
            raise ValueError("curvature range must be [low, high] in 1/mm with low < high, or null for auto")
        result["range"] = [float(span[0]), float(span[1])]
    if not isinstance(result["combs"], bool):
        raise ValueError("curvature combs must be true or false")
    samples = result["comb_samples"]
    if isinstance(samples, bool) or not isinstance(samples, int) or not (
            COMB_SAMPLES_RANGE[0] <= samples <= COMB_SAMPLES_RANGE[1]):
        raise ValueError("curvature comb_samples must be a whole number %d..%d" % COMB_SAMPLES_RANGE)
    scale = result["comb_scale"]
    if scale is not None:
        if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not (
                math.isfinite(scale) and scale > 0):
            raise ValueError("curvature comb_scale must be a positive length per 1/mm, or null for auto")
        result["comb_scale"] = float(scale)
    return result


def principal(face, u: float, v: float):
    """(k1, k2) at (u, v), positive where the face curves away from its outside; None at a singularity."""
    try:
        k1, k2 = face.curvatureAt(u, v)
    except Exception:  # noqa: BLE001 - a pole or degenerate point has no curvature
        return None
    if not (math.isfinite(k1) and math.isfinite(k2)):
        return None
    sign = -1.0 if face.Orientation != "Reversed" else 1.0
    return sign * k1, sign * k2


def quantity(curvatures, name: str):
    if curvatures is None:
        return None
    k1, k2 = curvatures
    if name == "gaussian":
        return k1 * k2
    if name == "mean":
        return (k1 + k2) / 2.0
    return max(k1, k2) if name == "max" else min(k1, k2)


def vertex_values(shape, face_points, name: str) -> dict:
    """{face index (1-based): [value or None per point]} for points on those faces.

    *face_points* maps a face index to points on it (anything with x, y, z, in
    the shape's coordinates). Each point is projected to its face's surface.
    """
    return {index: [quantity(k, name) for k in row] for index, row in vertex_principal(shape, face_points).items()}


def vertex_principal(shape, face_points) -> dict:
    """{face index (1-based): [(k1, k2) or None per point]}: `principal` at each point of its face.

    A point is [x, y, z], or [x, y, z, u, v] with the face parameters it was tessellated at (the view mesh's own
    triangulation nodes, BUG-2655). Those are used as they are when the face evaluates there to the point (within
    `UV_TOLERANCE`), with no projection; any other point is projected to the face's surface (~1 ms a point on a
    BSpline face: ~1 min for the pavilion's view mesh). Each face is evaluated on its surface (`_OnSurface`), not
    through Part's per-call face adaptor. Runs in a worker as ``CAD.CURVATURE`` with ``vertices`` (BUG-2653);
    `quantity` then gives any of the four maps from the values.
    """
    import FoamApp  # noqa: PLC0415

    values = {}
    faces = shape.Faces
    for index, points in face_points.items():
        face = _OnSurface.of(faces[index - 1])
        surface = face.Surface
        row = []
        for p in points:
            uv = _node_parameters(face, p)
            if uv is None:
                try:
                    uv = surface.parameter(FoamApp.Vector(p[0], p[1], p[2]))
                except Exception:  # noqa: BLE001 - no projection: leave the vertex uncoloured
                    row.append(None)
                    continue
            row.append(_principal_near(face, uv[0], uv[1]))
        values[index] = row
    return values


class _OnSurface:
    """A face's `valueAt` / `curvatureAt` evaluated on its (located) surface, read once (BUG-2655).

    Part's Face.valueAt and Face.curvatureAt build a BRepAdaptor_Surface on every call, which bounds the face's
    trimmed parameter range each time: ~0.16 ms a call on the pavilion's holed BSpline faces, 17 s of the 18 s its
    view mesh took. The surface gives the same values (the adaptor evaluates that surface); the orientation and
    the parameter range (read only at a singular point) are the face's.
    """

    def __init__(self, face, surface):
        self._face, self.Surface, self.Orientation = face, surface, face.Orientation

    @classmethod
    def of(cls, face):
        """The face on its surface, or the face itself when its surface cannot evaluate curvature."""
        surface = face.Surface
        if not (callable(getattr(surface, "value", None)) and callable(getattr(surface, "curvature", None))):
            return face
        return cls(face, surface)

    @property
    def ParameterRange(self):  # noqa: N802 - FoamCAD API
        return self._face.ParameterRange

    def valueAt(self, u, v):  # noqa: N802 - FoamCAD API
        return self.Surface.value(u, v)

    def curvatureAt(self, u, v):  # noqa: N802 - FoamCAD API
        """(min, max) principal curvature, as Face.curvatureAt; raises where it is undefined."""
        return self.Surface.curvature(u, v, "Min"), self.Surface.curvature(u, v, "Max")


#: A point's given (u, v) is used when the face evaluates there within this share of the point's coordinate
#: size: the view mesh's points are 32-bit floats (about 6e-8 relative), so a node's own parameters always pass
#: and a parameter of another point (a different triangulation) never does.
UV_TOLERANCE = 1e-5


def _node_parameters(face, p):
    """(u, v) given with the point when the face evaluates there to the point, else None."""
    if len(p) < 5 or p[3] is None or p[4] is None:
        return None
    try:
        at = face.valueAt(p[3], p[4])
    except Exception:  # noqa: BLE001 - outside the surface: project instead
        return None
    size = abs(p[0]) + abs(p[1]) + abs(p[2])
    if abs(at.x - p[0]) + abs(at.y - p[1]) + abs(at.z - p[2]) > UV_TOLERANCE * size + 1e-9:
        return None
    return p[3], p[4]


#: Share of the parameter span a singular vertex is moved towards the face's
#: parameter middle before its curvature is read again.
NUDGE = 1e-6


def _principal_near(face, u: float, v: float):
    """`principal` at (u, v); at a parametric singularity (a sphere's pole), just inside it.

    OCC gives no curvature where the parametrisation degenerates although the
    surface is smooth there; curvature is continuous, so the value a hair
    away is the value at the vertex.
    """
    k = principal(face, u, v)
    if k is not None:
        return k
    u0, u1, v0, v1 = face.ParameterRange
    if not all(math.isfinite(x) for x in (u0, u1, v0, v1)):
        return None
    mid_u, mid_v = (u0 + u1) / 2.0, (v0 + v1) / 2.0
    return principal(face, u + (mid_u - u) * NUDGE, v + (mid_v - v) * NUDGE)


def _percentile(sorted_values, share):
    if not sorted_values:
        return 0.0
    at = (len(sorted_values) - 1) * share / 100.0
    low = int(math.floor(at))
    high = min(low + 1, len(sorted_values) - 1)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (at - low)


def auto_range(values) -> list[float]:
    """[low, high] spanning the bulk of *values* (Nones ignored); never empty."""
    known = sorted(v for v in values if v is not None)
    if not known:
        return [-1e-3, 1e-3]
    low, high = (_percentile(known, p) for p in RANGE_PERCENTILES)
    if high - low < 1e-9 + 1e-3 * max(abs(low), abs(high)):
        # Constant curvature (a plane, a sphere): centre it on the scale.
        half = max(abs(high) * 0.1, 1e-6)
        mid = (low + high) / 2.0
        low, high = mid - half, mid + half
    return [low, high]


def colour(value, low: float, high: float):
    """RGB in 0..1: blue at *low*, green in the middle, red at *high*; grey for None."""
    if value is None:
        return NO_VALUE
    t = min(1.0, max(0.0, (value - low) / (high - low)))
    # Blue -> cyan -> green -> yellow -> red, in four equal steps.
    stops = ((0.0, 0.0, 1.0), (0.0, 1.0, 1.0), (0.0, 1.0, 0.0), (1.0, 1.0, 0.0), (1.0, 0.0, 0.0))
    at = t * 4.0
    i = min(int(at), 3)
    f = at - i
    a, b = stops[i], stops[i + 1]
    return tuple(x + (y - x) * f for x, y in zip(a, b))


def grid(face, samples: int) -> dict:
    """Curvature extremes of *face* on an n x n grid of parameter cell centres (inside the trim)."""
    u0, u1, v0, v1 = face.ParameterRange
    count = 0
    extremes = {name: [None, None] for name in QUANTITIES}
    tightest, where = 0.0, None
    for i in range(samples):
        u = u0 + (u1 - u0) * (i + 0.5) / samples
        for j in range(samples):
            v = v0 + (v1 - v0) * (j + 0.5) / samples
            if not face.isPartOfDomain(u, v):
                continue
            k = principal(face, u, v)
            if k is None:
                continue
            count += 1
            for name in QUANTITIES:
                value = quantity(k, name)
                low, high = extremes[name]
                extremes[name] = [value if low is None else min(low, value),
                                  value if high is None else max(high, value)]
            worst = max(abs(k[0]), abs(k[1]))
            if where is None or worst > tightest:
                tightest, where = worst, face.valueAt(u, v)
    return {
        "samples_per_side": samples,
        "samples": count,
        "ranges_per_mm": {name: [round(x, 12) for x in pair] if pair[0] is not None else None
                          for name, pair in extremes.items()},
        "min_radius_mm": round(1.0 / tightest, 9) if tightest > 1e-12 else None,
        "at": [round(where.x, 6), round(where.y, 6), round(where.z, 6)] if where is not None else None,
    }


def edge_teeth(edge, samples: int):
    """[(point, curvature 1/mm, unit direction away from the centre)] along *edge*."""
    first, last = edge.ParameterRange
    teeth = []
    for i in range(samples):
        t = first + (last - first) * i / (samples - 1)
        point = edge.valueAt(t)
        try:
            k = edge.curvatureAt(t)
            towards = edge.normalAt(t)  # towards the centre of curvature
        except Exception:  # noqa: BLE001 - a straight piece has no normal: a zero tooth
            k, towards = 0.0, None
        if towards is None or not math.isfinite(k) or k < 1e-12:
            teeth.append((point, 0.0, None))
            continue
        away = towards * -1.0
        teeth.append((point, k, away))
    return teeth


def combs(edges, samples: int, scale=None) -> dict:
    """Comb teeth for *edges*: {"scale", "edges": [[(point, tip)]], "max_curvature"}.

    One scale for every edge, so their combs compare. Auto scale makes the
    longest tooth `COMB_SHARE` of the edges' bounding-box diagonal.
    """
    rows = [edge_teeth(edge, samples) for edge in edges]
    peak = max((k for row in rows for _p, k, _d in row), default=0.0)
    if scale is None:
        extent = 0.0
        if edges:
            box = edges[0].BoundBox
            for edge in edges[1:]:
                box.add(edge.BoundBox)
            extent = box.DiagonalLength
        scale = COMB_SHARE * extent / peak if peak > 0 else 1.0
    drawn = []
    for row in rows:
        drawn.append([(p, p if d is None else p + d * (k * scale)) for p, k, d in row])
    return {"scale": scale, "edges": drawn, "max_curvature": peak}

def teeth(edges, samples: int) -> dict:
    """`edge_teeth` of *edges* as plain data a worker can send (BUG-2656): {"edges": [[[x, y, z, k] or
    [x, y, z, k, ax, ay, az] per tooth] per edge], "box": [xmin, ymin, zmin, xmax, ymax, zmax] of the edges or None}.

    A tooth with no direction (a straight piece) has only its point and a zero curvature. `comb_lines` turns the
    rows of one or more objects into drawable teeth with one scale.
    """
    rows = []
    for edge in edges:
        row = []
        for point, k, away in edge_teeth(edge, samples):
            row.append([point.x, point.y, point.z, k] if away is None
                       else [point.x, point.y, point.z, k, away.x, away.y, away.z])
        rows.append(row)
    box = None
    if edges:
        bound = edges[0].BoundBox
        for edge in edges[1:]:
            bound.add(edge.BoundBox)
        box = [bound.XMin, bound.YMin, bound.ZMin, bound.XMax, bound.YMax, bound.ZMax]
    return {"edges": rows, "box": box}


def comb_lines(rows, extent: float, scale=None) -> dict:
    """`combs` from `teeth` rows: {"scale", "edges": [[((x, y, z), tip)]], "max_curvature"}.

    *extent* is the combed edges' bounding-box diagonal (the auto scale makes the longest tooth `COMB_SHARE` of
    it). Plain arithmetic: the GUI draws from kept rows without touching the shapes.
    """
    peak = max((tooth[3] for row in rows for tooth in row), default=0.0)
    if scale is None:
        scale = COMB_SHARE * extent / peak if peak > 0 else 1.0
    drawn = []
    for row in rows:
        pairs = []
        for tooth in row:
            base = (tooth[0], tooth[1], tooth[2])
            if len(tooth) < 7:
                pairs.append((base, base))
                continue
            length = tooth[3] * scale
            pairs.append((base, (base[0] + tooth[4] * length, base[1] + tooth[5] * length,
                                 base[2] + tooth[6] * length)))
        drawn.append(pairs)
    return {"scale": scale, "edges": drawn, "max_curvature": peak}
