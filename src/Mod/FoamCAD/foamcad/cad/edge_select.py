# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2516: pick the edges of a fillet or chamfer by what they are, not by their number.

``CAD.FILLET`` / ``CAD.CHAMFER`` took edges only as 1-based numbers of the base shape.  An automated client
cannot know those numbers before the model exists, and they belong to one state of the model.  ``select`` names
the edges by rules on their geometry (``curve``, ``direction``, ``normals`` of the faces they join,
``convexity``, ``radius``, length bounds, ``extreme``).  The rules are kept on the feature
(``FoamCADEdgeSelect``) and applied again to the rebuilt base after every PARAM.SET / PARAM.REGENERATE /
CAD.FEATURE.SET that rebuilds it, so the inner bend of an L plate stays rounded whatever its edge number becomes.

Each rule must match as many edges as it did when the feature was made (or exactly ``count``; ``count: "all"``
takes any number from one up).  A rebuilt base on which a rule matches another number is refused in plain
words, never rounded somewhere else.
"""

from __future__ import annotations

import json
import math

from ..facade.params import input_error
from .handlers import GeometryError, _object, _seam_indices

#: Hidden property holding the rules (JSON: ``{"rules": [...], "counts": [...]}``).
PROP = "FoamCADEdgeSelect"
#: Feature types whose edges a selector drives.
PART_BLENDS = ("Part::Fillet", "Part::Chamfer")
DRESSUPS = ("PartDesign::Fillet", "PartDesign::Chamfer")
#: Rule keys.  Lengths are mm (Quantities are converted by the caller's schema check, plain numbers are mm).
KEYS = ("curve", "direction", "normals", "convexity", "radius", "min_length", "max_length", "extreme", "count")
_AXES = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}
#: A direction or a face normal matches within this angle.
ANGLE_TOL_DEG = 1.0
CONVEXITIES = ("concave", "convex")
COUNT_ALL = ("all",)


def _fail(op: str, text: str):
    return input_error(GeometryError(f"{op}: select: {text}"))


def _mm(op: str, value, key: str) -> float:
    from .units import to_mm  # noqa: PLC0415

    try:
        return float(to_mm(value))
    except Exception as exc:  # noqa: BLE001
        raise _fail(op, f"{key} must be a length ({exc})") from None


def _vector(op: str, value, key: str) -> list:
    """A unit vector from 'X' / '+y' / '-z' or [x, y, z]."""
    if isinstance(value, str):
        text = value.strip().lower()
        sign = -1.0 if text.startswith("-") else 1.0
        axis = _AXES.get(text.lstrip("+-"))
        if axis is None:
            raise _fail(op, f"{key} {value!r} is not an axis; use X, Y, Z (signed: '+x', '-z') or [x, y, z]")
        return [sign * c for c in axis]
    try:
        vec = [float(getattr(c, "value", c)) for c in value]
    except Exception:  # noqa: BLE001
        vec = []
    norm = math.sqrt(sum(c * c for c in vec)) if len(vec) == 3 else 0.0
    if not norm:
        raise _fail(op, f"{key} {value!r} is not a direction; use X, Y, Z (signed: '+x', '-z') or a non-zero [x, y, z]")
    return [c / norm for c in vec]


def parse(op: str, select) -> list:
    """The rules of ``select`` (a mapping or a list of mappings), normalised to plain JSON values."""
    raw = [select] if isinstance(select, dict) else list(select) if isinstance(select, (list, tuple)) else None
    if not raw:
        raise _fail(op, "give one rule {curve, direction, normals, convexity, ...} or a non-empty list of them")
    rules = []
    for number, given in enumerate(raw, 1):
        if not isinstance(given, dict) or not given:
            raise _fail(op, f"rule {number} must be a non-empty mapping")
        unknown = sorted(set(given) - set(KEYS))
        if unknown:
            raise _fail(op, f"rule {number} has unknown key(s) {unknown}; known: {list(KEYS)}")
        rule: dict = {}
        if given.get("curve") is not None:
            rule["curve"] = str(given["curve"]).strip().lower()
        if given.get("direction") is not None:
            rule["direction"] = _vector(op, given["direction"], "direction")
        if given.get("normals") is not None:
            normals = given["normals"]
            if isinstance(normals, str) or not isinstance(normals, (list, tuple)) or not normals:
                raise _fail(op, f"rule {number}: normals must be a list of one or two axes or vectors")
            if len(normals) == 3 and all(isinstance(c, (int, float)) for c in normals):
                normals = [normals]
            if len(normals) > 2:
                raise _fail(op, f"rule {number}: an edge joins at most two faces; normals lists {len(normals)}")
            rule["normals"] = [_vector(op, n, "normals") for n in normals]
        if given.get("convexity") is not None:
            convexity = str(given["convexity"]).strip().lower()
            if convexity not in CONVEXITIES:
                raise _fail(op, f"rule {number}: convexity must be 'concave' or 'convex', not {given['convexity']!r}")
            rule["convexity"] = convexity
        for key in ("radius", "min_length", "max_length"):
            if given.get(key) is not None:
                rule[key] = _mm(op, given[key], key)
        if given.get("extreme") is not None:
            rule["extreme"] = _vector(op, given["extreme"], "extreme")
        count = given.get("count")
        if count is not None:
            if count != "all" and (isinstance(count, bool) or not isinstance(count, int) or count < 1):
                raise _fail(op, f"rule {number}: count must be a whole number from 1 up or 'all', not {count!r}")
            rule["count"] = count
        if not set(rule) - {"count"}:
            raise _fail(op, f"rule {number} says nothing about the edge (give curve, direction, normals, ...)")
        rules.append(rule)
    return rules


def _angle_ok(a, b) -> bool:
    return abs(a.x * b[0] + a.y * b[1] + a.z * b[2]) >= math.cos(math.radians(ANGLE_TOL_DEG))


def _same_way(a, b) -> bool:
    return a.x * b[0] + a.y * b[1] + a.z * b[2] >= math.cos(math.radians(ANGLE_TOL_DEG))


class _Edges:
    """What the rules ask of each edge of one shape, measured once per edge on first use."""

    def __init__(self, shape):
        self.shape = shape
        self.edges = shape.Edges
        self.seams = _seam_indices(shape)
        self._faces = None

    def faces(self, number):
        if self._faces is None:
            self._faces = {}
            for face in self.shape.Faces:
                for edge in face.Edges:
                    try:
                        index = self.shape.findSubShape(edge)[1]
                    except Exception:  # noqa: BLE001 - an edge OCCT cannot place joins nothing here
                        continue
                    found = self._faces.setdefault(index, [])
                    if not any(face.isSame(f) for f in found):
                        found.append(face)
        return self._faces.get(number, [])

    def midpoint(self, edge):
        first, last = edge.ParameterRange
        return edge.valueAt((first + last) / 2.0)

    def matches(self, number: int, rule: dict) -> bool:
        edge = self.edges[number - 1]
        if number in self.seams:
            return False
        try:
            curve = edge.Curve
        except Exception:  # noqa: BLE001 - a curve type with no Python wrapper matches no curve rule
            curve = None
        kind = type(curve).__name__.lower() if curve is not None else "other"
        if "curve" in rule and rule["curve"] not in kind:
            return False
        if "radius" in rule and abs(float(getattr(curve, "Radius", -1.0)) - rule["radius"]) > 1e-4:
            return False
        if "min_length" in rule and edge.Length < rule["min_length"] - 1e-9:
            return False
        if "max_length" in rule and edge.Length > rule["max_length"] + 1e-9:
            return False
        if "direction" in rule:
            if kind in ("line", "linesegment"):
                axis = curve.Direction
            elif hasattr(curve, "Axis"):
                axis = curve.Axis
            else:
                return False
            if not _angle_ok(axis, rule["direction"]):
                return False
        if "normals" in rule or "convexity" in rule:
            faces = self.faces(number)
            if len(faces) != 2:
                return False
            if "normals" in rule:
                point = self.midpoint(edge)
                normals = []
                for face in faces:
                    try:
                        normals.append(face.normalAt(*face.Surface.parameter(point)))
                    except Exception:  # noqa: BLE001
                        return False
                if not all(any(_same_way(n, want) for n in normals) for want in rule["normals"]):
                    return False
            if "convexity" in rule:
                from .rolling_fillet import concave  # noqa: PLC0415

                found = concave(self.shape, edge)
                if found is None or found != (rule["convexity"] == "concave"):
                    return False
        return True

    def pick(self, rule: dict) -> list:
        found = [n for n in range(1, len(self.edges) + 1) if self.matches(n, rule)]
        if "extreme" in rule and found:
            axis = rule["extreme"]
            height = {n: sum(c * a for c, a in zip(self.midpoint(self.edges[n - 1]), axis)) for n in found}
            box = self.shape.BoundBox
            tol = 1e-6 * max(box.DiagonalLength, 1.0)
            top = max(height.values())
            found = [n for n in found if height[n] >= top - tol]
        return found


def _describe(rule: dict) -> str:
    return json.dumps(rule, sort_keys=True)


def resolve(op: str, shape, rules: list, counts: list | None = None) -> tuple:
    """(1-based edge numbers in rule order, per-rule match counts).  Raises GeometryError when a rule matches no
    edge, or another number of edges than ``count`` / ``counts`` (the number it matched when the feature was made)."""
    edges = _Edges(shape)
    numbers: list = []
    found_counts: list = []
    for position, rule in enumerate(rules):
        found = edges.pick(rule)
        want = rule.get("count")
        if want is None and counts is not None and position < len(counts):
            want = counts[position]
        if not found:
            raise GeometryError(f"{op}: select rule {position + 1} {_describe(rule)} matches no edge of the shape "
                                f"({len(edges.edges)} edges)")
        if want not in (None, "all") and len(found) != int(want):
            raise GeometryError(
                f"{op}: select rule {position + 1} {_describe(rule)} matches {len(found)} edges "
                f"(Edge{', Edge'.join(str(n) for n in found[:8])}{' ...' if len(found) > 8 else ''}) where "
                f"{int(want)} {'is' if rule.get('count') is not None else 'was matched when the feature was made and is'}"
                f" expected; add a rule key (normals, convexity, extreme, ...) that tells them apart")
        found_counts.append(len(found))
        numbers.extend(n for n in found if n not in numbers)
    return numbers, found_counts


def store(obj, rules: list, counts: list) -> None:
    if PROP not in obj.PropertiesList:
        obj.addProperty("App::PropertyString", PROP, "FoamCAD",
                        "Rules that pick this blend's edges (JSON, BUG-2516); applied again after every rebuild")
        obj.setEditorMode(PROP, 2)
    setattr(obj, PROP, json.dumps({"rules": rules,
                                   "counts": [c if r.get("count") is None else r["count"] for r, c in zip(rules, counts)]},
                                  sort_keys=True))


def stored(obj):
    """(rules, counts) kept on *obj*, or None."""
    if PROP not in (getattr(obj, "PropertiesList", None) or ()):
        return None
    try:
        data = json.loads(getattr(obj, PROP) or "{}")
    except ValueError:
        return None
    return (data["rules"], data.get("counts")) if data.get("rules") else None


def base_and_numbers(obj):
    """(base object, current 1-based edge numbers) of a blend feature."""
    if obj.TypeId in PART_BLENDS:
        return obj.Base, [int(e[0]) for e in obj.Edges]
    link = obj.Base
    if not link or link[0] is None:
        return None, []
    return link[0], [int(str(s).rsplit("Edge", 1)[1]) for s in link[1] if "Edge" in str(s)]


def _set_numbers(obj, base, numbers: list) -> None:
    if obj.TypeId in PART_BLENDS:
        sizes = obj.Edges[0][1:]
        obj.Edges = [(n, *sizes) for n in numbers]
    else:
        obj.Base = (base, [f"Edge{n}" for n in numbers])


#: {(document, blend): (base shape key, edge numbers)} after the last resolve, so an unchanged base is not measured
#: again on every recompute.
_RESOLVED: dict = {}


def _shape_key(shape) -> tuple:
    box = shape.BoundBox
    return (shape.hashCode(), len(shape.Edges), round(box.XMin, 9), round(box.YMin, 9), round(box.ZMin, 9),
            round(box.XMax, 9), round(box.YMax, 9), round(box.ZMax, 9))


def selected(doc) -> list:
    """Names of the blends in *doc* that carry select rules."""
    from .handlers import objects_of_types  # noqa: PLC0415 - BUG-2328: the blends only, found in C++

    return [o.Name for o in objects_of_types(doc, PART_BLENDS + DRESSUPS) if PROP in o.PropertiesList]


def follow(doc, names) -> tuple:
    """Apply the stored rules again to the blends among *names* whose base was rebuilt.

    Returns (names whose edges changed, [problem texts]).  The caller recomputes when something changed; a problem
    is a rule that no longer matches its number of edges (the blend keeps its edges and the caller refuses)."""
    changed, problems = [], []
    for name in names:
        obj = doc.getObject(name)
        if obj is None or getattr(obj, "TypeId", "") not in PART_BLENDS + DRESSUPS:
            continue
        kept = stored(obj)
        if kept is None:
            continue
        base, numbers = base_and_numbers(obj)
        shape = getattr(base, "Shape", None)
        if base is None or shape is None or shape.isNull() or not numbers:
            continue
        key = (doc.Name, obj.Name)
        shape_key = _shape_key(shape)
        if _RESOLVED.get(key) == (shape_key, tuple(numbers)):
            continue
        try:
            found, _ = resolve(obj.Label or obj.Name, shape, kept[0], kept[1])
        except GeometryError as exc:
            problems.append(f"{obj.Name}: {exc}")
            continue
        if found != numbers:
            _set_numbers(obj, base, found)
            changed.append(obj.Name)
        _RESOLVED[key] = (shape_key, tuple(found))
    return changed, problems


def follow_or_refuse(doc) -> list:
    """`follow` for every select blend of *doc*; a rule that no longer matches refuses the command (GeometryError)."""
    changed, problems = follow(doc, selected(doc))
    if problems:
        raise GeometryError("; ".join(problems) + ". The previous revision is preserved.")
    return changed


def selecting(inner):
    """Wrap CAD.FILLET / CAD.CHAMFER: ``select`` rules become the edges, and are kept on the created feature."""

    def handler(ctx):
        params = ctx.command.params
        select = params.get("select")
        if select is None:
            return inner(ctx)
        op = ctx.command.command_id
        if params.get("edges") is not None or params.get("faces") is not None:
            raise _fail(op, "give the edges by select or by edges / faces, not both")
        if op == "CAD.FILLET":
            from .fillet_suite import wanted  # noqa: PLC0415

            if wanted(params):
                raise _fail(op, "select works with a constant radius on edges (not with rows, width, full_round, "
                                "method, distances, rho, hold_line, face_fillet, keep_features, setback or propagate)")
        elif str(params.get("mode", "equal")).strip().lower().replace("-", "_") not in ("equal", "two_distances"):
            raise _fail(op, "select works with mode equal or two_distances")
        rules = parse(op, select)
        base = _object(ctx, str(params.get("base")))
        numbers, counts = resolve(op, base.Shape, rules)
        import dataclasses  # noqa: PLC0415

        original = ctx.command
        ctx.command = dataclasses.replace(original, params={**params, "edges": numbers})
        try:
            result = inner(ctx)
        finally:
            ctx.command = original
        doc = ctx.document
        for ref in ctx.created if doc is not None else ():
            obj = doc.getObject(ref.identifier)
            if obj is not None and getattr(obj, "TypeId", "") in PART_BLENDS + DRESSUPS:
                store(obj, rules, counts)
        return result

    handler.__wrapped__ = inner
    handler.__doc__ = inner.__doc__
    return handler


def register(facade) -> None:
    handlers = getattr(facade, "_handlers", {})
    for operation in ("CAD.FILLET", "CAD.CHAMFER"):
        if operation in handlers:
            handlers[operation] = selecting(handlers[operation])
