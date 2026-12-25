# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Scene Settings panel and the light options panel (PLAN-028 SR-1), in the options-panel style.

Scene Settings has a field for every CAD.SCENE.SET key (scene/model.py SCENE_FIELDS), opening on the
document's stored settings (or the preference defaults before the first use); Done sends only what changed,
as one CAD.SCENE.SET, and "Reset to" sends CAD.SCENE.RESET. The light panel shows the fields of one light's
kind, plus its label, the on switch and "From the view" (a sun shines along the view, a point or spot light
moves to the camera and a spot aims at what the view looks at); Done is one CAD.SCENE.LIGHT.SET. A spot also has
its aim as a compass direction and a height ("Comes from", "Height above horizon") and "Aim at the model"; the
panel's instructions carry the light's hint and its status (on, shadows). The Scene Settings panel lists every
light (on, intensity, shadows) with an Edit button each, or says there are none yet (PLAN-028 PA); a light row
that changed is one CAD.SCENE.LIGHT.SET of that light.

The field tables and the values-to-params mapping (``scene_fields``, ``light_fields``, ``changed_params``)
are pure, so the unit tests read them without a GUI.

PLAN-028 PB (PN04, PN06-PN08): AO radius reads 'Auto' at 0 and stops at a nice quarter of the scene; the detail
fields of an effect show only while it is on; chips 'Lights on N of M' and 'Shadow casters' and the buttons
Three-point lights, Studio lights, Sun and Turntable sit above the fields; every edit shows at once in the view
(``rig.PREVIEW``, the document untouched) and Cancel puts it back. Opened before the document has a scene, the
panel shows the default scene with its effects on (the reference's first open), and Done makes it.
"""

from __future__ import annotations

import re

from foamcad.scene import light_actions as la
from foamcad.scene import model as m

RESET_CHOICES = ("No", "Preferences", "Factory")
_AXES = ("x", "y", "z")
#: upstream dtpanels/models.py SceneModel: the note of a scene with no lights
NO_LIGHTS = "No lights yet: add a rig with the buttons above, or a single light from the toolbar."
#: degrees an aim field must move before it counts as changed (the panel shows whole degrees)
AIM_TOLERANCE = 0.01

# PLAN-028 PB (PN04, PN06, PN07, PN08) ----------------------------------------------------------- pure parts
SHADOW_DETAIL = ("shadow_darkness", "shadow_softness", "shadow_quality")
AO_DETAIL = ("ao_intensity", "ao_radius", "ao_quality")
AUTO_TEXT = "Auto"
SCENE_HINT = "Done keeps the changes, Cancel puts everything back as it was."
SCENE_ACTIONS = (("rig:three", "Three-point lights"), ("rig:studio", "Studio lights"), ("rig:sun", "Sun"),
                 ("turntable", "Turntable"))
#: BUG-4637: the scene action buttons per row (two rows of two fit the panel's normal width).
ACTION_COLUMNS = 2


def hidden_keys(values: dict) -> list:
    """The scene fields put away for `values`: shadow details unless shadows or the catcher, AO details unless AO."""
    out = []
    if not (values.get("shadows") or values.get("shadow_catcher")):
        out += list(SHADOW_DETAIL)
    if not values.get("ambient_occlusion"):
        out += list(AO_DETAIL)
    return out


def info_chips(slots, shadows: bool) -> list:
    """[(label, value, status)] of the panel's chips from the document's light slots (model.LightSlot)."""
    on = [s for s in slots if s.on]
    casters = [s for s in on if s.cast_shadows and s.kind in m.CASTING_KINDS]
    status = ("ok" if casters else "warn") if shadows else "none"
    value = str(len(casters)) if casters or not shadows else "none: no shadows"
    return [("Lights on", "%d of %d" % (len(on), len(slots)), "none"), ("Shadow casters", value, status)]


def ao_radius_maximum(diagonal: float) -> float:
    """The AO radius field's top: a nice quarter of the scene (the reference's nice(size * 0.25))."""
    from foamcad.scene.grid import nice as _nice  # PC moved the grid rounding to scene.grid

    return _nice(max(float(diagonal or 0.0), 1.0) * 0.25)


def implicit_base(current: dict) -> dict:
    """What a scene made on the way would hold: `current` with the on/off effects off (SC18)."""
    names = {f.name: f.key for f in m.SCENE_FIELDS}
    return {**current, **{names[n]: False for n in m.SWITCHES}}


def preview_properties(values: dict, to_mm=float, to_deg=float) -> dict:
    """{scene property: value} of the panel's values, for ``rig.PREVIEW`` (the reset row is not a field)."""
    out = {}
    for field in m.SCENE_FIELDS:
        if field.key in values:
            try:
                out[field.name] = _value(field, values, to_mm, to_deg)
            except (TypeError, ValueError, m.SceneError):
                continue
    return out


