# SPDX-License-Identifier: LGPL-2.1-or-later
"""IO-2: ``SKETCH.EXPORT.DXF`` writes a sketch's geometry to an ASCII DXF.

The counterpart of ``SKETCH.IMPORT.DXF``. Coordinates are the sketch's own (its plane, not the model's), in the
unit asked for with ``$INSUNITS`` set, so the file re-imports at the same size. The tag layout, header, layer table and the
independent read-back are the drawing-sheet writer's (``foamcad.drawing.dxf``); this module adds the curve
entities a sheet never needs and writes coordinates to micrometre precision.

Entities:

- line -> LINE, circle -> CIRCLE, circular arc -> ARC, point -> POINT (every version);
- ellipse, elliptic arc -> ELLIPSE, and B-splines (periodic ones unwrapped), clockwise ellipses and
  hyperbola/parabola arcs -> exact SPLINE with ``version="R2000"``: nothing is sampled; with ``R12`` (the
  default, the widest compatibility) there is no such entity, so each is written as a POLYLINE sampled to
  ``curve_tolerance``;
- constraints: DXF has no public constraint entity (AutoCAD keeps its parametric constraints in undocumented
  ACAD_ASSOCNETWORK objects), so they travel as registered-application XDATA (appid ``FOAMCAD``): every
  entity that keeps its sketch geometry type carries ``FCG:<geometry>:<reversed>`` and the first one carries
  the constraint list as JSON pieces (``FCC<n>:...``). Other CAD programs ignore XDATA; ``SKETCH.IMPORT.DXF``
  re-creates the constraints on the imported geometry (BUG-802). A constraint that touches geometry the file
  cannot carry as the same type (a sampled polyline, a periodic spline, a clockwise ellipse, internal
  alignment helpers) is counted in the report as skipped;
- construction geometry goes to layer ``CONSTRUCTION`` (``construction="layer"``, the default), is left out
  (``"skip"``) or written with the rest (``"include"``).

The file is never written over an existing one unless ``overwrite`` is true. Written files are read back
with the independent reader and the entity counts compared, so a truncated write is an error, not a success.
"""

from __future__ import annotations

import json
import math
import os

from ..drawing import dxf as sheet_dxf
from ..facade.dispatch import HandlerContext
from ..facade.envelope import OperationArtifact
from .handlers import GeometryError, _foamcad
from .sketch_operations import _require, _sketch
from .units import to_mm

OP = "SKETCH.EXPORT.DXF"
VERSIONS = ("R12", "R2000")
CONSTRUCTION_MODES = ("layer", "skip", "include")
#: unit -> (millimetres per unit, $INSUNITS code)
_UNITS = {"mm": (1.0, 4), "cm": (10.0, 5), "m": (1000.0, 6), "in": (25.4, 1), "ft": (304.8, 2)}
UNITS = tuple(_UNITS)
MODEL_LAYER = ("SKETCH", 7, "CONTINUOUS")
CONSTRUCTION_LAYER = ("CONSTRUCTION", 8, "DASHED")
_MAX_SAMPLES = 20000
APPID = "FOAMCAD"
#: sketch constraint types the XDATA record carries (internal alignment, weights and refraction have no DXF twin)
CARRIED_CONSTRAINTS = ("Coincident", "Horizontal", "Vertical", "Parallel", "Perpendicular", "Tangent", "Equal",
                       "Symmetric", "PointOnObject", "Distance", "DistanceX", "DistanceY", "Angle", "Radius",
                       "Diameter", "Block")
_LENGTH_CONSTRAINTS = ("Distance", "DistanceX", "DistanceY", "Radius", "Diameter")
_ABSENT = -2000
_PIECE = 200


