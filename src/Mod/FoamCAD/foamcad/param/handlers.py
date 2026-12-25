# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parameter operations (Master Plan §14, FC8).

The seven `PARAM.*` rows of artifact 1, and §14.3's variant workflow.

§14.3 lists eleven steps for every parameter set. Most of them are not written
here, and that is deliberate -- they already exist:

     1. Create child geometry revision      Facade
     2. Apply parameter values in one txn   PARAM.REGENERATE (here)
     3. Recompute                           PARAM.REGENERATE (here)
     4. Detect failed/suppressed features   PARAM.REGENERATE (here)
     5. Validate bodies                     PARAM.REGENERATE (here)
     6. Recreate/validate CFD domains       (FC6; out of scope for a rerun)
     7. Remap surface and volume names      Facade -> Reconciler
     8. Validate interfaces                 Facade -> validate_publication
     9. Mapping-confidence report           Reconciler evidence
    10. Commit or roll back                 Facade
    11. Publish only if gates pass          Publication Service (Contract E.4)

A handler that re-implemented 7-11 would be a second, weaker copy of the rules
the rest of the product is built on -- and the copy is the one that would drift.
So this module applies values and fails loudly; the machinery already in place
decides whether the design point survives.

Adapter: binding writes to FoamCAD properties, sketch constraints and
spreadsheet aliases.
"""

from __future__ import annotations

from ..cad.tolerance_health import valid_in_own_frame  # noqa: E402 - BUG-2497: the one validity rule

import keyword
import math
import re

from typing import Any

from ..cad.replay_feature import whole_only, widen
from ..cad.units import Quantity, to_deg, to_mm, to_mm2, to_mm3, to_scalar
from ..cad.units import UnitError
from ..facade.dispatch import Facade, HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import MISSING_REFERENCE, input_error
from ..observer.dependency import ImpactDeclaration
from ..semantic.names import NameTriple
from . import dimensions as dimensions_
from .formula import FormulaError
from . import configs, targets
from .lineage import available_evidence
from .lineage import derive as derive_lineage
from .lineage import snapshot as lineage_snapshot
from .registry import (
    REGISTRY_ATTRIBUTE,
    Binding,
    BindingKind,
    Parameter,
    ParameterError,
    ParameterRegistry,
    ParameterType,
    new_parameter_id,
    registry_of,
)


class ParameterBindingError(RuntimeError):
    """A parameter could not be registered, bound, set, or regenerated."""


def _registry(ctx: HandlerContext) -> ParameterRegistry:
    """The project's parameter registry, on the Facade's region table's owner.

    Parked on the revision graph's root document state rather than passed
    through `HandlerContext`: the registry outlives a revision, like the region
    table, and threading a new field through the Facade's constructor for FC8
    would change Contract A's shape for every existing handler.
    """
    registry = registry_of(ctx.regions)
    if registry is None:
        registry = ParameterRegistry()
        setattr(ctx.regions, REGISTRY_ATTRIBUTE, registry)
    targets.adopt(registry, ctx.document)
    return registry


def _require(ctx: HandlerContext, name: str) -> Any:
    try:
        return ctx.command.params[name]
    except KeyError:
        raise input_error(ParameterBindingError(
            f"{ctx.command.command_id} requires parameter {name!r}; given: "
            f"{sorted(ctx.command.params)}"
        )) from None


def _find(registry, text: str) -> Parameter | None:
    """A parameter by export name, id, or the name PARAM.REGISTER was given."""
    found = registry.find_by_export_name(text)
    if found is not None:
        return found
    for parameter in registry.parameters.values():
        if str(parameter.param_id) == text:
            return parameter
    # The name PARAM.REGISTER was given, e.g. "BoreRadius" for bore_radius (BUG-008).
    for parameter in registry.parameters.values():
        if parameter.names.display_name == text:
            return parameter
    return None


def _parameter(ctx: HandlerContext, value) -> Parameter:
    registry = _registry(ctx)
    text = str(value)
    found = _find(registry, text)
    if found is not None:
        return found
    raise input_error(ParameterBindingError(
        f"{ctx.command.command_id}: no parameter {text!r}. Known: "
        f"{sorted(p.export_name for p in registry.parameters.values())}"
    ), MISSING_REFERENCE)


#: §14.2's "unit and dimension type", as the converter each dimension needs.
#: Canonical storage is FoamCAD's own: millimetres and degrees.
_CONVERTERS = {
    "length": to_mm,
    "angle": to_deg,
    "area": to_mm2,
    "volume": to_mm3,
    "scalar": to_scalar,
    "": to_scalar,
}


def _dimension_of(quantity: Quantity) -> str:
    """Infer a dimension from the unit the caller actually wrote.

    Inferred rather than declared-and-trusted. A parameter that says
    `dimension="length"` and is handed `Quantity(5, "deg")` has one of the two
    wrong, and reading the unit is the half that cannot lie about itself. When
    the caller declares a dimension too, the converter still checks it: `to_mm`
    refuses degrees, loudly.
    """
    unit = quantity.unit.strip().lower()
    # CR-06: area and volume units (mm2, cm^2, in3, ...).
    cubed = unit.replace("^", "").replace("\u00b2", "2").replace("\u00b3", "3")
    if cubed.endswith(("2", "3")):
        entry = dimensions_.UNITS.get(cubed)
        if entry is not None:
            return dimensions_.name_of(entry[1])
    if unit in {u.lower() for u in _LENGTH_UNITS}:
        return "length"
    if unit in {u.lower() for u in _ANGLE_UNITS}:
        return "angle"
    return "scalar"


_LENGTH_UNITS = ("mm", "cm", "m", "km", "um", "µm", "nm", "in", "inch", "ft", "thou", "mil")
_ANGLE_UNITS = ("deg", "degree", "degrees", "°", "rad", "radian", "radians", "grad", "gon")


def _canonical(ctx: HandlerContext, raw, declared: str = ""):
    """A Quantity to its canonical magnitude, per its dimension.

    Contract A.3 is enforced by the Facade before a handler runs -- a bare
    float never gets here -- so this converts rather than re-polices. What it
    adds is the dimension: a length becomes millimetres and an angle degrees,
    which is what the document expects, and storing "25" without knowing which
    is how a unit bug reaches geometry looking plausible.
    """
    if not isinstance(raw, Quantity):
        return raw
    dimension = declared or _dimension_of(raw)
    convert = _CONVERTERS.get(dimension)
    if convert is None:
        raise ParameterBindingError(
            f"{ctx.command.command_id}: unknown dimension {dimension!r}; "
            f"expected one of {sorted(k for k in _CONVERTERS if k)}"
        )
    try:
        return convert(raw)
    except UnitError as exc:
        raise ParameterBindingError(f"{ctx.command.command_id}: {exc}") from None


def _limit(ctx: HandlerContext, raw, declared: str, dimension: str):
    """A default, minimum or maximum in canonical units. F-12-10: one with a unit must have the parameter's own
    dimension (90 deg on a length was taken as 90 mm)."""
    own = isinstance(raw, Quantity) and "scalar" not in (_dimension_of(raw), dimension)
    return _canonical(ctx, raw, declared or (dimension if own else ""))


def _object(ctx: HandlerContext, name: str):
    if ctx.document is None:
        raise ParameterBindingError(
            f"{ctx.command.command_id} needs a document; none is bound to the "
            f"Facade"
        )
    obj = ctx.document.getObject(str(name))
    if obj is None:
        raise ParameterBindingError(
            f"{ctx.command.command_id}: no object named {name!r} in "
            f"{ctx.document.Name!r}"
        )
    return obj


# ---------------------------------------------------------------- register


def _reserved(ctx: HandlerContext, export_name: str) -> str:
    """BUG-2356: why a parameter may not be named like a formula constant."""
    from .formula import CONSTANTS  # noqa: PLC0415

    if export_name not in CONSTANTS:  # F-12-12
        return (f"{export_name!r} is a word of the formula language, so no formula could read the parameter. "
                f"Choose another name.")
    return (f"{ctx.command.command_id}: {export_name!r} is reserved: it is the formula constant "
            f"{export_name} ({', '.join(sorted(CONSTANTS))} are reserved), so a formula's bare {export_name} "
            f"could never read the parameter; choose another name. Function names (floor, max, ...) may be "
            f"used: written bare they read the parameter, called they are the function.")


#: BUG-2734: the longest group name (a part or category name in the Parameters dialog).
MAX_GROUP = 80


def _group(ctx: HandlerContext) -> str:
    """The `group` a PARAM.REGISTER / PARAM.REPLACE gives, stripped; refused when it cannot be a group name."""
    text = " ".join(str(ctx.command.params.get("group", "") or "").split())
    if len(text) > MAX_GROUP:
        raise input_error(ParameterBindingError(
            f"{ctx.command.command_id}: group {text[:20]!r}... is {len(text)} characters; "
            f"a group name has at most {MAX_GROUP}"))
    return text


def register(ctx: HandlerContext) -> None:
    """PARAM.REGISTER (§14.2): declare a parameter and its metadata."""
    from .formula import CONSTANTS  # noqa: PLC0415

    registry = _registry(ctx)
    name = str(_require(ctx, "name"))
    if not name.strip():
        raise input_error(ParameterBindingError(f"{ctx.command.command_id}: name must not be empty"))
    try:
        export_name = NameTriple.from_display(name).export_name
    except ValueError:
        export_name = ""  # a malformed name is refused below, where the triple is built
    if export_name in CONSTANTS or keyword.iskeyword(export_name):
        raise input_error(ParameterBindingError(_reserved(ctx, export_name)))

    try:
        kind = ParameterType(str(ctx.command.params.get("type", "continuous")))
    except ValueError:
        raise ParameterBindingError(
            f"{ctx.command.command_id}: unknown type "
            f"{ctx.command.params.get('type')!r}; expected one of "
            f"{sorted(t.value for t in ParameterType)}"
        ) from None

    impact = ctx.command.params.get("impact")
    if impact is None:
        # §3.14 / Contract B.4's rule for an unclassified change: invalidating
        # too much costs time, too little costs correctness. A parameter whose
        # author did not say what it affects is assumed to affect everything.
        impact = ImpactDeclaration.everything()
    elif isinstance(impact, dict):
        impact = ImpactDeclaration(**impact)

    declared = str(ctx.command.params.get("dimension", ""))
    raw = ctx.command.params.get("value", ctx.command.params.get("default", 0))
    formula_text = str(ctx.command.params.get("formula", ""))
    if declared:
        dimension = declared
    elif isinstance(raw, Quantity):
        dimension = _dimension_of(raw)
    elif formula_text:
        # CR-06: a driven parameter takes the dimension its expression has.
        try:
            dimension = registry.infer_dimension(formula_text)
        except (ParameterError, FormulaError) as exc:
            raise ParameterBindingError(f"{ctx.command.command_id}: {exc}") from None
    else:
        dimension = "scalar"
    value = _canonical(ctx, raw, declared)
    unit = str(ctx.command.params.get("unit", "")) or (
        raw.unit if isinstance(raw, Quantity) else ""
    ) or (dimensions_.CANONICAL_UNIT.get(dimension, "") if formula_text else "")

    try:
        parameter = Parameter(
            param_id=new_parameter_id(),
            names=NameTriple.from_display(name),
            kind=kind,
            description=str(ctx.command.params.get("description", "")),
            unit=unit,
            dimension=dimension,
            default=_limit(ctx, ctx.command.params.get("default", raw), declared, dimension),
            minimum=_limit(ctx, ctx.command.params.get("minimum"), declared, dimension),
            maximum=_limit(ctx, ctx.command.params.get("maximum"), declared, dimension),
            choices=tuple(ctx.command.params.get("choices") or ()),
            formula=str(ctx.command.params.get("formula", "")),
            constraints=tuple(ctx.command.params.get("constraints") or ()),
            may_change_topology=bool(
                ctx.command.params.get("may_change_topology", False)
            ),
            requires_remeshing=bool(ctx.command.params.get("requires_remeshing", True)),
            may_invalidate_names=bool(
                ctx.command.params.get("may_invalidate_names", False)
            ),
            impact=impact,
            group=_group(ctx),
        )
        parameter.value = parameter.coerce(value)
        parameter.check_range(parameter.value)
        registry.add(parameter)
    except (ParameterError, FormulaError) as exc:
        raise ParameterBindingError(f"{ctx.command.command_id}: {exc}") from None

    # CR-06: bring every driven value up to date now, so the table shows what
    # the expression gives instead of the placeholder. A driven value outside
    # its range refuses the definition, and the parameter is taken back out.
    # BUG-2328: the registry's names-and-formulas index answers these without a pass over every parameter.
    index = registry._index()
    names = index.by_name.keys()
    if not index.unresolved:
        # BUG-2328: when every other formula was already resolved (so its value is current) and none reads the
        # new name, only the new parameter can change.
        current = not (index.readers.get(parameter.export_name, set()) - {parameter.export_name})
        try:
            if current:
                changes = registry.evaluate_changes({parameter.export_name})
                checked = [index.by_name[name] for name in changes]  # in evaluation order
            else:
                changes = registry.evaluate()
                checked = registry.evaluation_order()
            for driven in checked:
                if driven.is_driven:
                    driven.check_range(changes[driven.export_name])
        except (ParameterError, FormulaError) as exc:
            del registry.parameters[parameter.param_id]
            raise ParameterBindingError(f"{ctx.command.command_id}: {exc}") from None
        for name, value in changes.items():
            driven = index.by_name[name]
            if value is not driven.value:  # BUG-2328: an unchanged value keeps its undo-record piece
                driven.value = value
    # BUG-2478: a new parameter describes the model as it is; a later value differing from this one is pending
    unbuilt = names - registry.built.keys()
    registry.mark_built(unbuilt if len(unbuilt) <= 1 else
                        {q.export_name for q in registry.parameters.values() if q.export_name not in registry.built})

    unresolved = sorted(parameter.dependencies() - names)
    if unresolved:  # BUG-2305: a forward reference is allowed, but a misspelt name must not wait for PARAM.SET
        ctx.warnings.append(
            f"{parameter.display_name!r}: the formula {parameter.formula!r} refers to {unresolved}, which no "
            f"registered parameter has as its export name (or display name) yet; known: "
            f"{sorted(q.export_name for q in registry.parameters.values())}. Until it is registered every "
            f"PARAM.SET / PARAM.REGENERATE fails.")

    if not parameter.is_driven:
        for row in registry.configurations:  # PM-5: every configuration gets the new parameter
            row["values"].setdefault(parameter.export_name, parameter.value)

    ctx.artifacts.append(
        OperationArtifact(kind="parameter", payload=parameter.to_dict())
    )
    if parameter.may_change_topology:
        ctx.warnings.append(
            f"{parameter.display_name!r} is declared as possibly changing "
            f"topology, so a design point that moves it cannot be accepted "
            f"automatically: §12.15 requires exact evidence for a critical "
            f"region, and a changed topology cannot supply it."
        )


# ------------------------------------------------------------------ bind


def _bind(ctx: HandlerContext, kind: BindingKind, target_param: str) -> None:
    parameter = _parameter(ctx, _require(ctx, "parameter"))
    object_name = str(_require(ctx, "object"))
    target = str(_require(ctx, target_param))

    obj = _object(ctx, object_name)
    _verify_binding(ctx, obj, kind, target)
    _same_kind(ctx, parameter, obj, kind, target)
    _mean(ctx, obj)
    if kind in (BindingKind.PROPERTY, BindingKind.DIRECT_EDIT) and parameter.kind is not ParameterType.INTEGER:
        if whole_only(obj, target):  # PLAN-038 F-3-5: a factor an earlier version stored as a whole number
            target = widen(obj, target, float(getattr(obj, target)))
        leaf = _read_path(obj, target)
        if isinstance(leaf, int) and not isinstance(leaf, bool):
            # A whole-number property (a pattern's count) refused the parameter's float with a raw TypeError at
            # the first write, after the binding had committed.
            raise ParameterBindingError(
                f"{ctx.command.command_id}: {obj.Name}.{target} holds a whole number and {parameter.display_name!r} "
                f"is a {parameter.kind.value} parameter; register it with type 'integer' to drive {target}")

    # ISSUE-31: re-binding a target to a new parameter left the old one driving
    # it too, so two parameters fought over one constraint at each regenerate.
    for other in registry_of(ctx.regions).parameters.values():
        if other is parameter or (other.binding.kind is BindingKind.NONE and not other.extra_bindings):
            continue  # BUG-4528: an unbound parameter is passed over without building its bindings
        bindings = other.all_bindings
        kept = [b for b in bindings if (b.object_name, b.target) != (obj.Name, target)]
        if len(kept) != len(bindings):
            other.binding = kept[0] if kept else Binding()
            other.extra_bindings = tuple(kept[1:])
            ctx.warnings.append(
                f"{obj.Name}.{target} was driven by {other.display_name!r}; that "
                f"binding is removed so only {parameter.display_name!r} drives it."
            )
    # BUG-2277 (was BUG-015): a second bind ADDS a target. A parameter drives
    # every target bound to it; `replace=true` drops the earlier ones instead.
    new = Binding(kind=kind, object_name=obj.Name, target=target)
    existing = [] if ctx.command.params.get("replace") else list(parameter.all_bindings)
    existing = [b for b in existing if (b.object_name, b.target) != (obj.Name, target)]
    if ctx.command.params.get("replace") and parameter.all_bindings:
        ctx.warnings.append(
            f"{parameter.display_name!r} was bound to "
            f"{', '.join(f'{b.object_name}.{b.target}' for b in parameter.all_bindings)}; "
            f"replace=true dropped that, only {obj.Name}.{target} is driven now."
        )
    parameter.binding = existing[0] if existing else new
    parameter.extra_bindings = tuple(existing[1:] + [new]) if existing else ()
    # BUG-2484: the binding takes effect now. The parameter's value is written to its targets and the model rebuilt
    # in this same step (one undo step), as PARAM.SET rebuild=True does; a target that already holds the value is not
    # written, so binding to an equal value, a replay, or a later PARAM.REGENERATE changes nothing. A rebuild that
    # fails refuses the bind like PARAM.SET rebuild=True: the facade rolls the document and the registry back, so no
    # binding is recorded and nothing is half-applied.
    # A formula-driven value is current only once every formula resolves (PARAM.REGISTER evaluates them then); while
    # a forward reference is still unregistered the model cannot be regenerated at all, so the binding is recorded
    # and the value reaches the model at the PARAM.REGENERATE that follows the missing name.
    registry = _registry(ctx)
    unresolved = sorted(registry.unresolved_names()) if parameter.is_driven else ()  # BUG-2328: from the index
    if parameter.is_driven and unresolved:
        ctx.warnings.append(f"{parameter.display_name!r} is not written to {obj.Name}.{target} yet: its formula "
                            f"cannot be evaluated until {', '.join(unresolved)} is registered; it is applied at the "
                            f"next PARAM.REGENERATE after that")
    else:
        _regenerate_point(ctx, {}, only={(b.object_name, b.target) for b in parameter.all_bindings},
                          bound=[parameter])
    ctx.artifacts.append(
        OperationArtifact(
            kind="parameter_binding",
            payload={
                "param_id": str(parameter.param_id),
                "export_name": parameter.export_name,
                "binding": parameter.binding.to_dict(),
                "bindings": [b.to_dict() for b in parameter.all_bindings],
            },
        )
    )
    ctx.modified.append(EntityRef("object", obj.Name))


def _mean(ctx: HandlerContext, obj) -> None:
    """F-12-4: from here on the name of `obj` means this object; bindings left from a deleted one of that name go."""
    registry, number = _registry(ctx), getattr(obj, "ID", 0)
    if registry.targets.get(obj.Name, number) != number:
        for parameter in registry.parameters.values():
            for binding in _drop(parameter, lambda b: b.object_name == obj.Name):
                ctx.warnings.append(f"{parameter.display_name} drove {obj.Name}.{binding.target} of an object that was "
                                    f"deleted; that binding is removed.")
    if number:
        registry.targets[obj.Name] = number


def _same_kind(ctx: HandlerContext, parameter: Parameter, obj, kind: BindingKind, target: str) -> None:
    """F-12-11: an angle parameter does not drive a length (45 deg became 45 mm). A target or a parameter without a
    dimension takes any number, as before."""
    if kind is BindingKind.SKETCH:
        constraint = next(c for c in obj.Constraints if getattr(c, "Name", "") == target)
        has = "angle" if getattr(constraint, "Type", "") == "Angle" else "length"
    elif kind in (BindingKind.PROPERTY, BindingKind.DIRECT_EDIT):
        has = str(getattr(getattr(_read_path(obj, target), "Unit", None), "Type", "")).lower()
    else:
        return
    if parameter.dimension != has and {parameter.dimension, has} <= {"length", "angle", "area", "volume"}:
        raise ParameterBindingError(f"{parameter.display_name} is of the kind {parameter.dimension} and cannot drive "
                                    f"{obj.Name}.{target}, which is of the kind {has}.")


def _drop(parameter: Parameter, gone) -> list:
    """Remove the bindings of `parameter` for which `gone(binding)` holds; returns them."""
    bindings = parameter.all_bindings
    dropped = [b for b in bindings if gone(b)]
    if dropped:
        kept = [b for b in bindings if not gone(b)]
        parameter.binding = kept[0] if kept else Binding()
        parameter.extra_bindings = tuple(kept[1:])
    return dropped


def unbind(ctx: HandlerContext) -> None:
    """PARAM.UNBIND (F-12-3, F-12-4): a parameter stops driving a target; the target keeps its value.

    `object` and `target` name the binding; without them every binding of the parameter goes. The object need not
    exist any more: this is how a binding to a deleted one is removed.
    """
    registry = _registry(ctx)
    parameter = _parameter(ctx, _require(ctx, "parameter"))
    params = ctx.command.params
    name, target = params.get("object"), params.get("target")
    dropped = _drop(parameter, lambda b: name in (None, "", b.object_name) and target in (None, "", b.target))
    if not dropped:
        where = ".".join(str(v) for v in (name, target) if v)
        raise input_error(ParameterBindingError(
            f"{parameter.display_name} does not drive {where}." if where else
            f"{parameter.display_name} drives nothing."))
    used = {b.object_name for p in registry.parameters.values() for b in p.all_bindings}
    for gone in {b.object_name for b in dropped} - used:
        registry.targets.pop(gone, None)
    ctx.artifacts.append(OperationArtifact(kind="parameter_unbound", payload={
        "param_id": str(parameter.param_id), "export_name": parameter.export_name,
        "removed": [b.to_dict() for b in dropped], "bindings": [b.to_dict() for b in parameter.all_bindings]}))


_INDEXED = re.compile(r"^([A-Za-z_]\w*)\[(\d+)\]$")
_COMPONENTS = ("x", "y", "z")


def _split_part(part: str):
    """('Points', 2) for 'Points[2]', ('Length', None) for 'Length'."""
    match = _INDEXED.match(part)
    return (match.group(1), int(match.group(2))) if match else (part, None)


def indexed_targets(name: str, count: int) -> list[str]:
    """Binding targets for every coordinate of the `count` points of list property `name` (BUG-2284)."""
    return [f"{name}[{i}].{axis}" for i in range(count) for axis in _COMPONENTS]


def _alias(obj, name: str) -> str:
    """BUG-2304: a polyline (Part::Polygon) keeps its points in `Nodes`; `Points[i]`, the name every other
    curve uses, reaches them too."""
    if name == "Points" and not hasattr(obj, "Points") and hasattr(obj, "Nodes"):
        return "Nodes"
    if not hasattr(obj, name) and hasattr(obj, name + "Decimal"):
        return name + "Decimal"  # PLAN-038 F-3-5: a whole-number factor that became a decimal one (`widen`)
    return name


#: BUG-2335: a Rotation's yaw / pitch / roll (degrees), readable and bindable like a property.
_YPR = ("Yaw", "Pitch", "Roll")
#: BUG-2335: a binding into one rotation: `<path>.Rotation.Axis.x|y|z`, `.Angle`, `.Yaw|Pitch|Roll`.
_ROTATION_PART = re.compile(r"^(.*\bRotation)\.(?:Axis\.([xyz])|(Angle|Yaw|Pitch|Roll))$")


def _read_path(obj, target: str):
    """The value at `Length`, `Placement.Base.y` or `Points[2].z`; raises AttributeError/IndexError."""
    for part in target.split("."):
        name, index = _split_part(part)
        if name in _YPR and hasattr(obj, "getYawPitchRoll"):
            obj = obj.getYawPitchRoll()[_YPR.index(name)]
            continue
        obj = getattr(obj, _alias(obj, name))
        if index is not None:
            obj = list(obj)[index]
    return obj


def _has_path(obj, target: str) -> bool:
    """`Length`, or a dotted path into a value property: `Placement.Base.y`, or into one point of a
    point-list property: `Points[2].z` (a spline or loft section's shape, BUG-2284)."""
    try:
        leaf = _read_path(obj, target)
    except (AttributeError, IndexError, TypeError):
        return False
    # An indexed path must end in a coordinate or in one number of a number list (`Twist[2]`, BUG-2336):
    # a parameter is a number, not a whole point.
    return ("[" not in target or target.rsplit(".", 1)[-1] in _COMPONENTS
            or (isinstance(leaf, (int, float)) and not isinstance(leaf, bool)))


def _set_path(obj, parts: list[str], value) -> None:
    """Write through a dotted path. A Placement or Vector read from a document
    object is a copy, so each level is assigned back to its owner (an indexed
    level writes the whole list back with that one item replaced)."""
    name, index = _split_part(parts[0])
    name = _alias(obj, name)
    if len(parts) > 1:
        child = getattr(obj, name)
        if index is not None:
            items = list(child)
            _set_path(items[index], parts[1:], value)
            setattr(obj, name, items)
            return
        _set_path(child, parts[1:], value)
        value = child
    elif parts[0] == "Angle" and hasattr(obj, "Axis") and hasattr(obj, "Q"):
        # BUG-059: an angle parameter is canonical in degrees, but a
        # Rotation stores Angle in radians; 90 must not become 90 rad.
        value = math.radians(float(value))
    if index is not None:
        items = list(getattr(obj, name))
        if not isinstance(items[index], (int, float)) or isinstance(items[index], bool):
            raise ParameterBindingError(f"{parts[0]!r}: bind a coordinate, e.g. {name}[{index}].x")
        items[index] = float(value)  # BUG-2336: one number of a number list (a sweep's Twist law)
        setattr(obj, name, items)
        return
    setattr(obj, name, value)


def _rotation_jobs(registry) -> dict:
    """{(object, rotation path): {"x"|"y"|"z"|"Angle"|"Yaw"|"Pitch"|"Roll": value}} for every rotation with a
    bound axis component or yaw / pitch / roll (BUG-2335). Such a rotation is written once per regeneration with
    all its bound values together: a component written on its own was normalised with the axis the previous
    regeneration left, so the result depended on the history."""
    found: dict = {}
    for parameter in registry.evaluation_order():
        for binding in parameter.all_bindings:
            match = _ROTATION_PART.match(binding.target)
            if match and binding.kind in (BindingKind.PROPERTY, BindingKind.DIRECT_EDIT):
                found.setdefault((binding.object_name, match.group(1)), {})[
                    match.group(2) or match.group(3)] = parameter.value
    return {key: values for key, values in found.items() if set(values) - {"Angle"}}


def _apply_rotation(ctx: HandlerContext, object_name: str, path: str, values: dict) -> None:
    """Write one rotation from its bound values in one assignment (BUG-2335).

    Axis components (with Angle, degrees) and yaw / pitch / roll (degrees) are two ways to say one rotation; a
    rotation bound both ways is refused. An axis component left unbound is 0, not the current axis's: that one
    was normalised by the last write, so a partial binding (x and y only, a tilt about a horizontal axis) would
    still depend on the history. An unbound Angle, yaw, pitch or roll keeps its value.
    """
    obj = _object(ctx, object_name)
    parts = path.split(".")
    chain = [obj]
    for part in parts:
        chain.append(getattr(chain[-1], part))
    rotation = chain[-1]
    if set(values) & set(_YPR):
        if set(values) & {"x", "y", "z", "Angle"}:
            raise ParameterBindingError(
                f"{ctx.command.command_id}: {object_name}.{path} is bound both by axis/angle and by "
                f"yaw/pitch/roll; bind one form only")
        ypr = list(rotation.getYawPitchRoll())
        for i, name in enumerate(_YPR):
            if name in values:
                ypr[i] = float(values[name])
        rotation.setYawPitchRoll(*ypr)
    else:
        axis = rotation.Axis
        for component in _COMPONENTS:
            setattr(axis, component, float(values.get(component, 0.0)))
        if not any(values.get(component) for component in _COMPONENTS):
            raise ParameterBindingError(
                f"{ctx.command.command_id}: {object_name}.{path}: the bound axis components are all 0 "
                f"(an unbound one counts as 0); a rotation axis needs a length")
        degrees = float(values["Angle"]) if "Angle" in values else math.degrees(rotation.Angle)
        rotation = type(rotation)(axis, degrees)  # Rotation(axis, angle in degrees): one normalisation
    chain[-1] = rotation
    for owner, part, child in reversed(list(zip(chain, parts, chain[1:]))):
        setattr(owner, part, child)


def _verify_binding(ctx: HandlerContext, obj, kind: BindingKind, target: str) -> None:
    """Fail now, not at the first regeneration.

    A binding that names a property which does not exist is a study that dies
    at design point 1 of 200, hours after someone set it up. The check is cheap
    and the alternative is not.

    The branches follow `_apply`, deliberately: whatever `_apply` will write to
    is what this has to find. `PROPERTY` and `DIRECT_EDIT` share a branch here
    because they share one there -- ADR-RG1-001 settled that a §14.4 binding
    "is a property binding, not new machinery", so a Direct Edit Stack node's
    `Distance` is verified by exactly the rule that verifies a pad's `Length`.
    Splitting them was the whole of the defect this function exists to prevent:
    `DIRECT_EDIT` fell out of the chain unchecked and its refusal landed at the
    first `PARAM.REGENERATE` instead.

    Every kind is handled or raised. A silent fall-through is how a binding
    kind loses its check without any test noticing, which is precisely how it
    was lost the first time.
    """
    from ..cad.feature_relations import relation_driving  # noqa: PLC0415 - BUG-2498

    relation = relation_driving(obj, f"Constraints.{target}" if kind is BindingKind.SKETCH else target)
    if relation:  # the relation's expression would overwrite the bound value at every recompute
        raise ParameterBindingError(
            f"{ctx.command.command_id}: {obj.Name}.{target} is driven by the relation {relation}; one input has "
            f"one driver. Bind the relation's master instead, or remove it with CAD.RELATION.DELETE first.")
    how, driver = targets.other_driver(obj, Binding(kind=kind, object_name=obj.Name, target=target))
    if how == "expression":  # F-12-1: it would put its own value back at every recompute
        raise ParameterBindingError(f"{obj.Name}.{target} is driven by the expression {driver}. Remove the expression "
                                    f"before you bind a parameter.")
    if how == "layout":  # F-12-18: the next CAD.LAYOUT.UPDATE writes the master's value
        raise ParameterBindingError(f"{obj.Name}.{target} is driven by the master layout {driver}. Break the layout "
                                    f"link before you bind a parameter.")
    if kind in (BindingKind.PROPERTY, BindingKind.DIRECT_EDIT):
        if not _has_path(obj, target):
            hint = ""
            if kind is BindingKind.DIRECT_EDIT:
                # §14.4's binding drives the direct-edit record FoamCAD added,
                # and the dimension it records is an ordinary document property
                # (ADR-RG1-001). Naming the properties the node does carry is
                # the difference between "typo" and "wrong object".
                carried = sorted(getattr(obj, "PropertiesList", ()) or ())
                if carried:
                    hint = f" The node carries: {carried}."
            raise ParameterBindingError(
                f"{ctx.command.command_id}: {obj.Name} has no property "
                f"{target!r}. A binding to a property that does not exist "
                f"fails at the first regeneration, not here.{hint}"
            )
    elif kind is BindingKind.SKETCH:
        constraints = getattr(obj, "Constraints", None)
        if constraints is None:
            raise ParameterBindingError(
                f"{ctx.command.command_id}: {obj.Name} is not a sketch"
            )
        named = [c.Name for c in constraints if getattr(c, "Name", "")]
        if target not in named:
            raise ParameterBindingError(
                f"{ctx.command.command_id}: {obj.Name} has no named constraint "
                f"{target!r}. Only named constraints can be driven; a "
                f"constraint's index moves when the sketch is edited. Named: "
                f"{named}"
            )
    elif kind is BindingKind.SPREADSHEET:
        try:
            obj.get(target)
        except Exception:  # noqa: BLE001 - the alias simply is not there
            raise ParameterBindingError(
                f"{ctx.command.command_id}: {obj.Name} has no alias {target!r}"
            ) from None
    else:
        raise ParameterBindingError(
            f"{ctx.command.command_id}: binding kind {kind.value!r} has no "
            f"target check. A binding whose target is never verified commits "
            f"here and fails at the first regeneration; refusing it is the "
            f"honest answer until the check is written."
        )


def bind_property(ctx: HandlerContext) -> None:
    """PARAM.BIND.PROPERTY (§14.1): drive a document property.

    Pad length, pocket depth, revolve angle, hole diameter, fillet radius --
    §14.1's list is mostly this one operation.
    """
    _bind(ctx, BindingKind.PROPERTY, "property")


def bind_sketch(ctx: HandlerContext) -> None:
    """PARAM.BIND.SKETCH (§14.1): drive a named sketch constraint.

    Named, never indexed. A constraint's index changes the moment someone adds
    a line above it, and a parameter that then drives a different dimension is
    a wrong model that still recomputes.
    """
    _bind(ctx, BindingKind.SKETCH, "constraint")


def bind_spreadsheet(ctx: HandlerContext) -> None:
    """PARAM.BIND.SPREADSHEET (§14.1): drive a spreadsheet alias."""
    _bind(ctx, BindingKind.SPREADSHEET, "alias")


def bind_direct_edit(ctx: HandlerContext) -> None:
    """PARAM.BIND.DIRECT_EDIT (§14.4): a parameter around a direct edit.

    RG1 is closed and passed: the Direct Edit Stack is FoamCAD features above a
    base, so a direct edit *has* a property to drive and this is a
    `BIND.PROPERTY` with a different name and a warning attached.

    The warning is the point. §14.4 requires FoamCAD to "clearly explain that
    STEP and STL do not normally contain the original design feature tree", and
    that these are "FoamCAD parameters wrapped around direct edits, not
    recovered original CAD intent". A user who believes they have recovered the
    designer's intent will trust this parameter further than it can carry.
    """
    _bind(ctx, BindingKind.DIRECT_EDIT, "property")
    ctx.warnings.append(
        "§14.4: this is a FoamCAD parameter wrapped around a direct edit, not "
        "recovered CAD intent. The imported model has no feature tree; this "
        "drives the direct-edit record FoamCAD added on top of it, and it "
        "cannot know what the original designer meant by the face it moves."
    )


# ------------------------------------------------------------------- set


def _apply(ctx: HandlerContext, parameter: Parameter, value, binding: Binding | None = None) -> None:
    """Write one parameter's value to one target it drives (`binding`, default the first)."""
    binding = parameter.binding if binding is None else binding
    if binding.kind is BindingKind.NONE:
        return
    obj = _object(ctx, binding.object_name)

    if binding.kind in (BindingKind.PROPERTY, BindingKind.DIRECT_EDIT):
        if binding.target.startswith("Placement"):
            from ..direct.stack import why_not_moved  # noqa: PLC0415

            reason = why_not_moved(obj)  # F-24-7
            if reason:
                raise ParameterBindingError(f"{ctx.command.command_id}: {reason}")
        if binding.target == "ShellThickness" and hasattr(obj, "ShellOffsets"):
            # F-12-24: the wall lives in the shell's offsets, as in CAD.FEATURE.SET
            from ..cad.closed_shell import set_thickness  # noqa: PLC0415
            from ..cad.handlers import GeometryError  # noqa: PLC0415

            try:
                set_thickness(obj, float(value))
            except GeometryError as exc:
                raise ParameterBindingError(f"{exc} Nothing was changed.") from None
        _set_path(obj, binding.target.split("."), value)
    elif binding.kind is BindingKind.SKETCH:
        index = next(
            (
                i
                for i, c in enumerate(obj.Constraints)
                if getattr(c, "Name", "") == binding.target
            ),
            None,
        )
        if index is None:
            raise ParameterBindingError(
                f"{ctx.command.command_id}: sketch {obj.Name} no longer has a "
                f"constraint named {binding.target!r}; the binding is stale"
            )
        from ..cad.sketch_datum import DatumError, set_datum  # noqa: PLC0415 - BUG-2280/2292/2293

        try:
            set_datum(obj, index, _sketch_value(parameter, obj.Constraints[index], value))
        except DatumError as exc:
            raise ParameterBindingError(f"{ctx.command.command_id}: {obj.Name}: {exc}") from None
    elif binding.kind is BindingKind.SPREADSHEET:
        obj.set(binding.target, targets.cell_text(parameter, value, obj.getContents(binding.target)))


def _sketch_value(parameter: Parameter, constraint, value) -> float:
    """The datum `set_datum` takes for `value`: BUG-2333 (as BUG-059 for a placement), an angle parameter is
    canonical in degrees but a sketch angle constraint holds radians. A scalar parameter is written as it is
    (a `radians(...)` formula already gives radians)."""
    if parameter.dimension == "angle" and str(getattr(constraint, "Type", "")).startswith("Angle"):
        return math.radians(float(value))
    return float(value)


def _writes(ctx: HandlerContext, parameters, only: set | None, written: set) -> tuple[list, set]:
    """F-12-1, F-12-3, F-12-4: ([(parameter, binding)] whose target must be written, the export names of parameters
    a second driver holds off). `only` (BUG-2484): just these (object, target) bindings.

    A binding whose object or property is gone is passed over with a warning, so it does not stop the others. A
    target that an expression or a master layout drives as well would not keep the parameter's value: refused when
    the step changes that parameter (`written`), else passed over with a warning that names both.
    """
    registry, doc = _registry(ctx), ctx.document
    tolerance = 0.0 if only is None else BIND_HOLD_TOLERANCE
    out, held_off = [], set()
    for parameter in parameters:
        for binding in parameter.all_bindings:
            # BUG-244: a write touches its object even when the value is the one already there, so every point
            # rebuilt every bound object and all their dependents (184 of 216 objects on the airliner).
            if only is not None and (binding.object_name, binding.target) not in only:
                continue
            if targets.same_object(registry, doc, binding) and _holds(ctx, parameter, parameter.value, binding,
                                                                      tolerance):
                continue
            lost = targets.lost(registry, doc, parameter, binding) if doc is not None else ""
            if lost:
                ctx.warnings.append(lost)
                continue
            double = targets.two_drivers(ctx, parameter, binding) if doc is not None else ""
            if double and parameter.export_name in written:
                raise ParameterBindingError(f"{double} Nothing was changed.")
            if double:
                ctx.warnings.append(double)
                held_off.add(parameter.export_name)
                continue
            out.append((parameter, binding))
    return out, held_off


def _sketch_jobs(ctx: HandlerContext, writes: list) -> dict:
    """{sketch name: {constraint name: value}} for every sketch binding whose value must change (BUG-2295);
    `writes`: what `_writes` found to write."""
    jobs: dict = {}
    for parameter, binding in writes:
        if binding.kind is BindingKind.SKETCH:
            obj = ctx.document.getObject(binding.object_name) if ctx.document is not None else None
            constraint = next((c for c in getattr(obj, "Constraints", ()) or ()
                               if getattr(c, "Name", "") == binding.target), None)
            jobs.setdefault(binding.object_name, {})[binding.target] = _sketch_value(
                parameter, constraint, parameter.value)
    return jobs


def _apply_sketch_group(ctx: HandlerContext, sketch_name: str, values: dict) -> None:
    """Write several dimensions of one sketch in one joint move (see `sketch_datum.set_datums`)."""
    from ..cad.sketch_datum import DatumError, set_datums  # noqa: PLC0415 - BUG-2295
    from ..cad import ellipse_axes  # noqa: PLC0415 - BUG-2344

    obj = _object(ctx, sketch_name)

    def indices() -> dict:
        changes = {}
        for target, value in values.items():
            index = next((i for i, c in enumerate(obj.Constraints) if getattr(c, "Name", "") == target), None)
            if index is None:
                raise ParameterBindingError(
                    f"{ctx.command.command_id}: sketch {obj.Name} no longer has a "
                    f"constraint named {target!r}; the binding is stale")
            changes[index] = value
        return changes

    changes = indices()
    try:
        # BUG-2344: an ellipse whose bound sizes cross turns a quarter turn first (its constraints move lines)
        swapped = [e for e in ellipse_axes.crossing(obj, changes) if ellipse_axes.swap(obj, e, set_datums)]
        if swapped:
            changes = indices()
            ctx.warnings.append(f"{obj.Name}: the axes of ellipse {', '.join(map(str, swapped))} swapped roles "
                                f"(its bound sizes crossed), so it turned a quarter turn")
        set_datums(obj, changes)
    except DatumError as exc:
        raise ParameterBindingError(f"{ctx.command.command_id}: {obj.Name}: {exc}") from None


# BUG-2500: a bind writes nothing when its target already holds the value to this precision. Step lists and saved
# workflows carry numbers to 6 decimals, so a point stored at 99.666667 and bound to `span - 1/3` holds it. Writing
# the 3.3e-7 difference into one corner of a planar loft section made the section non-planar and the loft invalid;
# the PARAM.REGENERATE after the binding writes the exact value to every bound corner together.
BIND_HOLD_TOLERANCE = 1e-6


def _holds(ctx: HandlerContext, parameter: Parameter, value, binding: Binding | None = None,
           tolerance: float = 0.0) -> bool:
    """True when what `parameter` drives already holds exactly what `_apply`
    would write, so writing it would only touch the object (BUG-244).

    Exact equality on purpose: anything unreadable, or not bit-identical to
    the value `_apply` would write, is written as before. A bind passes
    `tolerance` (BUG-2500, `BIND_HOLD_TOLERANCE`): a number within it holds.
    """
    binding = parameter.binding if binding is None else binding
    try:
        if binding.kind is BindingKind.SPREADSHEET:
            content = ctx.document.getObject(binding.object_name).getContents(binding.target)
            return targets.same_cell(content, targets.cell_text(parameter, value, content))
        current, value = _standing(ctx, parameter, value, binding)
        if isinstance(current, bool) or isinstance(value, bool):
            return type(current) is type(value) and current == value
        return (isinstance(current, (int, float)) and isinstance(value, (int, float))
                and abs(float(current) - float(value)) <= tolerance)
    except Exception:  # noqa: BLE001 - unreadable: write it, as before
        return False


def _standing(ctx: HandlerContext, parameter: Parameter, value, binding: Binding) -> tuple:
    """(what the target of a property or sketch `binding` holds now, `value` as `_apply` writes it); raises when it
    cannot be read."""
    obj = ctx.document.getObject(binding.object_name)
    if binding.kind is BindingKind.SKETCH:
        from ..cad.sketch_datum import datum_scale  # noqa: PLC0415 - BUG-2280: an ellipse axis holds 2 x radius

        at = next(i for i, c in enumerate(obj.Constraints) if getattr(c, "Name", "") == binding.target)
        current = obj.Constraints[at].Value / datum_scale(obj, at)
        value = _sketch_value(parameter, obj.Constraints[at], value)  # BUG-2333: as _apply writes it
    elif binding.kind in (BindingKind.PROPERTY, BindingKind.DIRECT_EDIT):
        *owners, leaf = binding.target.split(".")
        if "[" in leaf:  # Twist[2]: one number of a number list (BUG-2336)
            current = _read_path(obj, binding.target)
        else:
            if "[" in binding.target:  # Points[2].z: a coordinate of one stored point
                obj = _read_path(obj, ".".join(owners))
            else:
                for part in owners:
                    obj = getattr(obj, part)
            current = _read_path(obj, leaf)  # a plain attribute, or a rotation's Yaw (BUG-2335)
        if leaf == "Angle" and hasattr(obj, "Axis") and hasattr(obj, "Q"):
            value = math.radians(float(value))  # as _set_path writes it
    else:
        raise ValueError(binding.kind)
    return (current.Value if type(current).__name__ == "Quantity" else current), value


def _not_standing(ctx: HandlerContext, writes: list) -> list[str]:
    """F-12-1: every value written that the recompute did not leave standing. A rotation is read back in another form
    than it is written (axis normalised, angle wrapped), so it is not compared."""
    out = []
    for parameter, binding in writes:
        if binding.kind is BindingKind.SPREADSHEET or _ROTATION_PART.match(binding.target):
            continue
        try:
            current, wanted = _standing(ctx, parameter, parameter.value, binding)
        except Exception:  # noqa: BLE001 - not readable: nothing to compare
            continue
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (current, wanted)):
            continue
        if binding.kind is BindingKind.SKETCH:  # the side of a dimension is the solver's
            current, wanted = abs(current), abs(wanted)
        if abs(current - wanted) > max(BIND_HOLD_TOLERANCE, 1e-9 * abs(wanted)):
            out.append(f"{binding.object_name}.{binding.target} should be {wanted:g} but is {current:g}")
    return out


