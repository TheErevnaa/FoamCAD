# SPDX-License-Identifier: LGPL-2.1-or-later
"""SK-7 / SF-2: the 3D sketch (``CAD.SKETCH3D.*``).

A ``Sketch3D`` is one FeaturePython whose shape is a compound of free 3D
elements: lines, polylines, interpolating splines and points. Each point is
either free ``[x, y, z]`` or a snap that stays live:

- ``{"vertex": "Obj.VertexN"}``: coincident with a model vertex;
- ``{"edge": "Obj.EdgeN", "t": 0..1}`` (or ``"near": [x, y, z]``, resolved to ``t`` when the
  point is made): on an edge, at that fraction of its parameter range;
- ``{"face": "Obj.FaceN", "near": [...]}``: on a face (stored as the face's u, v);
- ``{"plane": "Datum" | "Obj.FaceN", "uv": [u, v]}`` or ``"point": [x, y, z]`` (projected):
  on a datum plane or a planar face.

Specs are stored as JSON in ``Definition`` and the referenced objects are also linked in
``References``, so a recompute follows the source geometry (wherever its App::Part or Body stands; positions
given to the operations are places in the model, BUG-4826); a source that is gone makes the
recompute fail naming the element and point. The compound's edges are ordinary ``Obj.EdgeN``
edges, so a 3D sketch is a sweep path or a boundary curve as it stands.

``CAD.SKETCH3D.CREATE`` builds one; ``CAD.SKETCH3D.EDIT`` adds an element, moves one point,
deletes an element, or adds / removes a constraint (each one undo step). Constraints (BUG-950) tie the
sketch's own points and segments: coincident, fix, length, axis (parallel to X/Y/Z), parallel,
perpendicular and angle. They are stored in ``Constraints`` and solved on every edit and recompute by
moving the free points as little as possible (snapped points follow their sources), so a free point
coincident with a snapped one follows the model too. The parsing at the top is pure and unit-tested.
"""

from __future__ import annotations

import json

from ..facade.envelope import OperationArtifact
from ..facade.params import input_error
from .curves import _Proxy, _proxy_view, parse_ref
from .handlers import GeometryError, _doc, _foamcad, _object, _recompute, _record, _require
from .units import UnitError, to_deg, to_mm

ELEMENT_KINDS = ("line", "polyline", "spline", "point")
EDIT_ACTIONS = ("add", "move_point", "delete", "constrain", "unconstrain")
#: The snap keys of a point spec, one per kind.
SNAP_KINDS = ("vertex", "edge", "face", "plane")
#: Starts ``Frames`` of a sketch whose shape was made since BUG-4826 (points of geometry in a moved Part stand right).
_FRAMES_MARK = "placed;"
#: Gap (mm) between a snapped point and its entity that a check accepts.
SNAP_TOLERANCE_MM = 1e-7
_SPEC_KEYS = {"vertex": ("vertex",), "edge": ("edge", "t", "near"), "face": ("face", "near", "uv"),
              "plane": ("plane", "uv", "point")}


def _num(value, what="point"):
    if isinstance(value, bool):
        raise GeometryError(f"{what} must be 3 numbers [x, y, z]; got {value!r}")
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(to_mm(value))
    except (UnitError, TypeError, ValueError, AttributeError):
        raise GeometryError(f"{what} must be 3 numbers [x, y, z]; got {value!r}") from None


def _xyz(value, what="point"):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise GeometryError(f"{what} must be 3 numbers [x, y, z]; got {value!r}")
    return [_num(c, what) for c in value]


def _ref(text, kind, what):
    try:
        name, sub = parse_ref(text, (kind,) if kind else ("Edge", "Face", "Vertex"))
    except GeometryError as exc:
        raise GeometryError(f"{what}: {exc}") from None
    if kind and not sub:
        raise GeometryError(f"{what}: {text!r} must name a {kind}, e.g. 'Object.{kind}1'")
    return f"{name}.{sub}" if sub else name