class _Writer:
    def __init__(self, factor, version, tolerance):
        self.out = []
        self.factor = factor
        self.version = version
        self.tolerance = tolerance
        self.counts = {}
        self.sampled = []

    def tag(self, code, value):
        self.out.append("%3d\n%s" % (code, value))

    @staticmethod
    def fmt(value):
        return ("%.6f" % value).rstrip("0").rstrip(".") or "0"

    def num(self, value):
        return self.fmt(value / self.factor)

    def ratio(self, value):
        return ("%.9f" % value).rstrip("0").rstrip(".") or "0"

    def point(self, x_code, x, y, z=0.0):
        self.tag(x_code, self.num(x))
        self.tag(x_code + 10, self.num(y))
        self.tag(x_code + 20, self.num(z))

    def sub(self, marker):
        """A subclass marker (100): AC1015 readers (ODA) find an entity's fields by it; R12 has none (BUG-1880)."""
        if self.version == "R2000":
            self.tag(100, marker)

    def entity(self, kind, layer, marker=None):
        self.counts[kind] = self.counts.get(kind, 0) + 1
        self.tag(0, kind)
        self.sub("AcDbEntity")
        self.tag(8, layer)
        if marker:
            self.sub(marker)

    def xdata(self, geometry, reversed_arc, pieces):
        """Registered-application XDATA closing the entity just written (see the module docstring)."""
        self.tag(1001, APPID)
        self.tag(1000, "FCG:%d:%d" % (geometry, 1 if reversed_arc else 0))
        for number, piece in enumerate(pieces):
            self.tag(1000, "FCC%d:%s" % (number, piece))

    # -- primitives
    def line(self, layer, a, b):
        self.entity("LINE", layer, "AcDbLine")
        self.point(10, a.x, a.y)
        self.point(11, b.x, b.y)

    def circle(self, layer, c, r):
        self.entity("CIRCLE", layer, "AcDbCircle")
        self.point(10, c.x, c.y)
        self.tag(40, self.num(r))

    def arc(self, layer, c, r, start, end):
        self.entity("ARC", layer, "AcDbCircle")
        self.point(10, c.x, c.y)
        self.tag(40, self.num(r))
        self.sub("AcDbArc")
        self.tag(50, self.fmt(start))
        self.tag(51, self.fmt(end))

    def marker(self, layer, p):
        self.entity("POINT", layer, "AcDbPoint")
        self.point(10, p.x, p.y)

    def polyline(self, layer, points, closed):
        self.entity("POLYLINE", layer)
        self.tag(66, 1)
        self.tag(70, 1 if closed else 0)
        for p in points:
            self.tag(0, "VERTEX")
            self.tag(8, layer)
            self.point(10, p.x, p.y)
        self.tag(0, "SEQEND")
        self.tag(8, layer)

    def ellipse(self, layer, c, major, ratio, t0, t1):
        self.entity("ELLIPSE", layer, "AcDbEllipse")
        self.point(10, c.x, c.y)
        self.point(11, major[0], major[1])
        self.tag(210, 0)
        self.tag(220, 0)
        self.tag(230, 1)
        self.tag(40, self.ratio(ratio))
        self.tag(41, self.ratio(t0))
        self.tag(42, self.ratio(t1))

    def spline(self, layer, degree, knots, poles, weights):
        self.entity("SPLINE", layer, "AcDbSpline")
        weighted = any(abs(w - 1.0) > 1e-12 for w in weights)
        self.tag(70, 8 + (4 if weighted else 0))
        self.tag(71, degree)
        self.tag(72, len(knots))
        self.tag(73, len(poles))
        self.tag(74, 0)
        for k in knots:
            self.tag(40, self.ratio(k))
        if weighted:
            for w in weights:
                self.tag(41, self.ratio(w))
        for p in poles:
            self.point(10, p.x, p.y)


def _sampled(geometry, tolerance):
    points = geometry.toShape().discretize(Deflection=max(tolerance, 1e-6))
    if len(points) > _MAX_SAMPLES:
        raise GeometryError("a curve needs more than %d samples at curve_tolerance %g mm; raise the tolerance"
                            % (_MAX_SAMPLES, tolerance))
    return points