def set_value(ctx: HandlerContext) -> None:
    """PARAM.SET (§14.3 step 2): give a parameter a value.

    Applies formulas and checks every constraint before writing anything. A
    document half-updated with values that violate a constraint is a model that
    recomputes into a shape nobody specified.
    """
    registry = _registry(ctx)
    parameter = _parameter(ctx, _require(ctx, "parameter"))

    if parameter.is_driven:
        raise ParameterBindingError(
            f"{ctx.command.command_id}: {parameter.display_name!r} is driven "
            f"by the formula {parameter.formula!r}. Setting it would be "
            f"overwritten by the next evaluation; change the formula, or the "
            f"parameters it reads."
        )

    raw = _canonical(ctx, _require(ctx, "value"), parameter.dimension)
    previous = parameter.value
    before_all = {p.export_name: p.value for p in registry.parameters.values()}
    try:
        parameter.value = parameter.coerce(raw)
        parameter.check_range(parameter.value)
        values = registry.evaluate()
    except (ParameterError, FormulaError) as exc:
        parameter.value = previous
        raise ParameterBindingError(f"{ctx.command.command_id}: {exc}") from None

    violations = registry.violations(values)
    if violations:
        parameter.value = previous
        raise ParameterBindingError(
            f"{ctx.command.command_id}: {len(violations)} constraint(s) would "
            f"be violated: " + "; ".join(violations[:4])
        )

    for driven in registry.evaluation_order():
        driven.value = values[driven.export_name]
    configs.sync_active(registry)  # an edit belongs to the active configuration (PM-5)

    # BUG-603: `rebuild=True` writes the value through and recomputes in this
    # same step (what PARAM.REGENERATE does for this one value); without it the
    # model follows at the next PARAM.REGENERATE / Apply Variant.
    rebuilt = bool(ctx.command.params.get("rebuild", False))
    if rebuilt:
        try:
            _regenerate_point(ctx, {parameter.export_name: parameter.value})
        except Exception:
            for name, value in before_all.items():
                found = registry.find_by_export_name(name)
                if found is not None:
                    found.value = value
            raise
        configs.sync_active(registry)

    ctx.artifacts.append(
        OperationArtifact(
            kind="parameter_set",
            payload={
                "param_id": str(parameter.param_id),
                "export_name": parameter.export_name,
                "from": previous,
                "to": parameter.value,
                "rebuilt": rebuilt,
                "values": {k: v for k, v in values.items()},
            },
        )
    )


