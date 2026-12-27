# SPDX-License-Identifier: LGPL-2.1-or-later
"""Reference datums, part compare and draft/undercut analysis (FT-15, FT-17, FT-18).

Operations (all App side, no Gui imports):

* ``CAD.DATUM.MEAN_PLANE``   a datum plane fitted (least squares) to points, vertices, edges or faces
* ``CAD.DATUM.BBOX``         datum planes and points on the world bounding box of one or more bodies
* ``CAD.CURVE.COMPOSITE``    edges and curves joined end to end into one wire object
* ``CAD.CURVE.FROM_FILE``    a spline or polyline through the X Y Z points of a text file
* ``CAD.COMPARE.BODIES``     volume and face diff of two bodies (read only)
* ``CAD.ANALYZE.DRAFT``      draft angle per face against a pull direction, undercut regions and
                             the parting-line edges (read only; analysis, not mould tooling)

The arithmetic that needs no kernel lives in `analysis_math`.
"""

from __future__ import annotations

import itertools
from pathlib import Path

from ..facade.envelope import OperationArtifact
from ..revision.model import update_inventory_entry
from ..semantic.region import PublishIntent
from . import analysis_math as am
from . import datum_ops
from .curves import CurveFeature
from .face_links import LostElement, follow, followed, remember
from .handlers import (
    GeometryError, HandlerContext, _doc, _foamcad, _object, _recompute, _record, _require,
    optimal_bounds, enclosing_bounds,
)
from .units import to_deg, to_mm

#: CAD.DATUM.BBOX choices (the spec's enums read these tables).
BBOX_PLANES = ("none", "faces", "mid", "all")
BBOX_POINTS = ("none", "corners", "centre", "all")
#: CAD.CURVE.FROM_FILE: millimetres per file unit.
FILE_UNITS = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8}
FILE_UNIT_NAMES = tuple(FILE_UNITS)
#: CAD.ANALYZE.DRAFT: a world axis with an optional sign (a vector is also accepted).
#: ``auto`` analyses X, Y and Z and keeps the axis with the fewest undercut / under-drafted faces; ``best``
#: (BUG-962) also searches every other direction for the least draft shortfall and tries the best few.
PULL_AXES = ("X", "Y", "Z", "+X", "+Y", "+Z", "-X", "-Y", "-Z", "AUTO", "BEST")
#: Side-action (slide / lifter) directions tried for each undercut face of the chosen pull.
SIDE_DIRECTIONS = {"+X": (1.0, 0.0, 0.0), "-X": (-1.0, 0.0, 0.0), "+Y": (0.0, 1.0, 0.0),
                   "-Y": (0.0, -1.0, 0.0), "+Z": (0.0, 0.0, 1.0), "-Z": (0.0, 0.0, -1.0)}
CURVE_FILE_KINDS = ("spline", "polyline")
#: Refuse a file with more points than this: an interpolating spline through them is not a curve you edit.
MAX_FILE_POINTS = 20000
MAX_FILE_BYTES = 50 * 1024 * 1024

_SAMPLES_RANGE = (1, 16)
#: Per-side grid a split face (samples on both sides of the parting plane) is probed on for undercuts.
SPLIT_SAMPLES = 12


# ------------------------------------------------------------------ helpers


def _split(ref):
    name, _, sub = str(ref).partition(".")
    return name, sub


def _as_list(value):
    return [] if value is None else [value] if isinstance(value, str) else list(value)


def _shape_of(ctx, ref):
    """(object, sub-name, shape element) for 'Obj' or 'Obj.SubN'."""
    name, sub = _split(ref)
    obj = _object(ctx, name)
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        raise GeometryError(f"{ctx.command.command_id}: {obj.Name} has no shape")
    if not sub:
        return obj, "", shape
    try:
        element = shape.getElement(sub)
    except Exception:  # noqa: BLE001 - OCC raises several types for a bad index
        element = None
    if element is None or element.isNull():
        raise GeometryError(f"{ctx.command.command_id}: {obj.Name} has no {sub}")
    return obj, sub, element


def _points_of_shape(shape, deflection):
    """Points that stand for *shape*: vertices, an edge's discretisation, a face's tessellation."""
    points = []
    if shape.Faces:
        for face in shape.Faces:
            points.extend(face.tessellate(deflection)[0])
    elif shape.Edges:
        for edge in shape.Edges:
            try:
                points.extend(edge.discretize(Deflection=deflection))
            except Exception:  # noqa: BLE001 - a degenerate edge has no curve
                points.extend(v.Point for v in edge.Vertexes)
    else:
        points.extend(v.Point for v in shape.Vertexes)
    return points


def _datum(ctx, kind, name, origin, rotation=None, points=()):
    """A free (unattached) Part datum placed at *origin*, with the construction-only intent. A plane is drawn
    over *points* (world), the geometry it was made from (BUG-4707)."""
    FoamApp = _foamcad()
    type_id = {"plane": "Part::DatumPlane", "point": "Part::DatumPoint"}[kind]
    obj = _doc(ctx).addObject(type_id, name)
    obj.MapMode = "Deactivated"
    obj.Placement = FoamApp.Placement(origin, rotation or FoamApp.Rotation())
    _recompute(ctx, obj)
    if kind == "plane":
        datum_ops.set_plane_display(obj, [FoamApp.Vector(*p) for p in points])
    _record(ctx, obj)
    update_inventory_entry(ctx.revision.body_inventory, obj.Name,
                           {"intent": PublishIntent.CONSTRUCTION_ONLY.value})
    return obj


def _facing(FoamApp, direction):
    """Rotation turning local Z onto *direction*."""
    return FoamApp.Rotation(FoamApp.Vector(0, 0, 1), FoamApp.Vector(*direction))


# ------------------------------------------------- associative drivers (BUG-960)


class _Proxy:
    def __init__(self, obj):
        obj.Proxy = self

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        remember(obj)

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def _link_elements(links):
    """Shape elements of a PropertyLinkSubList value ('' or no sub-name: the whole shape)."""
    for obj, subs in links:
        for sub in (subs or ("",)):
            yield obj.Shape.getElement(sub) if sub else obj.Shape


