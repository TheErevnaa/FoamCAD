# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica
# Rig placement ported from ShowRoom CoinLights/rigs.py and new-light placement from CoinLights/*_light.py,
# LGPL-2.1-or-later; modified for FoamCAD: facade handlers, pure vector maths, no view access (the GUI passes
# the view direction).
"""CAD.SCENE.*: the display scene of a document as facade operations (PLAN-028 A1, A2, A4).

Each operation is one undo step (the facade's transaction) and runs headless. The GUI (ribbon, scene panel,
light gizmos and card) and MCP (``scene_set`` / ``scene_light``) call these; ``Gui/scene_fx`` rebuilds the
Coin lights from the document after each one.

* ``CAD.SCENE.ENSURE``        the scene object (made from the preference defaults on first use); with keys the
                              new-document scene: effect defaults, start rig and grid (PLAN-028 PB SC19)
* ``CAD.SCENE.SET``           scene settings (A1 fields); turning Shadows on with no caster adds a Sun
* ``CAD.SCENE.RESET``         settings back to the preference defaults (``factory: true``: FoamCAD's)
* ``CAD.SCENE.LIGHT.ADD``     a Point / Directional / Spot light
* ``CAD.SCENE.LIGHT.SET``     a light's fields (linked: Azimuth/Elevation <-> Direction, Location/Target)
* ``CAD.SCENE.LIGHT.DELETE``  one or more lights
* ``CAD.SCENE.RIG``           Sun / Three-point / Studio, placed from the view direction given; it replaces
                              every light already in the scene (BUG-4638)
* ``CAD.SCENE.GRID.SET``      the dynamic grid's fields (made on first use; ``remove: true`` deletes it)
"""

from __future__ import annotations

import math

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import input_error
from . import grid as g
from . import model as m
from . import objects as so


class SceneOperationError(RuntimeError):
    """Refusal of a CAD.SCENE.* request (always the caller's input)."""

    error_code = "INVALID_INPUT"


def _refuse(command_id: str, message: str, code: str = "INVALID_INPUT") -> BaseException:
    return input_error(SceneOperationError(f"{command_id}: {message}"), code)


def _doc(ctx: HandlerContext):
    if ctx.document is None:
        raise SceneOperationError(f"{ctx.command.command_id} needs a document; none is bound to the facade")
    return ctx.document


def _validated(ctx, fields, params, ignore=()):
    try:
        return m.validate(fields, params, ignore=ignore)
    except m.SceneError as exc:
        raise _refuse(ctx.command.command_id, str(exc)) from None


# ----------------------------------------------------------------------------------------- preferences

def preference_defaults(getter=None) -> dict:
    """{property: value} of the default scene: the user's preferences over FoamCAD's factory defaults.

    `getter(field)` returns the stored preference or None; default: ``FoamApp.ParamGet(PREFERENCES_PATH)``.
    A stored value the contract refuses is ignored (factory default)."""
    if getter is None:
        getter = _param_getter()
    out = m.defaults(m.SCENE_FIELDS)
    for field in m.SCENE_FIELDS:
        try:
            value = getter(field)
            if value is not None:
                out[field.name] = m.coerce(field, value)
        except Exception:  # noqa: BLE001 - a damaged preference: factory default
            continue
    return out


def _param_getter():
    try:
        import FoamApp  # noqa: PLC0415
        group = FoamApp.ParamGet(m.PREFERENCES_PATH)
    except Exception:  # noqa: BLE001 - plain CPython: factory defaults
        return lambda _field: None

    def get(field: m.Field):
        if field.name not in _stored_keys(group):
            return None
        if field.kind == "bool":
            return group.GetBool(field.name, field.default)
        if field.kind == "int":
            return group.GetInt(field.name, field.default)
        if field.kind == "enum":
            return group.GetString(field.name, field.default)
        return group.GetFloat(field.name, float(field.default))

    return get


def _stored_keys(group) -> set:
    keys = set()
    for reader in ("GetBools", "GetInts", "GetFloats", "GetStrings"):
        try:
            keys.update(getattr(group, reader)())
        except Exception:  # noqa: BLE001
            pass
    return keys


# ----------------------------------------------------------------------------------------------- state

