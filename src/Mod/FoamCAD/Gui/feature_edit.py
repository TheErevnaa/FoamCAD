# SPDX-License-Identifier: LGPL-2.1-or-later
"""Re-open a committed feature's options panel (BUG-1073).

Fix Feature (and a double-click on a B1 solid feature) opens the panel that edits the feature, instead of only
offering one number at a time:

* a Thicken (or the add / cut built on one): its own Thicken panel (BUG-294);
* a parametric B1 solid feature (thread, dome, rib, scale, split line, wrap, boundary boss; ``replay_feature``):
  a panel of its Parameters, previewed live by running the operation again with the edited values, committed
  as one ``CAD.BATCH`` of ``CAD.FEATURE.SET`` steps (one undo step);
* a feature whose tool registered an editor (A2-07, ``register_editor``; the contract is
  ``Plan/artifacts/plan-021-20261111/3A/RE-EDIT-CONTRACT.md``): the creating tool's own FoamCAD form, filled
  with the stored values (the primitives register here);
* a native feature with a stock task panel (PartDesign features, Part extrude / revolve / loft / sweep /
  fillet / chamfer / thickness, sketches): its stock panel.
"""

from __future__ import annotations

import json
import dataclasses
from dataclasses import dataclass

import FoamApp
import FoamGui

try:
    from . import temp_display
    from .statusbar import user_error
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import temp_display  # type: ignore[no-redef]
    from statusbar import user_error  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: Parameter property type -> options panel field kind.
FIELD_KINDS = {"App::PropertyDistance": "length", "App::PropertyAngle": "angle", "App::PropertyBool": "bool",
               "App::PropertyInteger": "int", "App::PropertyFloat": "number", "App::PropertyString": "text"}
#: Native types whose stock view provider opens a task panel on double-click.
NATIVE_EDITABLE = ("Part::Extrusion", "Part::Revolution", "Part::Loft", "Part::Sweep", "Part::Fillet",
                   "Part::Chamfer", "Part::Thickness", "Part::Offset", "Part::Mirroring", "Part::Box",
                   "Part::Cylinder", "Part::Sphere", "Part::Cone", "Part::Torus", "Part::Helix")


@dataclass(frozen=True)
class Editor:
    """A2-07: one tool's re-edit registration (contract: 3A/RE-EDIT-CONTRACT.md).

    ``operation``: the facade operation id the feature was made with. ``params``: the stored parameter names
    (facade names) the panel shows, in panel order. ``picks``: the subset of ``params`` that are references and
    open as re-pickable pick boxes. ``panel(obj, stored)``: opens the tool's own form on ``obj`` with ``stored``
    ({param: value}) as the field defaults and returns its dock (None when it could not open). ``matches(obj)``:
    for objects that carry no creating record (native types); without it the entry matches the record's
    operation id."""

    operation: str
    params: tuple
    picks: tuple = ()
    panel: object = None
    matches: object = None


_EDITORS: list = []


def register_editor(operation, params, picks=(), panel=None, matches=None) -> Editor:
    """Register a tool's re-edit form; a later registration of the same operation and matcher replaces it."""
    params, picks = tuple(params), tuple(picks)
    if not callable(panel):
        raise ValueError(tr("register_editor(%s): panel must be the function that opens the form") % operation)
    unknown = [name for name in picks if name not in params]
    if unknown:
        raise ValueError(tr("register_editor(%s): picks %s are not stored parameters") % (operation, unknown))
    entry = Editor(str(operation), params, picks, panel, matches)
    _EDITORS[:] = [e for e in _EDITORS if (e.operation, e.matches) != (entry.operation, entry.matches)]
    _EDITORS.append(entry)
    return entry


def creating_record(obj):
    """(operation id, params) ``obj`` was made with, when it stores them (``Operation`` + ``Params`` JSON)."""
    operation = getattr(obj, "Operation", None)
    if not isinstance(operation, str) or not operation:
        return None
    try:
        params = json.loads(getattr(obj, "Params", "") or "{}").get("params", {})
    except (TypeError, ValueError, AttributeError):
        params = {}
    return operation, dict(params) if isinstance(params, dict) else {}


def registered_editor(obj):
    """The Editor that re-opens ``obj``, or None. The editor of its creating record wins; otherwise the latest
    registration whose ``matches`` takes it (BUG-2418: joints, drawing and BIM items carry no record)."""
    record = creating_record(obj)
    if record is not None:
        for entry in reversed(_EDITORS):
            if entry.matches is None and record[0] == entry.operation:
                return entry
    for entry in reversed(_EDITORS):
        if entry.matches is not None:
            try:
                if entry.matches(obj):
                    return entry
            except Exception:  # noqa: BLE001 - a broken matcher must not hide the other editors
                continue
    return None


