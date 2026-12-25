# SPDX-License-Identifier: LGPL-2.1-or-later
"""The ``setup`` block of the FoamMesh hand-off (spec 9.3; F15-F23, F26): what the shape is, measured.

FoamCAD gives CAD information and nothing else (spec section 9). Every value here is a measurement of the model
(positions, axes, sizes, areas, volumes, counts) or a size the person set in FoamCAD (a size hint, a curvature point
count, a refinement volume they drew). Never written: a speed, a direction of rotation, a motion model, a gravity
vector, a pressure, a velocity, a temperature, a loss coefficient or any other solver value; `forbidden_keys` finds
one and the writer refuses to write it (Test/test_fmh_b_measure.py pins the rule).

Everything is measured in model units (mm) and converted at the end: `in_units(block, scale)` scales every value by
its dimension (`DIMENSIONS`), so the same block is given in mm to the CFD-data panel and in metres to the file.

The pure functions (no kernel) are at the top and are tested in plain CPython; `measure_setup` reads the document.
"""

from __future__ import annotations

import dataclasses
import math
import re
from types import SimpleNamespace
from typing import Any, Iterable, Sequence

from ..cad.inside import contains
from ..cad.partdesign import world_shape

SETUP_VERSION = 1

Vec = Sequence[float]

# --------------------------------------------------------------------------- units

#: Key -> power of length. Keys not listed are dimensionless (directions, counts, ratios, names, ids).
#: ``mass`` and ``inertia`` are converted from g / g*mm^2 (mm and kg/m3 make g) to kg / kg*m2 by `in_units`.
DIMENSIONS: dict[str, int] = {
    # lengths
    "centre": 1, "origin": 1, "insidePoint": 1, "min": 1, "max": 1, "position": 1, "point": 1,
    "planePoint": 1, "extentAlongFlow": 1, "tipRadius": 1, "hubRadius": 1, "diameter": 1, "zoneRadius": 1,
    "zoneHeight": 1, "perimeter": 1, "hydraulicDiameter": 1, "thickness": 1, "sizeHint": 1,
    "minCurvatureRadius": 1, "minFeatureSize": 1, "tessellationDeviation": 1, "width": 1, "tolerance": 1,
    "radius": 1, "height": 1, "rotationCentre": 1, "separationVector": 1, "maxDeviation": 1,
    "matchTolerance": 1, "radiusA": 1, "radiusB": 1, "deviation": 1, "base": 1,
    # areas
    "area": 2, "projectedArea": 2, "areaA": 2, "areaB": 2, "crossSection": 2,
    # volumes
    "volume": 3,
}

#: Keys whose values are masses or inertias (handled apart from lengths).
_MASS_KEYS = {"mass": 0, "inertia": 2}


def in_units(value: Any, scale: float, key: str | None = None) -> Any:
    """*value* (measured in mm) with every number scaled by its key's dimension.

    ``scale`` is the factor from mm to the target unit (0.001 for metres). Lists and dicts are walked; a number
    is scaled by ``scale ** DIMENSIONS[key]`` of the nearest key above it. Masses (g) and inertias (g mm2) go to kg
    and kg m2 when ``scale`` is 0.001, and stay in g / g mm2 otherwise.
    """
    if isinstance(value, dict):
        return {k: in_units(v, scale, k) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [in_units(v, scale, key) for v in value]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    if key in _MASS_KEYS:
        if scale == 1.0:
            return float(value)
        return float(value) * 1e-3 * (scale ** _MASS_KEYS[key])
    power = DIMENSIONS.get(key or "", 0)
    if power == 0:
        return value
    return float(value) * (scale ** power)


# --------------------------------------------------------------------------- the never-written rule

#: Words that name a solver value or a motion. A key containing one is never written (spec 9, 9.3 field rules).
_FORBIDDEN = re.compile(
    r"speed|rpm|omega|angularvelocity|rotationdirection|rotationsense|directionofrotation|spin|"
    r"gravity|pressure|velocity|temperature|loss|coefficient|fancurve|motion|mrf|slidingmesh|"
    r"boundarycondition|solver|openfoam|su2|flowrate|massflow|turbulence|viscosity",
    re.IGNORECASE,
)


def forbidden_keys(payload: Any, path: str = "$") -> list[str]:
    """JSON paths of every key in *payload* that names a speed, a rotation direction, gravity or a BC value."""
    found: list[str] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            here = f"{path}.{key}"
            if _FORBIDDEN.search(str(key).replace("_", "")):
                found.append(here)
            found.extend(forbidden_keys(value, here))
    elif isinstance(payload, (list, tuple)):
        for index, value in enumerate(payload):
            found.extend(forbidden_keys(value, f"{path}[{index}]"))
    return found


# --------------------------------------------------------------------------- vector helpers

def _sub(a: Vec, b: Vec) -> list[float]:
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]


def _dot(a: Vec, b: Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec, b: Vec) -> list[float]:
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _norm(a: Vec) -> float:
    return math.sqrt(_dot(a, a))


def unit(a: Vec) -> list[float] | None:
    length = _norm(a)
    if length <= 1e-300:
        return None
    return [a[0] / length, a[1] / length, a[2] / length]


def basis(axis: Vec) -> tuple[list[float], list[float]]:
    """Two unit vectors perpendicular to *axis* and to each other (right-handed with it)."""
    a = unit(axis) or [0.0, 0.0, 1.0]
    helper = [1.0, 0.0, 0.0] if abs(a[0]) < 0.9 else [0.0, 1.0, 0.0]
    u = unit(_cross(a, helper)) or [0.0, 1.0, 0.0]
    v = _cross(a, u)
    return u, v


def orient_axis(axis: Vec, flow_axis: Vec | None = None) -> list[float]:
    """The axis sign rule (spec F16): along the flow (inlet to outlet) when there is one, else along the
    axis's largest positive component. A rule, not a guess; it says nothing about the direction of rotation."""
    a = unit(axis) or [0.0, 0.0, 1.0]
    if flow_axis is not None:
        f = unit(flow_axis)
        if f is not None and abs(_dot(a, f)) > 1e-9:
            return a if _dot(a, f) > 0 else [-a[0], -a[1], -a[2]]
    biggest = max(range(3), key=lambda i: (abs(a[i]), -i))
    return a if a[biggest] > 0 else [-a[0], -a[1], -a[2]]


def project_on_axis(point: Vec, origin: Vec, axis: Vec) -> list[float]:
    """*point* moved along the plane normal to *axis* onto the axis line through *origin*."""
    a = unit(axis) or [0.0, 0.0, 1.0]
    t = _dot(_sub(point, origin), a)
    return [origin[0] + a[0] * t, origin[1] + a[1] * t, origin[2] + a[2] * t]


def cylindrical(point: Vec, origin: Vec, axis: Vec) -> tuple[float, float, float]:
    """``(r, theta, z)`` of *point* about the axis through *origin* (theta in radians, right-handed about axis)."""
    u, v = basis(axis)
    a = unit(axis) or [0.0, 0.0, 1.0]
    d = _sub(point, origin)
    x, y, z = _dot(d, u), _dot(d, v), _dot(d, a)
    return math.hypot(x, y), math.atan2(y, x), z


# --------------------------------------------------------------------------- measurements (pure)