def parse_point(spec):
    """A point spec -> its normalised dict, or a GeometryError saying what is wrong with it."""
    if isinstance(spec, (list, tuple)):
        return {"kind": "free", "xyz": _xyz(spec)}
    if not isinstance(spec, dict):
        raise GeometryError(f"a point is [x, y, z] or a snap dict (vertex, edge, face or plane); got {spec!r}")
    snaps = [k for k in SNAP_KINDS if k in spec]
    if len(snaps) != 1:
        raise GeometryError(f"a snapped point names exactly one of {', '.join(SNAP_KINDS)}; got {sorted(spec) or 'nothing'}")
    kind = snaps[0]
    stray = sorted(set(spec) - set(_SPEC_KEYS[kind]))
    if stray:
        raise GeometryError(f"{', '.join(stray)} does not apply to a {kind} snap")
    if kind == "vertex":
        return {"kind": "vertex", "ref": _ref(spec["vertex"], "Vertex", "vertex")}
    if kind == "edge":
        ref = _ref(spec["edge"], "Edge", "edge")
        if "t" in spec:
            t = _num(spec["t"], "t")
            if not 0.0 <= t <= 1.0:
                raise GeometryError(f"t must be within 0..1 of the edge's parameter range; got {t:g}")
            return {"kind": "edge", "ref": ref, "t": t}
        if "near" in spec:
            return {"kind": "edge", "ref": ref, "near": _xyz(spec["near"], "near")}
        raise GeometryError("an edge snap needs t or near")
    if kind == "face":
        ref = _ref(spec["face"], "Face", "face")
        if "uv" in spec:
            uv = spec["uv"]
            if not isinstance(uv, (list, tuple)) or len(uv) != 2:
                raise GeometryError(f"uv must be 2 numbers; got {uv!r}")
            return {"kind": "face", "ref": ref, "uv": [_num(c, "uv") for c in uv]}
        if "near" in spec:
            return {"kind": "face", "ref": ref, "near": _xyz(spec["near"], "near")}
        raise GeometryError("a face snap needs near (a point on or beside the face)")
    ref = _ref(spec["plane"], None, "plane")
    if "uv" in spec:
        uv = spec["uv"]
        if not isinstance(uv, (list, tuple)) or len(uv) != 2:
            raise GeometryError(f"uv must be 2 numbers; got {uv!r}")
        return {"kind": "plane", "ref": ref, "uv": [_num(c, "uv") for c in uv]}
    if "point" in spec:
        return {"kind": "plane", "ref": ref, "point": _xyz(spec["point"], "point")}
    raise GeometryError("a plane snap needs uv or point")


def spec_refs(spec):
    """The (object name, sub-element) pairs a normalised point spec depends on."""
    if spec.get("kind") == "free":
        return []
    name, sub = parse_ref(spec["ref"])
    return [(name, sub)]


def parse_element(element):
    """An element dict -> {"kind", "points": [normalised specs], "closed"}."""
    if not isinstance(element, dict) or element.get("kind") not in ELEMENT_KINDS:
        raise GeometryError(f"an element needs a kind, one of {', '.join(ELEMENT_KINDS)}; got "
                            f"{element.get('kind') if isinstance(element, dict) else element!r}")
    kind = element["kind"]
    points = element.get("points")
    if not isinstance(points, (list, tuple)):
        raise GeometryError(f"a {kind} needs a list of points")
    closed = bool(element.get("closed", False))
    if kind == "line" and len(points) != 2:
        raise GeometryError(f"a line takes exactly 2 points; got {len(points)}")
    if kind == "point" and len(points) != 1:
        raise GeometryError(f"a point element takes exactly 1 point; got {len(points)}")
    if kind in ("polyline", "spline") and len(points) < 2:
        raise GeometryError(f"a {kind} needs at least 2 points; got {len(points)}")
    if closed and kind not in ("polyline", "spline"):
        raise GeometryError(f"closed applies to a polyline or spline, not a {kind}")
    if closed and len(points) < 3:
        raise GeometryError(f"a closed {kind} needs at least 3 points; got {len(points)}")
    return {"kind": kind, "points": [parse_point(p) for p in points], "closed": closed}


# ------------------------------------------------------------------ kernel side


def _frame_of(obj):
    """The world placement of the frame a 3D sketch *obj* stores its points in, None for the world: that of its
    containers, or of those it was in when it was drawn (`containers.move_to`; its Placement makes up for it)."""
    from .partdesign import container_frame  # noqa: PLC0415

    if not hasattr(obj, "getParentGeoFeatureGroup"):
        return None
    frame = container_frame(obj)
    if hasattr(obj, "InputsShift"):
        frame = frame.multiply(obj.InputsShift)
    return None if frame.isIdentity() else frame


def _relative(obj, frame):
    """What takes a point of *obj*'s shape into *frame* (None: the world); None when nothing does."""
    from .partdesign import container_frame  # noqa: PLC0415

    if not hasattr(obj, "getParentGeoFeatureGroup"):
        own = None
    else:
        own = container_frame(obj)
        own = None if own.isIdentity() else own
    if frame is None:
        return own
    into = frame.inverse() if own is None else frame.inverse().multiply(own)
    return None if into.isIdentity(1e-9) else into


def _placed(spec, placement):
    """A normalised point spec with the positions it holds taken through *placement* (None: as it is)."""
    out = dict(spec)
    for key in ("xyz", "near", "point"):
        if placement is not None and key in out:
            p = placement.multVec(_foamcad().Vector(*out[key]))
            out[key] = [p.x, p.y, p.z]
    return out


def _element_of(doc, ref):
    name, sub = parse_ref(ref)
    obj = doc.getObject(name)
    if obj is None:
        raise ValueError(f"{name!r} is not in the document")
    if not sub:
        return obj, None
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        raise ValueError(f"{name} has no shape")
    try:
        return obj, shape.getElement(sub)
    except Exception:  # noqa: BLE001 - OCC raises several types
        raise ValueError(f"{ref} does not exist (topology changed?)") from None