def _ensure_scene(doc, ctx, switches=False):
    """The scene of `doc`, made from the preference defaults when missing; the on/off effects (m.SWITCHES) stay
    off unless `switches` (PLAN-028 PB SC18: the reference's createSceneFolder starts them off)."""
    scene = so.scene_of(doc)
    if scene is None:
        values = preference_defaults()
        if not switches:
            values.update({name: False for name in m.SWITCHES})
        scene = so.make_scene(doc, values)
        ctx.created.append(EntityRef("object", scene.Name))
    return scene


def light_record(light) -> dict:
    record = {"name": light.Name, "label": getattr(light, "Label", light.Name), "on": so.light_on(light)}
    record.update(so.read_fields(light, [f for f in m.LIGHT_FIELDS
                                         if f.name in m.KIND_FIELDS.get(str(light.Kind), ())]))
    return record


def scene_state(doc) -> dict:
    """What the scene of `doc` holds now: settings, lights, grid and the light budget."""
    scene = so.scene_of(doc)
    grid = so.grid_of(doc)
    settings = so.read_fields(scene, m.SCENE_FIELDS) if scene is not None else None
    kept, left = m.light_budget(so.light_slots(doc), shadows=bool(settings and settings.get("shadows")))
    return {"scene": scene.Name if scene is not None else None, "settings": settings,
            "lights": [light_record(light) for light in so.lights_of(doc)],
            "grid": ({"name": grid.Name, **so.read_fields(grid, m.GRID_FIELDS)} if grid is not None else None),
            "grids": [{"name": o.Name, "label": o.Label, **so.read_fields(o, m.GRID_FIELDS)}
                      for o in so.grids_of(doc)],
            "budget": {"kept": kept, "left_out": left, "notice": m.budget_notice(left)}}


def _report(ctx, doc, kind="scene", **extra) -> None:
    state = scene_state(doc)
    if state["budget"]["notice"]:
        ctx.warnings.append(state["budget"]["notice"])
    ctx.artifacts.append(OperationArtifact(kind=kind, payload={**state, **extra}))


# -------------------------------------------------------------------------------------------- geometry

def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _mul(a, k):
    return tuple(x * k for x in a)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a, fallback=(1.0, 0.0, 0.0)):
    length = math.sqrt(sum(x * x for x in a))
    return tuple(x / length for x in a) if length > 1e-9 else tuple(fallback)


def scene_extent(doc) -> tuple[tuple, float]:
    """(centre, diagonal) of the visible shapes; ((0, 0, 0), 0) when there are none (or no Part)."""
    try:
        from ..cad.camera_ops import scene_bounds  # noqa: PLC0415 - needs Part

        box = scene_bounds(doc)
    except Exception:  # noqa: BLE001 - nothing visible, or plain CPython
        return (0.0, 0.0, 0.0), 0.0
    centre = tuple((box[i] + box[i + 3]) / 2.0 for i in range(3))
    return centre, math.dist(box[:3], box[3:])


def _extent(ctx, doc, box):
    """(centre, diagonal) from the GUI's cached ``scene_box`` (xmin, ymin, zmin, xmax, ymax, zmax), or measured."""
    if box is None:
        return scene_extent(doc)
    try:
        box = tuple(float(v) for v in box)
    except (TypeError, ValueError):
        box = ()
    if len(box) != 6 or not all(math.isfinite(v) for v in box) or any(box[i] > box[i + 3] for i in range(3)):
        raise _refuse(ctx.command.command_id, "scene_box must be [xmin, ymin, zmin, xmax, ymax, zmax] with min <= max")
    return tuple((box[i] + box[i + 3]) / 2.0 for i in range(3)), math.dist(box[:3], box[3:])


def view_axes(view_direction=None, view_up=None):
    """(forward, right, up) unit vectors of a view; the isometric view when none is given."""
    forward = _unit(view_direction or (-1.0, 1.0, -1.0))
    up = view_up or (0.0, 0.0, 1.0)
    right = _cross(forward, up)
    if math.sqrt(sum(x * x for x in right)) < 1e-6:
        right = (1.0, 0.0, 0.0)
    right = _unit(right)
    up = _unit(_cross(right, forward))
    return forward, right, up


def _from(source, min_height=None):
    """Direction of a light coming from `source` (a vector pointing at the light)."""
    source = _unit(source)
    if min_height is not None and source[2] < min_height:
        source = _unit((source[0], source[1], min_height))  # shadows fall on the ground: light from above
    return _mul(source, -1.0)