def _bbox_placement(FoamApp, role, lo, hi):
    """Placement of one bbox datum role: face:<axis><+|->, mid:<axis>, corner:<ix><iy><iz>, centre."""
    mid = tuple((a + b) / 2.0 for a, b in zip(lo, hi))
    kind, _, arg = role.partition(":")
    if kind in ("face", "mid"):
        i = int(arg[0])
        sign = -1 if arg[1:] == "-" else 1
        direction = [0, 0, 0]
        direction[i] = sign
        origin = list(mid)
        if kind == "face":
            origin[i] = (hi if sign > 0 else lo)[i]
        return FoamApp.Placement(FoamApp.Vector(*origin), _facing(FoamApp, direction))
    if kind == "corner":
        return FoamApp.Placement(FoamApp.Vector(*((lo, hi)[int(c)][k] for k, c in enumerate(arg))),
                                 FoamApp.Rotation())
    return FoamApp.Placement(FoamApp.Vector(*mid), FoamApp.Rotation())


def _bounds(objects, tight):
    lo = hi = None
    for obj in objects:
        shape = obj.Shape
        bb = (optimal_bounds(shape) if tight else None) or enclosing_bounds(shape)
        mn, mx = (bb.XMin, bb.YMin, bb.ZMin), (bb.XMax, bb.YMax, bb.ZMax)
        lo = mn if lo is None else tuple(min(a, b) for a, b in zip(lo, mn))
        hi = mx if hi is None else tuple(max(a, b) for a, b in zip(hi, mx))
    return lo, hi


class DatumDriver(_Proxy):
    """App::FeaturePython that recomputes mean-plane / bbox datum placements from their sources.

    Each driven datum's Placement is the expression ``<driver>.Out_<i>``, so editing a source
    (a face, an edge, a body) and recomputing moves the datum (BUG-960). A mean plane keeps its
    normal on the same side as before, so a small edit never flips it.
    """

    @staticmethod
    def setup(obj, mode, roles, placements):
        obj.addProperty("App::PropertyString", "Mode", "Driver", "mean or bbox")
        obj.addProperty("App::PropertyLinkSubList", "Sources", "Driver", "Geometry the datums follow")
        obj.addProperty("App::PropertyVectorList", "TypedPoints", "Driver", "Extra fitted points (mean plane)")
        obj.addProperty("App::PropertyFloat", "Deflection", "Driver", "Tessellation deflection, mm (mean plane)")
        obj.addProperty("App::PropertyBool", "Tight", "Driver", "Tight bounding box (bbox)")
        obj.addProperty("App::PropertyStringList", "Roles", "Driver", "What each Out_i is")
        obj.Mode, obj.Roles = mode, list(roles)
        for i, placement in enumerate(placements):
            obj.addProperty("App::PropertyPlacement", f"Out_{i}", "Output", f"Placement of datum {i}")
            setattr(obj, f"Out_{i}", placement)
        DatumDriver(obj)

    def __init__(self, obj):
        super().__init__(obj)
        self.Object = obj

    def onDocumentRestored(self, obj):
        super().onDocumentRestored(obj)
        self.Object = obj

    def __getitem__(self, _index):
        """What a datum reads as `<driver>.Proxy[0]` to be in error itself, see `_lose`."""
        lost = getattr(self.Object, "Lost", "")
        if lost:
            raise LostElement(lost)
        return 0

    @staticmethod
    def _lose(obj, why):
        """The datums are what the user sees: they fail, with the reason, and not the driver. A failed driver
        would keep them from being rebuilt, and they would go on as up to date."""
        datums = [o for o in obj.InList if any(path == "Placement" for path, _expression in o.ExpressionEngine)]
        if "Lost" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "Lost", "Driver", "Why the datums cannot follow", 0, True, True)
        obj.Lost = why.replace(obj.Label, ", ".join(o.Label for o in datums))
        for datum in datums:
            if "Followed" not in datum.PropertiesList:
                datum.addProperty("App::PropertyInteger", "Followed", "FoamCAD", "Fails when the geometry is gone", 0, False, True)
                datum.setExpression("Followed", f"{obj.Name}.Proxy[0]")

    def execute(self, obj):
        FoamApp = _foamcad()
        try:
            follow(obj)
        except LostElement as exc:
            self._lose(obj, str(exc))
            return
        if getattr(obj, "Lost", ""):
            obj.Lost = ""
        if obj.Mode == "mean":
            points = [(p.x, p.y, p.z) for element in _link_elements(obj.Sources)
                      for p in _points_of_shape(element, obj.Deflection)]
            points += [(v.x, v.y, v.z) for v in obj.TypedPoints]
            fit = am.fit_plane(points)
            normal = FoamApp.Vector(*fit["normal"])
            if normal.dot(obj.Out_0.Rotation.multVec(FoamApp.Vector(0, 0, 1))) < 0:
                normal = -normal
            obj.Out_0 = FoamApp.Placement(FoamApp.Vector(*fit["centroid"]), _facing(FoamApp, normal))
            return
        lo, hi = _bounds([o for o, _subs in obj.Sources], obj.Tight)
        for i, role in enumerate(obj.Roles):
            setattr(obj, f"Out_{i}", _bbox_placement(FoamApp, role, lo, hi))


def _drive(ctx, mode, sources, roles, datums, **props):
    """Create the DatumDriver of *datums* and bind each datum's Placement to it."""
    driver = _doc(ctx).addObject("App::FeaturePython", f"{datums[0].Name}Driver")
    DatumDriver.setup(driver, mode, roles, [d.Placement for d in datums])
    driver.Sources = sources
    for key, value in props.items():
        setattr(driver, key, value)
    for i, datum in enumerate(datums):
        datum.setExpression("Placement", f"{driver.Name}.Out_{i}")
    _recompute(ctx, driver)
    _record(ctx, driver)
    update_inventory_entry(ctx.revision.body_inventory, driver.Name,
                           {"intent": PublishIntent.CONSTRUCTION_ONLY.value})
    return driver


# --------------------------------------------------------------- mean plane