def polygon_area(points: Sequence[tuple[float, float]]) -> float:
    total = 0.0
    for i in range(len(points)):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % len(points)]
        total += x1 * y2 - x2 * y1
    return abs(total) * 0.5


def convex_hull(points: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts

    def turn(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list = []
    for p in pts:
        while len(lower) >= 2 and turn(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list = []
    for p in reversed(pts):
        while len(upper) >= 2 and turn(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def projected_area(triangles: Iterable[Sequence[Vec]], axis: Vec, cells: int = 512) -> float:
    """Area of the union of *triangles* projected on the plane normal to *axis* (Q14's reference area).

    The projection is rasterised on a ``cells`` x ``cells`` grid over its bounds: a cell counts when its centre is
    inside any projected triangle. The error is about one cell along the outline (perimeter x cell size).
    """
    u, v = basis(axis)
    flat = []
    for tri in triangles:
        flat.append([(_dot(p, u), _dot(p, v)) for p in tri])
    if not flat:
        return 0.0
    xs = [p[0] for t in flat for p in t]
    ys = [p[1] for t in flat for p in t]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    size = max(x1 - x0, y1 - y0)
    if size <= 0.0:
        return 0.0
    step = size / cells
    nx = max(1, int(math.ceil((x1 - x0) / step)))
    ny = max(1, int(math.ceil((y1 - y0) / step)))
    grid = bytearray(nx * ny)
    for (ax, ay), (bx, by), (cx, cy) in flat:
        det = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(det) <= 1e-300:
            continue  # edge-on to the projection: no area
        i0 = max(0, int((min(ax, bx, cx) - x0) / step))
        i1 = min(nx - 1, int((max(ax, bx, cx) - x0) / step))
        j0 = max(0, int((min(ay, by, cy) - y0) / step))
        j1 = min(ny - 1, int((max(ay, by, cy) - y0) / step))
        for j in range(j0, j1 + 1):
            py = y0 + (j + 0.5) * step
            row = j * nx
            for i in range(i0, i1 + 1):
                if grid[row + i]:
                    continue
                px = x0 + (i + 0.5) * step
                l1 = ((by - cy) * (px - cx) + (cx - bx) * (py - cy)) / det
                l2 = ((cy - ay) * (px - cx) + (ax - cx) * (py - cy)) / det
                if l1 >= 0.0 and l2 >= 0.0 and l1 + l2 <= 1.0:
                    grid[row + i] = 1
    return sum(grid) * step * step


def blade_count(features: Sequence[tuple[Vec, float]], origin: Vec, axis: Vec, *, tolerance: float,
                max_count: int = 64) -> int:
    """The largest n for which turning the rotor by 360/n about the axis maps its faces onto themselves (F16).

    *features* are ``(centroid, area)`` of the rotor's wall faces. A face on the axis maps onto itself. Faces are
    grouped by radius, height and area (within *tolerance* and 1 %); every group's angles must repeat every
    360/n degrees. Returns 1 when no n >= 2 works, and 0 when every face lies on the axis (a plain cylinder or
    disc: no blades, FC-4).
    """
    if not features:
        return 0
    polar = []
    for centroid, area in features:
        r, theta, z = cylindrical(centroid, origin, axis)
        polar.append((r, theta, z, float(area)))
    groups: list[list[tuple[float, float, float, float]]] = []
    for item in sorted(polar, key=lambda p: (round(p[0] / max(tolerance, 1e-12)), round(p[2] / max(tolerance, 1e-12)))):
        for group in groups:
            r, _t, z, area = group[0]
            if (abs(item[0] - r) <= tolerance and abs(item[2] - z) <= tolerance
                    and abs(item[3] - area) <= 0.01 * max(area, item[3])):
                group.append(item)
                break
        else:
            groups.append([item])
    sizes = [len(g) for g in groups if g[0][0] > tolerance]
    if not sizes:
        return 0
    limit = min(max_count, min(sizes))
    for n in range(limit, 1, -1):
        if all(len(g) % n == 0 or g[0][0] <= tolerance for g in groups) and _invariant(groups, n, tolerance):
            return n
    return 1


def _invariant(groups, n: int, tolerance: float) -> bool:
    turn = 2.0 * math.pi / n
    for group in groups:
        r = group[0][0]
        if r <= tolerance:
            continue
        angle_tol = tolerance / r
        angles = [g[1] for g in group]
        for theta in angles:
            target = theta + turn
            if not any(abs(math.remainder(target - other, 2.0 * math.pi)) <= angle_tol for other in angles):
                return False
    return True


def blade_hand(samples: Sequence[Sequence[Vec]], origin: Vec, axis: Vec) -> str | None:
    """The hand of the blades' twist about the axis: ``"right"`` or ``"left"``, None when there is none (F16).

    *samples* holds, per blade face, points on it. Along each face the angle about the axis is fitted against the
    axial position; a right-hand twist turns positively (right-hand rule about the axis) as the axial position
    grows, as a right-hand screw thread does. The slopes are weighted by the axial span of their face. This is a
    property of the shape only: it says nothing about which way the part turns.
    """
    total = 0.0
    for points in samples:
        if len(points) < 3:
            continue
        polar = [cylindrical(p, origin, axis) for p in points]
        thetas = _unwrap([p[1] for p in polar])
        zs = [p[2] for p in polar]
        mz, mt = sum(zs) / len(zs), sum(thetas) / len(thetas)
        szz = sum((z - mz) ** 2 for z in zs)
        if szz <= 1e-24:
            continue
        slope = sum((z - mz) * (t - mt) for z, t in zip(zs, thetas)) / szz
        span = max(zs) - min(zs)
        mean_r = sum(p[0] for p in polar) / len(polar)
        total += slope * mean_r * span
    if abs(total) <= 1e-12:
        return None
    return "right" if total > 0 else "left"


def _unwrap(angles: list[float]) -> list[float]:
    out: list[float] = []
    for angle in angles:
        if out:
            angle = out[-1] + math.remainder(angle - out[-1], 2.0 * math.pi)
        out.append(angle)
    return out


def radii(points: Iterable[Vec], origin: Vec, axis: Vec) -> tuple[float, float] | None:
    """``(smallest, largest)`` distance of *points* from the axis line (hub and tip radius, F16)."""
    values = [cylindrical(p, origin, axis)[0] for p in points]
    if not values:
        return None
    return min(values), max(values)


def extent_along(points: Iterable[Vec], axis: Vec) -> float:
    a = unit(axis) or [1.0, 0.0, 0.0]
    values = [_dot(p, a) for p in points]
    return (max(values) - min(values)) if values else 0.0


def cross_section(bounds_min: Vec, bounds_max: Vec, axis: Vec) -> float:
    """Area of the box *bounds* projected along *axis* (the enclosure's cross-section for the blockage ratio)."""
    u, v = basis(axis)
    corners = [(x, y, z) for x in (bounds_min[0], bounds_max[0]) for y in (bounds_min[1], bounds_max[1])
               for z in (bounds_min[2], bounds_max[2])]
    return polygon_area(convex_hull((_dot(c, u), _dot(c, v)) for c in corners))


def sector_count(angle_deg: float | None) -> int | None:
    """360 / angle when that is a whole number of sectors (F21), else None."""
    if not angle_deg:
        return None
    n = 360.0 / abs(float(angle_deg))
    return int(round(n)) if abs(n - round(n)) < 1e-6 and round(n) >= 1 else None


def bbox_record(box) -> dict:
    return {"min": [box.XMin, box.YMin, box.ZMin], "max": [box.XMax, box.YMax, box.ZMax]}


# --------------------------------------------------------------------------- the kernel side

def _vec(v) -> list[float]:
    return [float(v.x), float(v.y), float(v.z)]


def _length_mm(value) -> float | None:
    """A stored length (a Quantity, a number in mm, or a FoamCAD quantity) in mm."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    try:
        from ..cad.units import Quantity, to_mm  # noqa: PLC0415

        if isinstance(value, Quantity):
            return to_mm(value)
    except ImportError:  # pragma: no cover
        pass
    try:
        return float(getattr(value, "Value", value))
    except (TypeError, ValueError):
        return None


def _faces_of(doc, regions, region, rev) -> list:
    """The kernel faces of a surface region in revision *rev* (in member order)."""
    membership = regions.memberships.get((region.sem_id, rev))
    faces = []
    for ref in getattr(membership, "members", ()) or ():
        obj = doc.getObject(ref.object_name) if doc is not None else None
        if obj is None or not str(ref.subelement).startswith("Face"):
            continue
        try:
            faces.append(world_shape(obj).getElement(ref.subelement))
        except Exception:  # noqa: BLE001 - a stale member: measured from the faces that are there
            continue
    return faces


def _solids_of(doc, regions, region, rev) -> list:
    membership = regions.memberships.get((region.sem_id, rev))
    solids = []
    for ref in getattr(membership, "members", ()) or ():
        obj = doc.getObject(ref.object_name) if doc is not None else None
        if getattr(obj, "Shape", None) is None or obj.Shape.isNull():
            continue
        shape = world_shape(obj)
        if not ref.subelement:
            solids.extend(shape.Solids)
        elif str(ref.subelement).startswith("Solid"):
            try:
                solids.append(shape.getElement(ref.subelement))
            except Exception:  # noqa: BLE001
                continue
    return solids


def _objects_of(doc, regions, region, rev) -> list:
    membership = regions.memberships.get((region.sem_id, rev))
    out = []
    for ref in getattr(membership, "members", ()) or ():
        obj = doc.getObject(ref.object_name) if doc is not None else None
        if obj is not None and obj not in out:
            out.append(obj)
    return out


#: What a volume region says about a body, in words; a role that is not here says nothing about it.
BODY_ROLES = {"fluid_volume": "fluid region", "stationary_volume": "stationary region", "enclosure": "enclosure region",
              "porous_volume": "porous region", "rotating_volume": "rotating region", "overset_volume": "overset region",
              "solid_volume": "solid region", "exclusion_volume": "excluded region"}


def one_body_per_solid(doc, regions, rev, volumes):
    """The volume regions as FoamMesh reads them: each solid belongs to one body (F-11-21).

    The named volume stays the body; a cell-zone intent (or a later volume) gives it a role only when it is a plain
    fluid, and takes the solids over when it covers only some of the body's. The regions themselves stay as they are.
    Returns ``bodies`` (regions, by export name), ``refinements`` (the refinement volumes, bodies or not),
    ``memberships`` (as `regions.memberships`, each solid in one of the bodies), ``body_id`` ({sem_id of a region that
    is no body of its own: sem_id of its body}) and ``findings`` (roles that contradict each other).
    """
    held: dict[str, list[tuple[str, str]]] = {}    # region -> its solids
    claims: dict[tuple[str, str], list] = {}       # solid -> the regions on it
    order = sorted(volumes, key=lambda r: (_role(r) not in BODY_ROLES,
                                           getattr(getattr(r, "intent", None), "value", None) == "publish_as_mesh_intent", str(r.sem_id)))
    for region in order:
        membership = regions.memberships.get((region.sem_id, rev))
        for ref in getattr(membership, "members", ()) or ():
            shape = getattr(doc.getObject(ref.object_name), "Shape", None) if doc is not None else None
            count = len(shape.Solids) if shape is not None and not shape.isNull() else 0
            subs = [ref.subelement] if ref.subelement else [f"Solid{i}" for i in range(1, count + 1)] or [""]
            for solid in ((ref.object_name, sub) for sub in subs):
                held.setdefault(str(region.sem_id), []).append(solid)
                if region not in claims.setdefault(solid, []):
                    claims[solid].append(region)

    by_id = {str(r.sem_id): r for r in volumes}
    giver: dict[tuple[str, str], Any] = {}         # solid -> the region whose role it gets
    clashes: dict[tuple[str, str], Any] = {}       # two regions -> their first common solid
    for solid, rows in claims.items():
        says = {}
        for region in rows:
            if _role(region) in BODY_ROLES:
                says.setdefault(_role(region), region)
        if len(says) > 1 and not {"solid_volume", "exclusion_volume"} & says.keys():
            says.pop("fluid_volume", None)         # a plain fluid is refined by any other fluid role
        giver[solid] = next(iter(says.values()), rows[0])
        if len(says) > 1:
            first, second = list(says.values())[:2]
            giver[solid] = rows[0]
            clashes.setdefault((str(first.sem_id), str(second.sem_id)), rows[0])

    owned: dict[str, list[tuple[str, str]]] = {}
    roles: dict[str, Any] = {}
    for region in order:
        rid = str(region.sem_id)
        mine = [s for s in held.get(rid, ()) if claims[s][0] is region]
        givers = {str(giver[s].sem_id) for s in mine}
        if len(givers) > 1:                        # an intent on some of its solids only: they are a body of their own
            for solid in mine:
                other = giver[solid]
                if other is not region and _role(other) != _role(region):
                    owned.setdefault(str(other.sem_id), []).append(solid)
                    roles[str(other.sem_id)] = other
            mine = [s for s in mine if giver[s] is region or _role(giver[s]) == _role(region)]
        elif givers:
            roles[rid] = by_id[givers.pop()]
        if mine or rid not in held:
            owned.setdefault(rid, []).extend(mine)

    bodies, memberships, body_id = [], dict(getattr(regions, "memberships", {})), {}
    for region in sorted(volumes, key=lambda r: r.export_name):
        rid = str(region.sem_id)
        if rid not in owned:
            body_id[rid] = next(b for b, solids in owned.items() if held[rid][0] in solids)
            continue
        source = roles.get(rid, region)
        if source is not region and _role(source) != _role(region):
            region = dataclasses.replace(region, role=source.role, origin=source.origin or region.origin,
                                         axis=source.axis or region.axis, cad=source.cad or region.cad)
        bodies.append(region)
        if set(owned[rid]) != set(held.get(rid, ())):
            refs = regions.memberships[(region.sem_id, rev)].members
            whole = {ref.object_name: ref for ref in refs if not ref.subelement}
            members = []
            for name, sub in owned[rid]:
                every = [s for s in claims if s[0] == name]
                ref = whole.get(name) if all(s in owned[rid] for s in every) else None
                ref = ref or SimpleNamespace(object_name=name, subelement=sub)
                if ref not in members:
                    members.append(ref)
            memberships[(region.sem_id, rev)] = SimpleNamespace(members=members)
    findings = []
    for (a, b), body in sorted(clashes.items()):
        first, second = by_id[a], by_id[b]
        findings.append(_finding(
            "BODY_ROLES_CONFLICT", "blocking",
            f"{shown_name(body)!r} has contradicting roles: {shown_name(first)!r} says {BODY_ROLES[_role(first)]}, "
            f"{shown_name(second)!r} says {BODY_ROLES[_role(second)]}; keep one of them", [first, second]))
    for rid, body in body_id.items():
        if _role(by_id[rid]) != "refinement_volume":   # that one goes over as a refinement volume
            findings.append(_finding(
                "BODY_NAMED_TWICE", "warning",
                f"{shown_name(by_id[rid])!r} names the same solid as {shown_name(by_id[body])!r}: it is handed over once, "
                f"as {shown_name(by_id[body])!r}", [by_id[rid], by_id[body]]))
    return SimpleNamespace(bodies=bodies, memberships=memberships, body_id=body_id, findings=findings,
                           refinements=[r for r in volumes if _role(r) == "refinement_volume"])


def shown_name(region) -> str:
    """The name the Regions panel shows."""
    return getattr(region, "display_name", "") or region.export_name


def _face_normal(face) -> list[float] | None:
    try:
        u0, u1, v0, v1 = face.ParameterRange
        return _vec(face.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1)))
    except Exception:  # noqa: BLE001 - a face without a normal at its centre
        return None


def surface_geometry(faces, *, opening: bool = False) -> dict:
    """F18: area, centre, mean outward normal, bounding box, planar, and the axis and radius of a round surface;
    for an opening also its perimeter and hydraulic diameter."""
    area = sum(float(f.Area) for f in faces)
    if not faces or area <= 0.0:
        return {"area": area}
    centre = [0.0, 0.0, 0.0]
    normal = [0.0, 0.0, 0.0]
    for face in faces:
        weight = float(face.Area)
        c = _vec(face.CenterOfMass)
        n = _face_normal(face) or [0.0, 0.0, 0.0]
        for i in range(3):
            centre[i] += c[i] * weight / area
            normal[i] += n[i] * weight
    xs = [f.BoundBox for f in faces]
    box = {"min": [min(b.XMin for b in xs), min(b.YMin for b in xs), min(b.ZMin for b in xs)],
           "max": [max(b.XMax for b in xs), max(b.YMax for b in xs), max(b.ZMax for b in xs)]}
    kinds = {type(getattr(f, "Surface", None)).__name__ for f in faces}
    n_unit = unit(normal)
    planar = kinds == {"Plane"} and all(
        (lambda n: n is not None and n_unit is not None and abs(_dot(n, n_unit)) > 1.0 - 1e-9)(_face_normal(f))
        for f in faces)
    out: dict[str, Any] = {"area": area, "centre": centre, "normal": n_unit, "planar": planar, "boundingBox": box}
    if len(kinds) == 1 and kinds & {"Cylinder", "Cone"}:
        surface = faces[0].Surface
        axis = _vec(surface.Axis)
        if all(abs(abs(_dot(unit(_vec(f.Surface.Axis)) or axis, unit(axis) or axis)) - 1.0) < 1e-9 for f in faces):
            out["surfaceType"] = "cylinder" if "Cylinder" in kinds else "cone"
            out["axis"] = unit(axis)
            radius = getattr(surface, "Radius", None)
            if radius is not None:
                out["radius"] = float(radius)
    if opening:
        perimeter = boundary_length(faces)
        out["perimeter"] = perimeter
        out["hydraulicDiameter"] = 4.0 * area / perimeter if perimeter > 0.0 else None
    return out


def boundary_length(faces) -> float:
    """Length of the edges used by one face of *faces* only (the outline of a face set)."""
    seen: dict[int, list] = {}
    for face in faces:
        for edge in face.Edges:
            bucket = seen.setdefault(edge.hashCode(), [])
            for entry in bucket:
                if entry[0].isSame(edge):
                    entry[1] += 1
                    break
            else:
                bucket.append([edge, 1])
    return sum(float(e.Length) for bucket in seen.values() for e, count in bucket if count == 1)


def min_curvature_radius(faces, samples: int = 5) -> float | None:
    """F26: the smallest principal curvature radius over a grid of points on *faces* (None for flat faces)."""
    best = None
    for face in faces:
        if type(getattr(face, "Surface", None)).__name__ == "Plane":
            continue
        try:
            u0, u1, v0, v1 = face.ParameterRange
        except Exception:  # noqa: BLE001
            continue
        for i in range(samples):
            for j in range(samples):
                u = u0 + (u1 - u0) * (i + 0.5) / samples
                v = v0 + (v1 - v0) * (j + 0.5) / samples
                try:
                    k = max(abs(float(c)) for c in face.curvatureAt(u, v))
                except Exception:  # noqa: BLE001 - a singular point
                    continue
                if k > 1e-12:
                    radius = 1.0 / k
                    best = radius if best is None else min(best, radius)
    return best


def min_feature_size(faces) -> float | None:
    """F26: the shortest edge of *faces* (the smallest feature a mesh must keep)."""
    lengths = [float(e.Length) for f in faces for e in f.Edges if float(e.Length) > 0.0]
    return min(lengths) if lengths else None


def _role(region) -> str:
    role = getattr(region, "role", None)
    return str(getattr(role, "value", role) or "unclassified")


def _zone_record(objects) -> dict | None:
    """The zone cylinder a rotating split was made with (``FoamCADZoneSplit``), in mm."""
    import json  # noqa: PLC0415

    for obj in objects:
        text = getattr(obj, "FoamCADZoneSplit", "") or ""
        if not text:
            continue
        try:
            record = json.loads(text)
            from ..agent.codec import decode  # noqa: PLC0415

            recorded = decode(record.get("params") or {})  # the split's own params, not this op's
        except Exception:  # noqa: BLE001 - an unreadable record: measured from the faces instead
            continue
        if str(recorded.get("zone", "cylinder")).lower() != "cylinder":
            continue
        radius, height = _length_mm(recorded.get("radius")), _length_mm(recorded.get("height"))
        base = [_length_mm(v) or 0.0 for v in (recorded.get("base") or ())] or [0.0, 0.0, 0.0]
        axis = [float(v) for v in (recorded.get("axis") or (0.0, 0.0, 1.0))]
        return {"radius": radius, "height": height, "base": base, "axis": unit(axis) or [0.0, 0.0, 1.0]}
    return None


def inside_point(shape, tolerance: float) -> list[float] | None:
    """A point inside *shape* at least *tolerance* from its boundary, proven with a point-in-solid test (F4)."""
    import FoamApp  # noqa: PLC0415

    try:
        candidates = [shape.CenterOfMass]
    except Exception:  # noqa: BLE001
        candidates = []
    box = shape.BoundBox
    for n in (3, 5, 9):
        for i in range(n):
            for j in range(n):
                for k in range(n):
                    candidates.append(FoamApp.Vector(box.XMin + box.XLength * (i + 0.5) / n,
                                                     box.YMin + box.YLength * (j + 0.5) / n,
                                                     box.ZMin + box.ZLength * (k + 0.5) / n))
        best, depth = None, 0.0
        for point in candidates:
            try:
                if not contains(shape, point, tolerance, False):
                    continue
                d = _depth(shape, point)
            except Exception:  # noqa: BLE001
                continue
            if d > depth:
                best, depth = point, d
        if best is not None and depth > tolerance:
            return _vec(best)
        candidates = []
        if n == 5:
            candidates = _under_faces(shape)
    return None


def _under_faces(shape) -> list:
    """Points at several depths under the largest faces: a thin body (a window frame) lies between the grid points."""
    points, size = [], shape.BoundBox.DiagonalLength
    for face in sorted(shape.Faces, key=lambda f: -f.Area)[:8]:
        corners, triangles = face.tessellate(size / 100.0)
        a, b, c = max(([corners[i] for i in t] for t in triangles),
                      key=lambda t: (t[1] - t[0]).cross(t[2] - t[0]).Length)
        normal = (b - a).cross(c - a)
        if normal.Length > 0.0:
            normal.normalize()
            points += [(a + b + c) / 3.0 + normal * (sign * size / 2.0 ** k) for k in range(3, 11) for sign in (-1, 1)]
    return points


def _depth(shape, point) -> float:
    import Part  # noqa: PLC0415

    vertex = Part.Vertex(point)
    return min(float(shell.distToShape(vertex)[0]) for shell in shape.Shells) if shape.Shells else 0.0


def _datum_record(obj) -> dict | None:
    """F22: a datum point, axis, plane or frame with its name, position and directions (global frame)."""
    import hashlib  # noqa: PLC0415

    import FoamApp  # noqa: PLC0415

    type_id = str(getattr(obj, "TypeId", ""))
    try:
        placement = obj.getGlobalPlacement()
    except Exception:  # noqa: BLE001
        placement = getattr(obj, "Placement", None)
    if placement is None:
        return None
    base = _vec(placement.Base)
    rot = placement.Rotation
    z = _vec(rot.multVec(FoamApp.Vector(0, 0, 1)))
    record: dict[str, Any] = {"id": "datum_" + hashlib.sha1(obj.Name.encode("utf-8")).hexdigest()[:12],
                              "name": str(getattr(obj, "Label", obj.Name))}
    lowered = type_id.lower()
    if "coordinatesystem" in lowered or type_id == "App::Origin":
        record.update(kind="frame", origin=base, e1=_vec(rot.multVec(FoamApp.Vector(1, 0, 0))),
                      e2=_vec(rot.multVec(FoamApp.Vector(0, 1, 0))))
    elif "plane" in lowered:
        record.update(kind="plane", point=base, normal=z)
    elif "line" in lowered or "axis" in lowered:
        record.update(kind="axis", point=base, direction=z)
    elif "point" in lowered:
        record.update(kind="point", position=base)
    else:
        return None
    return record


def _is_datum(obj) -> bool:
    type_id = str(getattr(obj, "TypeId", ""))
    if type_id in ("App::Line", "App::Plane", "App::Point"):  # an Origin's own features: the frame covers them
        return False
    return (type_id == "App::Origin" or type_id.startswith(("PartDesign::Point", "PartDesign::Line",
                                                            "PartDesign::Plane", "PartDesign::CoordinateSystem",
                                                            "Part::Datum"))
            or type_id in ("App::LocalCoordinateSystem", "App::DatumElement"))


def _refinement_boxes(doc) -> list[dict]:
    """F23: the refinement volumes the person drew (Part::Box objects with Refinement properties)."""
    out = []
    for obj in getattr(doc, "Objects", ()) or ():
        if str(getattr(obj, "TypeId", "")) != "Part::Box":
            continue
        try:
            groups = {obj.getGroupOfProperty(p) for p in obj.PropertiesList}
        except Exception:  # noqa: BLE001
            continue
        if "Refinement" not in groups:
            continue
        box = world_shape(obj).BoundBox
        level = getattr(obj, "RefinementLevel", None)
        out.append({"name": str(obj.Label), "shape": "box", "min": [box.XMin, box.YMin, box.ZMin],
                    "max": [box.XMax, box.YMax, box.ZMax], "level": int(level) if level is not None else None})
    return out


def document_facts(doc, objects) -> list:
    """What `measure_setup` reads that is neither a shape nor a region; cheap, for the key of the stored measurement."""
    fluid = _domain_fluid(doc)
    return [[_datum_record(o) for o in getattr(doc, "Objects", ()) or () if _is_datum(o)], _refinement_boxes(doc),
            fluid and [fluid.id, fluid.name, fluid.density_kg_m3],
            [[o.Name, _material([o]), _zone_record([o])] for o in objects]]


def measure_setup(doc, regions, rev, *, deviation_mm: float | None = None, pairs: dict | None = None) -> tuple[dict, list]:
    """The ``setup`` block of *doc* at revision *rev*, in mm, and the findings of its checks (F16).

    ``pairs`` is ``{pair sem_id: pair record}`` from the writer (model units), so a rotating part names its
    sliding interface. Returns ``(setup, findings)``; findings are dicts in the validation shape.
    """
    from ..cfd.solver_hints import tag_value  # noqa: PLC0415

    findings: list[dict] = []
    surfaces = [r for r in regions.regions_for_revision(rev)
                if r.sem_id.kind.value == "surfreg" and _role(r) != "analysis_group"]
    table = regions
    bodies = one_body_per_solid(doc, regions, rev,
                                [r for r in regions.regions_for_revision(rev) if r.sem_id.kind.value == "volreg"])
    volumes = bodies.bodies
    faces_by = {str(r.sem_id): _faces_of(doc, regions, r, rev) for r in surfaces}
    by_role: dict[str, list] = {}
    for r in surfaces:
        by_role.setdefault(_role(r), []).append(r)
    setup: dict[str, Any] = {"version": SETUP_VERSION}

    regions = SimpleNamespace(memberships=bodies.memberships)   # from here on each solid is in one body

    # ---- F18 surfaces
    geometry: dict[str, dict] = {}
    rows = []
    for r in surfaces:
        sid = str(r.sem_id)
        geometry[sid] = surface_geometry(faces_by[sid], opening=_role(r) in ("inlet", "outlet", "farfield"))
        rows.append({"surface": sid, **geometry[sid]})
    if rows:
        setup["surfaces"] = rows

    # ---- F17 domain
    flow_axis = None
    inlets, outlets = by_role.get("inlet", []), by_role.get("outlet", [])
    if inlets and outlets:
        a = _area_centre([geometry[str(r.sem_id)] for r in inlets])
        b = _area_centre([geometry[str(r.sem_id)] for r in outlets])
        if a and b:
            flow_axis = unit(_sub(b, a))
    enclosure = next((v for v in volumes if _role(v) == "enclosure"), None)
    if enclosure is None and flow_axis is not None:
        enclosure = next((v for v in volumes if _role(v) in ("fluid_volume", "stationary_volume")), None)
    domain: dict[str, Any] = {}
    if enclosure is not None:
        domain["enclosure"] = str(enclosure.sem_id)
        solids = _solids_of(doc, regions, enclosure, rev)
        if solids:
            domain["bounds"] = _bbox_union([s.BoundBox for s in solids])
    if flow_axis is not None:
        domain["flowAxis"] = flow_axis
    grounds = by_role.get("ground", [])
    if grounds:
        domain["ground"] = str(grounds[0].sem_id)
    walls = [r for r in by_role.get("wall", [])]
    if flow_axis is not None and walls:
        body_faces = [f for r in walls for f in faces_by[str(r.sem_id)]]
        tris = _triangles_of(body_faces, deviation_mm)
        points = [p for t in tris for p in t]
        if points:
            projected = projected_area(tris, flow_axis)
            body = {"extentAlongFlow": extent_along(points, flow_axis), "projectedArea": projected,
                    "centre": _area_centre([geometry[str(r.sem_id)] for r in walls])}
            if "bounds" in domain:
                section = cross_section(domain["bounds"]["min"], domain["bounds"]["max"], flow_axis)
                body["blockageRatio"] = projected / section if section > 0.0 else None
            domain["body"] = body
    fluid = _domain_fluid(doc)  # PLAN-034 R4b: the library id FoamMesh / FoamFlow look the fluid up by
    if fluid is not None:
        domain["fluid"] = fluid.id
    if domain:
        setup["domain"] = domain

    # ---- F20 regions
    region_rows = []
    rotating = []
    for v in volumes:
        solids = _solids_of(doc, regions, v, rev)
        objects = _objects_of(doc, regions, v, rev)
        row: dict[str, Any] = {"region": str(v.sem_id), "regionType": _region_type(v)}
        if solids:
            import Part  # noqa: PLC0415

            shape = Part.makeCompound(solids) if len(solids) > 1 else solids[0]
            row["volume"] = float(sum(s.Volume for s in solids))
            try:
                row["centre"] = _mass_centre(solids)
            except Exception:  # noqa: BLE001
                pass
            row["boundingBox"] = _bbox_union([s.BoundBox for s in solids])
            point = getattr(v, "inside_point", None)
            tol = max(1e-3, 1e-6 * shape.BoundBox.DiagonalLength)
            row["insidePoint"] = list(point) if point else inside_point(shape, tol)
            if row["insidePoint"] is None and row["regionType"] in ("fluid", "solid"):
                findings.append(_finding("REGION_NO_INSIDE_POINT", "blocking",
                                         f"region {v.export_name!r}: no point inside it could be proven", [v]))
        props = _material(objects)
        if fluid is not None and row["regionType"] == "fluid" and not (props["material"] or props["density"]):
            # a fluid region with no material of its own is the domain fluid
            props = {"material": fluid.name, "materialId": fluid.id, "density": fluid.density_kg_m3}
        row.update(material=props["material"], materialId=props["materialId"], density=props["density"],
                   mass=None, inertia=None)
        if props["density"] and solids:
            row["mass"] = row.get("volume", 0.0) * props["density"] * 1e-6  # mm3 * kg/m3 -> g
            try:
                inertia = [[0.0] * 3 for _ in range(3)]
                for s in solids:
                    m = s.MatrixOfInertia
                    for i in range(3):
                        for j in range(3):
                            inertia[i][j] += float(m.A[i * 4 + j]) * props["density"] * 1e-6
                row["inertia"] = inertia
            except Exception:  # noqa: BLE001
                pass
        region_rows.append(row)
        if _role(v) == "rotating_volume":
            rotating.append((v, solids, objects, row))
    if region_rows:
        setup["regions"] = region_rows

    # ---- F16 rotating parts
    parts = []
    for v, solids, objects, row in rotating:
        part, part_findings = _rotating_part(doc, regions, rev, v, solids, objects, surfaces, faces_by,
                                             flow_axis, pairs or {}, deviation_mm)
        parts.append(part)
        findings.extend(part_findings)
    if parts:
        setup["rotatingParts"] = parts

    # ---- F19 jump surfaces
    jumps = []
    for r in by_role.get("fan_disk", []) + by_role.get("porous_jump", []):
        g = geometry[str(r.sem_id)]
        jumps.append({"surface": str(r.sem_id), "kind": "fan" if _role(r) == "fan_disk" else "porousJump",
                      "area": g.get("area"), "centre": g.get("centre"), "normal": g.get("normal"),
                      "thickness": tag_value(r.tags, "thickness_mm:")})
    if jumps:
        setup["jumpSurfaces"] = jumps

    # ---- F21 symmetry, periodic and slice facts
    symmetry = []
    for r in by_role.get("symmetry", []):
        g = geometry[str(r.sem_id)]
        if g.get("planar"):
            symmetry.append({"surface": str(r.sem_id), "planePoint": g["centre"], "planeNormal": g["normal"]})
    if symmetry:
        setup["symmetry"] = symmetry
    slice_fact = _slice(surfaces, geometry)
    if slice_fact:
        setup["slice"] = slice_fact

    # ---- F22 datums
    datums = [rec for rec in (_datum_record(o) for o in getattr(doc, "Objects", ()) or () if _is_datum(o)) if rec]
    if datums:
        setup["datums"] = datums

    # ---- F23 / F26 meshing facts
    meshing: dict[str, Any] = {}
    mesh_rows = []
    for r in surfaces:
        faces = faces_by[str(r.sem_id)]
        mesh_rows.append({"surface": str(r.sem_id),
                          "sizeHint": tag_value(r.tags, "size_hint_mm:"),
                          "curvaturePoints": tag_value(r.tags, "curvature_points:"),
                          "minCurvatureRadius": min_curvature_radius(faces),
                          "minFeatureSize": min_feature_size(faces),
                          "tessellationDeviation": deviation_mm})
    if mesh_rows:
        meshing["surfaces"] = mesh_rows
    thickness = []
    for v in volumes:
        if _region_type(v) != "solid":
            continue
        value = wall_thickness(_solids_of(doc, regions, v, rev))
        if value is not None:
            thickness.append({"region": str(v.sem_id), "min": value})
    if thickness:
        meshing["wallThickness"] = thickness
    boxes = _refinement_boxes(doc)
    for v in bodies.refinements:
        solids = _solids_of(doc, table, v, rev)
        if solids:
            b = _bbox_union([s.BoundBox for s in solids])
            boxes.append({"name": v.export_name, "shape": "box", "min": b["min"], "max": b["max"],
                          "level": tag_value(v.tags, "level:")})
    if boxes:
        meshing["refinementVolumes"] = boxes
    meshing["health"] = _health(doc, regions, rev, surfaces, faces_by, volumes)
    findings.extend(_unpaired_contacts(doc, regions, rev, volumes, faces_by, pairs or {}))
    findings.extend(_baffles_outside(doc, regions, rev, volumes, by_role.get("baffle", ()), faces_by))
    setup["meshing"] = meshing
    findings.extend(domain_fluid_findings(doc))
    return setup, findings


def _finding(code: str, severity: str, message: str, regions=()) -> dict:
    return {"code": code, "severity": severity, "message": message, "ids": [str(r.sem_id) for r in regions]}


def _area_centre(geoms: list[dict]) -> list[float] | None:
    total = sum(g.get("area") or 0.0 for g in geoms if g.get("centre"))
    if total <= 0.0:
        return None
    return [sum(g["centre"][i] * g["area"] for g in geoms if g.get("centre")) / total for i in range(3)]


def _bbox_union(boxes) -> dict:
    return {"min": [min(b.XMin for b in boxes), min(b.YMin for b in boxes), min(b.ZMin for b in boxes)],
            "max": [max(b.XMax for b in boxes), max(b.YMax for b in boxes), max(b.ZMax for b in boxes)]}


def _mass_centre(solids) -> list[float]:
    total = sum(float(s.Volume) for s in solids)
    return [sum(_vec(s.CenterOfMass)[i] * float(s.Volume) for s in solids) / total for i in range(3)]


def _triangles_of(faces, deviation_mm: float | None) -> list:
    deviation = deviation_mm or 0.1
    out = []
    for face in faces:
        try:
            points, facets = face.tessellate(deviation)
        except Exception:  # noqa: BLE001
            continue
        out.extend([tuple(_vec(points[i]) for i in facet) for facet in facets])
    return out


def _region_type(region) -> str | None:
    stored = getattr(region, "region_type", None)
    if stored in ("fluid", "solid"):
        return stored
    role = _role(region)
    if role == "solid_volume":
        return "solid"
    if role in ("fluid_volume", "rotating_volume", "stationary_volume", "porous_volume", "enclosure"):
        return "fluid"
    return None


def _material(objects) -> dict:
    """``{material, materialId, density}`` of the first object that has a material or a density; the id is the
    material's id in FoamCAD's material library (None when the library does not know it)."""
    try:
        from ..cad.part_properties import part_properties  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        return {"material": None, "materialId": None, "density": None}
    for obj in objects:
        props = part_properties(obj)
        if props["material"] or props["density_kg_m3"]:
            return {"material": props["material"] or None, "materialId": props["material_id"] or None,
                    "density": props["density_kg_m3"] or None}
    return {"material": None, "materialId": None, "density": None}


def _domain_fluid(doc):
    """The library entry of the document's domain fluid (CAD.MATERIAL.FLUID.SET), or None."""
    from ..cad.material_names import domain_fluid_entry  # noqa: PLC0415

    return domain_fluid_entry(doc)[0]


def domain_fluid_findings(doc) -> list[dict]:
    """F-10-11: a warning when the document has a domain fluid that this computer's library does not have as such."""
    from ..cad.material_names import domain_fluid_entry  # noqa: PLC0415

    reason = domain_fluid_entry(doc)[1]
    return [_finding("DOMAIN_FLUID_UNKNOWN", "warning", reason)] if reason else []


def wall_thickness(solids) -> float | None:
    """F26: the smallest distance between two opposite parallel planar faces of a solid whose outlines overlap.

    Only planar pairs are measured; a thin curved wall is not (stated in LANE-B.md and KNOWN_ISSUES)."""
    best = None
    for solid in solids:
        planes = []
        for face in solid.Faces:
            if type(getattr(face, "Surface", None)).__name__ != "Plane":
                continue
            n = _face_normal(face)
            if n is not None:
                planes.append((face, n, _vec(face.CenterOfMass)))
        for i, (fa, na, ca) in enumerate(planes):
            for fb, nb, cb in planes[i + 1:]:
                if _dot(na, nb) > -1.0 + 1e-9:
                    continue  # not opposite
                gap = abs(_dot(_sub(cb, ca), na))
                if gap <= 0.0:
                    continue
                try:
                    if float(fa.distToShape(fb)[0]) > gap * (1.0 + 1e-6):
                        continue  # the outlines do not face each other
                except Exception:  # noqa: BLE001
                    continue
                best = gap if best is None else min(best, gap)
    return best


def _health(doc, regions, rev, surfaces, faces_by, volumes) -> dict:
    """F26: watertight or not, the model tolerance and the small faces (by surface)."""
    shapes = []
    for v in volumes:
        shapes.extend(_solids_of(doc, regions, v, rev))
    if not shapes:
        for r in surfaces:
            for obj in _objects_of(doc, regions, r, rev):
                shape = world_shape(obj)
                if shape not in shapes:
                    shapes.append(shape)
    watertight = bool(shapes) and all(shell.isClosed() for s in shapes for shell in s.Shells) and all(
        s.Shells for s in shapes)
    tolerance = 0.0
    for s in shapes:
        try:
            tolerance = max(tolerance, float(s.getTolerance(1)))
        except Exception:  # noqa: BLE001
            pass
    total = sum(float(f.Area) for faces in faces_by.values() for f in faces)
    small = []
    for r in surfaces:
        tiny = [float(f.Area) for f in faces_by[str(r.sem_id)] if float(f.Area) < 1e-6 * total]
        if tiny:
            small.append({"surface": str(r.sem_id), "count": len(tiny), "area": min(tiny)})
    return {"watertight": watertight, "tolerance": tolerance, "smallFaces": small}


def _unpaired_contacts(doc, regions, rev, volumes, faces_by, pairs) -> list[dict]:
    """F-11-19: a fluid and a solid that share faces no pair names: FoamMesh would read those faces as outer walls."""
    def key(face):
        return (round(float(face.Area), 4), *(round(v, 4) for v in _vec(face.CenterOfMass)))

    paired = {key(f) for pair in pairs.values() for side in ("sideA", "sideB") for f in faces_by.get(pair.get(side), ())}
    kinds: dict[str | None, list] = {}
    for v in volumes:
        faces = {key(f) for s in _solids_of(doc, regions, v, rev) for f in s.Faces}
        kinds.setdefault(_region_type(v), []).append((v, faces))
    findings = []
    for fluid, wet in kinds.get("fluid", ()):
        for solid, skin in kinds.get("solid", ()):
            count = len((wet & skin) - paired)
            if count:
                findings.append(_finding(
                    "CONTACT_NOT_PAIRED", "warning",
                    f"{shown_name(fluid)!r} and {shown_name(solid)!r} touch at faces that are not paired ({count}): "
                    "FoamMesh gets them as outer walls. Pair them with CHT Contact or Interface Pair", [fluid, solid]))
    return findings


def _baffles_outside(doc, regions, rev, volumes, baffles, faces_by) -> list[dict]:
    """F-11-20: a baffle that is not wholly inside the fluid volumes, for one that was moved after it was made."""
    from ..cfd.handlers import _face_samples  # noqa: PLC0415

    fluids = [s for v in volumes if _region_type(v) == "fluid" for s in _solids_of(doc, regions, v, rev)]
    return [_finding("BAFFLE_OUTSIDE_FLUID", "warning",
                     f"the baffle {shown_name(r)!r} is not wholly inside a fluid volume: the part outside has no effect "
                     "on the flow. Move it into the fluid", [r])
            for r in baffles if fluids and any(not any(contains(s, p, 1e-6, True) for s in fluids)
                                               for f in faces_by[str(r.sem_id)] for p in _face_samples(f))]


def _slice(surfaces, geometry) -> dict | None:
    """F21: a wedge (two wedge planes: axis and angle) or a 2D slice (two empty planes: normal and thickness)."""
    for kind in ("wedge", "empty"):
        sides = [r for r in surfaces if getattr(r, "mesh_patch_type", None) == kind]
        if len(sides) != 2:
            continue
        a, b = (geometry[str(r.sem_id)] for r in sides)
        na, nb = a.get("normal"), b.get("normal")
        if not (na and nb and a.get("planar") and b.get("planar")):
            continue
        if kind == "wedge":
            axis = unit(_cross(na, nb))
            angle = math.degrees(math.acos(max(-1.0, min(1.0, -_dot(na, nb)))))
            return {"kind": "wedge", "axis": axis, "angle": angle,
                    "surfaces": [str(r.sem_id) for r in sides]}
        return {"kind": "empty", "normal": na, "thickness": abs(_dot(_sub(b["centre"], a["centre"]), na)),
                "surfaces": [str(r.sem_id) for r in sides]}
    return None


def _rotating_part(doc, regions, rev, volume, solids, objects, surfaces, faces_by, flow_axis, pairs,
                   deviation_mm) -> tuple[dict, list]:
    """F16: centre, axis, blade count, radii, blade hand, walls and interface of one rotating volume."""
    import Part  # noqa: PLC0415

    findings: list[dict] = []
    part: dict[str, Any] = {"id": "rot_" + str(volume.sem_id).split("_", 1)[-1], "name": volume.export_name,
                            "zone": str(volume.sem_id)}
    zone = _zone_record(objects)
    shape = Part.makeCompound(solids) if solids else None
    tol = max(1e-3, 1e-6 * shape.BoundBox.DiagonalLength) if shape is not None else 1e-3

    # interface: the slidingInterface pair whose zone is this volume
    interface = None
    for pid, pair in pairs.items():
        if pair.get("kind") == "slidingInterface" and pair.get("zone") in (None, str(volume.sem_id)):
            if pair.get("zone") == str(volume.sem_id) or pair.get("regionA") == str(volume.sem_id) \
                    or pair.get("regionB") == str(volume.sem_id):
                interface = pid
                break
    if interface:
        part["interface"] = interface
    interface_sides = set()
    if interface:
        interface_sides = {pairs[interface].get("sideA"), pairs[interface].get("sideB")}

    # walls: wall surfaces inside the rotating volume, not on its interface
    walls = []
    if shape is not None:
        for r in surfaces:
            sid = str(r.sem_id)
            if sid in interface_sides or _role(r) not in ("wall", "baffle", "thin_wall", "unclassified"):
                continue
            faces = faces_by[sid]
            if faces and all(_inside_or_on(shape, f, tol) for f in faces):
                walls.append(r)
    part["walls"] = [str(r.sem_id) for r in walls]
    wall_faces = [f for r in walls for f in faces_by[str(r.sem_id)]]

    # axis, in the spec's order: stored pick / zone cylinder / round faces / symmetry
    axis = getattr(volume, "axis", None)
    origin = getattr(volume, "origin", None)
    if axis is None and zone:
        axis = zone["axis"]
    if axis is None:
        axis = _common_axis(wall_faces) or _common_axis(shape.Faces if shape is not None else [])
    if axis is None:
        findings.append(_finding("ROTOR_NO_AXIS", "blocking",
                                 f"rotating region {volume.export_name!r}: no axis could be measured "
                                 "(no zone cylinder, joint or round face); pick its axis", [volume]))
        return part, findings
    axis = orient_axis(axis, flow_axis)
    part["axis"] = axis

    if origin is None:
        if wall_faces:
            centre = _area_weighted([(_vec(f.CenterOfMass), float(f.Area)) for f in wall_faces])
        elif solids:
            centre = _mass_centre(solids)
        else:
            centre = None
        anchor = zone["base"] if zone else centre
        origin = project_on_axis(centre, anchor, axis) if centre is not None and anchor is not None else None
    if origin is not None:
        part["origin"] = list(origin)

    if zone:
        part["zoneRadius"] = zone["radius"]
        part["zoneHeight"] = zone["height"]
    if origin is not None and wall_faces:
        tris = _triangles_of(wall_faces, deviation_mm)
        points = [p for t in tris for p in t]
        span = radii(points, origin, axis)
        if span:
            part["hubRadius"], part["tipRadius"] = span
            part["diameter"] = 2.0 * span[1]
        part["bladeCount"] = blade_count([(_vec(f.CenterOfMass), float(f.Area)) for f in wall_faces],
                                         origin, axis, tolerance=max(tol, 1e-4 * (span[1] if span else 1.0)))
        if part["bladeCount"] >= 2:
            samples = []
            for face in wall_faces:
                if type(getattr(face, "Surface", None)).__name__ in ("Plane", "Cylinder", "Cone"):
                    continue
                pts, _facets = face.tessellate(deviation_mm or 0.1)
                samples.append([_vec(p) for p in pts])
            part["bladeHand"] = blade_hand(samples, origin, axis)

    # checks at every save (F16): the axis passes through the zone, the walls lie in it, the interface is
    # a surface of revolution about the same axis
    if shape is not None and origin is not None:
        import FoamApp  # noqa: PLC0415

        if not contains(shape, FoamApp.Vector(*origin), tol, True):
            findings.append(_finding("ROTOR_AXIS_OUTSIDE_ZONE", "blocking",
                                     f"rotating region {volume.export_name!r}: its centre on the axis is outside "
                                     "the zone", [volume]))
    if interface:
        side_faces = [f for side in interface_sides if side for f in faces_by.get(side, [])]
        if side_faces and not all(_revolves_about(f, axis, origin) for f in side_faces):
            findings.append(_finding("ROTOR_INTERFACE_NOT_REVOLUTION", "blocking",
                                     f"rotating region {volume.export_name!r}: its sliding interface is not a "
                                     "surface of revolution about the rotor axis", [volume]))
    return part, findings


def _inside_or_on(shape, face, tol: float) -> bool:
    try:
        return bool(contains(shape, face.CenterOfMass, tol, True))
    except Exception:  # noqa: BLE001
        return False


def _area_weighted(items) -> list[float] | None:
    total = sum(w for _p, w in items)
    if total <= 0.0:
        return None
    return [sum(p[i] * w for p, w in items) / total for i in range(3)]


def _common_axis(faces) -> list[float] | None:
    """The axis shared by the cylindrical and conical faces of *faces*, when they share one."""
    axis = None
    for face in faces:
        surface = getattr(face, "Surface", None)
        if type(surface).__name__ not in ("Cylinder", "Cone"):
            continue
        a = unit(_vec(surface.Axis))
        if axis is None:
            axis = a
        elif a is None or abs(abs(_dot(a, axis)) - 1.0) > 1e-6:
            return None
    return axis


def _revolves_about(face, axis, origin) -> bool:
    surface = getattr(face, "Surface", None)
    name = type(surface).__name__
    if name == "Plane":
        n = _face_normal(face)
        return n is not None and abs(abs(_dot(n, axis)) - 1.0) < 1e-6
    if name in ("Cylinder", "Cone"):
        a = unit(_vec(surface.Axis))
        if a is None or abs(abs(_dot(a, axis)) - 1.0) > 1e-6:
            return False
        if origin is None:
            return True
        location = _vec(getattr(surface, "Center", None) or getattr(surface, "Apex"))
        off = _sub(location, origin)
        return _norm(_cross(off, axis)) <= 1e-6 * max(1.0, _norm(off))
    return False


__all__ = ["SETUP_VERSION", "DIMENSIONS", "in_units", "forbidden_keys", "orient_axis", "projected_area",
           "blade_count", "blade_hand", "radii", "cross_section", "sector_count", "measure_setup"]