def _plane_frame(doc, ref, frame):
    """(origin, x axis, y axis, normal) of a datum plane object or a planar face, in *frame* (None: the world)."""
    FoamApp = _foamcad()
    obj, element = _element_of(doc, ref)
    if element is not None:
        surface = getattr(element, "Surface", None)
        if surface is None or surface.TypeId != "Part::GeomPlane":
            raise ValueError(f"{ref} is not planar")
        placement, into = FoamApp.Placement(surface.Position, surface.Rotation), _relative(obj, frame)
    else:
        placement = obj.getGlobalPlacement() if hasattr(obj, "getGlobalPlacement") else obj.Placement
        into = None if frame is None else frame.inverse()
    if into is not None:
        placement = into.multiply(placement)
    rotation, origin = placement.Rotation, placement.Base
    V = FoamApp.Vector
    return origin, rotation.multVec(V(1, 0, 0)), rotation.multVec(V(0, 1, 0)), rotation.multVec(V(0, 0, 1))


def resolve_point(doc, spec, frame=None):
    """The 3D position of a normalised point spec, from the document as it is now.

    *frame* is the placement of the frame the spec's own numbers and the answer are in (None: the world)."""
    FoamApp = _foamcad()
    kind = spec["kind"]
    if kind == "free":
        return FoamApp.Vector(*spec["xyz"])
    if kind in ("vertex", "edge", "face"):
        obj, element = _element_of(doc, spec["ref"])
        if kind == "vertex":
            p = element.Point
        elif kind == "edge":
            p = element.valueAt(element.FirstParameter + spec["t"] * (element.LastParameter - element.FirstParameter))
        else:
            p = element.valueAt(*spec["uv"])
        into = _relative(obj, frame)
        return p if into is None else into.multVec(p)
    origin, ex, ey, normal = _plane_frame(doc, spec["ref"], frame)
    if "uv" in spec:
        return origin + ex * spec["uv"][0] + ey * spec["uv"][1]
    p = FoamApp.Vector(*spec["point"])
    return p - normal * (p - origin).dot(normal)


def freeze_point(doc, spec, frame=None):
    """*spec* with ``near`` resolved to the parameter it stands for, and the snap distance (mm); *frame* as in
    `resolve_point`."""
    FoamApp = _foamcad()
    if spec["kind"] in ("edge", "face") and "near" in spec:
        near = FoamApp.Vector(*spec["near"])
        obj, element = _element_of(doc, spec["ref"])
        into = _relative(obj, frame)
        local = near if into is None else into.inverse().multVec(near)
        if spec["kind"] == "edge":
            u = element.Curve.parameter(local)
            u = min(max(u, element.FirstParameter), element.LastParameter)
            span = element.LastParameter - element.FirstParameter
            frozen = {"kind": "edge", "ref": spec["ref"], "t": (u - element.FirstParameter) / span}
        else:
            import Part  # noqa: PLC0415

            info = element.distToShape(Part.Vertex(local))[2][0]
            frozen = {"kind": "face", "ref": spec["ref"], "uv": [float(info[2][0]), float(info[2][1])]}
        return frozen, (resolve_point(doc, frozen, frame) - near).Length
    if spec["kind"] == "plane" and "point" in spec:
        return spec, (resolve_point(doc, spec, frame) - FoamApp.Vector(*spec["point"])).Length
    return spec, 0.0


def _points_of(doc, element, index, frame=None):
    out = []
    for n, spec in enumerate(element["points"], 1):
        try:
            out.append(resolve_point(doc, spec, frame))
        except (ValueError, RuntimeError) as exc:
            raise ValueError(f"element {index} ({element['kind']}) point {n}: {exc}") from None
    return out


# ------------------------------------------------------------------ constraints (BUG-950)

#: Constraints between the 3D sketch's own points and segments. A point is [element, point] (1-based), a
#: segment [element, segment] (segment n joins points n and n + 1; a closed polyline's last one closes it).
CONSTRAINT_KINDS = ("coincident", "fix", "length", "axis", "parallel", "perpendicular", "angle", "equal", "tangent")
AXES = ("x", "y", "z")
_SOLVE_TOLERANCE = 1e-9


def _pair(value, what):
    if (not isinstance(value, (list, tuple)) or len(value) != 2
            or any(isinstance(v, bool) or not isinstance(v, int) or v < 1 for v in value)):
        raise GeometryError(f"{what} must be [element, number], both 1-based; got {value!r}")
    return [int(value[0]), int(value[1])]


def _segments(element):
    n = len(element["points"])
    if element["kind"] == "line":
        return 1
    if element["kind"] == "polyline":
        return n if element["closed"] else n - 1
    return 0


