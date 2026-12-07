# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.SURFACE.THICKEN T5: Result new / add / cut (Plan/artifacts/thicken-w2-20261013/t5-result/DESIGN.md).

The Thicken stays a plain solid feature (hidden `<name>_Thicken` when a result is asked for); the existing facade
boolean (`handlers._boolean`, with its BUG-093/056/092/219/220 guards) fuses it into / cuts it from the target as
one Part::MultiFuse / Part::Cut called `name`. Same pattern as CAD.POCKET. `surface_utils.surface_thicken` calls
`result_options`, `_result_target` and `_combine_with_target`.
"""

from __future__ import annotations

from ..facade.params import MISSING_REFERENCE, input_error
from .handlers import GeometryError, _boolean_of, _doc, _object

OP = "CAD.SURFACE.THICKEN"


RESULTS = ("new", "add", "cut")


def result_options(params) -> tuple:
    """(result, target name or None), validated against each other. Pure."""
    op = OP
    result = str(params.get("result") or "new").lower()  # None is absent
    if result not in RESULTS:
        raise GeometryError(f"{op}: result must be one of {', '.join(RESULTS)}; got {params.get('result')!r}")
    target = params.get("target")
    if result == "new":
        if target is not None:
            raise GeometryError(f"{op}: target is only for result=add or result=cut; "
                                f"result=new makes a separate solid")
        return result, None
    if target is None:
        raise GeometryError(f"{op}: result={result} needs target (the solid body to {result} "
                            f"{'to' if result == 'add' else 'from'})")
    if not isinstance(target, str) or "." in target or not target:
        raise GeometryError(f"{op}: target must be one solid body ('Obj'), not {target!r}")
    return result, target


def _result_target(ctx, op, result, name, source):
    """The target body of an add / cut, or a refusal. Nothing is created yet."""
    try:
        target = _object(ctx, name)
    except GeometryError as exc:  # NEW-W2-10: a name that resolves to nothing
        raise input_error(exc, MISSING_REFERENCE) from None
    shape = getattr(target, "Shape", None)
    if shape is None or shape.isNull() or not shape.Solids or not shape.Volume > 0:
        raise input_error(GeometryError(
            f"{op}: result={result} needs a solid body as target; {target.Name} has no solid "
            f"(a surface or sketch cannot take material {'added to' if result == 'add' else 'cut from'} it)"))
    for src, _subs in source:
        if src is target:
            raise input_error(GeometryError(f"{op}: target {target.Name} is the body the source faces belong to; "
                                            f"pick another body, or use result=new"))
        if target in src.OutListRecursive:
            raise input_error(GeometryError(f"{op}: source {src.Name} is built from target {target.Name}; the result "
                                            f"would depend on itself"))
    return target


def _combine_with_target(ctx, op, result, target, tool, name):
    """Fuse / cut the verified thickened `tool` with `target` through the facade boolean.

    One Part::MultiFuse / Part::Cut called `name`, parametric on both operands. Refuses (the command
    rolls back as a whole, thicken feature included) when the result is not what the user asked for.
    """
    before_volume, before_solids = float(target.Shape.Volume), len(target.Shape.Solids)
    _boolean_of(ctx, "Part::MultiFuse" if result == "add" else "Part::Cut", target, [tool], None, name, None)
    out = _doc(ctx).getObject(ctx.created[-1].identifier)  # not getObject(name): a taken name is renamed
    changed = float(out.Shape.Volume) - before_volume
    floor = 1e-9 * max(before_volume, 1.0)  # as CAD.POCKET: float noise is not material
    if result == "add" and len(out.Shape.Solids) > before_solids:
        raise input_error(GeometryError(f"{op}: the thickened solid does not touch {target.Name}, so adding it "
                                        f"would leave a separate solid; move it onto the body or use result=new"))
    if result == "add" and changed <= floor:
        raise input_error(GeometryError(f"{op}: the thickened solid lies inside {target.Name}; adding it changes nothing"))
    if result == "cut" and -changed <= floor:
        raise input_error(GeometryError(f"{op}: the thickened solid does not overlap {target.Name}; cutting it "
                                        f"removes no material. Place the faces on the body or flip the direction"))
    # Result / Target live on the result, not on the Thicken tool: editing the target must not re-thicken.
    out.addProperty("App::PropertyEnumeration", "Result", "Thicken", "add or cut: how the thickened solid met Target")
    out.Result = list(RESULTS[1:])
    out.Result = result
    out.addProperty("App::PropertyLinkHidden", "Target", "Thicken", "The solid body the thickened solid was added to / cut from")
    out.Target = target
    out.setEditorMode("Result", 1)
    out.setEditorMode("Target", 1)
    return out


def _replaced(ctx, op, name):
    """The objects of an existing Thicken that `replace` rebuilds: [add / cut result, tool], or [the Thicken].

    `name` is the Thicken itself or the add / cut result built on it. Refused, before anything changes, for any
    other object and for one something else is built on (it would be left pointing at nothing)."""
    from .assembly_operations import _is_container  # noqa: PLC0415 - assembly_operations imports handlers

    obj = _object(ctx, name)

    def is_thicken(item):
        return type(getattr(item, "Proxy", None)).__name__ == "SurfaceThickenFeature"

    if is_thicken(obj):
        tool = obj
        built = [p for p in tool.InList if "Result" in p.PropertiesList and "Target" in p.PropertiesList]
        found = built + [tool]
    else:
        tool = next((o for o in (getattr(obj, "OutList", ()) or ()) if is_thicken(o)), None)
        if tool is None or "Result" not in obj.PropertiesList or "Target" not in obj.PropertiesList:
            raise input_error(GeometryError(
                f"{op}: replace must name a Thicken or the add / cut result built on one; {obj.Name} is neither"))
        found = [obj, tool]
    users = sorted({p.Name for o in found for p in (getattr(o, "InList", ()) or ())
                    if p not in found and not _is_container(p)})
    if users:
        raise input_error(GeometryError(
            f"{op}: {obj.Name} is used by {', '.join(users)}; delete or rebuild those first, or make a new "
            f"Thicken instead of replacing this one"))
    return found