WARM = (1.0, 0.95, 0.86)
COOL = (0.84, 0.90, 1.0)
WHITE = (1.0, 1.0, 1.0)
#: intensity of the Sun that Shadows on adds when no light casts shadows
AUTO_SUN_INTENSITY = 0.4
#: label of the tree folder a rig's lights are put in, inside the scene object; the Sun rig has none
RIG_FOLDERS = {m.RIG_THREE_POINT: "Three-point lights", m.RIG_STUDIO: "Studio lights"}


def rig_lights(rig: str, view_direction=None, view_up=None) -> list[tuple[str, dict]]:
    """[(label, {property: value})] of the directional lights of `rig`, placed for the given view."""
    forward, right, up = view_axes(view_direction, view_up)
    back = _mul(forward, -1.0)

    def light(label, direction, intensity, color, shadows):
        return label, {"Direction": direction, "Intensity": intensity, "Color": color, "CastShadows": shadows}

    if rig == m.RIG_THREE_POINT:
        return [
            light("Key light", _from(_add(_add(_mul(back, 0.5), _mul(up, 0.7)), _mul(right, -0.7)), 0.35),
                  0.45, WARM, True),
            light("Fill light", _from(_add(_add(_mul(back, 0.6), _mul(right, 0.8)), _mul(up, 0.15))),
                  0.15, COOL, False),
            light("Rim light", _from(_add(_add(_mul(forward, 0.8), _mul(up, 0.6)), _mul(right, 0.3))),
                  0.25, WHITE, False)]
    if rig == m.RIG_STUDIO:
        return [
            light("Top light", _from((0.15, -0.1, 1.0)), 0.3, WHITE, True),
            light("Left light", _from(_add(_add(_mul(back, 0.6), _mul(right, -0.9)), _mul(up, 0.3))),
                  0.15, WHITE, False),
            light("Right light", _from(_add(_add(_mul(back, 0.6), _mul(right, 0.9)), _mul(up, 0.3))),
                  0.15, WHITE, False)]
    if rig == m.RIG_SUN:
        # BUG-5186: from the viewer's left side at 45 degrees; a fixed azimuth of 135 shone along the isometric view,
        # which hid every shadow behind what cast it
        side = _unit(_add(_mul((right[0], right[1], 0.0), -1.0), _mul((back[0], back[1], 0.0), 0.3)))
        return [("Sun", {"Direction": _from((side[0], side[1], 1.0)), "Intensity": 0.5, "Color": WARM,
                         "CastShadows": True})]
    raise m.SceneError(f"rig must be one of {', '.join(m.RIGS)}, not {rig!r}")


def new_light_values(kind: str, centre, size: float) -> dict:
    """Where a new light goes when the request does not say: above the scene, towards the isometric viewer."""
    size = size or 100.0
    location = _add(centre, _mul((0.5, -0.5, 0.8), size))
    if kind == m.KIND_SPOT:
        return {"Location": location, "Target": tuple(centre),
                "Direction": _unit(_sub(centre, location))}
    if kind == m.KIND_POINT:
        return {"Location": location}
    return {"Direction": m.normalise(m.DEFAULT_DIRECTION)}


def _check_kind_fields(ctx, kind: str, values: dict) -> None:
    unused = sorted(n for n in values if n not in m.KIND_FIELDS[kind])
    if unused:
        keys = [m.fields_by_name(m.LIGHT_FIELDS)[n].key for n in unused]
        raise _refuse(ctx.command.command_id,
                      f"a {kind} light does not use {', '.join(keys)}"
                      + ("; a point light cannot cast shadows" if "CastShadows" in unused else ""))


def _linked(ctx, kind, current, values):
    try:
        return m.link_light(kind, current, values)
    except m.SceneError as exc:
        raise _refuse(ctx.command.command_id, str(exc)) from None


def _set_on(light, on) -> None:
    if not isinstance(on, bool):
        raise m.SceneError("on must be true or false")
    if bool(getattr(light, "Visibility", True)) != on:
        light.Visibility = on


# ---------------------------------------------------------------------------------------------- handlers

def scene_ensure(ctx: HandlerContext) -> None:
    doc = _doc(ctx)
    params = dict(ctx.command.params)
    unknown = sorted(k for k in params if k not in m.POPULATE_KEYS)
    if unknown:
        raise _refuse(ctx.command.command_id,
                      f"unknown key(s) {', '.join(unknown)}; this takes {', '.join(m.POPULATE_KEYS)}")
    if not params:
        _ensure_scene(doc, ctx)
        _report(ctx, doc)
        return
    _populate(ctx, doc, params)