def mean_plane(ctx: HandlerContext) -> None:
    """CAD.DATUM.MEAN_PLANE: a datum plane through the least-squares fit of the picked geometry.

    `references` are 'Obj', 'Obj.FaceN', 'Obj.EdgeN' or 'Obj.VertexN' (faces are tessellated to
    `deflection`, edges discretised to it); `points` adds typed [x, y, z] points. The plane passes
    through the centroid; its normal is the direction of least spread, and the artifact reports the
    rms and worst distance of the points to it. With references the plane is driven by a
    DatumDriver (BUG-960): edit a referenced face, edge or body and the plane refits on recompute.
    """
    FoamApp = _foamcad()
    params = ctx.command.params
    refs, typed = _as_list(params.get("references")), params.get("points")
    if not refs and not typed:
        raise GeometryError("CAD.DATUM.MEAN_PLANE needs references (faces, edges, vertices or bodies) "
                            "or typed points to fit a plane to")
    try:
        deflection = to_mm(params["deflection"]) if params.get("deflection") is not None else 0.1
    except Exception as exc:  # noqa: BLE001 - a unit error is the caller's
        raise GeometryError(f"CAD.DATUM.MEAN_PLANE: deflection: {exc}") from None
    if deflection <= 0:
        raise GeometryError("CAD.DATUM.MEAN_PLANE: deflection must be positive")
    points, links = [], []
    for ref in refs:
        obj, sub, element = _shape_of(ctx, ref)
        links.append((obj, sub))
        found = _points_of_shape(element, deflection)
        if not found:
            raise GeometryError(f"CAD.DATUM.MEAN_PLANE: {ref} has no geometry to fit")
        points.extend((p.x, p.y, p.z) for p in found)
    for p in typed or ():
        if not isinstance(p, (list, tuple)) or len(p) != 3:
            raise GeometryError("CAD.DATUM.MEAN_PLANE: every point is [x, y, z]")
        points.append(tuple(to_mm(c) for c in p))
    try:
        fit = am.fit_plane(points)
    except ValueError as exc:
        raise GeometryError(f"CAD.DATUM.MEAN_PLANE: {exc}") from None
    obj = _datum(ctx, "plane", params.get("name", "MeanPlane"), FoamApp.Vector(*fit["centroid"]),
                 _facing(FoamApp, fit["normal"]), points)
    driver = None
    if links:
        driver = _drive(ctx, "mean", links, ["plane"], [obj], Deflection=deflection,
                        TypedPoints=[FoamApp.Vector(*tuple(to_mm(c) for c in p)) for p in typed or ()])
    ctx.artifacts.append(OperationArtifact(kind="mean_plane", payload={
        "object": obj.Name, "driver": driver.Name if driver else None,
        "centroid": [round(c, 6) for c in fit["centroid"]],
        "normal": [round(c, 9) for c in fit["normal"]],
        "points": fit["points"],
        "rms_mm": round(fit["rms"], 9),
        "max_deviation_mm": round(fit["max_deviation"], 9),
    }))


# ---------------------------------------------------------------- bbox datums


def bbox_datums(ctx: HandlerContext) -> None:
    """CAD.DATUM.BBOX: datum planes and points on the world bounding box of the targets.

    `planes`: faces (the six box faces, normals outward), mid (the three mid-planes), all or none;
    `points`: corners (eight), centre, all or none. The box is the tight one where the build can
    compute it (`tight`), else the enclosing one. Axis-aligned in the world frame. The datums are
    driven by a DatumDriver (BUG-960): edit or move a target and they follow on recompute.
    """
    FoamApp = _foamcad()
    params = ctx.command.params
    names = _as_list(_require(ctx, "targets"))
    planes = str(params.get("planes", "faces")).lower()
    points = str(params.get("points", "centre")).lower()
    for key, value, table in (("planes", planes, BBOX_PLANES), ("points", points, BBOX_POINTS)):
        if value not in table:
            raise GeometryError(f"CAD.DATUM.BBOX: {key} {value!r} must be one of {', '.join(table)}")
    if planes == "none" and points == "none":
        raise GeometryError("CAD.DATUM.BBOX: planes and points are both none; nothing to create")
    tight = bool(params.get("tight", True))
    targets = []
    for name in names:
        obj = _object(ctx, str(name))
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            raise GeometryError(f"CAD.DATUM.BBOX: {obj.Name} has no shape")
        targets.append(obj)
    lo, hi = _bounds(targets, tight)
    prefix = str(params.get("name", "BBox"))
    axes = ("X", "Y", "Z")
    roles = []  # (kind, name, role)
    if planes in ("faces", "all"):
        for i, axis in enumerate(axes):
            roles += [("plane", f"{prefix}{axis}Min", f"face:{i}-"), ("plane", f"{prefix}{axis}Max", f"face:{i}+")]
    if planes in ("mid", "all"):
        roles += [("plane", f"{prefix}{axis}Mid", f"mid:{i}") for i, axis in enumerate(axes)]
    if points in ("corners", "all"):
        roles += [("point", f"{prefix}Corner{ix}{iy}{iz}", f"corner:{ix}{iy}{iz}")
                  for ix in (0, 1) for iy in (0, 1) for iz in (0, 1)]
    if points in ("centre", "all"):
        roles.append(("point", f"{prefix}Centre", "centre"))
    made = []
    corners = [tuple((lo, hi)[c][k] for k, c in enumerate(bits)) for bits in itertools.product((0, 1), repeat=3)]
    for kind, label, role in roles:
        placement = _bbox_placement(FoamApp, role, lo, hi)
        made.append(_datum(ctx, kind, label, placement.Base, placement.Rotation, corners))
    driver = _drive(ctx, "bbox", [(o, "") for o in targets], [r for _k, _n, r in roles], made, Tight=tight)
    ctx.artifacts.append(OperationArtifact(kind="bbox_datums", payload={
        "targets": [str(n) for n in names],
        "min": [round(c, 6) for c in lo], "max": [round(c, 6) for c in hi],
        "size": [round(b - a, 6) for a, b in zip(lo, hi)],
        "tight": tight, "created": [o.Name for o in made], "driver": driver.Name,
    }))


# ------------------------------------------------------------ composite curve