def parse_constraint(constraint, elements):
    """A constraint dict -> its normalised form, checked against *elements* (normalised)."""
    if not isinstance(constraint, dict) or constraint.get("kind") not in CONSTRAINT_KINDS:
        raise GeometryError(f"a constraint needs a kind, one of {', '.join(CONSTRAINT_KINDS)}; got "
                            f"{constraint.get('kind') if isinstance(constraint, dict) else constraint!r}")
    kind = constraint["kind"]
    keys = {"coincident": ("a", "b"), "fix": ("a",), "length": ("a", "value"), "axis": ("a", "axis"),
            "parallel": ("a", "b"), "perpendicular": ("a", "b"), "angle": ("a", "b", "value"),
            "equal": ("a", "b"), "tangent": ("a", "b")}[kind]
    stray = sorted(set(constraint) - set(keys) - {"kind", "at"})
    if stray:
        raise GeometryError(f"{', '.join(stray)} does not apply to a {kind} constraint (it takes {', '.join(keys)})")
    out = {"kind": kind}
    on_points = kind in ("coincident", "fix")
    for key in [k for k in ("a", "b") if k in keys]:
        if key not in constraint:
            raise GeometryError(f"a {kind} constraint needs {key}")
        e, n = _pair(constraint[key], key)
        if not 1 <= e <= len(elements):
            raise GeometryError(f"{key}: element {e} does not exist (1..{len(elements)})")
        element = elements[e - 1]
        limit = len(element["points"]) if on_points else _segments(element)
        if kind == "tangent" and element["kind"] == "spline":
            limit = len(element["points"]) - 1      # a spline offers its chords, for a tangent join only
        if not limit:
            raise GeometryError(f"{key}: element {e} is a {element['kind']}; a {kind} constraint takes straight "
                                "segments of a line or polyline")
        if not 1 <= n <= limit:
            raise GeometryError(f"{key}: element {e} has {'points' if on_points else 'segments'} 1..{limit}; got {n}")
        out[key] = [e, n]
    if kind in ("equal", "tangent") and out["a"] == out["b"]:
        raise GeometryError(f"a {kind} constraint joins two different segments")
    if kind == "coincident" and out["a"] == out["b"]:
        raise GeometryError("a coincident constraint joins two different points")
    if kind in ("length", "angle"):
        if "value" not in constraint:
            raise GeometryError(f"a {kind} constraint needs value")
        try:
            value = float(constraint["value"]) if isinstance(constraint["value"], (int, float)) else (
                float(to_mm(constraint["value"])) if kind == "length" else float(to_deg(constraint["value"])))
        except (UnitError, TypeError, ValueError, AttributeError):
            raise GeometryError(f"value must be a {'length' if kind == 'length' else 'angle'}; "
                                f"got {constraint['value']!r}") from None
        if kind == "length" and not value > 0:
            raise GeometryError("a length must be greater than zero")
        if kind == "angle" and not 0.0 <= value <= 180.0:
            raise GeometryError("an angle must be 0..180 degrees")
        out["value"] = value
    if kind == "axis":
        axis = str(constraint.get("axis", "")).lower()
        if axis not in AXES:
            raise GeometryError(f"axis must be x, y or z; got {constraint.get('axis')!r}")
        out["axis"] = axis
    if kind == "fix" and "at" in constraint:
        out["at"] = _xyz(constraint["at"], "at")
    return out


def _segment_ends(element, n):
    count = len(element["points"])
    return n - 1, n % count