def opens_on_double_click(obj) -> bool:
    """A2-07: a double-click on ``obj`` opens its registered editor (``open_feature_edit``): the one of its
    creating record, else one whose ``matches`` takes it (BUG-2418). Objects with neither keep their stock
    double-click, and a ReplayFeature keeps its own view provider's. The stock tree and 3D view are watched by
    ``commands_surface.install_result_doubleclick``."""
    return not is_replay(obj) and registered_editor(obj) is not None


def stored_values(obj, entry) -> dict:
    """The stored values of ``entry.params`` on ``obj`` (from its creating record); the panel fills the rest."""
    record = creating_record(obj)
    params = record[1] if record is not None else {}
    return {name: params[name] for name in entry.params if name in params}


def is_replay(obj) -> bool:
    return type(getattr(obj, "Proxy", None)).__name__ == "ReplayFeature"


def _is_thicken(obj) -> bool:
    try:
        from .commands_surface import thicken_tool_of  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat path
        from commands_surface import thicken_tool_of  # type: ignore
    return thicken_tool_of(obj)[0] is not None


def _is_native(obj) -> bool:
    type_id = getattr(obj, "TypeId", "")
    return ((type_id.startswith("PartDesign::") and type_id not in ("PartDesign::Body",))
            or type_id.startswith("Sketcher::") or type_id in NATIVE_EDITABLE)


def editor_of(obj) -> str | None:
    """'thicken', 'registered', 'parameters', 'native' or None: which panel re-opens on ``obj``."""
    if obj is None:
        return None
    if _is_thicken(obj):
        return "thicken"
    if registered_editor(obj) is not None:
        return "registered"
    if is_replay(obj):
        return "parameters"
    if _is_native(obj) and getattr(obj, "ViewObject", None) is not None:
        return "native"
    return None


def parameter_rows(obj) -> list:
    """[(parameter key, property name, field kind)] of a parametric B1 feature, in stored order."""
    try:
        props = json.loads(obj.Params or "{}").get("properties", {})
    except ValueError:
        return []
    rows = []
    for key, prop in props.items():
        if prop in obj.PropertiesList:
            kind = FIELD_KINDS.get(obj.getTypeIdOfProperty(prop))
            if kind is not None:
                rows.append((key, prop, kind))
    return rows


def _current(obj, prop, kind):
    value = getattr(obj, prop)
    return float(value.Value) if kind in ("length", "angle") else value


def fields_for(obj):
    from .options_host import OptionField  # noqa: PLC0415

    fields = []
    for key, prop, kind in parameter_rows(obj):
        extra = {"minimum": -1.0e6, "maximum": 1.0e6} if kind in ("length", "number") else {}
        if kind == "angle":
            extra = {"minimum": -3600.0, "maximum": 3600.0}
        if kind == "int":
            extra = {"minimum": -1000000, "maximum": 1000000}
        fields.append(OptionField(prop, prop, kind, _current(obj, prop, kind),
                                  help=tr("%s parameter %s") % (obj.Operation, key), **extra))
    return tuple(fields)


def _as_param(kind, value):
    from foamcad.facade import Quantity  # noqa: PLC0415

    if kind in ("length", "angle") and not hasattr(value, "unit"):
        return Quantity(float(value), "mm" if kind == "length" else "deg")
    return value


def _same(kind, now, value) -> bool:
    if kind == "length":
        from foamcad.cad.units import to_mm  # noqa: PLC0415

        return abs(to_mm(_as_param(kind, value)) - now) <= 1e-9
    if kind == "angle":
        from foamcad.cad.units import to_deg  # noqa: PLC0415

        return abs(to_deg(_as_param(kind, value)) - now) <= 1e-9
    if kind == "number":
        return abs(float(value) - float(now)) <= 1e-12
    return value == now


def changes(obj, values) -> list:
    """[(property, value)] of the panel values that differ from the feature's."""
    out = []
    for _key, prop, kind in parameter_rows(obj):
        if prop in values and not _same(kind, _current(obj, prop, kind), values[prop]):
            out.append((prop, _as_param(kind, values[prop])))
    return out


def edited_params(obj, values) -> dict:
    """The operation's parameters with the panel values in place (what the preview runs)."""
    from foamcad.cad.replay_feature import ReplayFeature  # noqa: PLC0415

    params = ReplayFeature.params_of(obj)
    for key, prop, kind in parameter_rows(obj):
        if prop in values:
            params[key] = _as_param(kind, values[prop])
    params.pop("name", None)
    return params


def set_shown(obj, visible, temporary=None):  # pragma: no cover - GUI
    """Show or hide ``obj`` in the view (an edit form hides the committed result while its preview stands in).
    ``temporary``: for the time of the form only, a file gets what it was before (F-20-3); a hide is by default."""
    try:
        if obj.ViewObject is not None:
            temp_display.show("feature_edit", obj.ViewObject, visible, not visible if temporary is None else temporary)
    except Exception:  # noqa: BLE001 - the object may be gone
        pass


