# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.DISPLAY.SET: per-object view-provider properties (BUG-2262).

The Property view's View tab -- tessellation (Deviation, AngularDeflection),
DisplayMode, PointSize, DrawStyle, Lighting, BoundingBox, Selectable and the
other editable scalar view properties -- through the facade, so an agent can
set them over MCP (session_execute) and the change is journalled and undoable.

Display state only; geometry is untouched. View properties exist only while
the GUI is up: the handler reads ``obj.ViewObject`` (never ``Gui/``) and
refuses headless, where there is no view provider.

Visibility, transparency, colours and line width are not set here: they have
their own operations, which keep rules a raw property write would bypass
(``REDIRECTS``).
"""

from __future__ import annotations

from ..facade.dispatch import HandlerContext
from ..facade.envelope import OperationArtifact

#: Typed keys of the op -> view-provider property.
KEYS = {"deviation": "Deviation", "angular_deflection": "AngularDeflection",
        "display_mode": "DisplayMode", "point_size": "PointSize"}

#: View properties another operation owns -> that operation.
REDIRECTS = {
    "Visibility": "CAD.VISIBILITY.SET (visible / isolate)",
    **dict.fromkeys(("Transparency", "ShapeColor", "ShapeAppearance", "DiffuseColor", "LineColor",
                     "LineColorArray", "LineWidth", "PointColorArray"),
                    "CAD.APPEARANCE.SET (color / transparency / edge_color / line_width)"),
}

_INTEGER_TYPES = ("App::PropertyInteger", "App::PropertyIntegerConstraint", "App::PropertyPercent")
_NUMBER_TYPES = ("App::PropertyFloat", "App::PropertyFloatConstraint", "App::PropertyPrecision", *_INTEGER_TYPES)
_ANGLE_TYPES = ("App::PropertyAngle",)
_LENGTH_TYPES = ("App::PropertyLength", "App::PropertyDistance")
SUPPORTED_TYPES = (*_NUMBER_TYPES, *_ANGLE_TYPES, *_LENGTH_TYPES, "App::PropertyBool",
                   "App::PropertyEnumeration")


def _helpers():
    from .handlers import GeometryError, _record  # noqa: PLC0415

    return GeometryError, _record


def view_provider(obj):
    """(view provider or None, why): ``obj.ViewObject`` and, when there is none, what is missing.

    ``DocumentObject.ViewObject`` answers None for every object once the GUI module is not in ``sys.modules``
    (the C++ getter does not import it), although the GUI is up (BUG-2275). The GUI host puts the module back
    before each request (``Gui.agent_session.ensure_gui_module``); this names the cause if it still happens.
    """
    vobj = getattr(obj, "ViewObject", None)
    if vobj is not None:
        return vobj, ""
    import sys  # noqa: PLC0415

    if "FoamGui" not in sys.modules:
        return None, "the GUI module is not loaded in this interpreter (a headless session, or it left sys.modules)"
    return None, "the GUI has no view provider for it (a non-visual object, or its document has no view)"


def _scalar(value):
    """A read-back property value as a plain Python value (Quantity -> its number)."""
    return getattr(value, "Value", value)


def convert(vobj, prop: str, value):
    """``value`` in the form ``vobj.<prop>`` takes, or ValueError saying why not."""
    from . import units  # noqa: PLC0415

    if prop in REDIRECTS:
        raise ValueError(f"{prop} is set by {REDIRECTS[prop]}")
    if prop not in getattr(vobj, "PropertiesList", ()):
        raise ValueError(f"has no view property {prop}")
    mode = vobj.getEditorMode(prop) or ()
    if "ReadOnly" in mode or "Hidden" in mode:
        raise ValueError(f"view property {prop} is not editable")
    kind = vobj.getTypeIdOfProperty(prop)
    if kind not in SUPPORTED_TYPES:
        raise ValueError(f"view property {prop} is a {kind}; only numbers, angles, lengths, true/false "
                         "and choices are set here")
    if kind == "App::PropertyBool":
        if not isinstance(value, bool):
            raise ValueError(f"{prop} takes true or false, not {value!r}")
        return value
    if kind == "App::PropertyEnumeration":
        choices = list(vobj.getEnumerationsOfProperty(prop) or ())
        if not isinstance(value, str) or value not in choices:
            raise ValueError(f"{prop} takes one of {', '.join(map(repr, choices))}, not {value!r}")
        return value
    if isinstance(value, bool) or not isinstance(value, (units.Quantity, int, float)):
        raise ValueError(f"{prop} takes a number, not {value!r}")
    if kind in _ANGLE_TYPES:  # UnitError is a ValueError: a bare or wrong-unit angle says why
        return units.to_deg(value)
    if kind in _LENGTH_TYPES:
        return units.to_mm(value)
    number = units.to_scalar(value, bare_ok=True)
    if kind in _INTEGER_TYPES:
        if number != int(number):
            raise ValueError(f"{prop} takes a whole number, not {number:g}")
        return int(number)
    return number


def requested(params) -> dict:
    """Property -> raw value from the typed keys and ``properties``; a property given twice is refused."""
    GeometryError = _helpers()[0]
    wanted = {KEYS[key]: params[key] for key in KEYS if params.get(key) is not None}
    extra = params.get("properties") or {}
    if not isinstance(extra, dict) or not all(isinstance(k, str) and k for k in extra):
        raise GeometryError("CAD.DISPLAY.SET: properties must be {ViewPropertyName: value}")
    for prop, value in extra.items():
        if prop in wanted:
            raise GeometryError(f"CAD.DISPLAY.SET: {prop} is given twice (as a key and in properties)")
        wanted[prop] = value
    if not wanted:
        raise GeometryError("CAD.DISPLAY.SET: give deviation, angular_deflection, display_mode, point_size "
                            "or properties")
    return wanted


def _targets(ctx, names) -> list:
    """(object, named) pairs: each named object, or for a folder/component every body below it."""
    from .assembly_operations import _is_container, _names, _shown_tree  # noqa: PLC0415

    found: dict = {}
    for obj in _names(ctx, names, "objects"):
        if _is_container(obj):
            for item in _shown_tree(obj):
                if not _is_container(item) and getattr(item, "Shape", None) is not None:
                    found.setdefault(item, False)
        else:
            found[obj] = True
    return list(found.items())


def set_display(ctx: HandlerContext) -> None:
    """CAD.DISPLAY.SET: set view-provider properties of objects (the View tab of the Property view)."""
    GeometryError, _record = _helpers()
    params = ctx.command.params
    wanted = requested(params)
    targets = _targets(ctx, params.get("objects"))
    plan = []  # (obj, vobj, {prop: value})
    for obj, named in targets:
        vobj, why = view_provider(obj)
        if vobj is None:
            if named:
                raise GeometryError(f"CAD.DISPLAY.SET: {obj.Name} has no view provider: {why}; display "
                                    "properties exist only in a FoamCAD GUI session (session_attach)")
            continue
        values = {}
        for prop, raw in wanted.items():
            if not named and prop not in REDIRECTS and prop not in getattr(vobj, "PropertiesList", ()):
                continue  # a body below a folder that lacks this property (a sketch's Deviation)
            try:
                values[prop] = convert(vobj, prop, raw)
            except ValueError as exc:
                raise GeometryError(f"CAD.DISPLAY.SET: {obj.Name}: {exc}") from exc
        if values:
            plan.append((obj, vobj, values))
    if not plan:
        raise GeometryError(f"CAD.DISPLAY.SET: none of the objects has {', '.join(sorted(wanted))}")
    changed, applied = [], {}
    for obj, vobj, values in plan:
        before = {prop: _scalar(getattr(vobj, prop)) for prop in values}
        for prop, value in values.items():
            setattr(vobj, prop, value)
            got = _scalar(getattr(vobj, prop))
            if isinstance(value, float) and abs(float(got) - value) > 1e-9 * max(1.0, abs(value)):
                for name, old in before.items():  # a constraint clamped it: refuse, keep the old values
                    setattr(vobj, name, old)
                raise GeometryError(f"CAD.DISPLAY.SET: {obj.Name}: {prop} {value:g} is outside its range "
                                    f"(FoamCAD would store {float(got):g})")
        after = {prop: _scalar(getattr(vobj, prop)) for prop in values}
        applied[obj.Name] = after
        if after != before:
            changed.append(obj)
    for obj in changed:
        _record(ctx, obj, created=False)
    ctx.artifacts.append(OperationArtifact(kind="display_properties", payload={
        "operation": "display", "objects": [obj.Name for obj, _named in targets],
        "applied": applied, "changed": [obj.Name for obj in changed]}))


DISPLAY_HANDLERS = {"CAD.DISPLAY.SET": set_display}