def solve_points(elements, positions, constraints):
    """Move the free points of *positions* (one list of [x, y, z] per element) as little as possible so every
    constraint holds. Snapped points stay where their source puts them. Returns (positions, dof).

    Damped Gauss-Newton with minimum-norm (least-squares) steps: redundant constraints that agree are
    accepted, conflicting ones leave a residual and raise GeometryError naming the worst one.
    """
    import numpy as np  # noqa: PLC0415

    free = {}
    for e, element in enumerate(elements):
        for p, spec in enumerate(element["points"]):
            if spec["kind"] == "free":
                free[(e, p)] = len(free)
    x0 = np.array([c for (e, p) in free for c in positions[e][p]], dtype=float)

    def point(x, e, p):
        k = free.get((e, p))
        return x[3 * k:3 * k + 3] if k is not None else np.asarray(positions[e][p], dtype=float)

    def direction(x, ref):
        e, n = ref[0] - 1, ref[1]
        i, j = _segment_ends(elements[e], n)
        return point(x, e, j) - point(x, e, i)

    def residual(x):
        out = []
        for c in constraints:
            kind = c["kind"]
            if kind == "coincident":
                out.extend(point(x, c["a"][0] - 1, c["a"][1] - 1) - point(x, c["b"][0] - 1, c["b"][1] - 1))
            elif kind == "fix":
                out.extend(point(x, c["a"][0] - 1, c["a"][1] - 1) - np.asarray(c["at"], dtype=float))
            elif kind == "length":
                out.append(np.linalg.norm(direction(x, c["a"])) - c["value"])
            elif kind == "axis":
                d = direction(x, c["a"])
                scale_ = max(np.linalg.norm(d), 1e-12)
                out.extend(d[k] / scale_ for k in range(3) if AXES[k] != c["axis"])
            else:
                a, b = direction(x, c["a"]), direction(x, c["b"])
                na, nb = max(np.linalg.norm(a), 1e-12), max(np.linalg.norm(b), 1e-12)
                if kind == "parallel":
                    out.extend(np.cross(a, b) / (na * nb))
                elif kind == "equal":
                    out.append(na - nb)
                elif kind == "tangent":
                    out.extend(a / na - b / nb)         # same unit direction: G1 across the joint
                elif kind == "perpendicular":
                    out.append(float(np.dot(a, b)) / (na * nb))
                else:
                    out.append(float(np.dot(a, b)) / (na * nb) - np.cos(np.radians(c["value"])))
        return np.array(out, dtype=float)

    def jacobian(x):
        h = 1e-7
        cols = []
        for k in range(len(x)):
            step = np.zeros_like(x)
            step[k] = h
            cols.append((residual(x + step) - residual(x - step)) / (2 * h))
        return np.array(cols).T if cols else np.zeros((len(residual(x)), 0))

    x = x0.copy()
    r = residual(x)
    for _ in range(100):
        if not len(r) or np.max(np.abs(r)) < _SOLVE_TOLERANCE or not len(x):
            break
        J = jacobian(x)
        step = np.linalg.lstsq(J, -r, rcond=1e-8)[0]  # drop directions no point can move (a unit-vector residual has one)
        t = 1.0
        while t > 1e-4:  # damp the step until the residual falls
            trial = residual(x + t * step)
            if np.linalg.norm(trial) < np.linalg.norm(r):
                break
            t *= 0.5
        x = x + t * step
        r = residual(x)
    worst = float(np.max(np.abs(r))) if len(r) else 0.0
    if worst > 1e-6:
        raise GeometryError(f"the 3D sketch constraints cannot all hold (largest residual {worst:.3g}); "
                            "remove a conflicting constraint")
    rank = int(np.linalg.matrix_rank(jacobian(x), tol=1e-6)) if len(x) and len(r) else 0
    out = [list(map(list, element_positions)) for element_positions in positions]
    for (e, p), k in free.items():
        out[e][p] = [float(v) for v in x[3 * k:3 * k + 3]]
    return out, len(x) - rank


def build_shape(doc, elements, constraints=(), frame=None):
    """The compound of *elements* (normalised) and the edge count of each, in order; *constraints*
    (normalised) are solved first, moving free points only. *frame* is the 3D sketch's own (`_frame_of`)."""
    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    resolved = [_points_of(doc, element, index, frame) for index, element in enumerate(elements, 1)]
    if constraints:
        solved, _dof = solve_points(elements, [[(p.x, p.y, p.z) for p in pts] for pts in resolved], constraints)
        resolved = [[FoamApp.Vector(*p) for p in pts] for pts in solved]
    shapes, counts = [], []
    for index, (element, pts) in enumerate(zip(elements, resolved), 1):
        for a, b in zip(pts, pts[1:] + ([pts[0]] if element["closed"] else [])):
            if (a - b).Length < 1e-7:
                raise ValueError(f"element {index} ({element['kind']}): two consecutive points coincide "
                                 f"at {tuple(round(c, 6) for c in a)}")
        kind = element["kind"]
        if kind == "point":
            shape = Part.Vertex(pts[0])
        elif kind == "line":
            shape = Part.makeLine(pts[0], pts[1])
        elif kind == "polyline":
            shape = Part.makePolygon(pts + ([pts[0]] if element["closed"] else []))
        else:
            curve = Part.BSplineCurve()
            curve.interpolate(Points=pts, PeriodicFlag=element["closed"])
            shape = curve.toShape()
        shapes.append(shape)
        counts.append(len(shape.Edges))
    return Part.makeCompound(shapes), counts


def _constraints_property(obj):
    if not hasattr(obj, "Constraints"):
        obj.addProperty("App::PropertyString", "Constraints", "Sketch3D",
                        "Constraints between the sketch's own points and segments (JSON); solved on recompute")
        obj.Constraints = "[]"


def constraints_of(obj):
    """The normalised constraints stored on a 3D sketch ([] for one made before BUG-950)."""
    raw = getattr(obj, "Constraints", "") or "[]"
    try:
        value = json.loads(raw)
    except ValueError:
        return []
    return value if isinstance(value, list) else []