def _chain(edges, tolerance):
    """Order and orient *edges* end to end; returns (ordered edges, leftover edges).

    The ends are tracked beside each edge: `valueAt` ignores a flipped orientation, so a reversed
    copy cannot be asked for its own ends.
    """
    remaining = list(edges)
    first = remaining.pop(0)
    ordered = [(first, first.valueAt(first.FirstParameter), first.valueAt(first.LastParameter))]
    grew = True
    while remaining and grew:
        grew = False
        head, tail = ordered[0][1], ordered[-1][2]
        for edge in list(remaining):
            a, b = edge.valueAt(edge.FirstParameter), edge.valueAt(edge.LastParameter)
            if (a - tail).Length <= tolerance:
                ordered.append((edge, a, b))
            elif (b - tail).Length <= tolerance:
                ordered.append((_reversed(edge), b, a))
            elif (b - head).Length <= tolerance:
                ordered.insert(0, (edge, a, b))
            elif (a - head).Length <= tolerance:
                ordered.insert(0, (_reversed(edge), b, a))
            else:
                continue
            remaining.remove(edge)
            grew = True
            break
    return [e for e, _a, _b in ordered], remaining


def _reversed(edge):
    flipped = edge.copy()
    flipped.reverse()
    return flipped


def _join(edges, tolerance):
    """One wire of *edges* joined end to end; GeometryError names the gap of edges that do not connect."""
    import Part  # noqa: PLC0415

    ordered, left = _chain(edges, tolerance)
    if left:
        gap = min(min((a - b).Length
                      for a in (e.valueAt(e.FirstParameter), e.valueAt(e.LastParameter))
                      for b in (o.valueAt(o.FirstParameter), o.valueAt(o.LastParameter)))
                  for e in left for o in ordered)
        raise GeometryError(
            f"CAD.CURVE.COMPOSITE: {len(left)} of {len(edges)} edge(s) do not connect to the chain "
            f"(nearest gap {gap:.4g} mm, tolerance {tolerance:.4g} mm); raise tolerance or pick "
            f"connected edges")
    # BUG-2547: the wire gets the tolerance its widest joint needs, not the join tolerance: stamping 1e-3 mm on a
    # wire whose ends meet exactly went on into the revolved hub of the FoamScan propeller, and its fuse with a
    # grazing blade came out valid but failed the STEP round trip.
    def ends(e):
        return e.valueAt(e.FirstParameter), e.valueAt(e.LastParameter)

    joints = [min((p - q).Length for p in ends(a) for q in ends(b)) for a, b in zip(ordered, ordered[1:])]
    closing = min((p - q).Length for p in ends(ordered[0]) for q in ends(ordered[-1])) if ordered else 0.0
    gap = max(joints + ([closing] if closing <= tolerance else []), default=0.0)
    try:
        wire = Part.Wire(ordered)
        wire.fixTolerance(max(min(gap, tolerance), 1e-7))
    except Exception as exc:  # noqa: BLE001 - OCC refuses an unjoinable set
        raise GeometryError(f"CAD.CURVE.COMPOSITE: the edges cannot be joined: {exc}") from None
    return wire


class CompositeCurve(_Proxy):
    """Part::FeaturePython: its source edges joined end to end, rebuilt on recompute (BUG-960)."""

    @staticmethod
    def setup(obj, sources, tolerance):
        obj.addProperty("App::PropertyLinkSubList", "Sources", "Curve", "Edges or curve objects joined end to end")
        obj.addProperty("App::PropertyFloat", "Tolerance", "Curve", "Ends closer than this join, mm")
        obj.Sources, obj.Tolerance = sources, tolerance
        CompositeCurve(obj)

    @followed()
    def execute(self, obj):
        edges = [e for element in _link_elements(obj.Sources) for e in element.Edges]
        obj.Shape = _join(edges, obj.Tolerance)


def composite_curve(ctx: HandlerContext) -> None:
    """CAD.CURVE.COMPOSITE: join edges and curves end to end into one wire.

    `sources` are 'Obj' (all its edges) or 'Obj.EdgeN'. Edges are ordered and flipped as needed;
    ends closer than `tolerance` count as joined. Edges that do not connect are refused with the
    gap. The result is a CompositeCurve feature linked to its sources: edit a source and it
    rebuilds on recompute (BUG-960).
    """
    params = ctx.command.params
    sources = _as_list(_require(ctx, "sources"))
    try:
        tolerance = to_mm(params["tolerance"]) if params.get("tolerance") is not None else 1e-3
    except Exception as exc:  # noqa: BLE001
        raise GeometryError(f"CAD.CURVE.COMPOSITE: tolerance: {exc}") from None
    if tolerance <= 0:
        raise GeometryError("CAD.CURVE.COMPOSITE: tolerance must be positive")
    edges, links = [], []
    for ref in sources:
        obj, sub, element = _shape_of(ctx, ref)
        if sub and not sub.startswith("Edge"):
            raise GeometryError(f"CAD.CURVE.COMPOSITE: {ref} is not an edge or a curve object")
        edges.extend(element.Edges if not sub else [element])
        links.append((obj, sub))
    if len(edges) < 2:
        raise GeometryError(f"CAD.CURVE.COMPOSITE needs at least two edges to join; got {len(edges)}")
    wire = _join(edges, tolerance)
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "CompositeCurve"))
    CompositeCurve.setup(obj, links, tolerance)
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0
    _recompute(ctx, obj)
    _record(ctx, obj)
    ctx.artifacts.append(OperationArtifact(kind="composite_curve", payload={
        "object": obj.Name, "edges": len(wire.Edges), "length_mm": round(wire.Length, 6),
        "closed": bool(wire.isClosed()), "tolerance_mm": tolerance,
    }))


# ---------------------------------------------------------- curve from file


def _stamp(path):
    """'size:mtime_ns' of *path*, or '' when it is not a readable file."""
    try:
        st = Path(path).stat()
    except OSError:
        return ""
    return f"{st.st_size}:{st.st_mtime_ns}"


class FileCurve(CurveFeature):
    """CurveFeature whose points are re-read from its source file when the file changes (BUG-960).

    The points stay stored on the curve: a moved or deleted file leaves the last curve in place.
    """

    @staticmethod
    def setup(obj, kind, points, closed, path, unit, stride):
        CurveFeature.setup(obj, kind, "interpolate", points=points, vertices=[], degree=3, closed=closed)
        obj.addProperty("App::PropertyFile", "SourceFile", "File", "Text file the points are read from")
        obj.addProperty("App::PropertyString", "Unit", "File", "Unit of the file's numbers")
        obj.addProperty("App::PropertyInteger", "Stride", "File", "Keep every n-th point")
        obj.addProperty("App::PropertyString", "FileStamp", "File", "size:mtime of the last read")
        obj.SourceFile, obj.Unit, obj.Stride, obj.FileStamp = str(path), unit, int(stride), _stamp(path)
        FileCurve(obj)

    def mustExecute(self, obj):
        stamp = _stamp(obj.SourceFile)
        return bool(stamp) and stamp != obj.FileStamp

    def execute(self, obj):
        stamp = _stamp(obj.SourceFile)
        if stamp and stamp != obj.FileStamp:
            FoamApp = _foamcad()
            rows = am.parse_xyz(Path(obj.SourceFile).read_text(encoding="utf-8-sig"), FILE_UNITS[obj.Unit])
            obj.Points = [FoamApp.Vector(*row) for row in rows[::max(1, obj.Stride)]]
            obj.FileStamp = stamp
        super().execute(obj)