_show = set_shown  # the earlier private name; lanes that called it keep working until they switch


def edit_fields(fields) -> tuple:
    """BUG-3223: a re-edit panel's fields recall and remember nothing. Every re-edit opens under the one tool id
    "FeatureEdit", so a value typed in one feature's re-edit was recalled into the next feature's panel wherever its
    stored value equalled the one replaced, and committed with it. The panel opens on what the edited feature stores
    (the same rule as Thicken's re-edit, BUG-3182 r2)."""
    return tuple(dataclasses.replace(field, remember=False) for field in fields)


def open_parameter_edit(obj):  # pragma: no cover - GUI
    """The Parameters panel on a parametric B1 feature."""
    try:
        from .commands import invoke, preview  # noqa: PLC0415
        from .options_host import show_options  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat path
        from commands import invoke, preview  # type: ignore
        from options_host import show_options  # type: ignore
    fields = fields_for(obj)
    if not fields:
        user_error(tr("[FoamCAD] %s has no editable parameters\n") % obj.Label)
        return None
    holder = [None]

    def apply(values):
        steps = [{"id": "set%d" % i, "operation": "CAD.FEATURE.SET",
                  "params": {"object": obj.Name, "property": prop, "value": value}}
                 for i, (prop, value) in enumerate(changes(obj, dict(values)))]
        if not steps:
            from PySide6 import QtCore  # noqa: PLC0415

            if holder[0] is not None:
                QtCore.QTimer.singleShot(0, holder[0]._foamcad_close)
            return None
        return invoke("CAD.BATCH", steps=steps)

    def show(values):
        return preview(obj.Operation, **edited_params(obj, dict(values)))

    _show(obj, False)  # the preview stands in for the committed feature while editing
    dock = show_options("FeatureEdit", tr("Edit {Label}").format(Label=obj.Label), edit_fields(fields), apply,
                        preview=show, instructions=tr("Change the parameters %s was made with; the preview reruns %s, Done "
                                     "commits the edit as one undo step") % (obj.Label, obj.Operation),
                        prompt=tr("Change the values, then Done."))
    if dock is None:
        _show(obj, True)
        return None
    holder[0] = dock
    dock.destroyed.connect(lambda *_a: _show(obj, True))
    # closing the card hides it at once; its deletion (destroyed) waits for the outer event loop
    dock.visibilityChanged.connect(lambda visible: None if visible else _show(obj, True))
    return dock


def open_feature_edit(obj):  # pragma: no cover - GUI
    """Open the panel that edits ``obj``; None when it has none."""
    kind = editor_of(obj)
    if kind == "thicken":
        try:
            from .commands_surface import open_thicken_edit  # noqa: PLC0415
        except ImportError:  # pragma: no cover
            from commands_surface import open_thicken_edit  # type: ignore
        return open_thicken_edit(obj)
    if kind == "registered":
        entry = registered_editor(obj)
        return entry.panel(obj, stored_values(obj, entry))
    if kind == "parameters":
        return open_parameter_edit(obj)
    if kind == "native":
        gui = FoamGui.getDocument(obj.Document.Name)
        if gui is not None and gui.getInEdit() is not None:
            gui.resetEdit()
        return obj.ViewObject.doubleClicked() or None
    return None


# ------------------------------------------------------------------ primitives (A2-07 / A2-22)

#: Part primitive type -> CAD.PRIMITIVE.CREATE kind.
PRIMITIVE_TYPES = {"Part::Box": "box", "Part::Cylinder": "cylinder", "Part::Sphere": "sphere",
                   "Part::Cone": "cone", "Part::Torus": "torus"}
#: CAD.PRIMITIVE.CREATE size parameter -> the primitive's property.
PRIMITIVE_PROPERTIES = {"length": "Length", "width": "Width", "height": "Height", "radius": "Radius",
                        "radius1": "Radius1", "radius2": "Radius2", "angle": "Angle"}
_PRIMITIVE_LABELS = {"length": "Length", "width": "Width", "height": "Height", "radius": "Radius",
                     "radius1": "Radius 1", "radius2": "Radius 2", "angle": "Sweep angle"}


def primitive_stored(obj) -> dict:
    """{size parameter: value in mm / deg} of a Part primitive, read from its properties."""
    props = set(getattr(obj, "PropertiesList", ()) or ())
    out = {}
    for param, prop in PRIMITIVE_PROPERTIES.items():
        if prop in props:
            value = getattr(obj, prop)
            out[param] = float(getattr(value, "Value", value))
    return out