def _write_geometry(writer, index, geometry, layer, FoamApp):
    kind = type(geometry).__name__
    if kind == "LineSegment":
        writer.line(layer, geometry.StartPoint, geometry.EndPoint)
    elif kind == "Circle":
        writer.circle(layer, geometry.Center, geometry.Radius)
    elif kind == "ArcOfCircle":
        c = geometry.Center
        start, end = geometry.StartPoint, geometry.EndPoint
        if geometry.Axis.z < 0:  # runs clockwise in the sketch; a DXF ARC is always counter-clockwise
            start, end = end, start
        writer.arc(layer, c, geometry.Radius,
                   math.degrees(math.atan2(start.y - c.y, start.x - c.x)) % 360.0,
                   math.degrees(math.atan2(end.y - c.y, end.x - c.x)) % 360.0)
    elif kind == "Point":
        writer.marker(layer, FoamApp.Vector(geometry.X, geometry.Y, 0))
    elif kind in ("Ellipse", "ArcOfEllipse") and writer.version == "R2000" and geometry.Axis.z > 0:
        a = geometry.AngleXU
        major = (geometry.MajorRadius * math.cos(a), geometry.MajorRadius * math.sin(a))
        full = kind == "Ellipse"
        writer.ellipse(layer, geometry.Center, major, geometry.MinorRadius / geometry.MajorRadius,
                       0.0 if full else geometry.FirstParameter, math.tau if full else geometry.LastParameter)
    elif kind in ("Ellipse", "ArcOfEllipse", "BSplineCurve", "ArcOfHyperbola", "ArcOfParabola") \
            and writer.version == "R2000":
        # BUG-802: R2000 writes every other curve as an exact SPLINE: a periodic B-spline is unwrapped to a
        # clamped one, a clockwise ellipse and the conic arcs are converted to their exact (rational) NURBS.
        if kind == "BSplineCurve":
            curve = geometry.copy()
            if curve.isPeriodic():
                curve.setNotPeriodic()
            if curve.getMultiplicities()[0] != curve.Degree + 1 or curve.getMultiplicities()[-1] != curve.Degree + 1:
                curve.segment(curve.FirstParameter, curve.LastParameter)  # clamp the ends (DXF readers want it)
        else:
            curve = geometry.toNurbs(geometry.FirstParameter, geometry.LastParameter)
        multiplicities = curve.getMultiplicities()
        flat = [k for k, m in zip(curve.getKnots(), multiplicities) for _ in range(m)]
        writer.spline(layer, curve.Degree, flat, curve.getPoles(), curve.getWeights())
    elif kind in ("Ellipse", "ArcOfEllipse", "BSplineCurve", "ArcOfHyperbola", "ArcOfParabola"):
        points = _sampled(geometry, writer.tolerance)
        closed = geometry.toShape().isClosed()
        writer.polyline(layer, points[:-1] if closed and len(points) > 2 else points, closed)
        writer.sampled.append({"geometry": index, "kind": kind, "points": len(points)})
    else:
        raise GeometryError("geometry %d is a %s, which a DXF export cannot write" % (index, kind))


def _carried(geometry, version):
    """(carried, arc written reversed): whether an entity written from ``geometry`` re-imports as the same type."""
    kind = type(geometry).__name__
    if kind in ("LineSegment", "Circle"):
        return True, False
    if kind == "ArcOfCircle":
        return True, geometry.Axis.z < 0
    if kind in ("Ellipse", "ArcOfEllipse"):
        return (version == "R2000" and geometry.Axis.z > 0), False
    if kind == "BSplineCurve":
        return (version == "R2000" and not geometry.isPeriodic()), False
    return False, False


def _constraint_record(sketch, carried, factor):
    """(JSON pieces, written, skipped-by-reason) for the constraints among the ``carried`` geometry indices."""
    rows, skipped = [], {}
    for constraint in sketch.Constraints:
        kind = constraint.Type
        if kind not in CARRIED_CONSTRAINTS:
            skipped[kind] = skipped.get(kind, 0) + 1
            continue
        refs = [(getattr(constraint, f), getattr(constraint, f + "Pos")) for f in ("First", "Second", "Third")]
        if any(g != _ABSENT and g >= 0 and g not in carried for g, _ in refs):
            skipped["geometry not carried by the file"] = skipped.get("geometry not carried by the file", 0) + 1
            continue
        rows.append([kind] + [x for pair in refs for x in pair] + [float(constraint.Value),
                                                                  1 if constraint.Driving else 0,
                                                                  constraint.Name or ""])
    if not rows:
        return [], 0, skipped
    text = json.dumps({"v": 1, "f": factor, "c": rows}, separators=(",", ":"), ensure_ascii=True)
    return [text[i:i + _PIECE] for i in range(0, len(text), _PIECE)], len(rows), skipped


