# SPDX-License-Identifier: LGPL-2.1-or-later
"""What a parameter binding means in the document now (PLAN-038, F-12-1, F-12-3, F-12-4, F-12-18, F-12-25).

A binding names its object. `ParameterRegistry.targets` keeps the id of the object that name meant ({name: id}; an
object's id survives undo, save and reopen, and is never given twice in one document), so a parameter does not take
over a new object that only has the name of a deleted one. A name without an id (a file saved before) means the object
that has it now; the id is taken over once.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

from .dimensions import CANONICAL_UNIT
from .registry import BindingKind


def adopt(registry, doc) -> None:
    """Take over the ids a file saved before does not hold; once per loaded registry."""
    if not hasattr(doc, "getObject") or getattr(registry, "_adopted", False):
        return
    object.__setattr__(registry, "_adopted", True)
    for parameter in registry.parameters.values():
        for binding in parameter.all_bindings:
            if binding.object_name not in registry.targets:
                obj = doc.getObject(binding.object_name)
                if getattr(obj, "ID", 0):
                    registry.targets[binding.object_name] = obj.ID


def follow_remade(registry, doc, gone: dict) -> None:
    """A command that deleted a bound object (`gone`: {name: id}) and made it again under its name kept it. The same
    holds for the features that the configurations suppress."""
    for ids in (registry.targets, getattr(registry, "config_suppressed", None),
                *(row.get("suppressed_ids") for row in registry.configurations)):
        for name, number in gone.items() if ids else ():
            obj = doc.getObject(name) if ids.get(name) == number else None
            if obj is not None:
                ids[name] = obj.ID


def follow_copies(registry, source, copy) -> None:
    """The copies in a preview document stand for the objects of `source`; a replaced one stays replaced."""
    for name, number in list(registry.targets.items()):
        old, new = source.getObject(name), copy.getObject(name)
        if old is not None and new is not None and old.ID == number:
            registry.targets[name] = new.ID


def same_object(registry, doc, binding) -> bool:
    """False when another object has taken the name of the bound one."""
    number = registry.targets.get(binding.object_name)
    return number is None or doc is None or getattr(doc.getObject(binding.object_name), "ID", None) == number


def lost(registry, doc, parameter, binding) -> str:
    """Why `binding` drives nothing any more (its object was deleted, or its property is gone), or ""."""
    from .handlers import _has_path  # noqa: PLC0415

    name, target = binding.object_name, binding.target
    obj = doc.getObject(name)
    if obj is None or not same_object(registry, doc, binding):
        return (f"{parameter.display_name} no longer drives {name}: the object was deleted. Bind it again or remove "
                f"the binding.")
    if binding.kind is BindingKind.SKETCH:
        there = any(getattr(c, "Name", "") == target for c in getattr(obj, "Constraints", ()))
    elif binding.kind is BindingKind.SPREADSHEET:
        there = cell_of(obj, target) != ""
    else:
        there = _has_path(obj, target)
    if not there:
        return (f"{parameter.display_name} no longer drives {name}.{target}: it is not there any more. Bind it again "
                f"or remove the binding.")
    return ""


def cell_of(sheet, target: str) -> str:
    """The address of the cell an alias (or an address) means, "" when there is none."""
    try:
        cell = sheet.getCellFromAlias(target)
        if not cell:
            sheet.getContents(target)  # raises for a name that is no address
            cell = target
    except Exception:  # noqa: BLE001 - not there
        return ""
    return cell


def other_driver(obj, binding) -> tuple:
    """What else drives the target of `binding`: ("expression", its text), ("layout", the master's file) or ("", "")."""
    from ..cad.drivers import cell_formula, expression_on, layout_master  # noqa: PLC0415

    target, cell = binding.target, binding.kind is BindingKind.SPREADSHEET
    formula = cell_formula(obj, target) if cell else expression_on(
        obj, f"Constraints.{target}" if binding.kind is BindingKind.SKETCH else target)
    if formula:
        return "expression", formula
    master = layout_master(obj, target if cell else "")
    return ("layout", master) if master else ("", "")


def shown(parameter, value) -> str:
    """A value of `parameter` as a sentence shows it: `25 mm`."""
    unit = CANONICAL_UNIT.get(parameter.dimension, "")
    return f"{value:g} {unit}".rstrip() if isinstance(value, (int, float)) and not isinstance(value, bool) else str(value)


def two_drivers(ctx, parameter, binding) -> str:
    """The sentence that names both drivers of a bound target, "" when the parameter is the only one."""
    from .handlers import _standing  # noqa: PLC0415

    obj = ctx.document.getObject(binding.object_name)
    how, driver = other_driver(obj, binding)
    if not how:
        return ""
    try:
        actual = (str(obj.get(binding.target)) if binding.kind is BindingKind.SPREADSHEET
                  else shown(parameter, _standing(ctx, parameter, parameter.value, binding)[0]))
    except Exception:  # noqa: BLE001 - not evaluated
        actual = "?"
    where, wanted = f"{obj.Name}.{binding.target}", shown(parameter, parameter.value)
    if how == "layout":
        return (f"{where} has two drivers: the parameter {parameter.display_name} ({wanted}) and the master layout "
                f"{driver} ({actual}). Break the layout link or unbind the parameter.")
    return (f"{where} has two drivers: the parameter {parameter.display_name} ({wanted}) and the expression {driver} "
            f"({actual}). Remove the expression or unbind the parameter.")


def problem(registry, doc, parameter) -> str:
    """What is wrong with the bindings of `parameter`, for the panel; "" when each drives its target alone."""
    out = []
    for binding in parameter.all_bindings:
        text = lost(registry, doc, parameter, binding) or two_drivers(SimpleNamespace(document=doc), parameter, binding)
        if text:
            out.append(text)
    return " ".join(out)


_CELL = re.compile(r"=?\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(\S*)$")


def cell_text(parameter, value, content: str) -> str:
    """What to write into a cell that holds `content`: a length or an angle with its unit (F-12-7), so formulas that
    read the cell go on working. A cell with a bare number stays one: what reads it counts on that."""
    unit = CANONICAL_UNIT.get(parameter.dimension, "")
    now = _CELL.match(content)
    if not unit or isinstance(value, bool) or not isinstance(value, (int, float)) or (now and not now.group(2)):
        return str(value)
    return f"{value} {unit.replace('mm2', 'mm^2').replace('mm3', 'mm^3')}"


def same_cell(content: str, text: str) -> bool:
    """Whether a cell with `content` holds what writing `text` gives."""
    a, b = _CELL.match(content), _CELL.match(text)
    return content == text or bool(a and b and float(a.group(1)) == float(b.group(1)) and a.group(2) == b.group(2))
