# SPDX-License-Identifier: LGPL-2.1-or-later
"""One value has one driver (PLAN-038, F-12-1, F-4-1, F-12-18): what drives a value besides the hand that sets it.

An expression, or a master layout, puts its own value back at the next recompute. Whoever writes such a value would
report a change that does not stand, so the write is refused and the driver is named.
"""

from __future__ import annotations

import ntpath
import re

from .feature_relations import norm_path
from .handlers import GeometryError

_INDEXED = re.compile(r"^(\w+)\[(\d+)\]$")


def _overlap(a: str, b: str) -> bool:
    return a == b or a.startswith((b + ".", b + "[")) or b.startswith((a + ".", a + "["))


def expressions(obj) -> list:
    """``[(path, expression)]`` of *obj*; a named sketch dimension as ``Constraints.<name>``, however it is stored."""
    out = []
    for path, text in getattr(obj, "ExpressionEngine", ()) or ():
        path = norm_path(path)
        found = re.fullmatch(r"Constraints\[(\d+)\]", path)
        if found and int(found.group(1)) < len(obj.Constraints):
            name = obj.Constraints[int(found.group(1))].Name
            path = f"Constraints.{name}" if name else path
        if text:
            out.append((path, text))
    return out


def expression_on(obj, path: str) -> str:
    """The expression that drives ``obj.path``, a part of it or the whole it belongs to; "" when it is free.
    A rotation is one value: an expression on its angle drives its yaw too."""
    whole = re.sub(r"(\bRotation)\..*", r"\1", norm_path(path))
    return next((text for driven, text in expressions(obj) if _overlap(whole, driven)), "")


def driven_text(name: str, formula: str) -> str:
    return f"{name} is driven by the formula {formula}. Change or remove the formula first."


def refuse_driven(obj, path: str, name: str = "") -> None:
    """Refuse to set ``obj.path`` by hand while an expression drives it."""
    formula = expression_on(obj, path)
    if formula:
        raise GeometryError(driven_text(name or f"{obj.Name}.{path}", formula))


def _value(obj, path: str):
    for part in path.split("."):
        found = _INDEXED.match(part)
        if part in ("Yaw", "Pitch", "Roll") and hasattr(obj, "getYawPitchRoll"):
            obj = obj.getYawPitchRoll()[("Yaw", "Pitch", "Roll").index(part)]
        elif found:
            obj = list(getattr(obj, found.group(1)))[int(found.group(2))]
        else:
            obj = getattr(obj, part)
    return getattr(obj, "Value", obj)


def _same(a, b) -> bool:
    if hasattr(a, "isSame"):  # a placement or a rotation
        return a.isSame(b, 1e-9)
    if hasattr(a, "distanceToPoint"):
        return a.distanceToPoint(b) <= 1e-9
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= 1e-9 * max(1.0, abs(a))
    return a == b


def driven_values(obj) -> list:
    """What the expressions of *obj* hold now (no sketch dimensions), for ``refuse_changed`` after the write."""
    out = []
    for path, text in expressions(obj):
        try:
            if not path.startswith("Constraints"):
                out.append((path, text, _value(obj, path)))
        except (AttributeError, IndexError, TypeError):
            continue  # not a value that can be read here
    return out


def refuse_changed(obj, before: list) -> None:
    """Refuse a step that wrote another value where an expression drives (``before``: ``driven_values``). The facade
    puts the model back."""
    for path, text, value in before:
        if not _same(value, _value(obj, path)):
            raise GeometryError(driven_text(f"{obj.Name}.{path}", text))


def set_pose(obj, pose, prop: str = "Placement") -> None:
    """Give *obj* the placement *pose*; refused when that changes a component an expression drives."""
    before = driven_values(obj)
    setattr(obj, prop, pose)
    refuse_changed(obj, before)


#: The content of a cell that is a value, not a formula: a number, with or without a unit (`=20 mm` is one too).
_CELL_VALUE = re.compile(r"=?\s*[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?\s*([^\W\d][\w^/*]*|[°%\"'])?\s*$")


def cell_formula(sheet, address: str) -> str:
    """The formula in a cell (named by alias or address), "" when it holds a value or text."""
    try:
        content = sheet.getContents(address)
    except Exception:  # noqa: BLE001 - no such cell
        return ""
    return content if content.startswith("=") and not _CELL_VALUE.match(content) else ""


def layout_master(obj, alias: str = "") -> str:
    """The master's file when a layout link writes *obj* (or its cell *alias*), else ""."""
    from .layout_model import LINKS_OBJECT, LINKS_PROPERTY, loads_store  # noqa: PLC0415

    holder = obj.Document.getObject(LINKS_OBJECT) if getattr(obj, "Document", None) is not None else None
    for local, link in loads_store(getattr(holder, LINKS_PROPERTY, "")).items():
        if link.get("object") == obj.Name and (link.get("kind") != "parameter" or alias in (local, link.get("cell"))):
            return ntpath.basename(str(link.get("source", "")))
    return ""