def label_of(field: m.Field) -> str:
    """'CutOffAngle' -> 'Cut off angle', 'AOIntensity' -> 'AO intensity'."""
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z]*|[a-z]+|\d+", field.name)
    text = " ".join(w if w.isupper() and len(w) > 1 else w.lower() for w in words)
    return text[:1].upper() + text[1:]


def color_text(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(float(c) * 255)))) for c in tuple(rgb)[:3])


def _kind(field: m.Field) -> str:
    return {"bool": "bool", "enum": "choice", "int": "int", "float": "number", "length": "length",
            "distance": "length", "angle": "angle", "color": "text"}.get(field.kind, "number")


def _option_rows(field: m.Field, value, group: str):
    """(name, label, kind, default, kwargs) rows of one model field (a vector is three rows)."""
    help_text = field.doc
    if field.kind == "vector":
        unit_kind = "number" if field.name == "Direction" else "length"
        return [(f"{field.key}_{axis}", f"{label_of(field)} {axis.upper()}", unit_kind, float(value[i]),
                 {"help": help_text if i == 0 else "", "group": group, "minimum": -1.0e7, "maximum": 1.0e7})
                for i, axis in enumerate(_AXES)]
    kwargs = {"help": help_text, "group": group}
    if field.kind == "enum":
        kwargs["choices"] = tuple(field.choices)
    if field.minimum is not None:
        kwargs["minimum"] = field.minimum
    if field.maximum is not None:
        kwargs["maximum"] = field.maximum
    if field.kind == "color":
        value = color_text(value)
    return [(field.key, label_of(field), _kind(field), value, kwargs)]


def scene_fields(current: dict) -> list:
    """Rows of the Scene Settings panel, opening on `current` ({key: value})."""
    rows = []
    for field in m.SCENE_FIELDS:
        group = "" if field.group == "Shadows" else field.group
        rows += _option_rows(field, current.get(field.key, field.default), group)
    rows.append(("reset", "Reset to", "choice", RESET_CHOICES[0],
                 {"choices": RESET_CHOICES, "group": "Reset",
                  "help": "Put every setting back to the preference defaults or FoamCAD's factory ones"}))
    return rows


def light_fields(kind: str, current: dict, label: str, on: bool) -> list:
    """Rows of the light panel for a light of `kind` whose properties are `current` ({key: value})."""
    rows = [("label", "Label", "text", label, {"help": "Name of the light in the tree", "group": ""}),
            ("on", "On", "bool", bool(on), {"help": "Switch the light on or off", "group": ""})]
    for field in m.LIGHT_FIELDS:
        if field.name not in m.KIND_FIELDS[kind] or field.name == "Kind":
            continue
        group = "" if field.group == "Light" else field.group
        rows += _option_rows(field, current.get(field.key, field.default), group)
    if kind == m.KIND_SPOT:
        azimuth, elevation = la.aim_angles(current.get("direction", m.DEFAULT_DIRECTION))
        rows += [("aim_azimuth", "Comes from (azimuth)", "angle", azimuth,
                  {"group": "Aim", "help": "Compass direction the spot shines from", "minimum": 0.0,
                   "maximum": 360.0}),
                 ("aim_elevation", "Height above horizon", "angle", elevation,
                  {"group": "Aim", "help": "How steeply the spot shines down", "minimum": -90.0, "maximum": 90.0}),
                 ("aim_at_model", la.ACTION_LABELS[la.AIM_AT_MODEL], "bool", False,
                  {"group": "", "help": "Aim the spot at the centre of the visible model"})]
    rows.append(("from_view", "From the view", "bool", False,
                 {"group": "", "help": "A sun shines along the view; a point or spot light moves to the camera "
                                       "and a spot aims at what the view looks at"}))
    return rows