def primitive_changes(stored, values) -> list:
    """[(property, Quantity)] of the edited sizes that differ from the stored ones."""
    out = []
    for param, now in stored.items():
        if param not in values:
            continue
        kind = "angle" if param == "angle" else "length"
        if not _same(kind, now, values[param]):
            out.append((PRIMITIVE_PROPERTIES[param], _as_param(kind, values[param])))
    return out


def primitive_preview_params(sizes) -> dict:
    """The CAD.PRIMITIVE.CREATE parameters of the re-edit preview: the sizes as Quantities and the origin as three
    length Quantities (P24-W4FQ-001: bare floats were refused, the failed preview then blocked Enter and Done)."""
    params = {k: _as_param("angle" if k == "angle" else "length", v) for k, v in sizes.items()}
    params["position"] = [_as_param("length", 0.0)] * 3
    return params


def batch_set(obj, changed):
    """The one CAD.BATCH of CAD.FEATURE.SET steps that commits an edit as one undo step (None: nothing)."""
    try:
        from .commands import invoke  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat path
        from commands import invoke  # type: ignore
    steps = [{"id": "set%d" % i, "operation": "CAD.FEATURE.SET",
              "params": {"object": obj.Name, "property": prop, "value": value}}
             for i, (prop, value) in enumerate(changed)]
    if not steps:
        return None
    return invoke("CAD.BATCH", steps=steps)


def open_primitive_edit(obj, stored=None):  # pragma: no cover - GUI
    """The Box / Cylinder / Sphere / Cone / Torus form on an existing primitive (A2-07)."""
    try:
        from .commands import preview  # noqa: PLC0415
        from .options_host import OptionField, show_options  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat path
        from commands import preview  # type: ignore
        from options_host import OptionField, show_options  # type: ignore
    kind = PRIMITIVE_TYPES[obj.TypeId]
    current = primitive_stored(obj)
    current.update({k: v for k, v in (stored or {}).items() if k in current})
    fields = tuple(
        OptionField(param, _PRIMITIVE_LABELS[param], "angle" if param == "angle" else "length", value,
                    minimum=0.0 if param == "radius2" else 0.0001, maximum=360.0 if param == "angle" else 1.0e6)
        for param, value in current.items())

    def apply(values):
        return batch_set(obj, primitive_changes(primitive_stored(obj), dict(values)))

    def show(values):
        sizes = {k: v for k, v in dict(values).items() if k in current}
        return preview("CAD.PRIMITIVE.CREATE", kind=kind, reference=obj.Name, **primitive_preview_params(sizes))

    _show(obj, False)  # the preview stands in for the primitive while editing
    dock = show_options("FeatureEdit", tr("Edit {Label}").format(Label=obj.Label), edit_fields(fields), apply,
                        preview=show, instructions=tr("The %s form on %s: Done commits the new sizes as one undo step, Esc "
                                     "keeps the old ones") % (tr(PRIMITIVE_TYPES[obj.TypeId]), obj.Label),
                        prompt=tr("Type the new sizes, then Done."))
    if dock is None:
        _show(obj, True)
        return None
    dock.destroyed.connect(lambda *_a: _show(obj, True))
    dock.visibilityChanged.connect(lambda visible: None if visible else _show(obj, True))
    return dock


register_editor("CAD.PRIMITIVE.CREATE", tuple(PRIMITIVE_PROPERTIES), (), open_primitive_edit,
                matches=lambda obj: getattr(obj, "TypeId", "") in PRIMITIVE_TYPES)


# ------------------------------------------------------------------ recorded results (A2-07, 1CD record)

#: Operations whose loose results carry a creating record (1CD, ``replay_feature.RECORDED_OPERATIONS``) and
#: re-open here: (stored parameters in panel order, the ones that are references).
RECORDED_EDITORS = {
    "CAD.HOLE": (("face", "position", "positions", "hole_type", "diameter", "depth", "end_condition", "up_to",
                  "end_offset", "tip_angle", "cbore_diameter", "cbore_depth", "csink_diameter", "csink_angle",
                  "thread", "standard", "size", "fit", "slot_length", "slot_angle", "start_offset"), ("face", "up_to")),
    "CAD.POCKET": (("profile", "depth", "end_condition", "depth2", "reversed", "symmetric", "taper", "taper2",
                    "up_to_face", "up_to_vertex", "up_to_body", "up_to_offset", "start_offset", "thin",
                    "thin_thickness", "thin_side"), ("profile", "up_to_face", "up_to_vertex", "up_to_body")),
    "CAD.PAD": (("profile", "length", "end_condition", "length2", "reversed", "symmetric", "taper", "taper2",
                 "up_to_face", "up_to_vertex", "up_to_body", "up_to_offset", "start_offset", "thin",
                 "thin_thickness", "thin_side"), ("profile", "up_to_face", "up_to_vertex", "up_to_body")),
    "CAD.PATTERN.LINEAR": (("count", "spacing", "axis", "up_to", "count2", "spacing2", "axis2", "skip"), ("up_to",)),
    "CAD.PATTERN.CIRCULAR": (("count", "angle", "axis", "centre", "up_to", "skip"), ("up_to",)),
    "CAD.SHELL": (("thickness", "inward", "faces"), ()),
}