# ------------------------------------------------- replace / unregister

#: What PARAM.REPLACE may change. Name, type, dimension and binding stay: a
#: formula refers to the export name, and the binding has its own op.
_REPLACEABLE = ("formula", "value", "default", "minimum", "maximum", "description",
                "choices", "constraints", "dimension", "group")


def replace(ctx: HandlerContext) -> None:
    """PARAM.REPLACE (ISSUE-31): change a registered parameter's definition.

    Keeps its id, export name and binding, so the constraint it drives and the
    formulas that read it are untouched. ``formula=""`` frees a driven
    parameter. The registry is re-evaluated and every constraint checked
    before anything is kept; the model is rebuilt by PARAM.REGENERATE, as after
    PARAM.SET.
    """
    import dataclasses  # noqa: PLC0415

    registry = _registry(ctx)
    parameter = _parameter(ctx, _require(ctx, "parameter"))
    params = ctx.command.params
    given = [key for key in _REPLACEABLE if key in params]
    if not given:
        raise ParameterBindingError(
            f"{ctx.command.command_id}: nothing to replace; give one of {list(_REPLACEABLE)}"
        )
    changes: dict[str, Any] = {}
    # BUG-602: Edit Definition can change the dimension (a legacy scalar that
    # holds a length formula); later values convert by the new dimension.
    dimension = str(params["dimension"]) if "dimension" in params else parameter.dimension
    if "dimension" in params:
        if dimension.strip().lower() not in dimensions_.BY_NAME:
            raise ParameterBindingError(
                f"{ctx.command.command_id}: dimension {dimension!r} is not one of "
                f"{sorted(k for k in dimensions_.BY_NAME if k)}"
            )
        dimension = dimension.strip().lower()
        if dimension != parameter.dimension:
            changes["dimension"] = dimension
            if parameter.unit in ("", "ratio") or parameter.unit == dimensions_.CANONICAL_UNIT.get(
                    parameter.dimension, ""):
                changes["unit"] = dimensions_.CANONICAL_UNIT.get(dimension, "")
    for key in given:
        raw = params[key]
        if key == "dimension":
            continue
        if key in ("value", "default", "minimum", "maximum"):
            changes[key] = None if raw is None else _canonical(ctx, raw, dimension)
        elif key in ("choices", "constraints"):
            changes[key] = tuple(raw or ())
        elif key == "group":
            changes[key] = _group(ctx)
        else:
            changes[key] = str(raw)
    previous = parameter
    before_all = {p.export_name: p.value for p in registry.parameters.values()}
    try:
        updated = dataclasses.replace(parameter, **changes)
        if "value" in changes:
            if updated.is_driven:
                raise ParameterError(
                    f"{parameter.display_name!r} has a formula; a value would be "
                    f"overwritten by it. Give formula=\"\" to free it."
                )
            updated.value = updated.coerce(changes["value"])
        registry.parameters[parameter.param_id] = updated
        registry.validate()
        values = registry.evaluate()
        violations = registry.violations(values)
        if violations:
            raise ParameterError(
                f"{len(violations)} constraint(s) would be violated: " + "; ".join(violations[:4])
            )
    except (ParameterError, FormulaError) as exc:
        registry.parameters[parameter.param_id] = previous
        raise ParameterBindingError(f"{ctx.command.command_id}: {exc}") from None
    for driven in registry.evaluation_order():
        driven.value = values[driven.export_name]
    configs.sync_active(registry)  # an edit belongs to the active configuration (PM-5)
    # N9-16: a new formula/value changes what a bound parameter says, so the model must follow in this same
    # step; otherwise the registry and the geometry disagree until someone remembers to regenerate (and an
    # undo or a reopen would keep the disagreement). A rebuild that fails refuses the replace.
    rebuilt = False
    if ctx.document is not None and any(
            p.binding.kind is not BindingKind.NONE and p.value != before_all.get(p.export_name)
            and not all(_holds(ctx, p, p.value, b) for b in p.all_bindings)
            for p in registry.parameters.values()):
        try:
            _regenerate_point(ctx, {})
        except Exception:
            registry.parameters[parameter.param_id] = previous
            for name, value in before_all.items():
                found = registry.find_by_export_name(name)
                if found is not None:
                    found.value = value
            raise
        configs.sync_active(registry)
        rebuilt = True
    ctx.artifacts.append(
        OperationArtifact(
            kind="parameter_replaced",
            payload={
                "param_id": str(updated.param_id),
                "export_name": updated.export_name,
                "changed": sorted(changes),
                "rebuilt": rebuilt,
                "from": {key: getattr(previous, key) for key in sorted(changes)},
                "parameter": updated.to_dict(),
            },
        )
    )
    if updated.binding.kind is not BindingKind.NONE and not rebuilt:
        ctx.warnings.append(
            f"{updated.display_name!r} is bound to {updated.binding.object_name}."
            f"{updated.binding.target}; PARAM.REGENERATE (Apply Variant) rebuilds "
            f"the model with the new definition."
        )