def aim_changes(kind: str, values: dict, current: dict, to_deg=float) -> dict:
    """The direction param of a spot whose Aim fields (aim_azimuth / aim_elevation) moved; {} otherwise."""
    if kind != m.KIND_SPOT or "aim_azimuth" not in values:
        return {}
    azimuth0, elevation0 = la.aim_angles(current.get("direction", m.DEFAULT_DIRECTION))
    azimuth, elevation = float(to_deg(values["aim_azimuth"])), float(to_deg(values["aim_elevation"]))
    if abs(azimuth - azimuth0) <= AIM_TOLERANCE and abs(elevation - elevation0) <= AIM_TOLERANCE:
        return {}
    return la.aim_params(kind, azimuth, elevation)


def light_instructions(kind: str, on: bool, cast_shadows: bool, scene_shadows: bool) -> str:
    """The light panel's instructions: the light's status chips and its hint (upstream LightModel info/hint)."""
    status = la.info_text(la.light_info(kind, on, cast_shadows, scene_shadows))
    return (f"{status}. {la.light_hint(kind)} Done applies what you changed as one undo step.")


def scene_light_rows(lights) -> list:
    """Rows of the Scene Settings panel for each light [(name, label, kind, values)] (values: Intensity,
    CastShadows, on), in one group per light (upstream SceneModel light rows)."""
    rows = []
    for name, label, kind, values in lights:
        group = f"Light: {label}"
        rows.append((f"light_{name}_on", "On", "bool", bool(values.get("on", True)),
                     {"group": group, "help": f"Switch {label} on or off"}))
        rows.append((f"light_{name}_intensity", "Intensity", "number",
                     float(values.get("Intensity", m.DEFAULT_INTENSITY)),
                     {"group": group, "help": "Intensity of the light, 0..1", "minimum": 0.0, "maximum": 1.0}))
        if kind in m.CASTING_KINDS:
            rows.append((f"light_{name}_cast", "Casts shadows", "bool", bool(values.get("CastShadows", False)),
                         {"group": group, "help": "Whether this light casts shadows while Shadows is on"}))
    return rows


def scene_light_changes(lights, values: dict) -> dict:
    """{light name: CAD.SCENE.LIGHT.SET params} of the light rows that changed."""
    out = {}
    for name, _label, kind, current in lights:
        params = {}
        key = f"light_{name}_on"
        if key in values and bool(values[key]) != bool(current.get("on", True)):
            params["on"] = bool(values[key])
        key = f"light_{name}_intensity"
        if key in values and abs(float(values[key]) - float(current.get("Intensity", m.DEFAULT_INTENSITY))) > 1e-9:
            params["intensity"] = float(values[key])
        key = f"light_{name}_cast"
        if kind in m.CASTING_KINDS and key in values and bool(values[key]) != bool(current.get("CastShadows")):
            params["cast_shadows"] = bool(values[key])
        if params:
            out[name] = params
    return out


def _value(field: m.Field, values: dict, to_mm, to_deg):
    if field.kind == "vector":
        convert = (lambda v: float(v)) if field.name == "Direction" else to_mm
        return tuple(convert(values[f"{field.key}_{axis}"]) for axis in _AXES)
    raw = values[field.key]
    if field.kind in ("length", "distance"):
        return to_mm(raw)
    if field.kind == "angle":
        return to_deg(raw)
    if field.kind == "color":
        return m.parse_color(raw, field.key)
    if field.kind == "float":
        return float(raw)
    return raw


def _differs(a, b) -> bool:
    if isinstance(a, tuple) or isinstance(b, tuple):
        return any(abs(float(x) - float(y)) > 1e-9 for x, y in zip(a, b))
    if isinstance(a, float) or isinstance(b, float):
        return abs(float(a) - float(b)) > 1e-9
    return a != b


def changed_params(fields, values: dict, current: dict, to_mm=float, to_deg=float, shown=None) -> dict:
    """{key: value} of the model `fields` whose panel `values` differ from `current` (vectors as lists).

    `shown` ({panel name: value}, what the panel opened with): a field the user left as shown is not changed,
    even when the panel rounded the stored value (a spot's location at 4 decimals would win over its aim)."""
    out = {}
    for field in fields:
        if field.kind == "vector":
            names = [f"{field.key}_{axis}" for axis in _AXES]
        else:
            names = [field.key]
        if names[0] not in values:
            continue
        if shown is not None and all(n in shown and shown[n] == values.get(n) for n in names):
            continue
        value = _value(field, values, to_mm, to_deg)
        if field.key not in current or _differs(value, current[field.key]):
            out[field.key] = list(value) if isinstance(value, tuple) else value
    return out