def populate_defaults(getter=None) -> dict:
    """{ENSURE key: value} of the new-document scene from the preferences (PF02-PF04, PF07; SC19)."""
    if getter is None:
        getter = _pb_getter()
    pref = {key: getter(key, default) for key, default in m.PB_PREFERENCES.items()}
    return {"rig": pref["StartRig"], "grid": bool(pref["AutoGrid"]), "ground_plane": bool(pref["AutoGroundPlane"]),
            "grid_style": pref["DefGridStyle"], "switches": True}


def _pb_getter():
    try:
        import FoamApp  # noqa: PLC0415
        group = FoamApp.ParamGet(m.PREFERENCES_PATH)
    except Exception:  # noqa: BLE001 - plain CPython: the reference defaults
        return lambda _key, default: default

    def get(key, default):
        if isinstance(default, bool):
            return group.GetBool(key, default)
        if isinstance(default, int):
            return group.GetInt(key, default)
        if isinstance(default, float):
            return group.GetFloat(key, default)
        return group.GetString(key, default)

    return get


def _populate(ctx, doc, params) -> None:
    """ENSURE with keys: the scene with the effect defaults, the start rig and the grid, in one undo step (the
    reference's SceneFX/autoscene.populate)."""
    cid = ctx.command.command_id
    populate = params.pop("populate", False)
    if not isinstance(populate, bool):
        raise _refuse(cid, "populate must be true or false")
    values = {**(populate_defaults() if populate else {}), **params}
    rig = values.get("rig", m.RIG_NONE)
    choice = next((r for r in m.START_RIGS if isinstance(rig, str) and r.lower() == rig.lower()), None)
    if choice is None:
        raise _refuse(cid, f"rig must be one of {', '.join(m.START_RIGS)}, not {rig!r}")
    for key in ("grid", "ground_plane", "switches"):
        if not isinstance(values.get(key, False), bool):
            raise _refuse(cid, f"{key} must be true or false")
    style_field = m.fields_by_key(m.GRID_FIELDS)["style"]
    try:
        style = m.coerce(style_field, values.get("grid_style", style_field.default))
        direction = values.get("view_direction")
        direction = m.normalise(m.parse_vector(direction, "view_direction")) if direction is not None else None
        up = m.parse_vector(values["view_up"], "view_up") if values.get("view_up") is not None else None
    except m.SceneError as exc:
        raise _refuse(cid, str(exc)) from None
    had_scene = so.scene_of(doc) is not None
    scene = _ensure_scene(doc, ctx, switches=bool(values.get("switches")))
    if values.get("switches") and had_scene:
        defaults = preference_defaults()
        if so.write_properties(scene, m.SCENE_FIELDS, {n: defaults[n] for n in m.SWITCHES}):
            ctx.modified.append(EntityRef("object", scene.Name))
    added = []
    if choice != m.RIG_NONE:
        for label, light_values in rig_lights(choice, direction, up):
            light = so.make_light(doc, scene, m.KIND_DIRECTIONAL,
                                  _linked(ctx, m.KIND_DIRECTIONAL, {}, light_values), label)
            ctx.created.append(EntityRef("object", light.Name))
            added.append(light.Name)
    grid = so.grid_of(doc)
    if values.get("grid") and grid is None:
        grid = so.make_grid(doc, scene, {"Style": style, "GroundPlane": bool(values.get("ground_plane"))})
        ctx.created.append(EntityRef("object", grid.Name))
    _report(ctx, doc, rig=choice, added=added)


def _ensure_caster(ctx, doc, scene) -> None:
    """Shadows on with no light able to cast them: add a Sun (A3), in the same undo step."""
    casters = [s for s in so.light_slots(doc) if s.on and s.cast_shadows and s.kind in m.CASTING_KINDS]
    if casters:
        return
    # upstream create_fx_tools.toggleShadows: a plain directional 'Sun' at 0.4 (more, on top of the viewer's
    # headlight, burns the picture out)
    values = {"Direction": m.normalise(m.DEFAULT_DIRECTION), "Intensity": AUTO_SUN_INTENSITY}
    light = so.make_light(doc, scene, m.KIND_DIRECTIONAL, _linked(ctx, m.KIND_DIRECTIONAL, {}, values), "Sun")
    ctx.created.append(EntityRef("object", light.Name))
    ctx.warnings.append(f"added the directional light 'Sun' ({light.Name}) to cast the shadows")


