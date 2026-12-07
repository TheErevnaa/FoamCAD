# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica
# Ported from ShowRoom (create_scene_config.py, CoinLights/universal_light.py, directional_light.py,
# spot_light.py, HelperTools/dynamic_grid.py), LGPL-2.1-or-later; modified for FoamCAD: the objects carry the
# fields of foamcad/scene/model.py, have no view provider of their own (Gui/scene_fx draws them from the
# document) and are written only by the CAD.SCENE.* facade operations.
"""The scene document objects: make, find, read and write them (App side, no GUI).

The objects are plain FeaturePython objects (the scene a DocumentObjectGroupPython) whose properties are saved
with the file. Their proxies hold no state (``__getstate__`` is None), so a file opens with or without FoamCAD's
GUI; ``onChanged`` keeps a light's linked properties consistent when something other than the facade -- the
property editor -- changes one of them.
"""

from __future__ import annotations

from typing import Any

from . import model as m

#: True while the facade writes: its values are already linked (model.link_light), so onChanged stays out.
_WRITING = [False]


# ------------------------------------------------------------------------------------------- reading values

def read_value(obj, field: m.Field) -> Any:
    """The stored value of `field` on `obj` as a plain Python value (floats, tuples, str, bool)."""
    value = getattr(obj, field.name)
    if field.kind == "placement":
        return _placement_value(value)
    if field.kind == "vector":
        if hasattr(value, "x"):
            return (float(value.x), float(value.y), float(value.z))
        return tuple(float(c) for c in value)
    if field.kind == "color":
        return tuple(float(c) for c in tuple(value)[:3])
    if field.kind in ("angle", "length", "distance", "float"):
        return float(getattr(value, "Value", value))
    if field.kind == "int":
        return int(value)
    if field.kind == "bool":
        return bool(value)
    return m.canonical_choice(field.name, str(value))  # PLAN-028 PB (SC12): a legacy name reads as its choice


def _placement_value(value):
    """((x, y, z), (q0, q1, q2, q3)) of a document Placement or of the stored tuple (stand-in documents)."""
    if hasattr(value, "Base") and hasattr(value, "Rotation"):
        base, q = value.Base, value.Rotation.Q
        return (float(base.x), float(base.y), float(base.z)), tuple(float(c) for c in q)
    base, q = value
    return tuple(float(c) for c in base), tuple(float(c) for c in q)


def read_fields(obj, fields) -> dict:
    """{key: value} of every field `obj` has."""
    props = getattr(obj, "PropertiesList", None) or ()
    return {f.key: read_value(obj, f) for f in fields if f.name in props}


def read_properties(obj, fields) -> dict:
    """{property name: value} of every field `obj` has."""
    props = getattr(obj, "PropertiesList", None) or ()
    return {f.name: read_value(obj, f) for f in fields if f.name in props}


# ------------------------------------------------------------------------------------------ writing values

def _add_field(obj, field: m.Field) -> None:
    obj.addProperty(field.property_type, field.name, field.group, field.doc)
    if field.kind == "enum":
        setattr(obj, field.name, list(field.choices))
    _write(obj, field, field.default)


def _write(obj, field: m.Field, value) -> None:
    if field.kind == "vector" and field.name == "Direction":
        value = m.normalise(value) if any(value) else value
    if field.kind == "placement":
        value = _placement_value(value)
        if read_safe(obj, field) == value:
            return
        setattr(obj, field.name, _placement(obj, field.name, value))
        return
    if field.kind in ("vector", "color"):
        value = tuple(float(c) for c in value)
    elif field.kind == "int":
        value = int(value)
    elif field.kind in ("float", "angle", "length", "distance"):
        value = float(value)
    elif field.kind == "enum":
        _migrate_enum(obj, field)
    if read_safe(obj, field) == value:
        return
    setattr(obj, field.name, value)


def _migrate_enum(obj, field: m.Field) -> None:
    """PLAN-028 PB (SC12): an enum saved with an older choice list gets the current one, its value kept."""
    try:
        stored = list(obj.getEnumerationsOfProperty(field.name) or ())
    except Exception:  # noqa: BLE001 - a stand-in object or a property just added
        return
    if stored == list(field.choices):
        return
    value = m.canonical_choice(field.name, str(getattr(obj, field.name, field.default)))
    setattr(obj, field.name, list(field.choices))
    setattr(obj, field.name, value if value in field.choices else field.default)


def migrate(obj, fields) -> None:
    """Current choice lists on every enum field of a restored scene object (SC12)."""
    for field in fields:
        if field.kind == "enum" and field.name in (getattr(obj, "PropertiesList", None) or ()):
            _migrate_enum(obj, field)