def unregister(ctx: HandlerContext) -> None:
    """PARAM.UNREGISTER (ISSUE-31): remove a parameter and its binding.

    Refused while another parameter's formula reads it, naming them: removing
    it would leave those formulas with no value. The target it drove keeps its
    current value; nothing in the model is rebuilt.
    """
    registry = _registry(ctx)
    parameter = _parameter(ctx, _require(ctx, "parameter"))
    readers = sorted(
        other.display_name for other in registry.parameters.values()
        if other is not parameter and parameter.export_name in other.dependencies()
    )
    if readers:
        raise ParameterBindingError(
            f"{ctx.command.command_id}: {parameter.display_name!r} is read by the "
            f"formula of {readers}; replace or unregister those first"
        )
    del registry.parameters[parameter.param_id]
    configs.forget_parameter(registry, parameter.export_name)
    ctx.artifacts.append(
        OperationArtifact(kind="parameter_unregistered", payload=parameter.to_dict())
    )


def rename(ctx: HandlerContext) -> None:
    """PARAM.RENAME (BUG-2331): give a parameter a new name, in one step.

    The id, value, definition and bindings stay. Every formula and constraint that reads the old name is
    rewritten to the new export name, and the configuration values keyed by it follow, so nothing has to be
    built twice to change a name. Refused, with nothing changed, when the new export name is taken.
    """
    import dataclasses  # noqa: PLC0415

    from .formula import CONSTANTS, rename_identifier  # noqa: PLC0415

    registry = _registry(ctx)
    parameter = _parameter(ctx, _require(ctx, "parameter"))
    new_name = str(_require(ctx, "new_name")).strip()
    try:
        names = NameTriple.from_display(new_name)
    except ValueError as exc:
        raise input_error(ParameterBindingError(f"{ctx.command.command_id}: {exc}")) from None
    old, new = parameter.export_name, names.export_name
    clash = registry.find_by_export_name(new)
    if clash is not None and clash is not parameter:
        raise input_error(ParameterBindingError(
            f"{ctx.command.command_id}: export name {new!r} is already used by {clash.display_name!r}"))
    if new in CONSTANTS or keyword.iskeyword(new):  # BUG-2356: a function name is fine (bare, it reads the parameter)
        raise input_error(ParameterBindingError(_reserved(ctx, new)))
    before = dict(registry.parameters)
    rewritten = []
    try:
        for other in list(registry.parameters.values()):
            changes = {}
            if other.formula:
                changes["formula"] = rename_identifier(other.formula, old, new)
            if other.constraints:
                changes["constraints"] = tuple(rename_identifier(c, old, new) for c in other.constraints)
            changes = {k: v for k, v in changes.items() if v != getattr(other, k)}
            if other is parameter:
                changes["names"] = names
            elif changes:
                rewritten.append(other.export_name)
            if changes:
                registry.parameters[other.param_id] = dataclasses.replace(other, **changes)
        registry.validate()
    except (ParameterError, FormulaError) as exc:
        registry.parameters.clear()
        registry.parameters.update(before)
        raise ParameterBindingError(f"{ctx.command.command_id}: {exc}") from None
    for row in registry.configurations:
        if old in row["values"]:
            row["values"][new] = row["values"].pop(old)
    if old != new and old in registry.built:  # F-12-6: "not rebuilt" stays with the parameter
        registry.built[new] = registry.built.pop(old)
    renamed = registry.parameters[parameter.param_id]
    ctx.artifacts.append(OperationArtifact(kind="parameter_renamed", payload={
        "param_id": str(renamed.param_id), "from": old, "to": new, "display_name": renamed.display_name,
        "rewritten": sorted(rewritten), "parameter": renamed.to_dict()}))