def scene_set(ctx: HandlerContext) -> None:
    doc = _doc(ctx)
    values = _validated(ctx, m.SCENE_FIELDS, ctx.command.params)
    if not values:
        raise _refuse(ctx.command.command_id,
                      f"give at least one setting: {', '.join(f.key for f in m.SCENE_FIELDS)}")
    scene = _ensure_scene(doc, ctx)
    changed = so.write_properties(scene, m.SCENE_FIELDS, values)
    if changed and EntityRef("object", scene.Name) not in ctx.created:
        ctx.modified.append(EntityRef("object", scene.Name))
    if values.get("Shadows"):
        _ensure_caster(ctx, doc, scene)
    _report(ctx, doc, changed=changed)


def scene_reset(ctx: HandlerContext) -> None:
    doc = _doc(ctx)
    params = dict(ctx.command.params)
    factory = params.pop("factory", False)
    if params:
        raise _refuse(ctx.command.command_id, f"takes only factory, got {', '.join(sorted(params))}")
    if not isinstance(factory, bool):
        raise _refuse(ctx.command.command_id, "factory must be true or false")
    values = m.defaults(m.SCENE_FIELDS) if factory else preference_defaults()
    scene = _ensure_scene(doc, ctx)
    changed = so.write_properties(scene, m.SCENE_FIELDS, values)
    if changed and EntityRef("object", scene.Name) not in ctx.created:
        ctx.modified.append(EntityRef("object", scene.Name))
    _report(ctx, doc, changed=changed, source="factory" if factory else "preferences")


def light_add(ctx: HandlerContext) -> None:
    doc = _doc(ctx)
    params = dict(ctx.command.params)
    label = params.pop("label", None)
    on = params.pop(m.LIGHT_ON_KEY, True)
    kind_value = params.pop("kind", m.KIND_DIRECTIONAL)
    box = params.pop("scene_box", None)
    try:
        kind = m.coerce(m.fields_by_key(m.LIGHT_FIELDS)["kind"], kind_value)
    except m.SceneError as exc:
        raise _refuse(ctx.command.command_id, str(exc)) from None
    if label is not None and not (isinstance(label, str) and label.strip()):
        raise _refuse(ctx.command.command_id, "label must be a non-blank name")
    values = _validated(ctx, m.LIGHT_FIELDS, params)
    _check_kind_fields(ctx, kind, values)
    centre, size = _extent(ctx, doc, box)
    start = new_light_values(kind, centre, size)
    current = {**m.defaults(m.LIGHT_FIELDS), **m.KIND_DEFAULTS.get(kind, {}), **start}
    if kind == m.KIND_DIRECTIONAL and not any(k in values for k in ("Direction", "Azimuth", "Elevation")):
        values = {**values, "Direction": start["Direction"]}
    # the given fields win; the default placement fills the rest, linked to them (a spot stays aimed)
    final = {**start, **_linked(ctx, kind, current, values)}
    scene = _ensure_scene(doc, ctx)
    light = so.make_light(doc, scene, kind, final, label.strip() if label else None)
    try:
        _set_on(light, on)
    except m.SceneError as exc:
        raise _refuse(ctx.command.command_id, str(exc)) from None
    ctx.created.append(EntityRef("object", light.Name))
    _report(ctx, doc, light=light_record(light))