def build_sketch_dxf(sketch, units="mm", construction="layer", version="R12", curve_tolerance=0.01):
    """(DXF text, report) for ``sketch``. Pure of the facade; raises GeometryError on bad input."""
    FoamApp = _foamcad()
    if units not in _UNITS:
        raise GeometryError("units must be one of: %s." % ", ".join(UNITS))
    if construction not in CONSTRUCTION_MODES:
        raise GeometryError("construction must be one of: %s." % ", ".join(CONSTRUCTION_MODES))
    if version not in VERSIONS:
        raise GeometryError("version must be one of: %s." % ", ".join(VERSIONS))
    factor, insunits = _UNITS[units]
    writer = _Writer(factor, version, float(curve_tolerance))
    skipped = 0
    written = {}
    for index, geometry in enumerate(sketch.Geometry):
        is_construction = bool(sketch.getConstruction(index))
        if is_construction and construction == "skip":
            continue
        ok, reversed_arc = _carried(geometry, version)
        if ok:
            written[index] = reversed_arc
    pieces, constraints_written, constraints_skipped = _constraint_record(sketch, set(written), factor)
    for index, geometry in enumerate(sketch.Geometry):
        is_construction = bool(sketch.getConstruction(index))
        if is_construction and construction == "skip":
            skipped += 1
            continue
        layer = CONSTRUCTION_LAYER[0] if is_construction and construction == "layer" else MODEL_LAYER[0]
        _write_geometry(writer, index, geometry, layer, FoamApp)
        if index in written:
            writer.xdata(index, written[index], pieces)
            pieces = []
    if not writer.counts:
        raise GeometryError("sketch %s has no geometry to export%s" % (
            sketch.Name, " (all of it is construction geometry; use construction='layer' or 'include')"
            if skipped else ""))
    head = []

    def tag(code, value):
        head.append("%3d\n%s" % (code, value))

    from .sketch_surface import local_shape  # noqa: PLC0415 - loads FoamApp

    box = local_shape(sketch).BoundBox if not sketch.Shape.isNull() else None  # BUG-4865: as the geometry is written
    tag(0, "SECTION"), tag(2, "HEADER")
    tag(9, "$ACADVER"), tag(1, "AC1009" if version == "R12" else "AC1015")
    tag(9, "$INSUNITS"), tag(70, insunits)
    tag(9, "$DWGCODEPAGE"), tag(3, "ANSI_1252")
    if box is not None and box.isValid():
        tag(9, "$EXTMIN"), tag(10, writer.num(box.XMin)), tag(20, writer.num(box.YMin)), tag(30, 0)
        tag(9, "$EXTMAX"), tag(10, writer.num(box.XMax)), tag(20, writer.num(box.YMax)), tag(30, 0)
    tag(0, "ENDSEC")
    tag(0, "SECTION"), tag(2, "TABLES")
    r2000 = version == "R2000"

    handles = iter("%X" % n for n in range(0x10, 0x10000))
    owner = [None]

    def table(name, count):
        # AC1015 tables carry their own handle (ezdxf's strict audit repairs a missing one: BUG-1880).
        tag(0, "TABLE"), tag(2, name)
        if r2000:
            owner[0] = next(handles)
            tag(5, owner[0]), tag(330, 0), tag(100, "AcDbSymbolTable")
        tag(70, count)

    def record(kind, table_record):
        # AC1015 readers take a record's name from after its subclass markers (BUG-1880); R12 has none.
        tag(0, kind)
        if r2000:
            tag(5, next(handles)), tag(330, owner[0])
            tag(100, "AcDbSymbolTableRecord"), tag(100, table_record)

    table("LTYPE", 2)
    record("LTYPE", "AcDbLinetypeTableRecord")
    tag(2, "CONTINUOUS"), tag(70, 0), tag(3, "Solid line"), tag(72, 65), tag(73, 0), tag(40, 0)
    record("LTYPE", "AcDbLinetypeTableRecord")
    tag(2, "DASHED"), tag(70, 0), tag(3, "Dashed"), tag(72, 65), tag(73, 2), tag(40, 6)
    tag(49, 4), tag(49, -2)
    tag(0, "ENDTAB")
    if written:
        table("APPID", 1)
        record("APPID", "AcDbRegAppTableRecord")
        tag(2, APPID), tag(70, 0)
        tag(0, "ENDTAB")
    layers = [MODEL_LAYER] + ([CONSTRUCTION_LAYER] if construction == "layer" else [])
    table("LAYER", len(layers))
    for name, colour, ltype in layers:
        record("LAYER", "AcDbLayerTableRecord")
        tag(2, name), tag(70, 0), tag(62, colour), tag(6, ltype)
    tag(0, "ENDTAB")
    if r2000:
        # AC1015 needs the model- and paper-space block records and their (empty) blocks before ENTITIES.
        table("BLOCK_RECORD", 2)
        for space in ("*Model_Space", "*Paper_Space"):
            record("BLOCK_RECORD", "AcDbBlockTableRecord")
            tag(2, space)
        tag(0, "ENDTAB")
    tag(0, "ENDSEC")
    if r2000:
        tag(0, "SECTION"), tag(2, "BLOCKS")
        for space in ("*Model_Space", "*Paper_Space"):
            tag(0, "BLOCK"), tag(100, "AcDbEntity"), tag(8, "0"), tag(100, "AcDbBlockBegin")
            tag(2, space), tag(70, 0), tag(10, 0), tag(20, 0), tag(30, 0), tag(3, space), tag(1, "")
            tag(0, "ENDBLK"), tag(100, "AcDbEntity"), tag(8, "0"), tag(100, "AcDbBlockEnd")
        tag(0, "ENDSEC")
    tag(0, "SECTION"), tag(2, "ENTITIES")
    text = "\n".join(head + writer.out + ["%3d\n%s" % (0, "ENDSEC"), "%3d\n%s" % (0, "EOF")]) + "\n"
    report = {"entities": dict(writer.counts), "units": units, "version": version, "construction": construction,
              "construction_skipped": skipped, "sampled_curves": writer.sampled,
              "constraints_written": constraints_written, "constraints_skipped": constraints_skipped,
              "bbox_mm": ([box.XMin, box.YMin, box.XMax, box.YMax] if box is not None and box.isValid() else None)}
    return text, report