def _placement(obj, name, value):
    """``value`` ((x, y, z), quaternion) as the object's Placement: written into a copy of the one it holds (a
    document Placement takes tuples, and foamcad.scene imports no FoamApp); stand-in documents keep the tuple."""
    current = getattr(obj, name, None)
    if not (hasattr(current, "Base") and hasattr(current, "Rotation")):
        return value
    current.Base = tuple(value[0])
    current.Rotation = tuple(value[1])
    return current


def read_safe(obj, field):
    try:
        return read_value(obj, field)
    except Exception:  # noqa: BLE001 - a property just added, not yet set
        return None


def write_properties(obj, fields, values: dict) -> list[str]:
    """Write {property name: value} on `obj` (adding any missing field property); the names actually changed."""
    table = m.fields_by_name(fields)
    changed = []
    _WRITING[0] = True
    try:
        for name, value in values.items():
            field = table[name]
            if name not in (getattr(obj, "PropertiesList", None) or ()):
                _add_field(obj, field)
            before = read_safe(obj, field)
            _write(obj, field, value)
            if read_safe(obj, field) != before:
                changed.append(name)
    finally:
        _WRITING[0] = False
    _purge(obj)
    return changed


def _purge(obj) -> None:
    try:
        obj.purgeTouched()  # nothing recomputes from scene data
    except Exception:  # noqa: BLE001 - a stand-in object
        pass


def _hide(obj, name: str) -> None:
    try:
        obj.setEditorMode(name, 2)
    except Exception:  # noqa: BLE001 - cosmetic only
        pass


def _mark(obj, kind: str) -> None:
    obj.addProperty("App::PropertyString", m.TYPE_PROPERTY, "FoamCAD", "Scene object type (do not edit)")
    setattr(obj, m.TYPE_PROPERTY, kind)
    _hide(obj, m.TYPE_PROPERTY)


# -------------------------------------------------------------------------------------------------- proxies

class _Proxy:
    """No state of its own: the properties are the record."""

    def execute(self, obj):  # noqa: D401 - nothing to compute
        pass

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        return None

    dumps, loads = __getstate__, __setstate__


class SceneProxy(_Proxy):
    def onDocumentRestored(self, obj):
        obj.Proxy = self
        try:
            migrate(obj, m.SCENE_FIELDS)  # PLAN-028 PB (SC12)
        except Exception:  # noqa: BLE001 - never block a document from opening
            pass


class GridProxy(_Proxy):
    pass


class LightProxy(_Proxy):
    """Keeps Direction <-> Azimuth/Elevation (directional) and Location/Target -> Direction (spot) linked when the
    property editor changes one of them; the facade writes linked values itself."""

    def __init__(self):
        self._linking = False

    def onChanged(self, obj, prop):
        if _WRITING[0] or getattr(self, "_linking", False):
            return
        if prop not in ("Direction", "Azimuth", "Elevation", "Location", "Target"):
            return
        if "Restore" in (getattr(obj, "State", None) or ()):
            return
        try:
            if obj.Document.Transacting:  # undo / redo restore every property themselves
                return
        except Exception:  # noqa: BLE001
            pass
        props = getattr(obj, "PropertiesList", None) or ()
        if not all(n in props for n in ("Kind", "Direction", "Azimuth", "Elevation", "Location", "Target")):
            return
        current = read_properties(obj, m.LIGHT_FIELDS)
        try:
            linked = m.link_light(current["Kind"], current, {prop: current[prop]})
        except m.SceneError:
            return
        self._linking = True
        try:
            table = m.fields_by_name(m.LIGHT_FIELDS)
            for name, value in linked.items():
                if name != prop and _differs(current.get(name), value):
                    _write(obj, table[name], value)
        finally:
            self._linking = False


def _differs(a, b, tol=1e-6) -> bool:
    if isinstance(a, tuple) and isinstance(b, tuple):
        return any(abs(x - y) > tol for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) > tol
    return a != b


# ------------------------------------------------------------------------------------------- finding them

def objects_of(doc, kind: str) -> list:
    return [o for o in (getattr(doc, "Objects", None) or ()) if m.scene_type(o) == kind]


def scene_of(doc):
    found = objects_of(doc, m.TYPE_SCENE)
    return found[0] if found else None


def grid_of(doc):
    """The document's first dynamic grid (the one an unnamed CAD.SCENE.GRID.SET changes), or None."""
    found = objects_of(doc, m.TYPE_GRID)
    return found[0] if found else None


def grids_of(doc) -> list:
    """Every dynamic grid of the document, in document order (PLAN-028 PC, GR25)."""
    return objects_of(doc, m.TYPE_GRID)