def register_batch(ctx: HandlerContext) -> None:
    """PARAM.REGISTER.BATCH (BUG-2329, D4): register several parameters in one command and one revision.

    Each entry of `parameters` is what PARAM.REGISTER takes (the facade types it key by key from the
    PARAM.REGISTER declaration, `param_spec`), and entries are registered in order (a formula may read an
    entry before it). Any refusal takes every entry of the batch back out.
    """
    import dataclasses  # noqa: PLC0415

    from ..facade import params as params_contract  # noqa: PLC0415

    entries = _require(ctx, "parameters")
    registry = _registry(ctx)
    before = dict(registry.parameters)
    rows = [dict(row, values=dict(row["values"])) for row in registry.configurations]
    command = ctx.command
    try:
        for number, entry in enumerate(entries):
            single = dataclasses.replace(command, command_id="PARAM.REGISTER", params=dict(entry))
            try:
                for key, value in single.params.items():
                    # BUG-3150: an int is as bare as a float here (a flag is not a number)
                    if isinstance(value, (int, float)) and not isinstance(value, bool) \
                            and not params_contract.bare_number_allowed("PARAM.REGISTER", key):
                        raise ValueError(f"parameter {key!r} is a bare number ({value}); give a Quantity with a unit")
                ctx.command = single
                HANDLERS["PARAM.REGISTER"](ctx)
            except (ValueError, ParameterBindingError) as exc:
                raise input_error(ParameterBindingError(
                    f"{command.command_id}: parameters[{number}] ({entry.get('name', '?')!r}): {exc}; "
                    f"no parameter of the batch was registered")) from None
    except Exception:
        registry.parameters.clear()
        registry.parameters.update(before)
        registry.configurations[:] = rows
        raise
    finally:
        ctx.command = command


# ------------------------------------------------------------ regenerate


def regenerate(ctx: HandlerContext) -> None:
    """PARAM.REGENERATE (§14.3): apply a design point and rebuild.

    Steps 2-5 of §14.3. Steps 7-11 -- remap, validate, confidence, commit,
    publish -- are the Facade's and the Publication Service's, and are not
    repeated here.

    Every value is applied in one transaction (step 2) *after* the whole set is
    evaluated and checked: a design point that fails a constraint must not
    leave half its values in the document, because the next recompute would
    build a shape from a mixture of two design points and nothing downstream
    would be able to tell.
    """
    registry = _registry(ctx)
    point = ctx.command.params.get("values") or {}
    if not isinstance(point, dict):
        raise ParameterBindingError(
            f"{ctx.command.command_id}: values={{export_name: value}} expected, "
            f"got {type(point).__name__}"
        )
    if ctx.command.params.get("coalesce"):
        # PLAN-028 B2: a tick of a live edit (param/edit.py) rebuilds only what the moved parameters drive -- their
        # bindings and those of the formulas that read them -- so a drag costs what the moved feature costs.
        moved = [_find(registry, str(name)) for name in point]
        bound = registry.dependents_of([p.export_name for p in moved if p is not None])
        only = {(b.object_name, b.target) for p in bound for b in p.all_bindings}
        _regenerate_point(ctx, point, only=only, bound=bound)
        registry.mark_built({p.export_name for p in bound})  # an unbound one is in step too: it drives nothing
    else:
        # F-16-18: with no values, no binding out of step and nothing to rebuild there is no change to commit
        stale = any("Touched" in (getattr(o, "State", None) or ()) for o in getattr(ctx.document, "Objects", ()))
        _regenerate_point(ctx, point)
        if not (point or stale or ctx.modified):
            ctx.no_change = (f"{ctx.command.command_id}: No change: the model is already built with these values, so "
                             f"nothing was committed.")
    configs.sync_active(registry)  # an edit belongs to the active configuration (PM-5)


def _pending_text(ctx: HandlerContext, registry, point: dict) -> str:
    """BUG-2478: a refused rebuild leaves values set that the model was not rebuilt with (an earlier PARAM.SET
    without rebuild). Name each, with the value the model still holds and how to get back in step. PARAM.SET's own
    rebuild puts its value back after the refusal, so that one is not pending."""
    pending = registry.pending(set_only=True)
    if ctx.command.command_id == "PARAM.SET":
        pending = {k: v for k, v in pending.items() if k not in point}
    if not pending:
        return ""
    current = registry.values()
    held = ", ".join(f"{k} = {v:g}" if isinstance(v, (int, float)) else f"{k} = {v!r}" for k, v in sorted(pending.items()))
    now = ", ".join(f"{k} = {current[k]:g}" if isinstance(current[k], (int, float)) else f"{k} = {current[k]!r}"
                    for k in sorted(pending))
    first, old = sorted(pending.items())[0]
    return (f" The parameters are not in step with the model: they say {now}, the model is still built with {held}"
            f" (marked 'regenerate pending' in the Parameters list). PARAM.SET {first} back to {old!r} restores the"
            f" match, or change the values and PARAM.REGENERATE again.")


class RebuildFailed(ParameterBindingError):
    """A design point was applied and the recompute left features failed."""

    def __init__(self, message: str, failed: list[str]):
        super().__init__(message)
        self.failed = failed


def _changes_base(obj):
    """True/False for a feature with a BaseFeature: does its shape differ in volume from its base's?

    None for anything else (no BaseFeature, a shape that cannot be measured, or nothing left in it to change the base
    because the features are suppressed: F-3-1).
    """
    from ..cad.history import passes_base  # noqa: PLC0415

    base = getattr(obj, "BaseFeature", None)
    if base is None or passes_base(obj):
        return None
    try:
        mine, theirs = obj.Shape, base.Shape
        if mine.isNull() or theirs.isNull():
            return None
        return abs(mine.Volume - theirs.Volume) > 1e-9 * max(1.0, abs(theirs.Volume))
    except Exception:  # noqa: BLE001 - unmeasurable: say nothing
        return None


def _bad_state(obj) -> bool:
    state = getattr(obj, "State", []) or []
    if "Invalid" in state or "Error" in state:
        return True
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        return False
    return not valid_in_own_frame(shape) or _loft_fault(obj) is not None


def _loft_fault(obj):
    """BUG-2722: why the loft `obj` is wrong for its sections although OCC reports its shape valid, or None."""
    from ..cad import loft_precheck  # noqa: PLC0415

    return loft_precheck.fault(obj)