class Sketch3DFeature(_Proxy):
    """FeaturePython: a compound of 3D elements whose snapped points follow their sources."""

    @staticmethod
    def setup(obj, elements, links):
        obj.addProperty("App::PropertyString", "Definition", "Sketch3D", "Elements and point specs (JSON)")
        obj.addProperty("App::PropertyLinkSubList", "References", "Sketch3D",
                        "Objects the snapped points depend on")
        obj.addProperty("App::PropertyString", "Frames", "Sketch3D", "Where the sources stood at the last recompute", 4)
        _constraints_property(obj)
        obj.Definition = json.dumps(elements)
        obj.References = links
        Sketch3DFeature(obj)

    @staticmethod
    def _frames(obj):
        """Where the datum planes the points snap to are now (an App::Plane has no Shape to touch), and the containers
        of the other sources when they are not this sketch's own (BUG-4826: moving a Part touches no shape in it)."""
        out, frame = [], _frame_of(obj)
        for source, subs in obj.References:
            if not subs or not subs[0]:
                placement = source.getGlobalPlacement() if hasattr(source, "getGlobalPlacement") else source.Placement
                if frame is not None:
                    placement = frame.inverse().multiply(placement)
            else:
                placement = _relative(source, frame)
            if placement is not None:
                out.append(f"{source.Name}:{placement.toMatrix()}")
        return ";".join(out)

    def mustExecute(self, obj):
        return hasattr(obj, "Frames") and obj.Frames.removeprefix(_FRAMES_MARK) != self._frames(obj)

    def onDocumentRestored(self, obj):
        super().onDocumentRestored(obj)
        self._from_older_version(obj)

    def _from_older_version(self, obj):
        """BUG-4826: a file saved before it holds this sketch where geometry in a moved Part does not stand.

        A sketch nothing is built on is put right here: a change made while a file opens does not mark the document.
        One that something is built on is left to the next recompute, which moves both (here the other would stay
        behind), and the person is told before the model jumps."""
        if not hasattr(obj, "Frames") or obj.Frames.startswith(_FRAMES_MARK):
            return
        frame = _frame_of(obj)
        if frame is None and all(_relative(source, None) is None for source, _subs in obj.References):
            return
        try:
            shape, _counts = build_shape(obj.Document, json.loads(obj.Definition), constraints_of(obj), frame)
        except Exception:  # noqa: BLE001 - a source is gone; the recompute says which
            return
        if len(shape.Vertexes) == len(obj.Shape.Vertexes) and all(
                (a.Point - b.Point).Length < 1e-6 for a, b in zip(shape.Vertexes, obj.Shape.Vertexes)):
            return
        users = [o.Label for o in obj.InList if not o.hasExtension("App::GroupExtension")]
        said = f"3D sketch {obj.Label}: an older version of FoamCAD put it beside the geometry it is snapped to. "
        if users:
            said += f"The next recompute moves it, and what is built on it ({', '.join(users)}), to the right place.\n"
        else:
            obj.Shape = shape
            said += "It now stands in the right place.\n"
        _foamcad().Console.PrintWarning(said)

    def execute(self, obj):
        obj.Shape, _counts = build_shape(obj.Document, json.loads(obj.Definition), constraints_of(obj),
                                         _frame_of(obj))
        if hasattr(obj, "Frames"):
            obj.Frames = _FRAMES_MARK + self._frames(obj)


def _links(doc, elements, own):
    """[(object, [sub])] for every snapped point, each object once per sub (a whole object takes [""])."""
    seen, out = set(), []
    for element in elements:
        for spec in element["points"]:
            for name, sub in spec_refs(spec):
                if name == own:
                    raise GeometryError(f"a 3D sketch cannot snap to itself ({name})")
                if (name, sub) not in seen:
                    seen.add((name, sub))
                    out.append((doc.getObject(name), [sub] if sub else [""]))
    return out


def _freeze_element(ctx, element, frame=None):
    """Normalise an element and resolve its snaps now; returns (element, snap report). *frame* as in `resolve_point`."""
    doc = _doc(ctx)
    element = parse_element(element)
    snaps, frozen = [], []
    for n, spec in enumerate(element["points"], 1):
        if spec["kind"] != "free":
            for name, _sub in spec_refs(spec):
                if doc.getObject(name) is None:
                    raise input_error(GeometryError(f"point {n}: {spec['ref']!r} is not in the document"))
        try:
            spec, distance = freeze_point(doc, spec, frame)
            resolve_point(doc, spec, frame)
        except (ValueError, RuntimeError) as exc:
            raise GeometryError(f"point {n}: {exc}") from None
        frozen.append(spec)
        if spec["kind"] != "free":
            snaps.append({"point": n, "kind": spec["kind"], "ref": spec["ref"],
                          "distance_mm": round(distance, 9)})
    element["points"] = frozen
    return element, snaps


_CONSTRAINT = {"vertex": "coincident", "edge": "on_edge", "face": "on_face", "plane": "on_plane"}


def _report(obj, elements, counts, snaps):
    edge_at = 0
    listed = []
    for index, (element, count) in enumerate(zip(elements, counts), 1):
        first = edge_at + 1
        edge_at += count
        listed.append({"element": index, "kind": element["kind"], "closed": element["closed"],
                       "points": len(element["points"]),
                       "edges": [f"{obj.Name}.Edge{i}" for i in range(first, edge_at + 1)]})
    constraints = [{"element": e, "point": s["point"], "constraint": _CONSTRAINT[s["kind"]], "ref": s["ref"]}
                   for e, element_snaps in snaps.items() for s in element_snaps]
    return {"object": obj.Name, "elements": listed, "constraints": constraints,
            "snap_distance_max_mm": max([s["distance_mm"] for v in snaps.values() for s in v] or [0.0])}