def light_set(ctx: HandlerContext) -> None:
    doc = _doc(ctx)
    params = dict(ctx.command.params)
    ref = params.pop("light", None)
    if not isinstance(ref, str) or not ref:
        raise _refuse(ctx.command.command_id, "light (a light's name or label) is required")
    light = so.find_light(doc, ref)
    if light is None:
        names = [o.Name for o in so.lights_of(doc)]
        raise _refuse(ctx.command.command_id, f"no light {ref!r}; the lights are {names or 'none'}",
                      "MISSING_REFERENCE")
    label = params.pop("label", None)
    on = params.pop(m.LIGHT_ON_KEY, None)
    if "kind" in params:
        if str(params["kind"]).lower() != str(light.Kind).lower():
            raise _refuse(ctx.command.command_id, "a light's kind is fixed once added; delete it and add "
                                                  "another kind")
        params.pop("kind")
    values = _validated(ctx, m.LIGHT_FIELDS, params)
    kind = str(light.Kind)
    _check_kind_fields(ctx, kind, values)
    if not values and on is None and label is None:
        raise _refuse(ctx.command.command_id, "give at least one field to change")
    current = so.read_properties(light, m.LIGHT_FIELDS)
    linked = _linked(ctx, kind, current, values)
    changed = so.write_properties(light, m.LIGHT_FIELDS, linked)
    if label is not None:
        if not (isinstance(label, str) and label.strip()):
            raise _refuse(ctx.command.command_id, "label must be a non-blank name")
        if light.Label != label.strip():
            light.Label = label.strip()
            changed.append("Label")
    if on is not None:
        try:
            before = so.light_on(light)
            _set_on(light, on)
        except m.SceneError as exc:
            raise _refuse(ctx.command.command_id, str(exc)) from None
        if before != on:
            changed.append("Visibility")
    if changed:
        ctx.modified.append(EntityRef("object", light.Name))
    _report(ctx, doc, light=light_record(light), changed=changed)


def light_delete(ctx: HandlerContext) -> None:
    doc = _doc(ctx)
    params = dict(ctx.command.params)
    refs = params.pop("lights", None)
    one = params.pop("light", None)
    if params:
        raise _refuse(ctx.command.command_id, f"takes light or lights, got {', '.join(sorted(params))}")
    if one is not None:
        refs = [one] + list(refs or ())
    if isinstance(refs, str):
        refs = [refs]
    if not refs:
        raise _refuse(ctx.command.command_id, "give light (a name or label) or lights (a list)")
    found = []
    for ref in refs:
        light = so.find_light(doc, str(ref))
        if light is None:
            raise _refuse(ctx.command.command_id, f"no light {ref!r}; the lights are "
                                                  f"{[o.Name for o in so.lights_of(doc)] or 'none'}",
                          "MISSING_REFERENCE")
        if light not in found:
            found.append(light)
    names = [light.Name for light in found]
    for light in found:
        doc.removeObject(light.Name)
        ctx.deleted.append(EntityRef("object", light.Name))
    _report(ctx, doc, deleted=names)


def scene_rig(ctx: HandlerContext) -> None:
    doc = _doc(ctx)
    params = dict(ctx.command.params)
    rig = params.pop("rig", None)
    direction = params.pop("view_direction", None)
    up = params.pop("view_up", None)
    if params:
        raise _refuse(ctx.command.command_id, f"takes rig, view_direction, view_up; got {', '.join(sorted(params))}")
    choice = next((r for r in m.RIGS if isinstance(rig, str) and r.lower() == rig.lower()), None)
    if choice is None:
        raise _refuse(ctx.command.command_id, f"rig must be one of {', '.join(m.RIGS)}, not {rig!r}")
    try:
        direction = m.normalise(m.parse_vector(direction, "view_direction")) if direction is not None else None
        up = m.parse_vector(up, "view_up") if up is not None else None
    except m.SceneError as exc:
        raise _refuse(ctx.command.command_id, str(exc)) from None
    scene = _ensure_scene(doc, ctx)
    # BUG-4638 (owner 2026-12-08): a rig replaces the scene's lighting. Every light there (an earlier rig's or one
    # added by hand) is deleted, and the folders left empty; more lights are then added on purpose (Add light).
    removed = []
    for light in so.lights_of(doc):
        removed.append(light.Name)
        doc.removeObject(light.Name)
        ctx.deleted.append(EntityRef("object", removed[-1]))
    for folder in so.objects_of(doc, m.TYPE_FOLDER):
        if not list(getattr(folder, "Group", None) or ()):
            name = folder.Name
            doc.removeObject(name)
            ctx.deleted.append(EntityRef("object", name))
    made = []
    parent = scene
    if choice in RIG_FOLDERS:  # one folder per rig: switch or delete the whole rig in the tree at once
        parent = so.make_folder(doc, scene, RIG_FOLDERS[choice])
        ctx.created.append(EntityRef("object", parent.Name))
    for label, values in rig_lights(choice, direction, up):
        light = so.make_light(doc, parent, m.KIND_DIRECTIONAL, _linked(ctx, m.KIND_DIRECTIONAL, {}, values), label)
        ctx.created.append(EntityRef("object", light.Name))
        made.append(light.Name)
    _report(ctx, doc, rig=choice, added=made, folder=parent.Name if parent is not scene else None, removed=removed)