def _skip_broken_body_features(doc, exempt, remember: dict | None = None, notes: dict | None = None,
                               objects=None) -> dict:
    """BUG-1320: suppress the Body features an edit broke, so each Body shows the edited model.

    A Body shows its tip, so a PartDesign fillet at the tip whose edges the edit removed left the Body
    showing the pre-edit model (and its edges). As a rebuild error is skipped in SolidWorks, the broken
    feature is suppressed (it passes its base through); features after it then rebuild and are checked
    in turn. Returns {name: (state it was in, its Body)}. `exempt`: names broken before the edit or bound by it.
    `remember` ({dress-up name: (base name, edge names, base shape)}, the pre-edit snapshot) lets a later
    regenerate re-find a suppressed dress-up's edges by geometry (BUG-1922/1924).
    `objects` (BUG-2328): the only objects the edit can have changed (a bind's scope); default every object.
    """
    skipped: dict = {}
    pool = doc.Objects if objects is None else list(objects)
    for _ in range(len(pool)):
        broken = []
        for obj in pool:
            if obj.Name in exempt or obj.Name in skipped:  # BUG-2328: before the parent lookup
                continue
            group = obj.getParentGeoFeatureGroup() if hasattr(obj, "getParentGeoFeatureGroup") else None
            if (group is None
                    or group.TypeId != "PartDesign::Body" or "Suppressed" not in (getattr(obj, "PropertiesList", None) or ())
                    or obj.Suppressed or not _bad_state(obj)):
                continue
            broken.append((obj, group.Name))
        if not broken:
            break
        for obj, body in broken:
            skipped[obj.Name] = (", ".join(getattr(obj, "State", []) or []) or "invalid shape", body)
            obj.Suppressed = True
            note = (notes or {}).get(obj.Name)
            _mark_regen_suppressed(obj, skipped[obj.Name][0] + (f"; {note}" if note else ""),
                                   (remember or {}).get(obj.Name))
        doc.recompute()
    return skipped


#: PartDesign dress-ups whose ``Base`` holds the picked edges as element names.
_DRESSUPS = ("PartDesign::Fillet", "PartDesign::Chamfer")
#: The same as loose features (BUG-5054): ``Base`` is the shape, ``Edges`` has a row (number, size, size) per edge.
_LOOSE_DRESSUPS = ("Part::Fillet", "Part::Chamfer")


def _topology_key(shape):
    """The incidence structure of *shape*: per edge its type and vertex numbers, per face its edge numbers.

    Two shapes with equal keys are the same topology under the index map i -> i, which is what an edit that
    only moves geometry (a sketch dimension) produces; an edit that adds, removes or reroutes an edge changes it.
    """
    vertices = shape.Vertexes
    edges = shape.Edges

    def index_of(items, item):
        for number, other in enumerate(items):
            if other.isSame(item):
                return number
        return -1

    edge_rows = tuple((type(e.Curve).__name__, tuple(sorted(index_of(vertices, v) for v in e.Vertexes)))
                      for e in edges)
    face_rows = tuple(tuple(sorted(index_of(edges, e) for e in f.Edges)) for f in shape.Faces)
    return (len(vertices), edge_rows, face_rows)


def _dressup_snapshot(doc, objects=None) -> dict:
    """{name: (base name, [edge names], base shape)} for every healthy fillet/chamfer, before an edit.
    `objects` (BUG-2328): look only at these (a bind's scope); default every object of `doc`."""
    from ..cad.handlers import objects_of_types  # noqa: PLC0415

    out: dict = {}
    for obj in (objects if objects is not None else objects_of_types(doc, _DRESSUPS + _LOOSE_DRESSUPS)):
        if getattr(obj, "TypeId", "") not in _DRESSUPS + _LOOSE_DRESSUPS or _bad_state(obj):
            continue
        try:
            base, subs = obj.Base if obj.TypeId in _DRESSUPS else (obj.Base, [f"Edge{row[0]}" for row in obj.Edges])
            shape = base.Shape
            if shape.isNull():
                continue
            out[obj.Name] = (base.Name, [str(s) for s in subs if str(s).startswith("Edge")], shape)
        except Exception:  # noqa: BLE001 - not a dress-up we can follow: leave it to the failure scan
            continue
    return out


def _pick_edges(obj, base, names) -> None:
    """Put a dress-up on these edges of `base`."""
    if obj.TypeId in _DRESSUPS:
        obj.Base = (base, names)
        return
    sizes = [tuple(row[1:]) for row in obj.Edges]
    if len(sizes) != len(names):  # an edge now in pieces
        if len(set(sizes)) != 1:
            raise ValueError("which size belongs to which piece is not known")
        sizes = sizes[:1] * len(names)
    obj.Edges = [(int(name[4:]), *size) for name, size in zip(names, sizes)]


def _follow_dressup_edges(doc, snapshot: dict, notes: dict | None = None, healthy: bool = False) -> list[str]:
    """Re-attach the dress-ups an edit broke when their base kept exactly the same topology.

    FoamCAD's element names do not survive every sketch resize (a Pad and a Fillet on two of its four side
    edges lose them). Where the base shape has the identical vertex/edge/face incidence as before, edge number
    N is still the same edge, so the stored names are written back and the feature recomputed. Where the
    topology changed nothing is guessed: the feature stays in error and the failure scan names it.
    Returns the names re-attached.  ``notes`` ({name: text}) receives, per dress-up, how its edges were found
    again when pieces were taken, or the identity outcome (ambiguous / lost, the candidates, the way out) when not.
    ``healthy``: also check a dress-up that still builds (BUG-4269, a copied history only, whose geometry did not
    move). Not after a parameter edit: there the edges move by design, so geometry cannot say which edge is the
    same one, and a found-again guess moved Q03's shank chamfer onto the head after a reopen.
    """
    followed: list[str] = []
    for _ in range(len(snapshot) + 1):
        progressed = False
        for name, (base_name, subs, old_shape) in snapshot.items():
            obj = doc.getObject(name)
            if obj is None or name in followed:
                continue
            if not _bad_state(obj):
                if healthy and _retarget_healthy(doc, obj, base_name, subs, old_shape):  # BUG-4269
                    followed.append(name)
                    progressed = True
                continue
            base = doc.getObject(base_name)
            if base is None or _bad_state(base) or base.Shape.isNull():
                continue
            try:
                if _topology_key(old_shape) == _topology_key(base.Shape):
                    chosen = subs
                else:
                    refind = _refind(_edge_memory(old_shape, subs), base.Shape)
                    chosen = refind.chosen
                    if chosen is None:
                        if notes is not None:
                            notes[name] = _edge_refind().explain(refind, name, base.Name)
                        continue
                    if notes is not None:
                        notes[name] = _edge_refind().found_text(refind)
                _pick_edges(obj, base, chosen)
            except Exception:  # noqa: BLE001 - cannot follow: the failure scan reports it
                continue
            doc.recompute()
            if not _bad_state(obj):
                followed.append(name)
                progressed = True
            else:
                try:
                    _pick_edges(obj, base, subs)  # leave the references as they were; the failure scan names it
                except Exception:  # noqa: BLE001
                    pass
        if not progressed:
            break
    return followed


def _same_edge(old, new, tol=1e-6) -> bool:
    """Whether two edges are the same piece of geometry (curve kind, length and centre)."""
    scale = max(float(old.Length), 1.0)
    return (type(old.Curve).__name__ == type(new.Curve).__name__
            and abs(float(old.Length) - float(new.Length)) <= tol * scale
            and (old.CenterOfMass - new.CenterOfMass).Length <= tol * scale)


def _retarget_healthy(doc, obj, base_name, subs, old_shape) -> bool:
    """BUG-4269: a dress-up that still builds, but whose edge numbers now name other edges of its rebuilt base.

    An old file's direct-edit node (PullRadius) rebuilt by today's code gave its edges in another order, and the
    Chamfer's Edge36 then named a groove circle instead of the end it was made on: same volume, no error, no word.
    When an edge it names now is not the edge it named before, the old edges are found again by geometry; found,
    the dress-up is put back on them (the caller says so); not found, it is left as it is. True when re-attached.
    """
    base = doc.getObject(base_name)
    if base is None or _bad_state(base) or base.Shape.isNull():
        return False
    try:
        current = [str(s) for s in obj.Base[1] if str(s).startswith("Edge")]
        shape = base.Shape
        if len(current) == len(subs) and all(
                _same_edge(old_shape.getElement(old), shape.getElement(new)) for old, new in zip(subs, current)):
            return False  # the same edges (renumbered or not)
        chosen = _refind(_edge_memory(old_shape, subs), shape).chosen
        if chosen is None or sorted(chosen) == sorted(current):
            return False
        obj.Base = (base, chosen)
    except Exception:  # noqa: BLE001 - cannot check: leave it as it is
        return False
    doc.recompute()
    if not _bad_state(obj):
        return True
    try:
        obj.Base = (base, current)
        doc.recompute()
    except Exception:  # noqa: BLE001
        pass
    return False


def _follow_edge_select(ctx: HandlerContext) -> list[str]:
    """BUG-2516: blends made with select= pick their edges again on the rebuilt base; returns the refusals."""
    from ..cad import edge_select  # noqa: PLC0415

    doc = ctx.document
    names = edge_select.selected(doc)
    before = {n: edge_select.base_and_numbers(doc.getObject(n))[1] for n in names}
    changed: list = []
    problems: list = []
    for _ in range(len(names)):  # a select blend on another one's result follows it in the next pass
        moved, problems = edge_select.follow(doc, names)
        if problems or not moved:
            break
        changed.extend(n for n in moved if n not in changed)
        doc.recompute()
    for name in changed:
        ctx.modified.append(EntityRef("object", name))
        ctx.warnings.append(f"{name}: its select rules picked edges {before[name]} -> "
                            f"{edge_select.base_and_numbers(doc.getObject(name))[1]} on the rebuilt base "
                            f"(the same edges, renumbered by the edit)")
    return problems


#: Dynamic properties on a feature that a regenerate (not the user) suppressed (BUG-1922/1924): why, and for a
#: dress-up the geometry of the edges it was built on, so a later regenerate can re-find them whatever the edit
#: history was.
_REGEN_SUPPRESSED = "FoamCADRegenSuppressed"
_EDGE_MEMORY = "FoamCADDressupEdges"

def _edge_refind():
    from ..cad import edge_refind  # noqa: PLC0415

    return edge_refind


def _edge_memory(shape, subs) -> list:
    """What to remember of the edges *subs* of *shape*: their C3 signature, neighbouring faces and bounding-box place."""
    return _edge_refind().describe(shape, subs)


def _refind(rows, shape):
    """One identity outcome (resolved / ambiguous / lost) per remembered edge row; see ``cad.edge_refind``."""
    return _edge_refind().resolve(rows, shape)


def _resolve_edges(rows, shape):
    """(edge names, "") when every remembered edge is found in *shape* by geometry, else (None, reason).

    The C3 edge classifier decides each edge: unchanged, translated, lengthened/shortened along its line or split
    into pieces on its own curve is taken; equal siblings (the four corners of a plate, the rims of two equal holes)
    are told apart by the faces beside them and by where the edge was (``cad.edge_refind``).  The result depends on
    the two shapes alone, never on the sequence of edits that led here.  What is truly ambiguous is not guessed.
    """
    refind = _refind(rows, shape)
    if refind.chosen is not None:
        return refind.chosen, ""
    return None, "; ".join("%s: %s (%s)" % (o.sub, o.outcome, o.reason) for o in refind.outcomes if not o.resolved)


def _set_dynamic(obj, name: str, kind: str, value) -> None:
    if name not in obj.PropertiesList:
        obj.addProperty(kind, name, "FoamCAD", "Set by a regenerate that suppressed this feature (BUG-1922/1924)")
        try:
            obj.setPropertyStatus(name, "Hidden")
        except Exception:  # noqa: BLE001 - cosmetic
            pass
    if getattr(obj, name) != value:
        setattr(obj, name, value)


def _mark_regen_suppressed(obj, why: str, snapshot_row) -> None:
    """Record that a regenerate (not the user) suppressed *obj*, and for a dress-up where its edges were."""
    import json  # noqa: PLC0415

    try:
        _set_dynamic(obj, _REGEN_SUPPRESSED, "App::PropertyString", why)
        if snapshot_row is not None:
            _base_name, subs, shape = snapshot_row
            _set_dynamic(obj, _EDGE_MEMORY, "App::PropertyString", json.dumps(_edge_memory(shape, subs)))
    except Exception:  # noqa: BLE001 - the marker is an aid; the suppression itself already happened
        pass