def _solved(doc, elements, constraints, frame=None):
    """*elements* with their free points moved to where *constraints* put them, and the free DOF left."""
    if not constraints:
        return elements, None
    positions = [[(p.x, p.y, p.z) for p in _points_of(doc, element, index, frame)]
                 for index, element in enumerate(elements, 1)]
    solved, dof = solve_points(elements, positions, constraints)
    out = []
    for element, pts in zip(elements, solved):
        specs = [{"kind": "free", "xyz": [round(c, 12) for c in pt]} if spec["kind"] == "free" else spec
                 for spec, pt in zip(element["points"], pts)]
        out.append({**element, "points": specs})
    return out, dof


def solved_points(doc, obj):
    """``[(kind, closed, [(x, y, z), ...]), ...]``: each element of the 3D sketch *obj* with its points where
    the constraints put them, in model coordinates (1-based order as the edit operation numbers them).

    Read-only; the GUI's pick-to-number reads this (PLAN-021 A4-18).
    """
    elements = [parse_element({**e, "points": [_unparse(s) if isinstance(s, dict) else s for s in e["points"]]})
                for e in json.loads(getattr(obj, "Definition", "") or "[]")]
    frame = _frame_of(obj)
    solved, _dof = _solved(doc, elements, constraints_of(obj), frame)
    out = []
    for i, e in enumerate(solved, 1):
        points = _points_of(doc, e, i, frame)
        out.append((e["kind"], e["closed"], [(p.x, p.y, p.z) for p in (
            points if frame is None else [frame.multVec(p) for p in points])]))
    return out


def _update(ctx, obj, elements, created, constraints=None):
    doc = _doc(ctx)
    if constraints is not None:
        _constraints_property(obj)
        obj.Constraints = json.dumps(constraints)
    obj.Definition = json.dumps(elements)
    obj.References = _links(doc, elements, obj.Name)
    _recompute(ctx, obj)
    _record(ctx, obj, created=created)


def _snaps_of(ctx, elements_in):
    out, snaps = [], {}
    for index, element in enumerate(elements_in, 1):
        try:
            frozen, found = _freeze_element(ctx, element)
        except GeometryError as exc:
            raise GeometryError(f"element {index}: {exc}") from None
        out.append(frozen)
        snaps[index] = found
    return out, snaps


def sketch3d_create(ctx) -> None:
    """CAD.SKETCH3D.CREATE (SK-7): a 3D sketch of lines, polylines, splines and points with snaps."""
    params = ctx.command.params
    given = _require(ctx, "elements")
    if not isinstance(given, (list, tuple)) or not given:
        raise GeometryError("elements must be a non-empty list of {kind, points, closed}")
    elements, snaps = _snaps_of(ctx, given)
    doc = _doc(ctx)
    obj = doc.addObject("Part::FeaturePython", params.get("name", "Sketch3D"))
    Sketch3DFeature.setup(obj, elements, _links(doc, elements, obj.Name))
    _proxy_view(obj)
    from .partdesign import join_container  # noqa: PLC0415

    join_container(ctx, obj)  # a sketch on one App::Part goes into it, and its own numbers with it
    frame = _frame_of(obj)
    if frame is not None:
        elements = [{**e, "points": [_placed(s, frame.inverse()) for s in e["points"]]} for e in elements]
        obj.Definition = json.dumps(elements)
    try:
        _recompute(ctx, obj)
    except GeometryError:
        doc.removeObject(obj.Name)
        raise
    _record(ctx, obj)
    _shape, counts = build_shape(doc, elements, frame=frame)
    ctx.artifacts.append(OperationArtifact(kind="sketch3d", payload=_report(obj, elements, counts, snaps)))


def _edit_target(ctx):
    obj = _object(ctx, _require(ctx, "target"))
    if not isinstance(getattr(obj, "Proxy", None), Sketch3DFeature):
        raise input_error(GeometryError(f"CAD.SKETCH3D.EDIT edits a 3D sketch made by CAD.SKETCH3D.CREATE; "
                                        f"{obj.Name} is a {obj.TypeId}"))
    return obj


def _index(value, name, count):
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= count:
        raise GeometryError(f"{name} must be a 1-based index 1..{count}; got {value!r}")
    return value