# ---------------------------------------------------------------------------------------------- GUI
def view_read(view) -> dict:  # pragma: no cover - GUI
    """What placing a light for the view needs: its direction, up, camera position and the point looked at."""
    import FoamApp

    direction = tuple(view.getViewDirection())
    up = tuple(view.getCameraOrientation().multVec(FoamApp.Vector(0, 1, 0)))
    camera = view.getCameraNode()
    eye = tuple(camera.position.getValue())
    focal = float(camera.focalDistance.getValue())
    return {"view_direction": list(direction), "view_up": list(up), "eye": list(eye),
            "target": [e + d * focal for e, d in zip(eye, direction)]}


def _options(rows):  # pragma: no cover - GUI
    from ..options_host import OptionField

    return tuple(OptionField(name, label, kind, default, remember=False, **kwargs)
                 for name, label, kind, default, kwargs in rows)


def _done(message):  # pragma: no cover - GUI
    from types import SimpleNamespace

    return SimpleNamespace(status="COMMITTED", succeeded=True, needs_review=False, artifacts=(), message=message)


def open_scene_settings(doc):  # pragma: no cover - GUI
    from foamcad.cad.units import to_deg, to_mm
    from foamcad.scene import handlers as sh
    from foamcad.scene import objects as so

    from ..commands import invoke
    from ..i18n import tr
    from ..options_host import show_options

    scene = so.scene_of(doc)
    if scene is not None:
        current = so.read_fields(scene, m.SCENE_FIELDS)
        base = dict(current)
    else:
        defaults = sh.preference_defaults()
        current = {f.key: defaults[f.name] for f in m.SCENE_FIELDS}
        base = implicit_base(current)  # PB: Done makes the default scene, its effects on as the panel shows
    lights = [(o.Name, str(o.Label), str(o.Kind), {**so.read_properties(o, m.LIGHT_FIELDS), "on": so.light_on(o)})
              for o in so.lights_of(doc)]

    def apply(values):
        if values.get("reset", "No") != "No":
            return invoke(m.OP_RESET, factory=values["reset"] == "Factory")
        params = changed_params(m.SCENE_FIELDS, values, base, to_mm, to_deg)
        light_params = scene_light_changes(lights, values)
        if not params and not light_params:
            return _done(tr("Nothing changed."))
        result = None
        if params:
            result = invoke(m.OP_SET, **params)
            if getattr(result, "succeeded", False):
                base.update(params)
        for name, changes in light_params.items():  # one CAD.SCENE.LIGHT.SET per changed light
            result = invoke(m.OP_LIGHT_SET, light=name, **changes)
            if getattr(result, "succeeded", False):  # BUG-4821: kept open, the next Done compares with this one
                light = doc.getObject(name)
                next(row for row in lights if row[0] == name)[3].update(
                    so.read_properties(light, m.LIGHT_FIELDS), on=so.light_on(light))
        return result

    def header(body):
        """PB's chips and action buttons (PN07) above PA's light list (BUG-4019: one header holds both)."""
        from PySide import QtWidgets

        holder = QtWidgets.QWidget(body)
        holder.setObjectName("FoamCADSceneHeaders")
        column = QtWidgets.QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(_scene_header(doc, holder))
        column.addWidget(_light_list(holder, doc, lights))
        return holder

    from ..sketch_fillet import anything_in_edit  # noqa: PLC0415

    dock = show_options("FoamCAD_SceneSettings", "Scene Settings",
                        _options(scene_fields(current) + scene_light_rows(lights)), apply, header=header,
                        allow_edit=anything_in_edit(),
                        instructions="Shadows, ambient occlusion and the turntable of this document, and its lights; "
                                     "saved with the file. Done applies what you changed. " + SCENE_HINT)
    if dock is not None:
        _live_scene_panel(doc, dock, to_mm, to_deg)
    return dock


def _light_list(body, doc, lights):  # pragma: no cover - GUI
    """The scene panel's light list: an Edit button per light (opens its light panel), or the no-lights note."""
    from PySide import QtWidgets

    from ..i18n import tr

    box = QtWidgets.QWidget(body)
    box.setObjectName("FoamCADSceneLightList")
    layout = QtWidgets.QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    if not lights:
        note = QtWidgets.QLabel(tr(NO_LIGHTS), box)
        note.setObjectName("FoamCADSceneNoLights")
        note.setWordWrap(True)
        layout.addWidget(note)
        return box
    for name, label, _kind, _values in lights:
        button = QtWidgets.QPushButton(tr("Edit {label}…").format(label=label), box)
        button.setObjectName("FoamCADSceneEdit_" + name)
        button.setToolTip(tr("Every option of this light"))

        def edit(_checked=False, n=name):
            light = doc.getObject(n)
            if light is not None:
                open_light_panel(doc, light)

        button.clicked.connect(edit)
        layout.addWidget(button)
    return box