def _restore_regen_suppressed(doc, exempt, notes: dict | None = None, objects=None) -> tuple[list[str], dict]:
    """Un-suppress what an earlier regenerate suppressed when it builds again; name what cannot.

    A dress-up is first given its edges back by geometry (see ``_resolve_edges``); anything else is simply tried.
    Whatever still fails stays suppressed. Returns (restored names, {still suppressed name: reason}).
    `objects` (BUG-2328): the only objects to look at (a bind's scope); default every object of `doc`.
    """
    import json  # noqa: PLC0415

    restored: list[str] = []
    pool = doc.Objects if objects is None else list(objects)
    for _ in range(len(pool) + 1):
        progressed = False
        for obj in list(pool):
            if (obj.Name in restored or obj.Name in exempt or _REGEN_SUPPRESSED not in (getattr(obj, "PropertiesList", None) or ())
                    or not getattr(obj, "Suppressed", False) or not getattr(obj, _REGEN_SUPPRESSED)):
                continue
            old_base = None
            try:
                if obj.TypeId in _DRESSUPS and _EDGE_MEMORY in (getattr(obj, "PropertiesList", None) or ()):
                    base = obj.Base[0]
                    refind = _refind(json.loads(getattr(obj, _EDGE_MEMORY)), base.Shape)
                    chosen = refind.chosen
                    if chosen is None:
                        if notes is not None:
                            notes[obj.Name] = _edge_refind().explain(refind, obj.Name, base.Name)
                        continue
                    if notes is not None:
                        notes[obj.Name] = _edge_refind().found_text(refind)
                    old_base = obj.Base
                    obj.Base = (base, chosen)
                obj.Suppressed = False
                doc.recompute()
            except Exception:  # noqa: BLE001 - cannot be tried: it stays suppressed
                obj.Suppressed = True
                continue
            if _bad_state(obj):
                obj.Suppressed = True
                if old_base is not None:
                    obj.Base = old_base
                doc.recompute()
                continue
            setattr(obj, _REGEN_SUPPRESSED, "")
            restored.append(obj.Name)
            progressed = True
        if not progressed:
            break
    still = {o.Name: getattr(o, _REGEN_SUPPRESSED) for o in pool
             if o.Name not in exempt and _REGEN_SUPPRESSED in (getattr(o, "PropertiesList", None) or ())
             and getattr(o, "Suppressed", False) and getattr(o, _REGEN_SUPPRESSED)}
    return restored, still


def _regenerate_point(ctx: HandlerContext, point: dict, suppress: dict | None = None,
                      scan_all: bool = False, only: set | None = None, bound: list | None = None,
                      back: bool = False) -> None:
    """Apply one design point (and, for PM-5, a suppression map) in this transaction.

    `only` (BUG-2484, PARAM.BIND.*): write just these (object, target) bindings, so binding one parameter does not
    also write values other parameters hold pending a PARAM.REGENERATE; only their parameters are marked built.
    `bound` (BUG-2328, with `only`): the parameters that hold those bindings (a bind's own parameter: ISSUE-31 leaves
    no other parameter on its targets), so the write loop does not walk every parameter's bindings.

    `back` (F-12-1): the way back to values the model had; a value with a second driver is passed over, not refused.

    `suppress` maps feature name -> bool and is applied in sorted order before
    the recompute. `scan_all` makes the failure scan cover every object that
    was healthy before, not only the bound ones, so a feature downstream of a
    bound one (a chamfer on a pad) is named when it fails.
    """
    registry = _registry(ctx)
    # BUG-4528: a bind (`only`, no point) writes no value here, so there is nothing to give back on a refusal
    previous = {p.export_name: p.value for p in registry.parameters.values()} if point or only is None else {}
    topology_movers: list[str] = []

    try:
        for name, raw in sorted(point.items()):
            parameter = _find(registry, str(name))
            if parameter is None:
                raise ParameterError(
                    f"no parameter {name!r}; known: "
                    f"{sorted(previous)}"
                )
            if parameter.is_driven:
                raise ParameterError(
                    f"{parameter.display_name!r} is driven by a formula and "
                    f"cannot be set by a design point"
                )
            parameter.value = parameter.coerce(
                _canonical(ctx, raw, parameter.dimension)
            )
            parameter.check_range(parameter.value)
            if parameter.may_change_topology:
                topology_movers.append(parameter.export_name)

        # BUG-2484: a bind (`only`, no new values) writes the values the registry already holds, which `_bind` has
        # checked are current; evaluating every formula again would only make a bind's cost grow with the number of
        # parameters (BUG-2328 bar).
        values = registry.values()
        if point or only is None:
            values = registry.evaluate()
            violations = registry.violations(values)
            if violations:
                raise ParameterError(
                    f"{len(violations)} constraint(s) violated: "
                    + "; ".join(violations[:4])
                )
            for driven in registry.evaluation_order():
                driven.value = values[driven.export_name]
    except (ParameterError, FormulaError) as exc:
        for name, value in previous.items():
            found = registry.find_by_export_name(name)
            if found is not None:
                found.value = value
        raise ParameterBindingError(
            f"{ctx.command.command_id}: the design point was rejected and no "
            f"value was applied: {exc}"
        ) from None
    writers = bound if bound is not None and only is not None else None  # BUG-4528: a bind walks its own bindings
    # F-12-1: what this step sets. A single value asked for by name counts even when the registry holds it already.
    written = set()
    if not back and (point or only is None):
        named = [_find(registry, str(name)).export_name for name in point]
        written = {p.export_name for p in (registry.dependents_of(named) if named else registry.parameters.values())
                   if len(named) == 1 or p.value != previous.get(p.export_name)
                   or registry.built.get(p.export_name, p.value) != p.value}
    try:
        writes, held_off = _writes(ctx, registry.evaluation_order() if writers is None else writers, only, written)
    except ParameterBindingError:
        for name, value in previous.items():
            registry.find_by_export_name(name).value = value
        raise

    # -- rungs 1-2: snapshot what the rebuild is about to touch --------
    # Taken BEFORE any value is written: lineage compares the shape the
    # members were named on with the shape the recompute produced, and a
    # snapshot taken after _apply would compare the new shape with itself.
    # BUG-2484 (BUG-2328 bar): a bind writes only its own targets, so only they and what depends on them can
    # change; checking every object of the document (isValid on each) made a bind's cost grow with the document.
    scope = None
    if only is not None and ctx.document is not None:
        scope = set()
        for target in {name for name, _ in only}:
            obj = ctx.document.getObject(target)
            if obj is not None:
                scope.update([obj.Name, *(d.Name for d in getattr(obj, "InListRecursive", ()))])
    scanned = (() if ctx.document is None else ctx.document.Objects if scope is None
               else [o for o in (ctx.document.getObject(n) for n in sorted(scope)) if o is not None])
    # Outside the scope nothing can change, so nothing there is restored, suppressed or reported: the scans below
    # look at `scanned` only (BUG-2328: naming every other object made a bind's cost grow with the document).
    pool = None if scope is None else scanned
    bound_objects = [
        b.object_name
        for p in registry.evaluation_order()
        for b in p.all_bindings
        if scope is None or b.object_name in scope
    ]
    before_shapes = lineage_snapshot(ctx.document, dict.fromkeys(bound_objects))
    dressups_before = _dressup_snapshot(ctx.document, pool)

    # -- PM-5: deterministic suppression, sorted by feature name ---------
    suppress_before: dict[str, bool] = {}
    for name in sorted(suppress or {}):
        feature = _object(ctx, name)
        wanted = bool((suppress or {})[name])
        from ..cad import history as _history  # noqa: PLC0415 - BUG-623: Part fillets/chamfers are bypassed

        current = _history.suppressed_state(feature)
        suppress_before[name] = current
        if current != wanted:
            place = "" if wanted else _history.lost_place_warning(feature)  # F-12-27: asked before the change
            if place:
                ctx.warnings.append(place)
            _history.apply_suppressed(ctx.document, feature, wanted)
            ctx.modified.append(EntityRef("object", name))
    # BUG-521 / BUG-522: what was healthy, and which features changed their base,
    # before the edit -- so the recompute can be compared with it.
    errored_before = {o.Name for o in scanned if _bad_state(o)}
    changed_base_before = {o.Name for o in scanned if _changes_base(o)}

    # -- step 2: apply, in one transaction ----------------------------
    touched: list[str] = []
    # BUG-2295: the sketch dimensions of one sketch move together (a rounded rectangle's edges and radius).
    sketch_jobs = _sketch_jobs(ctx, writes)
    rotation_jobs = None  # BUG-2335: one write per rotation; BUG-4528: gathered at the first rotation written
    rotations_done: set = set()
    for parameter, binding in writes:
        match = _ROTATION_PART.match(binding.target)
        rotation = (binding.object_name, match.group(1)) if match else None
        if rotation is not None and rotation_jobs is None:
            rotation_jobs = _rotation_jobs(registry)
        if binding.kind is BindingKind.SKETCH:
            if binding.object_name in sketch_jobs:
                _apply_sketch_group(ctx, binding.object_name, sketch_jobs.pop(binding.object_name))
            elif binding.object_name in touched:
                continue
        elif rotation is not None and rotation in rotation_jobs:
            if rotation in rotations_done:
                continue
            _apply_rotation(ctx, rotation[0], rotation[1], rotation_jobs[rotation])
            rotations_done.add(rotation)
        else:
            _apply(ctx, parameter, parameter.value, binding)
        if binding.object_name not in touched:
            touched.append(binding.object_name)
            ctx.modified.append(EntityRef("object", binding.object_name))

    # -- steps 3-5: recompute, and detect what did not survive ---------
    failed: list[str] = []
    notes: dict = {}  # {dress-up name: how its edges were found again, or why they could not be}
    if ctx.document is not None:
        ctx.document.recompute()
        for followed in _follow_dressup_edges(ctx.document, dressups_before, notes):
            ctx.modified.append(EntityRef("object", followed))
            ctx.warnings.append(f"{followed}: its edges were re-attached by geometry after the edit (the same "
                                f"edges, found again on the rebuilt shape)" + (f"; {notes[followed]}" if notes.get(followed) else ""))
        failed.extend(_follow_edge_select(ctx))
        restored, still_suppressed = _restore_regen_suppressed(ctx.document, set(suppress or {}) | errored_before,
                                                                notes, pool)
        for name in restored:
            ctx.modified.append(EntityRef("object", name))
            ctx.warnings.append(f"{name}: it was suppressed by an earlier regenerate and builds again, so it is "
                                f"restored (its edges were found again by geometry)")
        for name, why in still_suppressed.items():
            ctx.warnings.append(f"WARNING: {name} stays suppressed: an earlier regenerate suppressed it ({why}) and "
                                f"it still does not rebuild on this model; re-pick its references, then unsuppress it"
                                + (f". Now: {notes[name]}" if notes.get(name) and name not in restored else ""))
        # BUG-2478: the refine rules a boolean command applied when it was created (BUG-092/219/2164), applied
        # again to the refined booleans this rebuild re-ran, so the result is the one a fresh build would give
        rebuilt = {n for name in touched for o in [ctx.document.getObject(name)] if o is not None
                   for n in [o.Name, *(d.Name for d in getattr(o, "InListRecursive", ()))]}
        from ..cad.handlers import recheck_refined  # noqa: PLC0415

        recheck_refined(ctx, [o for o in ctx.document.Objects if o.Name in rebuilt] if pool is None else
                        sorted((o for o in pool if o.Name in rebuilt), key=lambda o: getattr(o, "ID", 0)))  # doc order
        watched = list(dict.fromkeys(bound_objects))
        failed.extend(_not_standing(ctx, writes))
        for name in watched:
            obj = ctx.document.getObject(name)
            if obj is None:
                continue
            state = getattr(obj, "State", []) or []
            if "Invalid" in state or "Error" in state:
                from ..cad.handlers import revolution_crossing  # noqa: PLC0415

                crossing = revolution_crossing(obj)  # BUG-2480: an axis moved into its profile, said plainly
                failed.append(f"{obj.Name} ({', '.join(state)})" + (f": {crossing}" if crossing else ""))
                continue
            shape = getattr(obj, "Shape", None)
            if shape is not None and not shape.isNull() and not valid_in_own_frame(shape):
                failed.append(f"{obj.Name} (invalid shape)")

    # -- BUG-521 / BUG-522: everything downstream of the edit ----------------
    # Objects that were healthy and are now in error, and features that used to
    # change their base and no longer do (a hole whose plate moved away, a pocket
    # that removes nothing). A configuration switch refuses them; a design point
    # commits but carries a located blocking warning -- never a silent commit.
    downstream: list[str] = []
    skipped: dict = {}
    if ctx.document is not None and not scan_all and not failed:
        skipped = _skip_broken_body_features(ctx.document, set(watched) | errored_before, dressups_before,
                                             notes, pool)
    for name, (state, body) in skipped.items():
        downstream.append(f"{name} is in error after the edit ({state}); it is suppressed so {body} shows the "
                          f"edited model (re-pick its references, then unsuppress it)"
                          + (f". Identity: {notes[name]}" if notes.get(name) else ""))
        ctx.modified.append(EntityRef("object", name))
    loft_wrong = None
    if ctx.document is not None:
        for obj in scanned:
            if obj.Name in watched or obj.Name in errored_before or obj.Name in skipped:
                continue
            if _bad_state(obj):
                state = getattr(obj, "State", []) or []
                if "Invalid" not in state and "Error" not in state:
                    # BUG-2478: an up-to-date feature holding an invalid solid is never committed (refused below)
                    wrong = _loft_fault(obj)  # BUG-2722: a loft OCC built wrong from a section the edit collapsed
                    if wrong and loft_wrong is None:
                        loft_wrong = (obj.Name, wrong)
                    failed.append(f"{obj.Name} ({wrong['code']}: {wrong['message']})" if wrong else
                                  f"{obj.Name} (invalid shape after the rebuild)")
                    continue
                downstream.append(f"{obj.Name} is in error after the edit ({', '.join(state)})")
            elif obj.Name in changed_base_before and not getattr(obj, "Suppressed", False)                     and _changes_base(obj) is False:
                downstream.append(f"{obj.Name} no longer changes the shape it is applied to "
                                  f"(it cuts or adds nothing now)")
    if downstream and not scan_all:
        for line in downstream:
            ctx.warnings.append(
                f"BLOCKING: {line}. The edit was applied but the model is not what the "
                f"features were built for; fix or remove {line.split(' ')[0]} before "
                f"publishing, or undo (Ctrl+Z) to restore the previous model."
            )
    elif downstream:
        failed.extend(downstream)

    if failed:
        # Leave the registry and the suppression flags as they were; the
        # Facade's rollback restores the document itself.
        for name, value in previous.items():
            found = registry.find_by_export_name(name)
            if found is not None:
                found.value = value
        for name, state in suppress_before.items():
            try:
                from ..cad import history as _history  # noqa: PLC0415

                _history.apply_suppressed(ctx.document, _object(ctx, name), state)
            except Exception:  # noqa: BLE001 - the rollback owns the document
                pass
        if scan_all:
            raise RebuildFailed(
                f"{ctx.command.command_id}: the design point did not rebuild: "
                f"{'; '.join(failed)}", failed)
        # §14.3 step 10 is the Facade's, and raising is how a handler reaches
        # it: the child revision is discarded and the parent is untouched, so a
        # rejected design point leaves nothing behind.
        refusal = ParameterBindingError(
            f"{ctx.command.command_id}: the design point did not rebuild: "
            f"{'; '.join(failed)}. Artifact 1's fallback for this row is "
            f"'reject design point', and the parent revision is preserved."
            + _pending_text(ctx, registry, point)
        )
        if loft_wrong is not None:  # BUG-2722: the structured error names the loft and the pre-check's code
            refusal.object, refusal.domain_code, refusal.hint = (loft_wrong[0], loft_wrong[1]["code"],
                                                                 loft_wrong[1]["hint"])
        raise refusal
    # BUG-2478: the model now holds every current value (BUG-2484: of the bound parameters only)
    out_of_step = {name: registry.built[name] for name in held_off if name in registry.built}
    registry.mark_built(None if only is None else {
        p.export_name for p in (registry.parameters.values() if writers is None else writers)  # BUG-4528
        if any((b.object_name, b.target) in only for b in p.all_bindings)})
    if out_of_step:
        registry.built.update(out_of_step)

    # -- rungs 1-2: hand the recompute's own record to the reconciler --
    # This is the FC8 audit's missing half: without it, a symmetric part's
    # congruent faces fell to rung 5's uniqueness rule and every sweep went
    # to review. The lineage is a statement about what the rebuild did (the
    # kernel's element map, or a primitive constructor's fixed enumeration —
    # see param/lineage.py for why that is not the forbidden face-count
    # inference), so the Facade's reconciliation can auto-accept on it.
    recorded, lineage_evidence = derive_lineage(ctx.document, before_shapes)
    ctx.lineage.update(recorded)

    ctx.artifacts.append(
        OperationArtifact(
            kind="design_point",
            payload={
                "requested": {
                    k: (point[k].to_dict() if isinstance(point[k], Quantity)
                        else point[k])
                    for k in sorted(point)
                },
                "resolved": {k: values[k] for k in sorted(values)},
                "objects_touched": touched,
                "topology_movers": sorted(topology_movers),
                "remesh_required": bool(point) and any(  # BUG-4528: a bind requests no value
                    p.requires_remeshing
                    for p in registry.parameters.values()
                    if p.export_name in point
                ),
                "lineage": {
                    "recorded_faces": len(recorded),
                    "evidence": lineage_evidence,
                    "runtime": available_evidence(ctx.document),
                },
            },
        )
    )

    if topology_movers:
        # The Facade reconciles after this handler returns. A topology change
        # is precisely where §12.15 refuses inferred evidence for a critical
        # region, so this warning explains a review that is about to happen
        # rather than causing one.
        ctx.warnings.append(
            f"design point moves {', '.join(sorted(topology_movers))}, "
            f"declared as possibly changing topology. Named regions are "
            f"reconciled next; a critical region that cannot be mapped on "
            f"exact evidence will send this point to review rather than "
            f"publish it (§12.15, §20.4)."
        )