def sketch3d_edit(ctx) -> None:
    """CAD.SKETCH3D.EDIT: add an element, move one point, delete an element, or add / remove a constraint
    between the sketch's own points and segments (BUG-950: solved on every edit and recompute)."""
    params = ctx.command.params
    obj = _edit_target(ctx)
    action = str(_require(ctx, "action")).lower()
    if action not in EDIT_ACTIONS:
        raise GeometryError(f"action {action!r} is not supported; use {', '.join(EDIT_ACTIONS)}")
    uses = {"add": ("element",), "move_point": ("element", "point", "to"), "delete": ("element",),
            "constrain": ("constraint",), "unconstrain": ("constraint",)}
    stray = sorted(k for k in ("element", "point", "to", "constraint")
                   if k not in uses[action] and params.get(k) is not None)
    if stray:
        raise GeometryError(f"{', '.join(stray)} {'does' if len(stray) == 1 else 'do'} not apply to {action}")
    elements = json.loads(obj.Definition)
    for element in elements:
        element["points"] = list(element["points"])
    snaps = {}
    constraints = constraints_of(obj)
    doc = _doc(ctx)
    frame = _frame_of(obj)  # the numbers given are places in the model, the stored ones are in this frame
    into = None if frame is None else frame.inverse()
    if action == "add":
        element = _require(ctx, "element")
        try:
            element = parse_element(element)
            element["points"] = [_unparse(_placed(s, into)) for s in element["points"]]
            frozen, found = _freeze_element(ctx, element, frame)
        except GeometryError as exc:
            raise GeometryError(f"element: {exc}") from None
        elements.append(frozen)
        snaps[len(elements)] = found
    elif action == "move_point":
        index = _index(_require(ctx, "element"), "element", len(elements))
        element = elements[index - 1]
        point = _index(_require(ctx, "point"), "point", len(element["points"]))
        probe = {"kind": element["kind"], "points": list(element["points"]), "closed": element["closed"]}
        try:
            probe["points"][point - 1] = _placed(parse_point(_require(ctx, "to")), into)
            frozen, found = _freeze_element(ctx, {**probe, "points": [_unparse(s) for s in probe["points"]]}, frame)
        except GeometryError as exc:
            raise GeometryError(f"to: {exc}") from None
        elements[index - 1] = frozen
        snaps[index] = [s for s in found if s["point"] == point]
    elif action == "delete":
        index = _index(_require(ctx, "element"), "element", len(elements))
        if len(elements) == 1:
            raise GeometryError("a 3D sketch needs at least one element; delete the object instead")
        del elements[index - 1]
        kept = []
        for c in constraints:  # constraints on the deleted element go; later elements move down one
            refs = [c[k] for k in ("a", "b") if k in c]
            if any(r[0] == index for r in refs):
                continue
            kept.append({**c, **{k: [c[k][0] - (c[k][0] > index), c[k][1]] for k in ("a", "b") if k in c}})
        constraints = kept
    elif action == "constrain":
        given = _require(ctx, "constraint")
        try:
            constraint = parse_constraint(given, elements)
        except GeometryError as exc:
            raise GeometryError(f"constraint: {exc}") from None
        if constraint["kind"] == "fix" and "at" not in constraint:
            e, n = constraint["a"]
            if elements[e - 1]["points"][n - 1]["kind"] != "free":
                raise GeometryError(f"constraint: point {n} of element {e} is snapped; it already follows its source")
            current, _dof = _solved(doc, elements, constraints, frame)
            constraint["at"] = list(current[e - 1]["points"][n - 1]["xyz"])
        elif constraint["kind"] == "fix":
            constraint["at"] = _placed({"point": constraint["at"]}, into)["point"]
        constraints = constraints + [constraint]
    else:
        number = _require(ctx, "constraint")
        if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= len(constraints):
            raise GeometryError(f"constraint must be the 1-based number of a constraint (1..{len(constraints)})"
                                if constraints else f"{obj.Name} has no constraints to remove")
        constraints = constraints[:number - 1] + constraints[number:]
    elements, dof = _solved(doc, elements, constraints, frame)
    _update(ctx, obj, elements, created=False, constraints=constraints)
    _shape, counts = build_shape(doc, elements, constraints, frame)
    payload = _report(obj, elements, counts, snaps)
    payload["action"] = action
    said = [{**c, "at": _placed({"point": c["at"]}, frame)["point"]} if "at" in c else c for c in constraints]
    payload["solver"] = {"constraints": [dict(c, number=i) for i, c in enumerate(said, 1)],
                         "dof": dof}
    ctx.artifacts.append(OperationArtifact(kind="sketch3d", payload=payload))


def _unparse(spec):
    """A normalised spec back in its input form (so an element can be re-parsed after one point changes)."""
    kind = spec["kind"]
    if kind == "free":
        return list(spec["xyz"])
    key = {"vertex": "vertex", "edge": "edge", "face": "face", "plane": "plane"}[kind]
    return {key: spec["ref"], **{k: v for k, v in spec.items() if k not in ("kind", "ref")}}


SKETCH3D_HANDLERS = {
    "CAD.SKETCH3D.CREATE": sketch3d_create,
    "CAD.SKETCH3D.EDIT": sketch3d_edit,
}