def decode_stored(value):
    """A record value as the facade takes it: ``{"__quantity__": [v, unit]}`` becomes a Quantity."""
    if isinstance(value, dict) and set(value) == {"__quantity__"}:
        from foamcad.facade import Quantity  # noqa: PLC0415

        number, unit = value["__quantity__"]
        return Quantity(float(number), str(unit))
    if isinstance(value, dict):  # BUG-4218: CAD.HOLE from_edges / series rows hold Quantities too
        return {key: decode_stored(item) for key, item in value.items()}
    if isinstance(value, list):
        return [decode_stored(item) for item in value]
    return value


def record_field_kind(value, is_pick=False):
    """The options-panel kind for a stored value; None keeps it as stored without a field (lists of numbers)."""
    if is_pick:
        return "pick"
    if hasattr(value, "unit"):
        # BUG-2437: only a real length / angle gets the units combo; a count or ratio is a plain number
        from foamcad.cad import units  # noqa: PLC0415

        unit = str(value.unit).strip()
        if unit in units._ANGLE_TO_DEG or unit.lower() in units._ANGLE_TO_DEG:
            return "angle"
        if unit in units._LENGTH_TO_MM or unit.lower() in units._LENGTH_TO_MM:
            return "length"
        return "number"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "text"
    return None


def edited_quantity(value, stored):
    """BUG-2437: a re-edit form value for a stored Quantity. A length / angle field gives a Quantity in the unit
    picked in its combo, which goes on as it is; a plain number (a count, a ratio) takes the stored unit."""
    if hasattr(value, "unit"):
        return value
    return type(stored)(float(value), str(stored.unit))


def shown_ref(value, base):
    """A stored pick as the pick box shows it: a bare "FaceN" (CAD.HOLE `face`) gets its object, `base`."""
    text = str(value)
    if base and "." not in text and text.startswith(("Face", "Edge", "Vertex")):
        return "%s.%s" % (base, text)
    return text


def stored_ref(text, given, base):
    """The pick box text back as the facade received it: bare again when it was bare and stays on `base`."""
    text = str(text or "").strip()
    if base and "." not in str(given) and text.startswith(base + "."):
        return text[len(base) + 1:]
    return text


#: Operations whose body-less request builds a PartDesign Body since BUG-3023: a re-run of a recorded (loose Part)
#: result passes ``body=False`` so it stays what it was.
LOOSE_BY_BODY_FALSE = ("CAD.PAD", "CAD.POCKET", "CAD.HOLE")


def rerun_request(obj, operation, stored, values):
    """(operation, params) re-running ``obj``'s creating operation with the edited values. A result something is
    built on (a Fillet on a Hole) is re-run too: `rerun_steps` hands its users over to the new result (BUG-4215)."""
    params = dict(stored)
    params.update(values)
    params.setdefault("name", getattr(obj, "Label", "") or obj.Name)
    if operation in LOOSE_BY_BODY_FALSE:
        params.setdefault("body", False)  # a recorded result is a loose Part one; no body= is a Body now (BUG-3023)
    return operation, params


def rerun_steps(obj, operation, params):
    """The one CAD.BATCH of a re-edit: delete the old result, then run the operation again (one undo step).

    BUG-4215: a result something is built on (HoleL under two Fillets) was refused. It is now run again first,
    the old one hands its users over to the new result as it is deleted, and the new result takes the old label.
    """
    from foamcad.cad.assembly_operations import _is_container  # noqa: PLC0415 - a folder only files it

    if not [user for user in getattr(obj, "InList", ()) or () if not _is_container(user)]:
        return [{"id": "s1", "operation": "CAD.DELETE", "params": {"objects": [obj.Name]}},
                {"id": "s2", "operation": operation, "params": params}]
    from foamcad.agent.codec import OutputRef  # noqa: PLC0415 - the facade's step reference

    new = OutputRef("s1", -1)  # the operation's result is the last object it creates
    return [{"id": "s1", "operation": operation, "params": params},
            {"id": "s2", "operation": "CAD.DELETE", "params": {"objects": [obj.Name], "replace_with": new}},
            {"id": "s3", "operation": "CAD.OBJECT.RENAME", "params": {"object": new, "label": obj.Label}}]