def _grid_box(ctx, doc, box):
    """The scene box the grid fits to: the GUI's cached ``scene_box``, else measured; None when nothing shows."""
    if box is not None:
        centre, size = _extent(ctx, doc, box)  # validates it
        return tuple(float(v) for v in box) if size > 0 else None
    try:
        from ..cad.camera_ops import scene_bounds  # noqa: PLC0415 - needs Part

        found = scene_bounds(doc)
    except Exception:  # noqa: BLE001 - nothing visible, or plain CPython
        return None
    return tuple(found) if found is not None and math.dist(found[:3], found[3:]) > 0 else None


def grid_set(ctx: HandlerContext) -> None:
    doc = _doc(ctx)
    params = dict(ctx.command.params)
    remove = params.pop(m.GRID_REMOVE_KEY, False)
    fit = params.pop("fit", False)
    box = params.pop("scene_box", None)
    # PLAN-028 PC (GR25): several grids -- ``grid`` names the one to change, ``add`` makes a new one
    ref = params.pop(m.GRID_REF_KEY, None)
    add = params.pop(m.GRID_ADD_KEY, False)
    if not isinstance(remove, bool) or not isinstance(fit, bool) or not isinstance(add, bool):
        raise _refuse(ctx.command.command_id, "remove, fit and add must be true or false")
    if add and ref is not None:
        raise _refuse(ctx.command.command_id, "add makes a new grid: it takes no grid name")
    if ref is not None:
        grid = so.find_grid(doc, str(ref))
        if grid is None:
            raise _refuse(ctx.command.command_id, f"no dynamic grid named {ref!r}", "MISSING_REFERENCE")
    else:
        grid = None if add else so.grid_of(doc)
    if remove:
        if params or fit or add or box is not None:
            raise _refuse(ctx.command.command_id, "remove takes no other keys (but grid)")
        if grid is None:
            raise _refuse(ctx.command.command_id, "the document has no dynamic grid to remove", "MISSING_REFERENCE")
        name = grid.Name
        doc.removeObject(name)
        ctx.deleted.append(EntityRef("object", name))
        _report(ctx, doc, deleted=[name])
        return
    values = _validated(ctx, m.GRID_FIELDS, params)
    style = values.get("Style") or (str(getattr(grid, "Style", "")) if grid is not None else "") or "Grid"
    sized = "Size" in values or "Spacing" in values
    # upstream: a new grid is fitted to the model (GR24), and a change of style fits again (the rose sits closer)
    auto = not sized and (grid is None or ("Style" in values and values["Style"] != getattr(grid, "Style", None)))
    if fit or auto:
        fitted = g.fit(_grid_box(ctx, doc, box), style)
        if fitted is None and fit:
            raise _refuse(ctx.command.command_id, "fit: nothing visible to fit the grid to")
        if fitted is not None:
            values = {"Size": fitted[0], "Spacing": fitted[1], **values}
    elif box is not None:
        _extent(ctx, doc, box)  # validated even when not used
    scene = _ensure_scene(doc, ctx)
    if grid is None:
        if "Style" not in values:  # PLAN-028 PB (PF07): a new grid takes the DefGridStyle preference
            style = _pb_getter()("DefGridStyle", m.PB_PREFERENCES["DefGridStyle"])
            values = {**values, "Style": style if style in m.GRID_STYLES else m.GRID_STYLES[0]}
        grid = so.make_grid(doc, scene, values)
        ctx.created.append(EntityRef("object", grid.Name))
    elif so.write_properties(grid, m.GRID_FIELDS, values):
        ctx.modified.append(EntityRef("object", grid.Name))
    _report(ctx, doc, grid_name=grid.Name)


SCENE_HANDLERS = {
    m.OP_ENSURE: scene_ensure,
    m.OP_SET: scene_set,
    m.OP_RESET: scene_reset,
    m.OP_LIGHT_ADD: light_add,
    m.OP_LIGHT_SET: light_set,
    m.OP_LIGHT_DELETE: light_delete,
    m.OP_RIG: scene_rig,
    m.OP_GRID_SET: grid_set,
}