def export_dxf(ctx: HandlerContext) -> None:
    """SKETCH.EXPORT.DXF: see the module docstring."""
    params = ctx.command.params
    sketch = _sketch(ctx)
    path = str(_require(ctx, "file"))
    if not path.lower().endswith(".dxf"):
        raise GeometryError("%s: the output path must end in .dxf" % OP)
    if os.path.exists(path) and not params.get("overwrite", False):
        raise GeometryError("%s: %s exists; pass overwrite=true to replace it" % (OP, path))
    folder = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(folder):
        raise GeometryError("%s: the folder %s does not exist" % (OP, folder))
    tolerance = 0.01 if params.get("curve_tolerance") is None else to_mm(params["curve_tolerance"])
    if not tolerance > 0:
        raise GeometryError("%s: curve_tolerance must be greater than zero" % OP)
    text, report = build_sketch_dxf(sketch, params.get("units", "mm"), params.get("construction", "layer"),
                                    params.get("version", "R12"), tolerance)
    data = text.encode("cp1252", "replace")
    try:
        with open(path, "wb") as handle:
            handle.write(data)
    except OSError as exc:
        raise GeometryError("%s: cannot write %s: %s" % (OP, path, exc)) from exc
    info = sheet_dxf.inspect_dxf(path)
    wanted = sum(report["entities"].values())
    got = sum(n for kind, n in info["entities"].items() if kind not in ("VERTEX", "SEQEND"))
    if got != wanted:
        raise GeometryError("%s: the written file reads back with %d entities, not %d; %s may be damaged"
                            % (OP, got, wanted, path))
    report.update({"sketch": sketch.Name, "file": path, "bytes": len(data), "read_back": info["entities"]})
    ctx.artifacts.append(OperationArtifact(kind="dxf_export", payload=report))


DXF_EXPORT_HANDLERS = {OP: export_dxf}
