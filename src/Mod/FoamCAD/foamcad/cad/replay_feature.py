# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parametric wrapper for the B1 solid features (BUG-911).

Boundary boss, rib, thread, scale, split line, dome and wrap compute a shape from their inputs and used to
publish it as a dead ``Part::Feature``. They now publish a ``Part::FeaturePython`` whose proxy stores the
operation and the parameters it ran with, links the objects those parameters name (so the dependency graph
recomputes it when one changes) and re-runs the same handler on recompute. The scalar parameters are exposed
as properties in the ``Parameters`` group (``Length``, ``Height``, ``Hand``...), so the property editor,
``CAD.FEATURE.SET`` / ``CAD.FEATURE.EDIT`` and Fix Feature edit them and the shape follows.

The handler is the one geometry path: during a replay ``feature_common.publish`` hands back the feature being
rebuilt (its shape replaced) instead of adding an object, and nothing is recorded, recomputed or hidden.

Loose results of RECORDED_OPERATIONS carry the same creating record (``Operation`` + ``Params``) for the
feature editor; an operation in INVALIDATES that succeeds clears the record on the object it edited in place.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

from ..facade.envelope import Quantity
from .bound_inputs import bound_names, own_names
from .units import _ANGLE_TO_DEG, _LENGTH_TO_MM

GROUP = "Parameters"
#: The feature a replay is rebuilding (a stack: a replay never nests, but a stack costs nothing).
_ACTIVE: list = []
#: Properties a parameter must not shadow.
_RESERVED = {"Shape", "Placement", "Label", "Label2", "Visibility", "Proxy", "Operation", "Params", "Inputs",
             "ExpressionEngine", "Refine"}


def active():
    """The feature being replayed, or None outside a replay."""
    return _ACTIVE[-1] if _ACTIVE else None