# ----------------------------------------------------------- comparison


def _measure_objects(ctx: HandlerContext) -> dict:
    """Per-object geometry measurements for the comparison record (§3.8)."""
    from ..facade.dispatch import top_level_objects  # noqa: PLC0415 - cycle

    measured: dict = {}
    if ctx.document is None:
        return measured
    for obj in top_level_objects(ctx.document):
        shape = getattr(obj, "Shape", None)
        if shape is None or getattr(shape, "isNull", lambda: True)():
            continue
        box = getattr(shape, "BoundBox", None)
        measured[obj.Name] = {
            "volume_mm3": round(float(getattr(shape, "Volume", 0.0)), 9),
            "area_mm2": round(float(getattr(shape, "Area", 0.0)), 9),
            "faces": len(getattr(shape, "Faces", [])),
            "solids": len(getattr(shape, "Solids", [])),
            "bbox_mm": (
                [
                    round(v, 9)
                    for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)
                ]
                if box is not None
                else None
            ),
        }
    return measured


def _measure_regions(ctx: HandlerContext) -> dict:
    """Per-region membership summary for the head revision."""
    revision = ctx.revision.rev_id
    out: dict = {}
    for region in ctx.regions.regions.values():
        membership = ctx.regions.memberships.get((region.sem_id, revision))
        out[str(region.sem_id)] = {
            "export_name": region.export_name,
            "member_count": membership.member_count if membership else 0,
            "total_area_mm2": round(membership.total_area(), 9) if membership else 0.0,
            "review_state": region.review_state.value,
        }
    return out


def compare(ctx: HandlerContext) -> None:
    """PARAM.COMPARE (§5.5 'Compare Revisions', §14.3): variants, measured.

    A query with two modes, both stateless:

    * without ``baseline=``, it measures the current geometry and regions and
      returns the snapshot — the thing a study loop records per design point;
    * with ``baseline=`` (a snapshot payload from an earlier call), it returns
      the deltas: volume, area, face count, bounding box per object, and
      membership drift per region.

    Stateless on purpose. FoamStudy owns design points and their storage
    (§2.3); FoamCAD's part is to measure honestly, not to keep a private
    database of variants that would drift from the study's.
    """
    current = {
        "objects": _measure_objects(ctx),
        "regions": _measure_regions(ctx),
        # BUG-4885: the revision measured, not this read's own draft, which the facade discards
        "revision": str(ctx.revision.parent or ctx.revision.rev_id),
    }
    baseline = ctx.command.params.get("baseline")

    if baseline is None:
        ctx.artifacts.append(
            OperationArtifact(kind="geometry_snapshot", payload=current)
        )
        return

    if not isinstance(baseline, dict) or "objects" not in baseline:
        raise ParameterBindingError(
            f"{ctx.command.command_id}: baseline= must be a geometry_snapshot "
            f"payload from an earlier PARAM.COMPARE"
        )

    deltas: dict = {}
    names = set(baseline["objects"]) | set(current["objects"])
    for name in sorted(names):
        old = baseline["objects"].get(name)
        new = current["objects"].get(name)
        if old is None or new is None:
            deltas[name] = {"status": "created" if old is None else "deleted"}
            continue
        deltas[name] = {
            "status": "changed"
            if any(old[k] != new[k] for k in ("volume_mm3", "area_mm2", "faces"))
            else "unchanged",
            "volume_delta_mm3": round(new["volume_mm3"] - old["volume_mm3"], 9),
            "area_delta_mm2": round(new["area_mm2"] - old["area_mm2"], 9),
            "face_delta": new["faces"] - old["faces"],
            "topology_changed": new["faces"] != old["faces"]
            or new["solids"] != old["solids"],
        }

    region_drift: dict = {}
    for sem_id in sorted(set(baseline.get("regions", {})) | set(current["regions"])):
        old = baseline.get("regions", {}).get(sem_id)
        new = current["regions"].get(sem_id)
        if old is None or new is None:
            region_drift[sem_id] = {"status": "created" if old is None else "deleted"}
            continue
        region_drift[sem_id] = {
            "member_delta": new["member_count"] - old["member_count"],
            "area_delta_mm2": round(
                new["total_area_mm2"] - old["total_area_mm2"], 9
            ),
            "review_state": new["review_state"],
        }

    ctx.artifacts.append(
        OperationArtifact(
            kind="geometry_comparison",
            payload={
                "baseline_revision": baseline.get("revision", ""),
                "current_revision": current["revision"],
                "objects": deltas,
                "regions": region_drift,
                "topology_changed": any(
                    d.get("topology_changed") for d in deltas.values()
                ),
            },
        )
    )


# -------------------------------------------------------- study contract


def study_contract(ctx: HandlerContext) -> None:
    """PARAM.STUDY_CONTRACT (Gate G): what FoamStudy needs, in one document.

    Gate G's fourth criterion: "FoamStudy receives complete parameter,
    impact, and provenance contracts". This is that contract — every
    registered parameter with its range, formula, binding, and impact
    declaration; the evaluation order; and the provenance to cite when a
    design point is questioned later. Identity travels by param_id, the same
    rule as regions (§12.18): a study keyed on export names breaks the day
    someone renames one.
    """
    import json  # noqa: PLC0415
    import os  # noqa: PLC0415

    registry = _registry(ctx)
    parameters = [p.to_dict() for p in registry.parameters.values()]
    contract = {
        "schema_version": "0.1.0",
        "contract": "foamstudy-parameters",
        "document": getattr(ctx.document, "Name", ""),
        # BUG-4764: a read, so its own draft is discarded; the contract cites the revision it read
        "revision": str(ctx.revision.parent or ctx.revision.rev_id),
        "parameters": sorted(parameters, key=lambda p: p.get("export_name", "")),
        "evaluation_order": [
            p.export_name for p in registry.evaluation_order()
        ],
        "operations": {
            "set": "PARAM.SET",
            "regenerate": "PARAM.REGENERATE",
            "compare": "PARAM.COMPARE",
        },
        "provenance": {
            "command": ctx.command.command_id,
            "actor": str(ctx.command.actor.value),
        },
    }

    output_dir = ctx.command.params.get("output_dir")
    path = None
    if output_dir:
        os.makedirs(str(output_dir), exist_ok=True)
        path = os.path.join(str(output_dir), "study-contract.json")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(contract, handle, indent=2, sort_keys=True)
            handle.write("\n")

    ctx.artifacts.append(
        OperationArtifact(kind="study_contract", path=path, payload=contract)
    )


HANDLERS = {
    "PARAM.REGISTER": register,
    "PARAM.REGISTER.BATCH": register_batch,
    "PARAM.RENAME": rename,
    "PARAM.UNBIND": unbind,
    "PARAM.BIND.PROPERTY": bind_property,
    "PARAM.BIND.SKETCH": bind_sketch,
    "PARAM.BIND.SPREADSHEET": bind_spreadsheet,
    "PARAM.BIND.DIRECT_EDIT": bind_direct_edit,
    "PARAM.SET": set_value,
    "PARAM.REPLACE": replace,
    "PARAM.UNREGISTER": unregister,
    "PARAM.REGENERATE": regenerate,
    "PARAM.COMPARE": compare,
    "PARAM.STUDY_CONTRACT": study_contract,
}


def register_all(facade: Facade) -> list[str]:
    """Register every FC8 parameter handler. Returns the operation IDs bound."""
    from .config_ops import HANDLERS as CONFIG_HANDLERS  # noqa: PLC0415 - config_ops imports this module

    from .study import HANDLERS as STUDY_HANDLERS  # noqa: PLC0415 - study imports this module

    from .edit import HANDLERS as EDIT_HANDLERS  # noqa: PLC0415 - PLAN-028 B2: run at the facade level (edit.run)

    bound = {**HANDLERS, **CONFIG_HANDLERS, **STUDY_HANDLERS, **EDIT_HANDLERS}
    for operation_id, handler in bound.items():
        facade.register(operation_id, handler)
    return sorted(bound)