def find_grid(doc, ref: str):
    """The grid named or labelled `ref`, or None."""
    grids = grids_of(doc)
    return (next((g for g in grids if getattr(g, "Name", None) == ref), None)
            or next((g for g in grids if getattr(g, "Label", None) == ref), None))


def lights_of(doc) -> list:
    return objects_of(doc, m.TYPE_LIGHT)


def find_light(doc, ref: str):
    """The light named or labelled `ref`, or None."""
    for light in lights_of(doc):
        if getattr(light, "Name", None) == ref:
            return light
    for light in lights_of(doc):
        if getattr(light, "Label", None) == ref:
            return light
    return None


def light_on(obj) -> bool:
    return bool(getattr(obj, "Visibility", True))


def light_slots(doc) -> list[m.LightSlot]:
    """The budget's view of the document's lights, in document order."""
    out = []
    for light in lights_of(doc):
        kind = str(getattr(light, "Kind", m.KIND_POINT))
        out.append(m.LightSlot(light.Name, kind, light_on(light), bool(getattr(light, "CastShadows", False))))
    return out


# ------------------------------------------------------------------------------------------- making them

def _group_add(scene, obj) -> None:
    if scene is None:
        return
    add = getattr(scene, "addObject", None)
    if add is not None:
        try:
            add(obj)
            return
        except Exception:  # noqa: BLE001 - a stand-in group
            pass
    group = list(getattr(scene, "Group", None) or ())
    if obj not in group:
        scene.Group = group + [obj]


def make_scene(doc, values: dict | None = None):
    """The scene object, made with the defaults (`values` {property: value} on top)."""
    obj = doc.addObject("App::DocumentObjectGroupPython", m.SCENE_OBJECT)
    obj.Proxy = SceneProxy()
    _mark(obj, m.TYPE_SCENE)
    obj.Label = "Scene"
    _WRITING[0] = True
    try:
        for field in m.SCENE_FIELDS:
            _add_field(obj, field)
    finally:
        _WRITING[0] = False
    if values:
        write_properties(obj, m.SCENE_FIELDS, values)
    _purge(obj)
    return obj


def make_light(doc, scene, kind: str, values: dict, label: str | None = None):
    """A light of `kind` with the defaults, `values` {property: value} on top (already linked), in `scene`."""
    obj = doc.addObject("App::FeaturePython", m.LIGHT_OBJECT)
    obj.Proxy = LightProxy()
    _mark(obj, m.TYPE_LIGHT)
    obj.Label = label or {m.KIND_POINT: "Point light", m.KIND_DIRECTIONAL: "Sun",
                          m.KIND_SPOT: "Spot light"}[kind]
    used = m.KIND_FIELDS[kind]
    start = {**m.defaults(m.LIGHT_FIELDS), **m.KIND_DEFAULTS.get(kind, {}), "Kind": kind,
             "CastShadows": m.DEFAULT_CAST_SHADOWS[kind]}
    _WRITING[0] = True
    try:
        for field in m.LIGHT_FIELDS:
            obj.addProperty(field.property_type, field.name, field.group, field.doc)
            if field.kind == "enum":
                setattr(obj, field.name, list(field.choices))
            _write(obj, field, start[field.name])
            if field.name not in used:
                _hide(obj, field.name)
        try:
            obj.setEditorMode("Kind", 1)  # fixed once added: read-only in the property editor
        except Exception:  # noqa: BLE001 - cosmetic only
            pass
    finally:
        _WRITING[0] = False
    write_properties(obj, m.LIGHT_FIELDS, values)
    _group_add(scene, obj)
    _purge(obj)
    return obj


def make_folder(doc, scene, label: str):
    """A plain tree folder inside `scene` (a light rig's lights go in it, as upstream rigs.py did); marked as scene
    data, so it is never a body or a feature."""
    obj = doc.addObject("App::DocumentObjectGroup", m.FOLDER_OBJECT)
    _mark(obj, m.TYPE_FOLDER)
    obj.Label = label
    _group_add(scene, obj)
    return obj


def make_grid(doc, scene, values: dict | None = None):
    obj = doc.addObject("App::FeaturePython", m.GRID_OBJECT)
    obj.Proxy = GridProxy()
    _mark(obj, m.TYPE_GRID)
    obj.Label = "Dynamic grid"
    _WRITING[0] = True
    try:
        for field in m.GRID_FIELDS:
            _add_field(obj, field)
    finally:
        _WRITING[0] = False
    if values:
        write_properties(obj, m.GRID_FIELDS, values)
    _group_add(scene, obj)
    _purge(obj)
    return obj