def _encode(value):
    if type(value).__name__ == "Quantity" and hasattr(value, "unit"):
        return {"__quantity__": [float(value.value), str(value.unit)]}
    if isinstance(value, dict):
        return {str(k): _encode(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_encode(v) for v in value]
    if hasattr(value, "x") and hasattr(value, "y") and hasattr(value, "z"):  # a FoamApp.Vector
        return [float(value.x), float(value.y), float(value.z)]
    return value


def _decode(value):
    if isinstance(value, dict):
        if set(value) == {"__quantity__"}:
            v, unit = value["__quantity__"]
            return Quantity(float(v), unit)
        return {k: _decode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_decode(v) for v in value]
    return value


def _prop_name(key: str, taken: set) -> str:
    name = "".join(part[:1].upper() + part[1:] for part in str(key).split("_") if part) or "Param"
    while name in _RESERVED or name in taken:
        name = "P" + name
    return name


def _property_kind(value):
    """(FoamCAD property type, stored value) for a scalar parameter, or None for one kept in JSON only."""
    if type(value).__name__ == "Quantity" and hasattr(value, "unit"):
        unit = str(value.unit).strip()
        if unit in _LENGTH_TO_MM:
            return "App::PropertyDistance", float(value.value) * _LENGTH_TO_MM[unit]
        if unit in _ANGLE_TO_DEG:
            return "App::PropertyAngle", float(value.value) * _ANGLE_TO_DEG[unit]
        return None
    if isinstance(value, bool):
        return "App::PropertyBool", value
    if isinstance(value, int):
        return "App::PropertyInteger", value
    if isinstance(value, float):
        return "App::PropertyFloat", value
    if isinstance(value, str):
        return "App::PropertyString", value
    return None


def _fractional(op: str, key: str) -> bool:
    """Whether parameter `key` of `op` is declared as a number that may be a fraction, not as a count."""
    from ..facade.params import spec_of  # noqa: PLC0415 - keeps this module light at import
    from ..facade.value_types import AnyOf, Integer, Number, QuantityType  # noqa: PLC0415

    declared = getattr(spec_of(op, key), "type", None)
    options = declared.types if isinstance(declared, AnyOf) else (declared,)
    return (any(isinstance(o, (Number, QuantityType)) for o in options)
            and not any(isinstance(o, Integer) for o in options))


def whole_only(obj, prop: str) -> bool:
    """PLAN-038 F-3-5: whether `prop` of a ReplayFeature is an integer property for a number that may be a fraction: a
    factor given as 2, stored so by an earlier version."""
    if type(getattr(obj, "Proxy", None)).__name__ != "ReplayFeature" or prop not in obj.PropertiesList or (
            obj.getTypeIdOfProperty(prop) != "App::PropertyInteger"):
        return False
    names = json.loads(obj.Params or "{}").get("properties", {})
    return any(name == prop and _fractional(obj.Operation, key) for key, name in names.items())


def decimal_name(obj, prop: str) -> str:
    """`prop`, or the name of the decimal property that took its place (`widen`)."""
    return prop + "Decimal" if prop not in obj.PropertiesList and prop + "Decimal" in obj.PropertiesList else prop


def widen(obj, prop: str, value) -> str:
    """Put a decimal property in the place of that one when `value` needs it; the name to write to.

    It gets a name of its own: undo loses a property that is removed and added under one name in one step."""
    if isinstance(value, int) or not whole_only(obj, prop):
        return prop
    name, record = prop + "Decimal", json.loads(obj.Params)
    obj.addProperty("App::PropertyFloat", name, GROUP, obj.getDocumentationOfProperty(prop))
    setattr(obj, name, float(getattr(obj, prop)))
    record["properties"] = {key: name if old == prop else old for key, old in record["properties"].items()}
    obj.Params = json.dumps(record, sort_keys=True)
    _point_at(obj, prop, name)
    obj.removeProperty(prop)
    return name


def _point_at(obj, old: str, new: str) -> None:
    """Let every expression, spreadsheet cell and feature relation that reads `obj`'s property `old` read `new`."""
    from .feature_relations import relations_in  # noqa: PLC0415

    names = "|".join(re.escape(n) for n in (obj.Name, f"<<{obj.Label}>>"))
    named = re.compile(rf"(?<![\w.])({names})\.{old}\b")
    bare = re.compile(rf"(?<![\w.#>])\.?{old}\b")

    def moved(text, own=False):
        text = named.sub(rf"\1.{new}", text)
        return "".join(part if part.startswith("<<") else bare.sub(new, part)
                       for part in re.split(r"(<<.*?>>)", text)) if own else text

    for user in dict.fromkeys([*obj.InList, obj]):
        for path, text in list(user.ExpressionEngine):
            if moved(text, user is obj) != text:
                user.setExpression(path, moved(text, user is obj))
        if user.TypeId == "Spreadsheet::Sheet":
            for cell in user.getUsedCells():
                text = user.getContents(cell)
                if text.startswith("=") and moved(text) != text:
                    user.set(cell, moved(text))
    for relation in relations_in(obj.Document):
        driven = [moved(text) for text in relation.Driven]
        if driven != relation.Driven:
            relation.Driven = driven
        if moved(relation.Master) != relation.Master:
            relation.Master = moved(relation.Master)


def _named_objects(doc, params, own=None):
    """Document objects the parameters name (``Obj`` or ``Obj.SubN``), in first-seen order."""
    found = []

    def walk(value):
        if isinstance(value, str):
            obj = doc.getObject(value.split(".", 1)[0]) if value else None
            if obj is not None and obj is not own and obj not in found:
                found.append(obj)
        elif isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, (list, tuple)):
            for v in value:
                walk(v)

    for key, value in params.items():
        if key != "name":
            walk(value)
    return found