def _scene_header(doc, body):  # pragma: no cover - GUI
    """PN07: the chips and the action buttons above the Scene Settings fields."""
    from PySide import QtCore, QtWidgets

    from ..i18n import tr

    holder = QtWidgets.QWidget(body)
    holder.setObjectName("FoamCADSceneHeader")
    column = QtWidgets.QVBoxLayout(holder)
    column.setContentsMargins(0, 0, 0, 0)
    # BUG-4637: the chips one above the other and wrapping, the buttons ACTION_COLUMNS to a row, so the header
    # fits the panel's normal width (one row of four widened the whole panel and scrolled it sideways)
    labels = []
    for index in range(2):
        label = QtWidgets.QLabel(holder)
        label.setObjectName("FoamCADSceneChip%d" % index)
        label.setFrameShape(QtWidgets.QFrame.StyledPanel)
        label.setWordWrap(True)
        column.addWidget(label)
        labels.append(label)
    buttons = QtWidgets.QGridLayout()
    for index, (name, text) in enumerate(SCENE_ACTIONS):
        button = QtWidgets.QPushButton(tr(text), holder)
        button.setObjectName("FoamCADSceneAction_" + name.replace(":", "_"))
        button.clicked.connect(lambda _c=False, n=name: _scene_action(n))
        buttons.addWidget(button, *divmod(index, ACTION_COLUMNS))
    column.addLayout(buttons)

    def refresh():
        from foamcad.scene import objects as so

        from . import rig

        try:
            chips_now = info_chips(so.light_slots(doc), rig.settings_of(doc).shadows)
        except Exception:  # noqa: BLE001 - the document closed under the panel
            return
        for label, (caption, value, status) in zip(labels, chips_now):
            label.setText("%s: %s" % (tr(caption), tr(value)))
            label.setEnabled(status != "none" or caption == "Lights on")
            label.setStyleSheet("font-weight: bold" if status == "warn" else "")

    timer = QtCore.QTimer(holder)
    timer.setInterval(500)
    timer.timeout.connect(refresh)
    timer.start()
    refresh()
    return holder


def _scene_action(name):  # pragma: no cover - GUI
    import FoamGui

    from ..commands_scene import add_rig

    if name == "turntable":
        FoamGui.runCommand("FoamCAD_TurntableLive")
        return
    add_rig({"rig:three": m.RIG_THREE_POINT, "rig:studio": m.RIG_STUDIO, "rig:sun": m.RIG_SUN}[name])


def _live_scene_panel(doc, dock, to_mm, to_deg):  # pragma: no cover - GUI
    """PN04, PN06, PN08: 'Auto' radius, detail fields shown while their effect is on, edits shown at once."""
    from PySide import QtCore

    from ..options_host import _event_filter
    from . import rig, schedule, scene_box as bounds

    widgets = getattr(dock, "_foamcad_fields", {})
    radius = widgets.get("ao_radius", (None, None))[0]
    if radius is not None:
        if hasattr(radius, "setSpecialValueText"):
            radius.setSpecialValueText(AUTO_TEXT)
        box = bounds.box(doc)
        if box and hasattr(radius, "setMaximum"):
            diagonal = sum((box[i + 3] - box[i]) ** 2 for i in range(3)) ** 0.5
            radius.setMaximum(ao_radius_maximum(diagonal))
    try:
        from .pb_scene import scale_font

        scale_font(dock.widget())
    except Exception:  # noqa: BLE001 - cosmetic only
        pass
    name = doc.Name

    def update(*_args):
        try:
            values = dock._foamcad_values()
        except Exception:  # noqa: BLE001 - the panel is closing
            return
        hidden = set(hidden_keys(values))
        for key in SHADOW_DETAIL + AO_DETAIL:
            if key in widgets:
                dock._foamcad_show_field(key, key not in hidden)
        rig.PREVIEW[name] = preview_properties(values, to_mm, to_deg)
        schedule(doc)

    def closed(_watched, event):  # F-10-15: Cancel hides the dock, it is destroyed later or never
        if event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide):
            finished()
        return False

    def finished(*_args):
        if rig.PREVIEW.pop(name, None) is not None:
            schedule(doc)  # Cancel or close: the view shows the document again

    for widget, _units in widgets.values():
        for signal in ("toggled", "currentIndexChanged", "valueChanged", "textChanged"):
            if hasattr(widget, signal):
                try:
                    getattr(widget, signal).connect(update)
                except Exception:  # noqa: BLE001 - a signal with another signature
                    pass
    dock.destroyed.connect(finished)
    dock._foamcad_preview_end = _event_filter(closed, dock)
    dock.installEventFilter(dock._foamcad_preview_end)
    update()