def curve_from_file(ctx: HandlerContext) -> None:
    """CAD.CURVE.FROM_FILE: a spline or polyline through the X Y Z points of a text file.

    One point per line (comma, semicolon, tab or space separated; `#` comments and one header
    line allowed). `unit` scales the file's numbers to millimetres; `stride` keeps every n-th point.
    The points are stored on the curve, so it stays editable after the file moves; while the file
    is there, saving it and recomputing re-reads the points (BUG-960).
    """
    from . import curves  # noqa: PLC0415

    params = ctx.command.params
    path = Path(str(_require(ctx, "path"))).expanduser()
    kind = str(params.get("kind", "spline")).lower()
    unit = str(params.get("unit", "mm")).lower()
    if kind not in CURVE_FILE_KINDS:
        raise GeometryError(f"CAD.CURVE.FROM_FILE: kind {kind!r} must be spline or polyline")
    if unit not in FILE_UNIT_NAMES:
        raise GeometryError(f"CAD.CURVE.FROM_FILE: unit {unit!r} must be one of {', '.join(FILE_UNIT_NAMES)}")
    stride = int(params.get("stride", 1))
    if stride < 1:
        raise GeometryError("CAD.CURVE.FROM_FILE: stride must be a whole number of 1 or more")
    if not path.is_file():
        raise GeometryError(f"CAD.CURVE.FROM_FILE: no such file: {path}")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise GeometryError(f"CAD.CURVE.FROM_FILE: {path.name} is larger than {MAX_FILE_BYTES // 2**20} MB")
    try:
        rows = am.parse_xyz(path.read_text(encoding="utf-8-sig", errors="strict"), FILE_UNITS[unit])
    except UnicodeDecodeError:
        raise GeometryError(f"CAD.CURVE.FROM_FILE: {path.name} is not a UTF-8 text file") from None
    except ValueError as exc:
        raise GeometryError(f"CAD.CURVE.FROM_FILE: {path.name}: {exc}") from None
    rows = rows[::stride]
    if len(rows) > MAX_FILE_POINTS:
        raise GeometryError(f"CAD.CURVE.FROM_FILE: {len(rows)} points; at most {MAX_FILE_POINTS} are "
                            f"accepted -- raise stride to thin the file")
    closed = bool(params.get("closed", False))
    FoamApp = _foamcad()
    points = [FoamApp.Vector(*row) for row in rows]
    try:
        curves._check_points(points, "the file's points", 3 if closed else 2)
        if closed and (points[0] - points[-1]).Length < 1e-7:
            raise GeometryError("a closed curve lists each point once; drop the repeated last point")
    except GeometryError as exc:
        raise GeometryError(f"CAD.CURVE.FROM_FILE: {path.name}: {exc}") from None
    try:
        curves.build_curve(kind, "interpolate", points, 3, closed)
    except Exception as exc:  # noqa: BLE001 - OCC refuses some point sets
        raise GeometryError(f"CAD.CURVE.FROM_FILE: the {kind} cannot be built: {exc}") from None
    obj = _doc(ctx).addObject("Part::FeaturePython",
                              params.get("name", "Polyline" if kind == "polyline" else "Spline"))
    FileCurve.setup(obj, kind, points, closed, path.resolve(), unit, stride)
    curves._proxy_view(obj)
    _recompute(ctx, obj)
    _record(ctx, obj)
    ctx.artifacts.append(OperationArtifact(kind="curve_from_file", payload={
        "object": obj.Name, "file": str(path), "points": len(points), "stride": stride,
        "unit": unit, "kind": kind, "closed": closed, "length_mm": round(obj.Shape.Length, 6),
    }))


# ----------------------------------------------------------------- compare


def _tolerance(ctx, key, default):
    raw = ctx.command.params.get(key)
    try:
        value = to_mm(raw) if raw is not None else default
    except Exception as exc:  # noqa: BLE001
        raise GeometryError(f"{ctx.command.command_id}: {key}: {exc}") from None
    if value <= 0:
        raise GeometryError(f"{ctx.command.command_id}: {key} must be positive")
    return value


def _samples(ctx, default=4):
    low, high = _SAMPLES_RANGE
    try:
        count = int(ctx.command.params.get("samples", default))
    except (TypeError, ValueError):
        raise GeometryError(f"{ctx.command.command_id}: samples must be a whole number {low}..{high}") from None
    if not low <= count <= high:
        raise GeometryError(f"{ctx.command.command_id}: samples must be {low}..{high} per face side; got {count}")
    return count