class ReplayFeature:
    """FeaturePython: re-runs a B1 solid-feature handler on recompute."""

    def __init__(self, obj):
        obj.Proxy = self
        self._skip = False

    @staticmethod
    def setup(obj, op: str, params: dict, shape, consumed=()):
        """Store ``op`` and ``params`` on ``obj``; ``shape`` is what the first run made (no second run).

        ``consumed`` are the inputs the result replaces (BUG-2508): the record lists them, so an input the parameters
        only name as a reference (a vertex to scale about) stays a body of its own.
        """
        params = {k: v for k, v in dict(params).items() if v is not None}
        obj.addProperty("App::PropertyString", "Operation", "FoamCAD", "Facade operation this feature re-runs")
        obj.addProperty("App::PropertyString", "Params", "FoamCAD",
                        "Parameters the operation runs with (JSON); scalar ones are the Parameters properties")
        obj.addProperty("App::PropertyLinkList", "Inputs", "FoamCAD",
                        "Objects the parameters name: a change to one rebuilds this feature")
        obj.setEditorMode("Params", 1)
        obj.setEditorMode("Operation", 1)
        props, taken = {}, set(obj.PropertiesList)
        for key, value in params.items():
            if type(value) is int and _fractional(op, key):
                value = float(value)
            kind = _property_kind(value) if key != "name" else None
            if kind is None:
                continue
            prop = _prop_name(key, taken)
            taken.add(prop)
            obj.addProperty(kind[0], prop, GROUP, f"Operation parameter {key}")
            setattr(obj, prop, kind[1])
            props[key] = prop
        obj.Operation = op
        obj.Params = json.dumps({"params": _encode(own_names(obj, params)), "properties": props,
                                 "consumed": [o.Name for o in consumed]}, sort_keys=True)
        obj.Inputs = _named_objects(obj.Document, params, own=obj)
        proxy = ReplayFeature(obj)
        proxy._skip = True  # the first run already made the shape
        obj.Shape = shape

    @staticmethod
    def params_of(obj) -> dict:
        """The parameters as the next replay will pass them: the JSON with the property values on top."""
        stored = json.loads(obj.Params or "{}")
        params = _decode(stored.get("params", {}))
        for key, prop in stored.get("properties", {}).items():
            if prop not in obj.PropertiesList:
                continue
            value = getattr(obj, prop)
            kind = obj.getTypeIdOfProperty(prop)
            if kind == "App::PropertyDistance":
                value = Quantity(float(value.Value), "mm")
            elif kind == "App::PropertyAngle":
                value = Quantity(float(value.Value), "deg")
            params[key] = value
        return params

    def execute(self, obj):
        if getattr(self, "_skip", False):
            self._skip = False
            return
        from . import solid_features  # noqa: PLC0415 - the handler table imports this module's users

        handler = solid_features.SOLID_FEATURE_HANDLERS.get(obj.Operation)
        if handler is None:
            raise RuntimeError(f"{obj.Name}: no handler for {obj.Operation!r}")
        params = bound_names(obj.Inputs, self.params_of(obj))
        ctx = SimpleNamespace(document=obj.Document, command=SimpleNamespace(command_id=obj.Operation, params=params),
                              artifacts=[], warnings=[], created=[], modified=[], deleted=[], impacts=[],
                              lineage={}, timings={}, deferred=None, dry_run=False,
                              add_time=lambda *_a, **_k: None)
        _ACTIVE.append(obj)
        try:
            handler(ctx)
        finally:
            _ACTIVE.pop()

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        self._skip = False

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        self._skip = False


# ------------------------------------------------------------ creating record (A2-07, A4-11)