def open_light_panel(doc, light):  # pragma: no cover - GUI
    from foamcad.cad.units import to_deg, to_mm
    from foamcad.scene import objects as so

    from ..commands import invoke
    from ..i18n import tr
    from ..options_host import show_options

    kind = str(light.Kind)
    name = light.Name
    fields = [f for f in m.LIGHT_FIELDS if f.name in m.KIND_FIELDS[kind] and f.name != "Kind"]
    current = so.read_fields(light, fields)
    label, on = str(light.Label), so.light_on(light)

    shown: dict = {}  # what the panel opened with (filled once it is up)

    def apply(values):
        nonlocal label, on
        params = changed_params(fields, values, current, to_mm, to_deg, shown=shown or None)
        if any(values.get(key) != shown.get(key) for key in ("aim_azimuth", "aim_elevation")):
            params.update(aim_changes(kind, values, current, to_deg))
        if values.get("aim_at_model"):
            params.update(action_params(doc, light, la.AIM_AT_MODEL))
        if values.get("from_view"):
            import FoamGui

            from foamcad.agent.view_tools import from_view_values

            params.update(from_view_values(kind, view_read(FoamGui.getDocument(doc.Name).activeView())))
        if str(values.get("label", "")).strip() and values["label"].strip() != label:
            params["label"] = values["label"].strip()
        if bool(values.get("on")) != on:
            params["on"] = bool(values["on"])
        if not params:
            return _done(tr("Nothing changed."))
        result = invoke(m.OP_LIGHT_SET, light=name, **params)
        if getattr(result, "succeeded", False):  # BUG-4821: kept open, the next Done compares with this one
            current.update(so.read_fields(light, fields))
            label, on = str(light.Label), so.light_on(light)
            shown.update(values)
        return result

    scene = so.scene_of(doc)
    shadows = bool(getattr(scene, "Shadows", False)) if scene is not None else False
    from ..sketch_fillet import anything_in_edit  # noqa: PLC0415

    dock = show_options("FoamCAD_SceneLights", "Light", _options(light_fields(kind, current, label, on)), apply,
                        allow_edit=anything_in_edit(),
                        instructions=light_instructions(kind, on, bool(current.get("cast_shadows")), shadows))
    try:
        shown.update(dock._foamcad_values())
    except Exception:  # noqa: BLE001 - no panel: every field compares with the stored value
        pass
    return dock


def action_params(doc, light, action) -> dict:  # pragma: no cover - GUI
    """The CAD.SCENE.LIGHT.SET params of one quick action (light_actions) on `light`, from the GUI: the cached
    model box (never measured here), the active view's camera and view read. ActionError when it cannot apply."""
    import FoamGui

    from foamcad.scene import objects as so

    from . import scene_box as bounds

    view = FoamGui.getDocument(doc.Name).activeView()
    read = view_read(view) if hasattr(view, "getCameraNode") else None
    return la.action_params(str(light.Kind), action, so.read_properties(light, m.LIGHT_FIELDS),
                            box=bounds.box(doc), eye=read["eye"] if read else None, view=read)


def run_action(doc, light, action):  # pragma: no cover - GUI
    """Run one quick action on `light` (light card buttons, MCP scene_light_card): one CAD.SCENE.LIGHT.SET."""
    from ..commands import invoke
    from ..i18n import tr
    from ..statusbar import user_error

    try:
        params = action_params(doc, light, action)
    except la.ActionError as exc:
        user_error(tr("[FoamCAD] {action}: {reason}\n").format(action=tr(la.ACTION_LABELS[action]), reason=exc))
        return None
    return invoke(m.OP_LIGHT_SET, light=light.Name, **params)
