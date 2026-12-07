# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2498: lasting relations between features of one part (CAD.RELATION.CREATE / LIST / DELETE).

A relation is not solved. It is a record object the document keeps (an ``App::FeaturePython`` with no proxy, kind
and members in its ``Relation`` properties) plus the expressions it writes into its dependents' existing inputs. The
document's own expression engine re-evaluates those at every recompute and saves them with the file, so the relation
holds through edits of the master, PARAM.SET / PARAM.REGENERATE, save and reopen. Creating one is one facade
operation (one undo step); deleting one removes its expressions (the driven inputs keep their current values) and
the record.

Kinds and what each drives (a feature's *axis* is defined by its inputs, see `feature_axis`):

  concentric  features [A, B, ...]: A is the master. A Part revolve's axis is Base + Axis; an extrude's is the line
              through its profile's origin along its direction (Dir); a loft's is the line through its sections'
              origins. A revolve B gets A's whole axis (every component of ``Base`` and ``Axis``). An extrude or
              loft B (parallel to A) gets the two coordinates across A's axis (which must then lie along X, Y or Z)
              of every profile / section ``Placement.Base``.
  equal       sizes ["Obj.path", "Obj.path", ...]: the first is the master; every other size is driven by the
              expression ``<master>``. A path is a property path (``LengthFwd``, ``Angle``, ``Placement.Base.z``)
              or ``Constraints.<name>`` of a sketch's named constraint. All sizes have one dimension.
  symmetric   feature F, plane XY | XZ | YZ: F's axis point's coordinate across the plane is driven to 0 (and an
              extrude along the plane normal is made Symmetric); the result is then checked to be its own mirror
              image, so a profile that is not symmetric about its own origin is refused, not left half-done.
  tangent     curve C (interpolating spline), end start | end, direction "+x".."-z" or [x, y, z], or along A (a
              feature whose axis direction it follows): drives C's StartTangent / EndTangent (BUG-2499), added
              by ``curves.set_tangent`` when the spline was made without one.

Every refusal names the reason in plain words; nothing is committed on a refusal (the facade rolls back).
"""

from __future__ import annotations

import math

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import MISSING_REFERENCE, input_error

KINDS = ("concentric", "equal", "symmetric", "tangent")
#: symmetry plane -> the world axis normal to it
PLANES = {"XY": "z", "XZ": "y", "YZ": "x"}
DIRECTIONS = {"+x": (1.0, 0.0, 0.0), "-x": (-1.0, 0.0, 0.0), "+y": (0.0, 1.0, 0.0),
              "-y": (0.0, -1.0, 0.0), "+z": (0.0, 0.0, 1.0), "-z": (0.0, 0.0, -1.0)}
#: BUG-2499 (lane SPL): the interpolating spline's end-tangent properties. Confirm against curves.py in phase 2.
TANGENT_PROPERTY = {"start": "StartTangent", "end": "EndTangent"}
#: the record's marker property; an object carrying it is a relation
KIND_PROPERTY = "RelationKind"
AXIS_TYPES = ("Part::Revolution", "Part::Extrusion", "Part::Loft", "Part::Cylinder", "Part::Cone")
TOL_MM = 1e-6
TOL_PARALLEL = 1e-9  # 1 - |cos| below this: parallel
TOL_VOLUME = 1e-4    # relative volume difference of a solid and its mirror image


class RelationError(RuntimeError):
    """A relation cannot be created, listed or deleted as asked."""


def _fail(message: str, code: str | None = None):
    from .handlers import GeometryError  # noqa: PLC0415

    error = GeometryError(message)
    return input_error(error, code) if code else input_error(error)


# ------------------------------------------------------------------ pure helpers (unit tested without the kernel)


def axis_letter(direction, tol: float = TOL_PARALLEL) -> str | None:
    """'x', 'y' or 'z' when `direction` lies along that world axis (either sense), else None."""
    x, y, z = (float(c) for c in direction)
    length = math.sqrt(x * x + y * y + z * z)
    if length < 1e-12:
        return None
    for letter, value in zip("xyz", (x, y, z)):
        if 1.0 - abs(value) / length < tol:
            return letter
    return None


def across(letter: str) -> tuple[str, str]:
    """The two world components across an axis along `letter`."""
    return tuple(c for c in "xyz" if c != letter)  # type: ignore[return-value]


def parallel(a, b, tol: float = TOL_PARALLEL) -> bool:
    la = math.sqrt(sum(float(c) ** 2 for c in a))
    lb = math.sqrt(sum(float(c) ** 2 for c in b))
    if la < 1e-12 or lb < 1e-12:
        return False
    return 1.0 - abs(sum(float(p) * float(q) for p, q in zip(a, b))) / (la * lb) < tol


def parse_direction(value) -> tuple[float, float, float]:
    """'+x'..'-z' or three numbers (not all 0) as a unit vector; RelationError otherwise."""
    if isinstance(value, str):
        key = value.strip().lower()
        if key in DIRECTIONS:
            return DIRECTIONS[key]
        raise RelationError(f"direction {value!r} must be one of {sorted(DIRECTIONS)} or [x, y, z]")
    try:
        parts = [float(getattr(c, "value", c)) for c in value]
    except (TypeError, ValueError):
        raise RelationError(f"direction {value!r} must be one of {sorted(DIRECTIONS)} or [x, y, z]") from None
    length = math.sqrt(sum(c * c for c in parts)) if len(parts) == 3 else 0.0
    if length < 1e-12:
        raise RelationError(f"direction {list(parts)!r} must be three numbers, not all zero")
    return tuple(c / length for c in parts)  # type: ignore[return-value]


def split_ref(text: str) -> tuple[str, str]:
    """'Pad.LengthFwd' -> ('Pad', 'LengthFwd'); 'Sketch.Constraints.dia' -> ('Sketch', 'Constraints.dia')."""
    name, _, path = str(text).partition(".")
    if not name or not path:
        raise RelationError(f"{text!r} must be 'Object.property' (e.g. Pad.LengthFwd) or 'Sketch.Constraints.<name>'")
    return name, path


def slot_text(obj_name: str, path: str, expression: str) -> str:
    return f"{obj_name}.{path}={expression}"


def parse_slot(text: str) -> tuple[str, str, str]:
    """`slot_text`'s inverse: (object, path, expression)."""
    target, _, expression = text.partition("=")
    name, _, path = target.partition(".")
    return name, path, expression


def norm_path(path: str) -> str:
    """An ExpressionEngine path without its leading dot ('.Placement.Base.x' -> 'Placement.Base.x')."""
    return str(path).lstrip(".")


def validate_request(params: dict) -> str:
    """The kind, after checking the keys that kind needs; RelationError names what is missing or wrong."""
    kind = str(params.get("kind", "")).lower()
    if kind not in KINDS:
        raise RelationError(f"kind {params.get('kind')!r} must be one of {list(KINDS)}")
    if kind == "concentric":
        features = params.get("features")
        if not isinstance(features, (list, tuple)) or len(features) < 2 or len(set(map(str, features))) < len(features):
            raise RelationError("concentric needs 'features': two or more different features, the master first")
    elif kind == "equal":
        sizes = params.get("sizes")
        if not isinstance(sizes, (list, tuple)) or len(sizes) < 2 or len(set(map(str, sizes))) < len(sizes):
            raise RelationError("equal needs 'sizes': two or more different 'Object.property' sizes, the master first")
        for size in sizes:
            split_ref(size)
    elif kind == "symmetric":
        if not params.get("feature"):
            raise RelationError("symmetric needs 'feature'")
        if str(params.get("plane", "")).upper() not in PLANES:
            raise RelationError(f"symmetric needs 'plane': one of {list(PLANES)}")
    else:
        if not params.get("curve"):
            raise RelationError("tangent needs 'curve' (an interpolating spline)")
        if str(params.get("end", "")).lower() not in TANGENT_PROPERTY:
            raise RelationError("tangent needs 'end': start or end")
        if (params.get("direction") is None) == (params.get("along") is None):
            raise RelationError("tangent needs one of 'direction' (+x..-z or [x, y, z]) or 'along' (a feature)")
        if params.get("direction") is not None:
            parse_direction(params["direction"])
    for key in ("features", "sizes", "feature", "curve", "along", "plane", "end", "direction"):
        if key in params and key not in _KEYS[kind]:
            raise RelationError(f"{kind} does not take {key!r}; it takes {sorted(_KEYS[kind])}")
    return kind


_KEYS = {"concentric": {"features"}, "equal": {"sizes"}, "symmetric": {"feature", "plane"},
         "tangent": {"curve", "end", "direction", "along"}}


# ------------------------------------------------------------------ kernel side


def _vec(v):
    return (float(v.x), float(v.y), float(v.z))


def _unattached(profile, feature) -> None:
    if str(getattr(profile, "MapMode", "Deactivated")) != "Deactivated":
        raise RelationError(
            f"{feature.Name}'s profile {profile.Name} is attached ({profile.MapMode}): its placement belongs to the "
            f"attachment, so a relation cannot drive it; use a sketch made with plane= / position=")
    if not hasattr(profile, "Placement"):
        raise RelationError(f"{feature.Name}'s profile {profile.Name} has no placement to drive")


def _profile_centre(profile):
    """The centre of mass of the region `profile` bounds (its wires made into a face)."""
    import Part  # noqa: PLC0415

    shape = profile.Shape
    faces = list(shape.Faces)
    if not faces:
        wires = [w for w in shape.Wires if w.isClosed()]
        if not wires:
            raise RelationError(f"{profile.Name} has no closed profile to find a centre of")
        faces = list(Part.makeFace(wires, "Part::FaceMakerBullseye").Faces)
    return Part.Compound(faces).CenterOfMass if len(faces) > 1 else faces[0].CenterOfMass


def _distance_to_line(point, base, direction) -> float:
    d = direction.normalize() if hasattr(direction, "normalize") else direction
    offset = point - base
    return (offset - d * offset.dot(d)).Length


def feature_axis(obj, centred: bool = True) -> dict:
    """{'owners': [(object, 'Base' | 'Placement.Base')], 'point': Vector, 'direction': Vector,
    'direction_expr': [expression per component]} -- what defines `obj`'s axis and where it is.

    Refuses a feature whose axis is not carried by a point this relation can drive with an expression. `centred`
    False skips the check that an extrude's profile is centred on its origin (a symmetric extrude along the plane
    normal needs only its profile plane on the symmetry plane)."""
    import FoamApp  # noqa: PLC0415

    type_id = str(getattr(obj, "TypeId", ""))
    if type_id == "Part::Revolution":
        if not obj.Placement.isIdentity():
            raise RelationError(f"{obj.Name} has a Placement of its own; its axis (Base, Axis) is not where its shape is")
        direction = FoamApp.Vector(obj.Axis)
        return {"owners": [(obj, "Base")], "point": FoamApp.Vector(obj.Base), "direction": direction,
                "direction_expr": [f"{obj.Name}.Axis.{c}" for c in "xyz"]}
    if type_id == "Part::Extrusion":
        profile = obj.Base
        if profile is None:
            raise RelationError(f"{obj.Name} has no profile")
        _unattached(profile, obj)
        direction = FoamApp.Vector(obj.Dir)  # Normal / Edge modes write the direction they use back to Dir
        point = FoamApp.Vector(profile.Placement.Base)
        if centred and _distance_to_line(_profile_centre(profile), point, FoamApp.Vector(direction)) > 1e-4:
            raise RelationError(
                f"{obj.Name}'s profile {profile.Name} is not centred on its own origin, so the line through that "
                f"origin is not its axis; draw the profile about the sketch origin")
        return {"owners": [(profile, "Placement.Base")], "point": point, "direction": direction,
                "direction_expr": [f"{obj.Name}.Dir.{c}" for c in "xyz"]}
    if type_id == "Part::Loft":
        sections = list(obj.Sections)
        if len(sections) < 2:
            raise RelationError(f"{obj.Name} has fewer than two sections")
        for section in sections:
            _unattached(section, obj)
        first, last = sections[0], sections[-1]
        point = FoamApp.Vector(first.Placement.Base)
        direction = FoamApp.Vector(last.Placement.Base) - point
        if direction.Length < 1e-9:
            raise RelationError(f"{obj.Name}'s first and last sections share an origin; it has no axis line")
        for section in sections:
            for what, where in (("origin", FoamApp.Vector(section.Placement.Base)), ("centre", _profile_centre(section))):
                if _distance_to_line(where, point, FoamApp.Vector(direction)) > 1e-4:
                    raise RelationError(
                        f"{obj.Name}'s section {section.Name} {what} is off the line through its first and last "
                        f"section origins, so the loft has no single axis")
        return {"owners": [(s, "Placement.Base") for s in sections], "point": point, "direction": direction,
                "direction_expr": [f"({last.Name}.Placement.Base.{c} - {first.Name}.Placement.Base.{c})" for c in "xyz"]}
    if type_id in ("Part::Cylinder", "Part::Cone"):
        # BUG-4209: a primitive's axis is its local Z through its Placement.Base. Its direction follows the
        # placement's rotation, which an expression cannot read per component, so a revolve put on it gets the
        # direction it has now.
        direction = obj.Placement.Rotation.multVec(FoamApp.Vector(0, 0, 1))
        return {"owners": [(obj, "Placement.Base")], "point": FoamApp.Vector(obj.Placement.Base),
                "direction": direction, "direction_expr": [repr(round(float(v), 12)) for v in direction]}
    if type_id.startswith("PartDesign::"):
        raise RelationError(
            f"{obj.Name} is a {type_id} in a Body: its axis is a ReferenceAxis link (or its sketch's placement is "
            f"attached), not a point and direction an expression can drive. Concentric / symmetric / along take Part "
            f"revolves, extrudes and lofts (CAD.REVOLVE axis X/Y/Z or [x, y, z], CAD.PAD with body=False and no base, CAD.LOFT)")
    raise RelationError(f"{obj.Name} is a {type_id or type(obj).__name__}: it has no axis (a relation of this kind "
                        f"takes {', '.join(AXIS_TYPES)})")


def _drivers(ctx: HandlerContext) -> dict:
    """{(object, path): who drives it} for every parameter binding and relation expression in the document."""
    found: dict = {}
    try:
        from ..param.registry import BindingKind, registry_of  # noqa: PLC0415

        registry = registry_of(ctx.regions)
    except Exception:  # noqa: BLE001 - no registry: no parameter drives anything
        registry = None
    if registry is not None:
        for parameter in registry.parameters.values():
            for binding in parameter.all_bindings:
                path = (f"Constraints.{binding.target}" if binding.kind is BindingKind.SKETCH else binding.target)
                found[(binding.object_name, path)] = f"parameter {parameter.display_name!r}"
    for record in relations_in(ctx.document):
        for text in record.Driven:
            name, path, _ = parse_slot(text)
            found[(name, path)] = f"relation {record.Name}"
    return found


def _check_free(ctx: HandlerContext, obj, path: str, drivers: dict) -> None:
    """Refuse a slot that something else already drives (a parameter, a relation, an expression)."""
    who = drivers.get((obj.Name, path))
    if who is None:
        for engine_path, expression in getattr(obj, "ExpressionEngine", ()) or ():
            p = norm_path(engine_path)
            if expression and (p == path or path.startswith(p + ".") or p.startswith(path + ".")):
                who = f"the expression {expression!r} on {p}"
                break
    if who is not None:
        raise RelationError(f"{obj.Name}.{path} is already driven by {who}; one input has one driver "
                            f"(delete or unbind that first)")


def relations_in(doc) -> list:
    # BUG-2328: the marker is looked up by name; building every object's PropertiesList grew with the model
    # BUG-4528: a relation record is an App::FeaturePython (`relation_create`), so only those are looked at (Document
    # .findObjects filters by type in C++), not every object after every bind
    find = getattr(doc, "findObjects", None)
    objects = find(Type="App::FeaturePython") if callable(find) else (getattr(doc, "Objects", ()) or ())
    return [o for o in objects if hasattr(o, KIND_PROPERTY) and KIND_PROPERTY in getattr(o, "PropertiesList", ())]


def relation_driving(obj, path: str) -> str:
    """The name of the relation whose expression drives `obj.path` (or a part of it), else ""."""
    for record in relations_in(getattr(obj, "Document", None)):
        for name, driven, _expression in map(parse_slot, record.Driven):
            if name == obj.Name and (driven == path or driven.startswith(path + ".") or path.startswith(driven + ".")):
                return record.Name
    return ""


def _member(ctx: HandlerContext, name):
    obj = ctx.document.getObject(str(name))
    if obj is None:
        raise _fail(f"{ctx.command.command_id}: no object named {name!r}", MISSING_REFERENCE)
    return obj


def _plan_concentric(ctx, params) -> tuple[list, list, dict]:
    """A revolve dependent gets the master's whole axis (Base and Axis, every component: where along the axis its
    point lies does not matter to a revolve). An extrude or loft dependent keeps its direction (it must be parallel)
    and gets the two coordinates across the master's axis, which therefore must lie along X, Y or Z."""
    features = [_member(ctx, n) for n in params["features"]]
    master = features[0]
    axis = feature_axis(master)
    owner, prefix = axis["owners"][0]
    master_owners = {o.Name for o, _ in axis["owners"]}
    letter = axis_letter(_vec(axis["direction"]))
    slots = []
    for feature in features[1:]:
        dep = feature_axis(feature)
        for dep_owner, _dep_prefix in dep["owners"]:
            if dep_owner.Name in master_owners:
                raise RelationError(f"{feature.Name} and {master.Name} share {dep_owner.Name}; driving it would make "
                                    f"the master depend on itself")
        if feature.TypeId == "Part::Revolution":
            slots += [(feature, f"Base.{c}", f"{owner.Name}.{prefix}.{c}") for c in "xyz"]
            slots += [(feature, f"Axis.{c}", e) for c, e in zip("xyz", axis["direction_expr"])]
            continue
        if letter is None:
            raise RelationError(f"the master {master.Name}'s axis runs along {_round(axis['direction'])}, not along "
                                f"X, Y or Z; {feature.Name} is a {feature.TypeId}, whose axis is moved by the two "
                                f"coordinates across the master's axis, which needs it along a model axis")
        if not parallel(_vec(dep["direction"]), _vec(axis["direction"])):
            raise RelationError(f"{feature.Name}'s axis runs along {_round(dep['direction'])}, not parallel to "
                                f"{master.Name}'s ({_round(axis['direction'])}); concentric moves an extrude's or "
                                f"loft's axis, it does not turn it")
        for dep_owner, dep_prefix in dep["owners"]:
            slots += [(dep_owner, f"{dep_prefix}.{c}", f"{owner.Name}.{prefix}.{c}") for c in across(letter)]
    return features, slots, {}


def _size(ctx, ref) -> tuple:
    """(object, path, value, dimension) of a size reference."""
    name, path = split_ref(ref)
    obj = _member(ctx, name)
    if path.startswith("Constraints."):
        wanted = path.split(".", 1)[1]
        constraint = next((c for c in getattr(obj, "Constraints", ()) or () if getattr(c, "Name", "") == wanted), None)
        if constraint is None:
            raise RelationError(f"{obj.Name} has no named constraint {wanted!r}")
        kind = str(constraint.Type)
        if kind.startswith("Angle"):
            return obj, path, math.degrees(float(constraint.Value)), "angle"
        if kind in ("Distance", "DistanceX", "DistanceY", "Radius", "Diameter"):
            return obj, path, float(constraint.Value), "length"
        raise RelationError(f"{obj.Name}'s constraint {wanted!r} is a {kind}, not a size")
    value = obj
    try:
        for part in path.split("."):
            value = getattr(value, part)
    except AttributeError:
        raise RelationError(f"{obj.Name} has no property {path!r}") from None
    unit = getattr(getattr(value, "Unit", None), "Type", None)
    if unit is not None:
        return obj, path, float(value.Value), {"Length": "length", "Angle": "angle"}.get(unit, unit.lower() or "scalar")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RelationError(f"{obj.Name}.{path} is not a size (a number or a length / angle)")
    # a bare float in a vector / placement component is a length (Placement.Base.x, Base.y)
    return obj, path, float(value), "length" if ".Base." in f".{path}" or path.startswith("Base.") else "scalar"


def _plan_equal(ctx, params) -> tuple[list, list, dict]:
    sizes = [_size(ctx, ref) for ref in params["sizes"]]
    master = sizes[0]
    for obj, path, _value, dimension in sizes[1:]:
        if dimension != master[3]:
            raise RelationError(f"{obj.Name}.{path} is a {dimension} and {master[0].Name}.{master[1]} a {master[3]}; "
                                f"equal sizes have one dimension")
        if obj is master[0] and path.startswith("Constraints.") and master[1].startswith("Constraints."):
            raise RelationError(f"both sizes are constraints of {obj.Name}; use CAD.SKETCH.CONSTRAINT.ADD equal there")
    slots = [(obj, path, f"{master[0].Name}.{master[1]}") for obj, path, _v, _d in sizes[1:]]
    members = []
    for obj, *_ in sizes:
        if obj not in members:
            members.append(obj)
    return members, slots, {}


def _plan_symmetric(ctx, params) -> tuple[list, list, dict]:
    feature = _member(ctx, params["feature"])
    plane = str(params["plane"]).upper()
    normal = PLANES[plane]
    axis = feature_axis(feature, centred=feature.TypeId != "Part::Extrusion"
                        or axis_letter(_vec(feature.Dir)) != normal)
    direction = _vec(axis["direction"])
    along_normal = axis_letter(direction) == normal
    across_normal = abs(direction["xyz".index(normal)]) < 1e-9 * max(1.0, math.sqrt(sum(c * c for c in direction)))
    slots = []
    if feature.TypeId == "Part::Revolution":
        if abs(float(getattr(feature.Angle, "Value", feature.Angle)) - 360.0) > 1e-9:
            raise RelationError(f"{feature.Name} turns {float(getattr(feature.Angle, 'Value', feature.Angle)):g} deg, "
                                f"not a full turn: a part revolve is symmetric about a plane through its axis only "
                                f"when it is a full revolution")
        if not across_normal:
            raise RelationError(f"{feature.Name}'s axis runs along {_round(axis['direction'])}, which crosses {plane}; "
                                f"symmetry about {plane} needs the axis in the plane")
    elif feature.TypeId == "Part::Extrusion" and along_normal:
        slots.append((feature, "Symmetric", "1"))  # the profile plane becomes the mid-plane
    elif not across_normal:
        raise RelationError(f"{feature.Name}'s axis runs along {_round(axis['direction'])}, neither in {plane} nor "
                            f"square to it; symmetry about {plane} cannot be had by moving it")
    for owner, prefix in axis["owners"]:
        slots.insert(0, (owner, f"{prefix}.{normal}", "0 mm"))
    return [feature], slots, {"Plane": plane}


def _plan_tangent(ctx, params) -> tuple[list, list, dict]:
    curve = _member(ctx, params["curve"])
    end = str(params["end"]).lower()
    prop = TANGENT_PROPERTY[end]
    kind, mode = str(getattr(curve, "Kind", "")), str(getattr(curve, "Mode", ""))
    if kind != "spline" or mode != "interpolate":
        raise RelationError(
            f"{curve.Name} is a {kind or curve.TypeId}{' (' + mode + ')' if mode else ''}: a tangent relation drives "
            f"an interpolating spline's end tangent (CAD.CURVE.CREATE kind spline with points); a polyline's or a "
            f"pole spline's end direction is its end segment / pole leg, which this does not move")
    if getattr(curve, "Closed", False):
        raise RelationError(f"{curve.Name} is closed: it has no start or end")
    members, extra = [curve], {"End": end}
    if prop not in curve.PropertiesList:
        # made without start_tangent / end_tangent: the property is added (curves.set_tangent) holding the end's
        # present direction, so the curve does not change before the relation drives it
        edge = curve.Shape.Edges[0 if end == "start" else -1]
        extra["_add"] = (curve, prop, edge.tangentAt(edge.FirstParameter if end == "start" else edge.LastParameter))
    if params.get("along") is not None:
        along = _member(ctx, params["along"])
        expressions = feature_axis(along)["direction_expr"]
        members.append(along)
        extra["Direction"] = f"along {along.Name}"
    else:
        direction = parse_direction(params["direction"])
        expressions = [repr(float(c)) for c in direction]
        extra["Direction"] = str(params["direction"]) if isinstance(params["direction"], str) else str(list(direction))
    slots = [(curve, f"{prop}.{c}", e) for c, e in zip("xyz", expressions)]
    return members, slots, extra


_PLANS = {"concentric": _plan_concentric, "equal": _plan_equal, "symmetric": _plan_symmetric,
          "tangent": _plan_tangent}


def _round(v) -> list:
    return [round(c, 6) + 0.0 for c in _vec(v)]


# ------------------------------------------------------------------ holds


def check(record) -> tuple[bool, str]:
    """(holds, why not) for a relation record, measured on the model as it is now."""
    import FoamApp  # noqa: PLC0415

    doc = record.Document
    kind = record.RelationKind
    members = list(record.Members)
    if any(m is None for m in members) or not members:
        return False, "a member is gone"
    try:
        for name, path, expression in (parse_slot(t) for t in record.Driven):
            obj = doc.getObject(name)
            engine = {norm_path(p): e for p, e in (getattr(obj, "ExpressionEngine", ()) or ())} if obj else {}
            if engine.get(path) != expression:
                return False, f"{name}.{path} is no longer driven by {expression!r}"
        if kind == "concentric":
            master = feature_axis(members[0])
            for feature in members[1:]:
                dep = feature_axis(feature)
                if not parallel(_vec(dep["direction"]), _vec(master["direction"])):
                    return False, f"{feature.Name}'s axis is not parallel to {members[0].Name}'s"
                if _distance_to_line(dep["point"], master["point"], FoamApp.Vector(master["direction"])) > TOL_MM:
                    return False, f"{feature.Name}'s axis is off {members[0].Name}'s"
            return True, ""
        if kind == "equal":
            refs = [record.Master] + [f"{n}.{p}" for n, p, _e in map(parse_slot, record.Driven)]
            values = [_size_by_slot(doc, ref) for ref in refs]
            if max(values) - min(values) > TOL_MM * max(1.0, abs(values[0])):
                return False, f"values differ: {values}"
            return True, ""
        if kind == "symmetric":
            return _mirror_holds(members[0], record.Plane)
        curve = members[0]
        edge = curve.Shape.Edges[0 if record.End == "start" else -1]
        at = edge.FirstParameter if record.End == "start" else edge.LastParameter
        tangent = edge.tangentAt(at)
        want = FoamApp.Vector(getattr(curve, TANGENT_PROPERTY[record.End]))
        if want.Length < 1e-12 or tangent.dot(want) / (tangent.Length * want.Length) < 1 - 1e-6:
            return False, f"the {record.End} tangent runs along {_round(tangent)}, not {_round(want)}"
        return True, ""
    except RelationError as exc:
        return False, str(exc)


def _size_by_slot(doc, ref) -> float:
    name, path = split_ref(ref)
    obj = doc.getObject(name)
    if path.startswith("Constraints."):
        wanted = path.split(".", 1)[1]
        constraint = next(c for c in obj.Constraints if getattr(c, "Name", "") == wanted)
        return math.degrees(float(constraint.Value)) if str(constraint.Type).startswith("Angle") else float(constraint.Value)
    value = obj
    for part in path.split("."):
        value = getattr(value, part)
    return float(getattr(value, "Value", value))


def _mirror_holds(feature, plane: str) -> tuple[bool, str]:
    import FoamApp  # noqa: PLC0415

    shape = feature.Shape
    if shape.isNull() or not shape.Solids:
        return False, f"{feature.Name} has no solid to compare with its mirror image"
    normal = FoamApp.Vector(*DIRECTIONS["+" + PLANES[plane]])
    mirrored = shape.mirror(FoamApp.Vector(0, 0, 0), normal)
    volume = abs(shape.Volume)
    common = abs(shape.common(mirrored).Volume)
    if abs(volume - common) > TOL_VOLUME * max(volume, 1e-9):
        return False, (f"{feature.Name} is not its own mirror image about {plane} (volume {volume:.6g} mm3, shared "
                       f"with the mirror {common:.6g} mm3)")
    return True, ""


# ------------------------------------------------------------------ handlers


def describe(record) -> dict:
    out = {"relation": record.Name, "label": record.Label, "kind": record.RelationKind,
           "members": [m.Name for m in record.Members if m is not None],
           "driven": [{"object": n, "path": p, "expression": e} for n, p, e in map(parse_slot, record.Driven)]}
    for prop in ("Master", "Plane", "End", "Direction"):
        value = str(getattr(record, prop, "") or "")
        if value:
            out[prop.lower()] = value
    return out


def relation_create(ctx: HandlerContext) -> None:
    """CAD.RELATION.CREATE (BUG-2498): a lasting concentric / equal / symmetric / tangent relation; see the module."""
    from .handlers import _doc, _record, _recompute, revolution_crossing  # noqa: PLC0415
    from ..revision.model import update_inventory_entry  # noqa: PLC0415
    from ..semantic.region import PublishIntent  # noqa: PLC0415

    params = ctx.command.params
    op = ctx.command.command_id
    doc = _doc(ctx)
    try:
        kind = validate_request(params)
        members, slots, extra = _PLANS[kind](ctx, params)
        drivers = _drivers(ctx)
        for obj, path, _expression in slots:
            _check_free(ctx, obj, path, drivers)
    except RelationError as exc:
        raise _fail(f"{op}: {exc}") from None

    record = doc.addObject("App::FeaturePython", str(params.get("name") or kind.capitalize()))
    record.addProperty("App::PropertyString", KIND_PROPERTY, "Relation", "concentric, equal, symmetric or tangent")
    record.addProperty("App::PropertyLinkList", "Members", "Relation", "The related features, the master first")
    record.addProperty("App::PropertyStringList", "Driven", "Relation", "Object.path=expression this relation drives")
    for prop in ("Master", "Plane", "End", "Direction"):
        record.addProperty("App::PropertyString", prop, "Relation")
    record.RelationKind = kind
    record.Members = members
    if kind == "equal":
        record.Master = str(params["sizes"][0])
    added = extra.pop("_add", None)
    for prop, value in extra.items():
        setattr(record, prop, value)
    if added is not None:
        from .curves import set_tangent  # noqa: PLC0415

        set_tangent(*added)
    driven = []
    for obj, path, expression in slots:
        obj.setExpression(path, expression)
        # the engine keeps its own spelling of the text ('1.0' -> '1'); record that, so `check` compares like with like
        stored = {norm_path(p): e for p, e in (obj.ExpressionEngine or ())}.get(path, expression)
        driven.append(slot_text(obj.Name, path, stored))
    record.Driven = driven

    touched = list(dict.fromkeys(obj for obj, _path, _expression in slots))
    try:
        _recompute(ctx, touched[0])  # one full recompute; it refuses anything this newly broke
    except Exception as exc:  # noqa: BLE001 - say why in the relation's words; the facade rolls back
        detail = next((t for t in map(revolution_crossing, touched + members) if t), "") or str(exc)
        raise _fail(f"{op}: driving {', '.join(o.Name for o in touched)} for the {kind} relation broke the "
                    f"model: {detail}") from None
    if getattr(ctx, "deferred", None) is not None:
        doc.recompute()  # CAD.BATCH defers rebuilds; the relation is checked on the rebuilt model now
    holds, why = check(record)
    if not holds:
        raise _fail(f"{op}: the {kind} relation does not hold after driving its inputs: {why}")

    _record(ctx, record)
    update_inventory_entry(ctx.revision.body_inventory, record.Name,
                           {"intent": PublishIntent.CONSTRUCTION_ONLY.value})
    for obj in touched:
        ctx.modified.append(EntityRef("object", obj.Name))
    ctx.artifacts.append(OperationArtifact(kind="feature_relation", payload=describe(record)))


def relation_list(ctx: HandlerContext) -> None:
    """CAD.RELATION.LIST: every relation (or those of `object`), with whether it holds now. Read only."""
    from .handlers import _doc  # noqa: PLC0415

    wanted = ctx.command.params.get("object")
    doc = _doc(ctx)
    if wanted is not None and doc.getObject(str(wanted)) is None:
        # BUG-2914: an unknown name is refused, as RELATION.DELETE refuses one, not answered with an empty list
        raise _fail(f"{ctx.command.command_id}: no object named {str(wanted)!r} in {doc.Name}", MISSING_REFERENCE)
    rows = []
    for record in relations_in(doc):
        row = describe(record)
        if wanted is not None and str(wanted) not in [record.Name] + row["members"]:
            continue
        row["holds"], why = check(record)
        if why:
            row["why"] = why
        rows.append(row)
    ctx.artifacts.append(OperationArtifact(kind="feature_relations", payload={"relations": rows}))


def relation_delete(ctx: HandlerContext) -> None:
    """CAD.RELATION.DELETE: remove a relation; the inputs it drove keep their current values and become free."""
    from .handlers import _doc, _recompute  # noqa: PLC0415

    doc = _doc(ctx)
    name = str(ctx.command.params.get("relation", ""))
    record = doc.getObject(name)
    if record is None or KIND_PROPERTY not in record.PropertiesList:
        known = [r.Name for r in relations_in(doc)]
        raise _fail(f"{ctx.command.command_id}: {name!r} is not a relation; relations: {known}", MISSING_REFERENCE)
    payload = describe(record)
    freed = []
    for obj_name, path, expression in map(parse_slot, record.Driven):
        obj = doc.getObject(obj_name)
        if obj is None:
            continue
        engine = {norm_path(p): (p, e) for p, e in (getattr(obj, "ExpressionEngine", ()) or ())}
        if engine.get(path, (None, None))[1] == expression:
            obj.setExpression(engine[path][0], None)
            freed.append(obj)
    doc.removeObject(record.Name)
    ctx.revision.body_inventory.pop(name, None)
    ctx.deleted.append(EntityRef("object", name))
    for obj in dict.fromkeys(freed):
        _recompute(ctx, obj)
        ctx.modified.append(EntityRef("object", obj.Name))
    ctx.artifacts.append(OperationArtifact(kind="feature_relation_deleted", payload=payload))


FEATURE_RELATION_HANDLERS = {
    "CAD.RELATION.CREATE": relation_create,
    "CAD.RELATION.LIST": relation_list,
    "CAD.RELATION.DELETE": relation_delete,
}