def _grid(face, samples):
    """(u, v, point) at cell centres of the face's UV box, inside its trim.

    A thin or hollow face (an annulus, a narrow strip) can miss every cell centre; then the centroids
    of its tessellation triangles stand in, which lie on the face by construction.
    """
    u0, u1, v0, v1 = face.ParameterRange
    found = False
    for i in range(samples):
        u = u0 + (u1 - u0) * (i + 0.5) / samples
        for j in range(samples):
            v = v0 + (v1 - v0) * (j + 0.5) / samples
            if face.isPartOfDomain(u, v):
                found = True
                yield u, v, face.valueAt(u, v)
    if found:
        return
    points, triangles = face.tessellate(max(face.BoundBox.DiagonalLength * 0.01, 1e-3))
    centroids = [(points[a] + points[b] + points[c]) * (1.0 / 3.0) for a, b, c in triangles]
    step = max(1, len(centroids) // (samples * samples))
    for centre in centroids[::step]:
        u, v = face.Surface.parameter(centre)
        yield u, v, face.valueAt(u, v)


def _face_points(face, samples):
    pts = [p for _u, _v, p in _grid(face, samples)]
    return pts or [face.CenterOfMass]


def _overlap_ratio(face, others, tolerance):
    """Share of *face*'s area that lies on the *others* faces (fuzzy boolean common), or None."""
    box = face.BoundBox
    box.enlarge(tolerance * 2.0)
    near = [o for o in others if box.intersect(o.BoundBox)]
    if not near:
        return 0.0
    area = face.Area
    if area <= 0:
        return None
    try:
        common = face.common(near, tolerance)
    except Exception:  # noqa: BLE001 - OCC boolean failures fall back to sampling
        return None
    return min(1.0, sum(f.Area for f in common.Faces) / area)


def _face_statuses(shape, other, tolerance, samples, absent):
    """Per face of *shape*: unchanged / changed / `absent` against *other*'s surface (BUG-961).

    The status is exact: the face is intersected with the other body's faces by a fuzzy boolean
    common (`tolerance`) and the overlapping share of its area decides -- all of it `unchanged`,
    none `absent` (added or removed), some `changed`. `max_distance_mm` is the largest distance of
    `samples` x `samples` probes to the other surface (a diagnostic). A face the boolean cannot
    intersect falls back to the probes and says so (`method`).
    """
    import Part  # noqa: PLC0415

    skin = Part.Compound(other.Faces) if other.Faces else other
    others = list(other.Faces)
    rows = []
    for index, face in enumerate(shape.Faces, 1):
        distances = [skin.distToShape(Part.Vertex(p))[0] for p in _face_points(face, samples)]
        ratio = _overlap_ratio(face, others, tolerance)
        if ratio is None:
            near = sum(1 for d in distances if d <= tolerance)
            status = "unchanged" if near == len(distances) else absent if near == 0 else "changed"
            method = "sampled"
        else:
            status = ("unchanged" if ratio >= 1.0 - 1e-6 else absent if ratio <= 1e-6 else "changed")
            method = "boolean"
        rows.append({"face": f"Face{index}", "status": status,
                     "overlap": None if ratio is None else round(ratio, 6), "method": method,
                     "max_distance_mm": round(max(distances), 6), "samples": len(distances)})
    return rows


def _volume(shape):
    return float(shape.Volume) if shape.Solids else 0.0


def compare_bodies(ctx: HandlerContext) -> None:
    """CAD.COMPARE.BODIES: what differs between `target` (the new) and `reference` (the old). Read only.

    Volume: added = in target, not in reference; removed = in reference, not in target; common.
    Faces: each target face is unchanged / changed / added and each reference face unchanged /
    changed / removed, by the share of its area that lies on the other body's surface (an exact
    fuzzy boolean at `tolerance`; `samples` probes per face side only as a fallback and for the
    distance diagnostic). Both bodies are compared where they stand in the world.
    """
    params = ctx.command.params
    target = _object(ctx, str(_require(ctx, "target")))
    reference = _object(ctx, str(_require(ctx, "reference")))
    if target.Name == reference.Name:
        raise GeometryError("CAD.COMPARE.BODIES: target and reference are the same object")
    tolerance = _tolerance(ctx, "tolerance", 1e-3)
    samples = _samples(ctx)
    from .partdesign import world_shape  # noqa: PLC0415 - partdesign imports handlers

    new, old = world_shape(target), world_shape(reference)
    for obj, shape in ((target, new), (reference, old)):
        if shape.isNull() or not shape.Faces:
            raise GeometryError(f"CAD.COMPARE.BODIES: {obj.Name} has no faces to compare")
    try:
        common = _volume(new.common(old)) if new.Solids and old.Solids else 0.0
    except Exception as exc:  # noqa: BLE001 - OCC boolean failures
        raise GeometryError(f"CAD.COMPARE.BODIES: the volumes cannot be intersected: {exc}") from None
    v_new, v_old = _volume(new), _volume(old)
    added, removed = max(v_new - common, 0.0), max(v_old - common, 0.0)
    target_faces = _face_statuses(new, old, tolerance, samples, "added")
    reference_faces = _face_statuses(old, new, tolerance, samples, "removed")
    counts = {"target": {}, "reference": {}}
    for key, rows in (("target", target_faces), ("reference", reference_faces)):
        for row in rows:
            counts[key][row["status"]] = counts[key].get(row["status"], 0) + 1
    scale = max(v_new, v_old, 1e-12)
    identical = (added <= tolerance * scale and removed <= tolerance * scale
                 and all(r["status"] == "unchanged" for r in (*target_faces, *reference_faces)))
    ctx.artifacts.append(OperationArtifact(kind="part_comparison", payload={
        "target": target.Name, "reference": reference.Name,
        "tolerance_mm": tolerance, "samples_per_side": samples,
        "volume": {"target": round(v_new, 6), "reference": round(v_old, 6), "common": round(common, 6),
                   "added": round(added, 6), "removed": round(removed, 6),
                   "difference": round(v_new - v_old, 6)},
        "area": {"target": round(new.Area, 6), "reference": round(old.Area, 6)},
        "face_counts": {"target": len(target_faces), "reference": len(reference_faces)},
        "status_counts": counts,
        "target_faces": target_faces, "reference_faces": reference_faces,
        "identical": bool(identical),
    }))


# ------------------------------------------------------------ draft analysis


def _pull(ctx):
    """Unit pull vector, None for ``auto`` (the best of X, Y and Z) or "BEST" for the search over all directions."""
    raw = ctx.command.params.get("pull_direction", "Z")
    from .features import _place_axis  # noqa: PLC0415

    text = str(raw).strip() if isinstance(raw, str) else None
    if text and text.upper() == "AUTO":
        return None
    if text and text.upper() == "BEST":
        return "BEST"
    sign = 1.0
    if text and text[0] in "+-" and text[1:].upper() in ("X", "Y", "Z"):
        sign, raw = (-1.0 if text[0] == "-" else 1.0), text[1:]
    vector = _place_axis(raw)
    try:
        return am.unit((vector.x * sign, vector.y * sign, vector.z * sign))
    except ValueError as exc:
        raise GeometryError(f"CAD.ANALYZE.DRAFT: {exc}") from None


def _shadowed(shape, point, normal, direction, length):
    """True when a ray from just outside *point* along *direction* meets *shape* again."""
    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    eps = 1e-4 * max(length, 1.0) * 0.01
    start = FoamApp.Vector(point.x + normal.x * eps, point.y + normal.y * eps, point.z + normal.z * eps)
    end = FoamApp.Vector(start.x + direction[0] * length, start.y + direction[1] * length,
                         start.z + direction[2] * length)
    hits = shape.section(Part.makeLine(start, end))
    return bool(hits.Vertexes)


def _volume_tol(shape):
    box = shape.BoundBox
    return max(1e-6, 1e-9 * box.XLength * box.YLength * box.ZLength)


def _blocked(shape, face, direction, length, volume_tol):
    """True / False: does the part fill any of the prism *face* sweeps along *direction*? None if
    the boolean fails. Exact (BUG-962): the whole face is swept, not one ray per sample."""
    FoamApp = _foamcad()
    try:
        prism = face.extrude(FoamApp.Vector(*direction) * length)
        return shape.common(prism).Volume > volume_tol
    except Exception:  # noqa: BLE001 - OCC sweep/boolean failure: the caller samples instead
        return None


def _normal_samples(shape, samples):
    """[(normal, area weight)] over every face of *shape*: the (u, v) grid's normals, the face area shared out."""
    out = []
    for face in shape.Faces:
        grid = _grid(face, samples)
        if not grid:
            normal = face.normalAt(*face.Surface.parameter(face.CenterOfMass))
            out.append(((normal.x, normal.y, normal.z), face.Area))
            continue
        for u, v, _point in grid:
            normal = face.normalAt(u, v)
            out.append(((normal.x, normal.y, normal.z), face.Area / len(grid)))
    return out


def _draft_rows(shape, pull, minimum, goal, samples, want_undercuts):
    """(rows, sides) of one pull direction."""
    ray = max(shape.BoundBox.DiagonalLength * 1.05, 1.0)
    volume_tol = _volume_tol(shape)
    rows, sides = [], {}
    minus = tuple(-c for c in pull)
    for index, face in enumerate(shape.Faces, 1):
        angles, probes = [], []
        for u, v, point in _grid(face, samples):
            normal = face.normalAt(u, v)
            angle = am.draft_angle_deg((normal.x, normal.y, normal.z), pull)
            angles.append(angle)
            probes.append((point, normal, angle))
        if not angles:  # a face too small for the grid: its centre stands for it
            normal = face.normalAt(*face.Surface.parameter(face.CenterOfMass))
            angles = [am.draft_angle_deg((normal.x, normal.y, normal.z), pull)]
        blocked, method = 0, "none"
        one_side = all(a >= minimum for a in angles) or all(a <= -minimum for a in angles)
        if want_undercuts and one_side:
            hit = _blocked(shape, face, pull if angles[0] > 0 else minus, ray, volume_tol)
            if hit is not None:
                blocked, method = int(hit), "swept"
        if want_undercuts and method == "none":
            method = "sampled"
            if len(angles) > 1 and not one_side and samples < SPLIT_SAMPLES:
                # BUG-962: a face with samples on both sides of the parting plane cannot be swept whole; it is
                # probed on a finer grid (SPLIT_SAMPLES per side) so a narrow blocked strip is not missed
                probes = []
                for u, v, point in _grid(face, SPLIT_SAMPLES):
                    normal = face.normalAt(u, v)
                    probes.append((point, normal, am.draft_angle_deg((normal.x, normal.y, normal.z), pull)))
                method = "sampled_fine"
            for point, normal, angle in probes:
                if abs(angle) >= minimum:
                    if _shadowed(shape, point, normal, pull if angle > 0 else minus, ray):
                        blocked += 1
        kind = am.classify_face(angles, minimum, goal, shadowed=blocked > 0)
        mean = sum(angles) / len(angles)
        side = 0 if kind in ("split", "insufficient") else (1 if mean > 0 else -1)
        sides[index] = side
        rows.append({"face": f"Face{index}", "class": kind, "min_deg": round(min(angles), 6),
                     "max_deg": round(max(angles), 6), "samples": len(angles),
                     "blocked_samples": blocked, "undercut_method": method})
    return rows, sides


def _side_actions(shape, rows, pull):
    """For each undercut face, the first world direction (not the pull axis) that releases it: no
    probe of the face points against it and a ray from every probe along it leaves the part (a
    wall parallel to a slide's travel releases, as a side core does)."""
    ray = max(shape.BoundBox.DiagonalLength * 1.05, 1.0)
    out = []
    for row in rows:
        if row["class"] != "undercut":
            continue
        face = shape.getElement(row["face"])
        probes = [(p, face.normalAt(u, v)) for u, v, p in _grid(face, 4)]
        found = None
        for name, direction in SIDE_DIRECTIONS.items():
            if abs(sum(a * b for a, b in zip(direction, pull))) > 0.999 or not probes:
                continue
            if any(n.x * direction[0] + n.y * direction[1] + n.z * direction[2] < -1e-6
                   for _p, n in probes):
                continue
            if not any(_shadowed(shape, p, n, direction, ray) for p, n in probes):
                found = name
                break
        out.append({"face": row["face"], "release": found})
    return out


def analyze_draft(ctx: HandlerContext) -> None:
    """CAD.ANALYZE.DRAFT: draft angle per face against a pull direction, undercuts, parting edges. Read only.

    The part is opened along `pull_direction` (+pull half) and its opposite (-pull half), the way a
    two-half tool would. Each face sample's draft angle is asin(normal . pull). A face releasing
    along +pull (or -pull) with draft at least `min_draft` is swept along that direction; if the
    part fills any of the sweep the face is an **undercut** (an exact boolean, BUG-962; a face with
    samples on both sides falls back to one ray per sample). Classes, worst first: undercut,
    split (samples on both sides of the parting plane: the parting line crosses the face),
    insufficient (some |angle| < min_draft), marginal (|angle| < target_draft), ok_top, ok_bottom.
    Parting edges are edges between a top-releasing and a bottom-releasing face.
    `pull_direction` ``auto`` analyses X, Y and Z and keeps the axis with the fewest undercut, then
    insufficient or split, faces (all three are reported); ``best`` also searches every other direction for
    the least draft shortfall (``analysis_math.ranked_pulls``) and analyses the best four besides X, Y, Z. Each undercut face lists the first other
    world direction that releases it (a side action or lifter), or none. Analysis only: building a
    core, cavity or slides is mould tooling, which is outside FoamCAD's scope. The pull direction is a
    direction of the world, also for a part in a moved container.
    """
    from .partdesign import world_shape  # noqa: PLC0415 - partdesign imports handlers

    params = ctx.command.params
    target = _object(ctx, str(_require(ctx, "target")))
    shape = world_shape(target)
    if shape.isNull() or not shape.Faces:
        raise GeometryError(f"CAD.ANALYZE.DRAFT: {target.Name} has no faces to analyse")
    pull = _pull(ctx)
    try:
        minimum = to_deg(params["min_draft"]) if params.get("min_draft") is not None else 1.0
        goal = to_deg(params["target_draft"]) if params.get("target_draft") is not None else 3.0
    except Exception as exc:  # noqa: BLE001
        raise GeometryError(f"CAD.ANALYZE.DRAFT: {exc}") from None
    if not 0.0 <= minimum < 90.0 or not 0.0 <= goal < 90.0:
        raise GeometryError("CAD.ANALYZE.DRAFT: min_draft and target_draft must be 0..90 degrees")
    if goal < minimum:
        raise GeometryError(f"CAD.ANALYZE.DRAFT: target_draft ({goal:g}) is below min_draft ({minimum:g})")
    samples = _samples(ctx)
    want_undercuts = bool(params.get("undercuts", True))
    want_parting = bool(params.get("parting_line", True))
    candidates = []
    if pull is None or pull == "BEST":
        axes = [("Z", (0.0, 0.0, 1.0)), ("X", (1.0, 0.0, 0.0)), ("Y", (0.0, 1.0, 0.0))]
        if pull == "BEST":  # BUG-962: any direction; the best few by draft shortfall are then analysed exactly
            ranked = am.ranked_pulls(_normal_samples(shape, samples), minimum, goal)
            axes = [(f"best{k + 1}", r["pull"]) for k, r in enumerate(ranked)] + axes
        for name, axis in axes:
            rows, sides = _draft_rows(shape, axis, minimum, goal, samples, want_undercuts)
            score = (sum(r["class"] == "undercut" for r in rows),
                     sum(r["class"] in ("insufficient", "split") for r in rows))
            candidates.append({"axis": name, "pull": list(axis), "undercut_faces": score[0],
                               "insufficient_or_split_faces": score[1], "_rows": rows,
                               "_sides": sides, "_score": score})
        best = min(candidates, key=lambda c: c["_score"])
        pull, rows, sides = tuple(best["pull"]), best["_rows"], best["_sides"]
        candidates = [{k: v for k, v in c.items() if not k.startswith("_")} for c in candidates]
    else:
        rows, sides = _draft_rows(shape, pull, minimum, goal, samples, want_undercuts)
    parting = []
    if want_parting:
        import Part  # noqa: PLC0415

        faces = shape.Faces
        for edge_index, edge in enumerate(shape.Edges, 1):
            owners = []
            for owner in shape.ancestorsOfType(edge, Part.Face):
                at = next((i for i, f in enumerate(faces, 1) if f.isSame(owner)), None)
                if at is not None and at not in owners:
                    owners.append(at)
            if len(owners) == 2 and {sides[owners[0]], sides[owners[1]]} == {1, -1}:
                parting.append({"edge": f"Edge{edge_index}", "length_mm": round(edge.Length, 6),
                                "faces": [f"Face{i}" for i in owners]})
    counts = {name: 0 for name in am.DRAFT_CLASSES}
    for row in rows:
        counts[row["class"]] += 1
    groups = {name: [r["face"] for r in rows if r["class"] == name] for name in am.DRAFT_CLASSES}
    side_actions = _side_actions(shape, rows, pull) if want_undercuts else []
    ctx.artifacts.append(OperationArtifact(kind="draft_analysis", payload={
        "target": target.Name,
        "pull": [round(c, 9) for c in pull],
        "pull_candidates": candidates,
        "min_draft_deg": minimum, "target_draft_deg": goal, "samples_per_side": samples,
        "undercut_check": want_undercuts,
        "faces": rows, "counts": counts,
        "undercut_faces": groups["undercut"], "split_faces": groups["split"],
        "insufficient_faces": groups["insufficient"],
        "side_actions": side_actions,
        "parting_edges": parting, "parting_check": want_parting,
        "parting_length_mm": round(sum(p["length_mm"] for p in parting), 6),
        "moldable": not groups["undercut"] and not groups["insufficient"],
    }))


DATUM_ANALYSIS_HANDLERS = {
    "CAD.DATUM.MEAN_PLANE": mean_plane,
    "CAD.DATUM.BBOX": bbox_datums,
    "CAD.CURVE.COMPOSITE": composite_curve,
    "CAD.CURVE.FROM_FILE": curve_from_file,
    "CAD.COMPARE.BODIES": compare_bodies,
    "CAD.ANALYZE.DRAFT": analyze_draft,
}

#: The read-only members: `dispatch.READ_ONLY_OPERATIONS` lists them.
READ_ONLY = ("CAD.COMPARE.BODIES", "CAD.ANALYZE.DRAFT")


class _SnapshotCloseObserver:
    """BUG-1190: a closed document's revision shape snapshots (BUG-963) are dropped with it."""

    def slotDeletedDocument(self, document):  # noqa: N802 - FoamCAD observer slot name
        from ..revision.model import forget_document  # noqa: PLC0415
        try:
            forget_document(document.Name)
        except Exception:  # noqa: BLE001 - nothing to drop
            pass


_SNAPSHOT_OBSERVER = []
_NO_FOAMAPP = []  # non-empty once `import FoamApp` failed in this process


def watch_snapshot_close() -> None:
    """Register `_SnapshotCloseObserver` once per process (no-op without FoamCAD)."""
    if _SNAPSHOT_OBSERVER or _NO_FOAMAPP:
        return
    try:
        import FoamApp  # noqa: PLC0415
    except ImportError:
        # Plain Python (unit tests): a failed import searches all of sys.path again on every
        # command (~1 ms, BUG-2328), so the answer is remembered for the process.
        _NO_FOAMAPP.append(True)
        return
    if hasattr(FoamApp, "addDocumentObserver"):
        _SNAPSHOT_OBSERVER.append(_SnapshotCloseObserver())
        FoamApp.addDocumentObserver(_SNAPSHOT_OBSERVER[0])