def hole_record_on_seat(obj, record):
    """BUG-4215: a CAD.HOLE record with ``face`` and its centres taken from where the hole stands now.

    The recompute re-finds a renumbered or moved seat face (`HoleToolFeature.seats`); the record keeps the name
    and centres given at creation. W1f HoleL's "Face10" of HoleR had become another face, so the re-edit form
    showed HoleR.Face10 and the BUG-4216 centre check refused every Done ("21.48 mm off the selected face").
    A centre seated on another face than the first keeps its stored value."""
    tool = getattr(obj, "Tool", None)
    base = getattr(tool, "HoleBase", None)
    if base is None or getattr(base, "Name", None) != record.get("base") or record.get("from_edges"):
        return record
    from foamcad.cad.hole import HoleToolFeature  # noqa: PLC0415

    seats = HoleToolFeature.seats(tool)
    if not seats or seats[0] is None:
        return record
    face = seats[0][0]
    record = dict(record, face=face)
    key = "positions" if record.get("positions") else "position" if record.get("position") else ""
    if not key:
        return record
    given = list(record[key]) if key == "positions" else [record[key]]
    for index, here in enumerate(seats[:len(given)]):
        if here is not None and here[0] == face:
            given[index] = [{"__quantity__": [float(c), "mm"]} for c in (here[1].x, here[1].y, here[1].z)]
    record[key] = given if key == "positions" else given[0]
    return record


#: BUG-4818: a stored Pad / Pocket direction the create form's list has no entry for (a vector).
AS_MADE = "As made"


def with_stored(fields, stored) -> tuple:
    """BUG-4818: the create form's ``fields`` opened on the ``stored`` values; there is no Name (the label stays)."""
    out = []
    for field in fields:
        if field.name == "name":
            continue
        if field.name in stored:
            value = stored[field.name]
            choices = field.choices
            if field.kind == "choice" and value not in choices:
                choices = tuple(choices) + (value,)
            field = dataclasses.replace(field, default=value, choices=choices)
        out.append(field)
    return tuple(out)


def _numbers(record, *names) -> dict:
    """The stored sizes among ``names`` in mm / deg, as the form's fields start."""
    return {name: float(record[name]) for name in names if record.get(name) is not None}


def prism_values(kind, record) -> dict:
    """BUG-4818: a decoded CAD.PAD / CAD.POCKET record (``kind`` "pad" / "pocket") as the create form's values."""
    from . import solid_options as so  # noqa: PLC0415

    out = _numbers(record, so._size_key(kind), so._second_key(kind), "start_offset", "taper", "taper2",
                   "up_to_offset", "thin_thickness")
    token = str(record.get("end_condition") or "dimension").strip().lower().replace(" ", "_").replace("-", "_")
    token = {"up_to_next": "up_to_first", "mid_plane": "symmetric"}.get(token, token)
    ends = {end.lower().replace(" ", "_"): end for end in so.END_CONDITIONS}
    out["end_condition"] = ends.get(token, "Dimension")
    for end, (key, _noun, _prefix) in so._PICKED_LIMITS.items():
        if record.get(key):
            out["end_condition"], out["up_to"] = end, str(record[key])
    if record.get(so._second_key(kind)) is not None:
        out["end_condition"] = "Two Sides"
    # the plain Part pocket cuts into the part with reversed=True, its default; the form's box means the other way
    out["reversed"] = bool(record.get("reversed")) if kind == "pad" else not record.get("reversed", True)
    out["symmetric"], out["thin"] = bool(record.get("symmetric")), bool(record.get("thin"))
    if record.get("thin_side"):
        out["thin_side"] = str(record["thin_side"]).capitalize()
    direction = record.get("direction")
    if isinstance(direction, str) and "." in direction:
        out["direction"], out["direction_ref"] = so.REFERENCE, direction
    elif direction is not None:
        named = str(direction).upper()
        out["direction"] = named if named in so.DIRECTIONS else AS_MADE
    if kind == "pad":
        out["merge"] = record.get("merge") is not False
    elif record.get("scope"):
        every = record["scope"] == "all"
        out["scope"] = so.SCOPES[1] if every else so.SCOPES[2]
        out["scope_bodies"] = () if every else tuple(record["scope"])
    return out


def prism_request(kind, record, values) -> dict:
    """BUG-4818: the re-edited Pad / Pocket form as CAD.PAD / CAD.POCKET parameters. A result whose options the
    plain Part feature can hold stays one (``body=False``); any other option builds in a Body, as the tool does."""
    from . import solid_options as so  # noqa: PLC0415

    params = so.build_params(kind, values)
    if params.get("direction") == AS_MADE:
        params["direction"] = record["direction"]
    if kind == "pad":
        params["body"] = False  # CAD.PAD goes to a Body by itself for an option that needs one
    elif set(params) <= {"body", "end_condition", "depth", "reversed"} and params["end_condition"] == "dimension":
        params.update(body=False, reversed=not values.get("reversed"))
    for key in ("profile", "base", "profile_faces"):
        if record.get(key):
            params[key] = record[key]
    return params