#: Loose results that carry their creating record: the editor (Gui/feature_edit.py) matches a feature by its
#: ``Operation`` and re-opens it with ``Params["params"]``. A PartDesign result has its own native editor.
RECORDED_OPERATIONS = (
    "CAD.HOLE", "CAD.POCKET", "CAD.PAD", "CAD.PATTERN.LINEAR", "CAD.PATTERN.CIRCULAR", "CAD.SHELL",
    "CAD.CURVE.CREATE", "CAD.CURVE.PROJECT", "CAD.CURVE.INTERSECT", "CAD.CURVE.BLEND", "CAD.LOFT",
    "CAD.SWEEP", "CAD.SURFACE.FILL", "CAD.SURFACE.NETWORK", "CAD.SURFACE.BLEND", "CAD.SURFACE.EXTEND",
    "CAD.SURFACE.TRIM", "CAD.SURFACE.OFFSET", "CAD.SURFACE.MATCH", "CAD.SURFACE.SYMMETRIC",
    "CAD.SURFACE.TRANSFORM", "CAD.SURFACE.FAIR", "CAD.SURFACE.DEFORM", "CAD.SURFACE.FLATTEN",
    "CAD.CURVE.OFFSET", "CAD.CURVE.TRIM", "CAD.CURVE.ON_SURFACE", "CAD.CURVE.MESH_SECTION",
    "CAD.SURFACE.SWEEP2", "CAD.SURFACE.BOUNDARY", "CAD.SURFACE.RULED", "CAD.SURFACE.PLANAR",
    "CAD.SURFACE.PROFILE", "CAD.SURFACE.UNTRIM", "CAD.SURFACE.DELETE_FACE", "CAD.SURFACE.REBUILD",
    "CAD.SURFACE.TO_NURBS", "CAD.SURFACE.ORIENT",
)
#: Operations that edit an object in place so its creating record no longer describes it: the parameter that
#: names that object. Re-running the stored record would discard the edit, so the record is cleared.
INVALIDATES = {"CAD.CURVE.EDIT": "target", "CAD.SURFACE.EDIT": "target"}
#: The parameter that names the feature an operation re-runs in place (``replace`` wherever it is declared).
IN_PLACE = {"CAD.LOFT": "target"}