def hole_values(record) -> dict:
    """BUG-4818: a decoded CAD.HOLE record (with ``face``) as the create form's values. It is a Part hole, so
    "In PartDesign Body" opens off; a standard size or a screw cut still builds in a Body, as the tool does."""
    from foamcad.cad.hole import default_end_condition  # noqa: PLC0415

    from .commands import Hole  # noqa: PLC0415

    token = str(record.get("hole_type") or ("tapped" if record.get("threaded") else "simple")).lower()
    out = {"tip_angle": 0.0, "body": False, "cut_type": "By type", "modelled_thread": False,
           "face": shown_ref(record["face"], str(record.get("base") or "")), "up_to": str(record.get("up_to") or ""),
           "hole_type": {t.lower().replace(" ", "_"): t for t in Hole.TYPES}[token],
           "end_condition": {e.lower().replace(" ", "_"): e for e in Hole.ENDS}[default_end_condition(record)]}
    out.update(_numbers(record, "diameter", "depth", "tip_angle", "cbore_diameter", "cbore_depth", "csink_diameter",
                        "csink_angle", "slot_length", "slot_angle", "end_offset", "start_offset"))
    if token in ("tapped", "pipe_tap"):
        out["pipe_thread" if token == "pipe_tap" else "thread"] = str(record.get("thread") or "")
    out["series"] = "; ".join("%r" % float(stage["diameter"]) + (
        ":%r" % float(stage["depth"]) if stage.get("depth") is not None else "") for stage in record.get("series") or ())
    centres = [tuple(float(c) for c in point)
               for point in record.get("positions") or ([record["position"]] if record.get("position") else [])]
    out["centre"] = "Picked point" if centres else "Face centre"
    if centres:
        out["position"] = centres[0]
        out["more_points"] = "; ".join("%r,%r,%r" % point for point in centres[1:])
    if record.get("from_edges"):
        out["centre"] = "From edges"
        for index, row in enumerate(record["from_edges"], 1):
            out["edge%d" % index], out["edge%d_distance" % index] = str(row["edge"]), float(row["distance"])
    return out


def shell_values(record) -> dict:
    """BUG-4818: a decoded CAD.SHELL record as the create form's values."""
    base, faces = str(record.get("base") or ""), list(record.get("faces") or ())
    return {"thickness": float(record["thickness"]),
            "direction": "Inward" if record.get("inward", True) else "Outward",
            "openings": "Selected faces" if faces else "None (closed skin)",
            "open_faces": tuple("%s.Face%d" % (base, int(f)) for f in faces),
            "face_thickness": "; ".join("%d:%r" % (int(row["face"]), float(row["thickness"]))
                                        for row in record.get("face_thickness") or ())}


def open_create_form(obj, operation, record):  # pragma: no cover - GUI
    """BUG-4818: re-open a recorded Hole, Pad, Pocket or Shell in its create form, every option of it, on the stored
    values. None for another operation, or a record that form cannot show (a hole placed without a face)."""
    base = obj.Document.getObject(str(record.get("base") or ""))
    name = {"name": record["name"]} if record.get("name") else {}
    if operation in ("CAD.PAD", "CAD.POCKET"):
        from . import solid_options as so  # noqa: PLC0415

        kind = "pad" if operation == "CAD.PAD" else "pocket"
        dock = open_rerun_form(
            obj, operation, with_stored(so.fields(kind), prism_values(kind, record)),
            lambda values: rerun_request(obj, operation, name, prism_request(kind, record, dict(values))))
        so._wire(dock, kind)
        return dock
    from . import commands  # noqa: PLC0415

    if operation == "CAD.HOLE" and base is not None and record.get("face"):
        stored = hole_values(record)
        command = commands.Hole()
    elif operation == "CAD.SHELL" and base is not None:
        stored = shell_values(record)
        command = commands.Shell()
    else:
        return None

    def show(fields, params):
        return open_rerun_form(obj, operation, with_stored(fields, stored),
                               lambda values: rerun_request(obj, operation, name, params(dict(values))))

    if operation == "CAD.HOLE":
        return command.open_form(base, str(record["face"]), None, show)
    return command.open_form(base, [int(f) for f in record.get("faces") or ()], show)


def open_recorded_edit(obj, stored=None):  # pragma: no cover - GUI
    """The re-edit form of a recorded Hole / Pocket / Pad / pattern / Shell result (A2-07)."""
    try:
        from .options_host import OptionField  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat path
        from options_host import OptionField  # type: ignore
    operation, record = creating_record(obj)
    if operation == "CAD.HOLE":
        record = hole_record_on_seat(obj, record)
    names, picks = RECORDED_EDITORS[operation]
    base = str(record.get("base") or "")
    every = {key: decode_stored(value) for key, value in record.items()}
    dock = open_create_form(obj, operation, every)
    if dock is not None:
        return dock
    fields, given = [], {}
    for name in names:
        if name not in every:
            continue
        value = every[name]
        kind = record_field_kind(value, name in picks)
        if kind is None:
            continue
        given[name] = value
        default = shown_ref(value, base) if kind == "pick" else value
        if hasattr(default, "unit"):
            # a length / angle field starts in mm / deg; float() of the stored Quantity is that (BUG-2437)
            default = float(default) if kind in ("length", "angle") else float(default.value)
        extra = {"limit": 1} if kind == "pick" else {}
        if kind in ("int", "number", "length", "angle"):
            extra.update(minimum=-1.0e6, maximum=1.0e6)
        fields.append(OptionField(name, name.replace("_", " ").capitalize(), kind, default, **extra))

    def request(values):
        edited = {}
        for name, value in dict(values).items():
            if name in picks:
                edited[name] = stored_ref(value, given[name], base)
            elif hasattr(given.get(name), "unit"):
                edited[name] = edited_quantity(value, given[name])
            else:
                edited[name] = value
        return rerun_request(obj, operation, every, edited)

    return open_rerun_form(obj, operation, fields, request)


def open_rerun_form(obj, operation, fields, request):  # pragma: no cover - GUI
    """The re-edit form every recorded result shares (3A/RE-EDIT-CONTRACT.md): ``fields`` (OptionFields with
    the stored values as defaults) under tool id "FeatureEdit"; ``request(values)`` returns the edited
    (operation, params), usually through ``rerun_request``. The preview runs that request while ``obj`` is
    hidden; Done commits it as one CAD.BATCH (delete ``obj``, re-run: ``rerun_steps``), one undo step; Esc
    keeps ``obj``. Returns the dock, or None.

    BUG-4818: the hidden part ``obj`` was made from is shown while the form is open, as when the feature was first
    made (the preview covers it, still pickable), so a limit or an edge can be picked on it in the view."""
    try:
        from .commands import invoke, preview  # noqa: PLC0415
        from .options_host import show_options  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat path
        from commands import invoke, preview  # type: ignore
        from options_host import show_options  # type: ignore

    base = obj.Document.getObject(str((creating_record(obj) or ("", {}))[1].get("base") or ""))
    if base is not None and base.Visibility:
        base = None  # in view already

    def apply(values):
        op, params = request(values)
        leave()  # the view as the model stood, so one Undo brings that back, not a hidden result
        return invoke("CAD.BATCH", steps=rerun_steps(obj, op, params))

    def show(values):
        op, params = request(values)
        if dock is None or dock.isVisible():
            set_shown(obj, False)  # both put back by a refused Done
            set_shown(base, True, temporary=True)
        return preview(op, **params)

    def leave(*_args):
        set_shown(obj, True)
        set_shown(base, False, temporary=False)

    dock = None
    set_shown(obj, False)  # the preview stands in for the result while editing
    set_shown(base, True, temporary=True)
    dock = show_options("FeatureEdit", tr("Edit {Label}").format(Label=obj.Label), edit_fields(fields), apply, preview=show,
                        instructions=tr("%s on %s with its stored values: Done re-runs it in one undo step (the old "
                                     "result is replaced), Esc keeps it.") % (operation, obj.Label),
                        prompt=tr("Change the stored values; Done re-runs the feature."))
    if dock is None:
        leave()
        return None
    hidden = []

    def on_visible(visible):
        if not visible:
            hidden.append(True)
            leave()

    dock.visibilityChanged.connect(on_visible)
    dock.destroyed.connect(lambda *_a: hidden or leave())  # it comes late, when the next form may show the part
    return dock


for _operation, (_names, _picks) in RECORDED_EDITORS.items():
    register_editor(_operation, _names, _picks, open_recorded_edit)


class ReplayViewProvider:  # pragma: no cover - GUI
    """Double-click on a parametric B1 feature opens its Parameters panel."""

    def __init__(self, view_object):
        view_object.Proxy = self

    def attach(self, view_object):
        self.ViewObject = view_object
        self.Object = view_object.Object

    def doubleClicked(self, view_object):
        from PySide6 import QtCore  # noqa: PLC0415

        obj = view_object.Object
        QtCore.QTimer.singleShot(0, lambda: open_parameter_edit(obj))
        return True

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        return None


try:  # foamcad/ never imports Gui/: the solid features find this provider through the registry
    from foamcad.cad import surface_utils as _surface_utils

    _surface_utils.VIEW_PROVIDERS["CAD.SOLID_FEATURE"] = ReplayViewProvider
except Exception:  # noqa: BLE001 - headless without FoamCAD
    pass