def _has_path(value) -> bool:
    """True when ``value`` holds an absolute file path (never stored in a record)."""
    if isinstance(value, str):
        return value[1:3] in (":\\", ":/") or value.startswith(("/", "\\\\"))
    if isinstance(value, dict):
        return any(_has_path(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_path(v) for v in value)
    return False


def creating_params(op: str, params) -> dict:
    """The declared parameters of ``op`` that were given, JSON-encoded; picks stay as their ``Obj.SubN`` refs.

    Undeclared keys, None, absolute file paths and anything that is not plain data (a shape) are left out."""
    from ..facade.params import DECLARED  # noqa: PLC0415 - keeps this module light at import

    declared = DECLARED.get(op, frozenset())
    out = {}
    for key, value in dict(params or {}).items():
        if key not in declared or value is None or _has_path(value):
            continue
        encoded = _encode(value)
        try:
            json.dumps(encoded)
        except (TypeError, ValueError):
            continue
        out[key] = encoded
    return out


def stamp_record(obj, op: str, params) -> bool:
    """Give a loose result its creating record: ``Operation`` (string) and ``Params`` (``{"params": {...}}``).

    Skipped (False) for a PartDesign feature, or an object that already has either property (a ReplayFeature,
    a fuzzy boolean's ``Operation``)."""
    props = getattr(obj, "PropertiesList", None)
    if props is None or "Operation" in props or "Params" in props:
        return False
    if str(getattr(obj, "TypeId", "")).startswith("PartDesign::"):
        return False
    # Prop_Output (8): writing the record does not touch the feature, so nothing recomputes because of it.
    obj.addProperty("App::PropertyString", "Operation", "FoamCAD", "Facade operation that made this feature", 8)
    obj.addProperty("App::PropertyString", "Params", "FoamCAD",
                    "Parameters the operation was given (JSON); the feature editor re-opens its panel with them", 8)
    obj.Operation = op
    obj.Params = json.dumps({"params": creating_params(op, own_names(obj, params))}, sort_keys=True)
    obj.setEditorMode("Operation", 1)
    obj.setEditorMode("Params", 1)
    return True


def refresh_record(obj, op: str, params, key: str) -> bool:
    """A re-run in place: ``obj``'s record takes the parameters given now on top of the stored ones (``key``,
    which only named ``obj``, is not stored), so it describes the feature as it is now. A feature recorded by
    another operation keeps its record; one with none gets it (it is this operation's result)."""
    given = {k: v for k, v in dict(params or {}).items() if k != key}
    props = getattr(obj, "PropertiesList", None)
    if props is None:
        return False
    if "Operation" not in props and "Params" not in props:
        return stamp_record(obj, op, given)
    if getattr(obj, "Operation", None) != op or "Params" not in props:
        return False
    try:
        stored = json.loads(obj.Params or "{}").get("params", {})
    except (TypeError, ValueError, AttributeError):
        stored = {}
    stored = {k: v for k, v in dict(stored).items() if k != key}
    obj.Params = json.dumps({"params": {**stored, **creating_params(op, own_names(obj, given))}}, sort_keys=True)
    return True


def _in_place_key(op: str):
    from ..facade.params import DECLARED  # noqa: PLC0415

    return IN_PLACE.get(op) or ("replace" if "replace" in DECLARED.get(op, ()) else None)


def recording(op: str, inner):
    """Wrap ``op``'s handler: the first visible object it creates (its result; tools, consumed inputs and
    normalized loft sections are hidden) gets the creating record of the command it ran. When it creates none
    and re-ran the feature its in-place parameter names (``IN_PLACE``), that feature's record is refreshed."""

    def handler(ctx):
        before = len(ctx.created)
        result = inner(ctx)
        doc = getattr(ctx, "document", None)
        for ref in ctx.created[before:] if doc is not None else ():
            obj = doc.getObject(ref.identifier) if ref.kind == "object" else None
            if obj is not None and getattr(obj, "Visibility", True):
                stamp_record(obj, op, ctx.command.params)
                return result
        key = _in_place_key(op)
        name = (ctx.command.params or {}).get(key) if key and doc is not None else None
        if isinstance(name, str) and any(r.kind == "object" and r.identifier == name for r in ctx.modified):
            obj = doc.getObject(name)
            if obj is not None:
                refresh_record(obj, op, ctx.command.params, key)
        return result

    handler.__wrapped__ = inner
    handler.__doc__ = inner.__doc__
    return handler


def clear_record(obj) -> bool:
    """Empty ``obj``'s creating record (a ReplayFeature's, which drives its recompute, is kept)."""
    props = getattr(obj, "PropertiesList", None)
    if props is None or "Operation" not in props or not getattr(obj, "Operation", ""):
        return False
    if isinstance(getattr(obj, "Proxy", None), ReplayFeature) or obj.getTypeIdOfProperty("Operation") !=             "App::PropertyString":
        return False
    obj.Operation = ""
    if "Params" in props:
        obj.Params = ""
    return True


def invalidating(op: str, inner):
    """Wrap ``op``'s handler: when it succeeds, the object its INVALIDATES parameter names loses its record
    (inside the same command, so Undo restores it)."""

    def handler(ctx):
        result = inner(ctx)
        doc = getattr(ctx, "document", None)
        name = (ctx.command.params or {}).get(INVALIDATES[op])
        obj = doc.getObject(str(name).split(".", 1)[0]) if doc is not None and name else None
        if obj is not None:
            clear_record(obj)
        return result

    handler.__wrapped__ = inner
    handler.__doc__ = inner.__doc__
    return handler


def register_records(facade) -> None:
    """Wrap the registered handlers of RECORDED_OPERATIONS and INVALIDATES (after every handler is bound)."""
    handlers = getattr(facade, "_handlers", {})
    for op in RECORDED_OPERATIONS:
        if op in handlers:
            handlers[op] = recording(op, handlers[op])
    for op in INVALIDATES:
        if op in handlers:
            handlers[op] = invalidating(op, handlers[op])
