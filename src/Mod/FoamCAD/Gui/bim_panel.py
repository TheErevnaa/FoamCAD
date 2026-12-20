# SPDX-License-Identifier: LGPL-2.1-or-later
"""BIM creation panels (BUG-1001): the options panel of each ``CAD.BIM.*`` operation.

Each tool is a row of ``TOOLS``: the facade operation, the title, the option fields and the parameters fixed
by the button (a Column button is ``CAD.BIM.STRUCTURE`` with ``kind=column``). ``bim_params`` turns the
panel's values into the operation's parameters; it is pure, so the unit test needs no Qt. Done sends one
operation, which is one undo step and one journal entry; Esc creates nothing.

PLAN-021 A5-33 / A5-22: host wall, roof outline and member lists are pick fields (click them in the view);
point tools take their points from clicks in the view (``bim_points``; walls chain); the elements that have
geometry preview live before Done.
"""

from __future__ import annotations

from types import SimpleNamespace
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: field name -> (label, kind, default, choices, help); lengths are millimetres.
_L = "length"


def _f(name, label, kind=_L, default=0.0, choices=(), help="", minimum=-1.0e6, maximum=1.0e6, kinds=(), limit=0):
    return dict(name=name, label=label, kind=kind, default=default, choices=choices, help=help,
                minimum=minimum, maximum=maximum, kinds=kinds, limit=limit)


def _pick(name, label, help, limit=1, kinds=("Body",)):
    """A5-22: a reference picked in the view (Pick / Clear buttons), not a typed name."""
    return _f(name, label, "pick", "" if limit == 1 else (), help=help, kinds=kinds, limit=limit)


def _xyz(prefix, label, z=0.0, z_help=""):
    z_label = label + (" Z (top)" if z_help else " Z")  # D-B086-7: say where a top-hung element's Z is
    return [_f(prefix + "_x", label + " X"), _f(prefix + "_y", label + " Y"),
            _f(prefix + "_z", z_label, default=z, help=z_help)]


_LABEL = _f("label", "Label", "text", "", help="Optional name shown in the tree")
NO_LEVEL = "(none)"
#: A5-34: the level/building the element goes in (choices filled from the document), its IFC class
_LEVEL = _f("level", "Level", "choice", NO_LEVEL, ("@levels",), help="The level (storey) the element is added to")
_IFC = _f("ifc_type", "IFC class", "text", "", help="Blank files it under the default class for the element")

#: tool id -> dict(op, title, fixed, fields, points[, preview]); preview: the element has geometry to show live
TOOLS = {
    "Level": dict(op="CAD.BIM.LEVEL", title="Level", fixed={}, points=(), fields=[
        _f("elevation", "Elevation", help="Height of the level above the model origin"),
        _f("height", "Storey height", default=3000.0, minimum=1.0),
        _f("building", "Building", "choice", NO_LEVEL, ("@buildings",), help="The building the level is added to"),
        _IFC, _LABEL]),
    "Wall": dict(op="CAD.BIM.WALL", title="Wall", fixed={}, points=("start", "end"), preview=True, fields=[
        *_xyz("start", "Start"), *_xyz("end", "End"),
        _f("height", "Height", default=3000.0, minimum=1.0), _f("thickness", "Thickness", default=200.0, minimum=1.0),
        _f("align", "Align", "choice", "Center", ("Center", "Left", "Right"),
           help="Which side of the line the thickness grows to"),
        _pick("base", "Follows", "Optional: pick a sketch or wire the wall follows instead of Start/End",
              kinds=("Body", "Edge")), _LEVEL, _IFC, _LABEL]),
    "Column": dict(op="CAD.BIM.STRUCTURE", title="Column", fixed={"kind": "column"}, points=("position",),
                   preview=True, fields=[
        *_xyz("position", "Position"), _f("width", "Width", default=300.0, minimum=1.0),
        _f("depth", "Depth", default=300.0, minimum=1.0), _f("height", "Height", default=3000.0, minimum=1.0),
        _pick("base", "Profile", "Optional: pick a closed sketch or wire to extrude instead of the block",
              kinds=("Body", "Edge")), _LEVEL, _IFC, _LABEL]),
    "Beam": dict(op="CAD.BIM.STRUCTURE", title="Beam", fixed={"kind": "beam"}, points=("start", "end"),
                 preview=True, fields=[
        *_xyz("start", "Start", z=3000.0, z_help="The top of the beam; its Depth hangs below"),
        *_xyz("end", "End", z=3000.0, z_help="The top of the beam; its Depth hangs below"),
        _f("width", "Width", default=200.0, minimum=1.0), _f("depth", "Depth", default=400.0, minimum=1.0),
        _LEVEL, _IFC, _LABEL]),
    "Slab": dict(op="CAD.BIM.STRUCTURE", title="Slab", fixed={"kind": "slab"}, points=("position",),
                 preview=True, fields=[
        *_xyz("position", "Centre", z_help="The top face of the slab; its Thickness hangs below"),
        _f("width", "Width", default=4000.0, minimum=1.0),
        _f("depth", "Depth", default=4000.0, minimum=1.0), _f("thickness", "Thickness", default=200.0, minimum=1.0),
        _pick("base", "Outline", "Optional: pick a closed sketch or wire to extrude instead of the block",
              kinds=("Body", "Edge")), _LEVEL, _IFC, _LABEL]),
    "Window": dict(op="CAD.BIM.OPENING", title="Window", fixed={"kind": "window"}, points=(), preview=True, fields=[
        _pick("wall", "Wall", "Pick the straight wall that hosts it"),
        _f("offset", "Distance along wall"), _f("width", "Width", default=1200.0, minimum=1.0),
        _f("height", "Height", default=1200.0, minimum=1.0), _f("sill", "Sill height", default=900.0, minimum=0.0),
        _IFC, _LABEL]),
    "Door": dict(op="CAD.BIM.OPENING", title="Door", fixed={"kind": "door"}, points=(), preview=True, fields=[
        _pick("wall", "Wall", "Pick the straight wall that hosts it"),
        _f("offset", "Distance along wall"), _f("width", "Width", default=900.0, minimum=1.0),
        _f("height", "Height", default=2100.0, minimum=1.0), _IFC, _LABEL]),
    "Space": dict(op="CAD.BIM.SPACE", title="Space", fixed={}, points=(), fields=[
        _pick("boundaries", "Bounded by", "Pick the walls and slabs around the room", limit=0),
        _pick("base", "From", "Optional: pick the face or solid the space is made from", kinds=("Body", "Face")),
        _LEVEL, _IFC, _LABEL]),
    "Roof": dict(op="CAD.BIM.ROOF", title="Roof", fixed={}, points=(), preview=True, fields=[
        _pick("base", "Outline", "Pick the closed sketch or wire the roof covers", kinds=("Body", "Edge")),
        _f("slope", "Slope", "angle", 45.0, minimum=1.0, maximum=89.0),
        _f("run", "Run", default=1000.0, minimum=1.0), _f("thickness", "Thickness", default=200.0, minimum=1.0),
        _f("overhang", "Overhang", minimum=0.0), _LEVEL, _IFC, _LABEL]),
    "Stairs": dict(op="CAD.BIM.STAIRS", title="Stairs", fixed={}, points=("origin",), preview=True, fields=[
        *_xyz("origin", "Foot"), _f("length", "Run", default=3000.0, minimum=1.0),
        _f("width", "Width", default=1000.0, minimum=1.0), _f("height", "Rise", default=3000.0, minimum=1.0,
           help="Floor to floor: the last step is the floor above, so the top tread is one riser lower. "
                "The flight comes with its two railings"),
        _f("steps", "Steps", "int", 17, minimum=2, maximum=200), _f("yaw", "Direction", "angle", 0.0),
        _LEVEL, _IFC, _LABEL]),
    "SectionPlane": dict(op="CAD.BIM.SECTION_PLANE", title="Section Plane", fixed={}, points=("origin",), fields=[
        _f("axis", "Normal", "choice", "Y", ("X", "Y", "Z"), help="Y: front elevation, X: side, Z: plan"),
        *_xyz("origin", "Through"), _pick("objects", "Objects", "Pick the objects it cuts; none cuts all", limit=0),
        _f("size_x", "Symbol width", minimum=0.0, help="0 keeps the default size"),
        _f("size_y", "Symbol height", minimum=0.0, help="0 keeps the default size"), _IFC, _LABEL]),
    "Project": dict(op="CAD.BIM.HIERARCHY", title="Project", fixed={"kind": "project"}, points=(), fields=[
        _pick("members", "Members", "Pick the sites to put in the project", limit=0), _IFC, _LABEL]),
    "Site": dict(op="CAD.BIM.HIERARCHY", title="Site", fixed={"kind": "site"}, points=(), fields=[
        _pick("members", "Members", "Pick the buildings to put on the site", limit=0), _IFC, _LABEL]),
    "Building": dict(op="CAD.BIM.HIERARCHY", title="Building", fixed={"kind": "building"}, points=(), fields=[
        _pick("members", "Members", "Pick the levels to put in the building", limit=0), _IFC, _LABEL]),
    "Grid": dict(op="CAD.BIM.GRID", title="Grid", fixed={}, points=("origin",), fields=[
        *_xyz("origin", "Origin"), _f("x_count", "Bays along X", "int", 3, minimum=0, maximum=200),
        _f("x_spacing", "X spacing", default=6000.0, minimum=1.0),
        _f("y_count", "Bays along Y", "int", 3, minimum=0, maximum=200),
        _f("y_spacing", "Y spacing", default=6000.0, minimum=1.0), _LEVEL, _IFC, _LABEL]),
}

_LIST_KEYS = {"boundaries", "objects", "members"}
_NAME_KEYS = {"wall", "base"}
_OPTIONAL_BASE = {"Wall", "Slab", "Column", "Space"}  # A5-34: a blank base means "use the points" (or the
# boundaries), never the selection
_CHOICE_SOURCES = {"@levels": "levels", "@buildings": "buildings"}
_XYZ = ("_x", "_y", "_z")
_ELEMENT = ("Face", "Edge", "Vertex")


def ref_object(ref) -> str:
    """The object a picked reference names: ``Wall001.Face3`` and ``Building.Level.Wall001.Face3`` -> ``Wall001``."""
    parts = [part for part in str(ref).split(".") if part]
    if parts and parts[-1].startswith(_ELEMENT) and parts[-1].lstrip("FaceEdgVrtx").isdigit():
        parts.pop()
    return parts[-1] if parts else ""


def _names(value) -> list:
    """Object names from a pick tuple, or a typed comma-separated list; each once, in order."""
    items = value if isinstance(value, (tuple, list)) else str(value).replace(";", ",").split(",")
    names = []
    for item in items:
        name = ref_object(item.strip())
        if name and name not in names:
            names.append(name)
    return names


def bim_params(tool_id: str, values: dict, selection=()) -> dict:
    """The operation parameters for a panel's values. Raises ValueError for what the panel can tell alone."""
    tool = TOOLS[tool_id]
    out = dict(tool["fixed"])
    skip = set()
    for point in tool["points"]:
        out[point] = [values[point + suffix] for suffix in _XYZ]
        skip.update(point + suffix for suffix in _XYZ)
    for field in tool["fields"]:
        key = field["name"]
        if key in skip or key not in values:
            continue
        value = values[key]
        if key in _LIST_KEYS:
            names = _names(value) or list(selection)
            if names:
                out[key] = names
            continue
        if key in _NAME_KEYS:
            fallback = selection[0] if selection and tool_id not in _OPTIONAL_BASE else ""
            text = ref_object(value) or fallback
            if text:
                out[key] = text
            continue
        if key in ("label", "ifc_type"):
            if str(value).strip():
                out[key] = str(value).strip()
            continue
        if key in ("level", "building"):
            if value and value != NO_LEVEL:
                out[key] = _SHOWN_NAME.get(value, value)
            continue
        if key in ("size_x", "size_y"):
            if float(getattr(value, "value", value)) > 0:
                out[key] = value
            continue
        out[key] = int(value) if field["kind"] == "int" else value
    if tool_id in ("Window", "Door") and "wall" not in out:
        raise ValueError(tr("name the wall that hosts the %s (or select it first)") % tr(tool_id).lower())
    if tool_id == "Roof" and "base" not in out:
        raise ValueError(tr("name the closed sketch or wire the roof covers (or select it first)"))
    if tool_id == "Wall" and "base" in out:  # it follows the base; the two points are not sent
        out.pop("start")
        out.pop("end")
    elif tool_id in ("Wall",) and tuple(out["start"][:2]) == tuple(out["end"][:2]):
        raise ValueError(tr("the wall's start and end are the same point"))
    return out


def fill_choices(fields, sources, last_level=None) -> dict:
    """field name -> (choices, default) for the fields whose choices come from the document (pure): "(none)"
    first, then the names; the default is the level last used when it still exists."""
    out = {}
    for field in fields:
        choices = tuple(field["choices"])
        source = _CHOICE_SOURCES.get(choices[0]) if choices else None
        if source is None:
            continue
        names = tuple(sources.get(source, ()))
        last = next((shown for shown, name in _SHOWN_NAME.items() if name == last_level), last_level)
        default = last if source == "levels" and last in names else NO_LEVEL
        out[field["name"]] = ((NO_LEVEL,) + names, default)
    return out


#: D-B086-2: the Level / Building lists show labels; the shown text -> the object name the operation takes
_SHOWN_NAME = {}


def shown_names(pairs) -> dict:
    """(name, label) pairs -> {shown text: name} (pure): the label, or "label (name)" when two share a label."""
    labels = [label for _name, label in pairs]
    return {(label if label and labels.count(label) == 1 else "%s (%s)" % (label, name)) if label != name
            else name: name for name, label in pairs}


def _document_choices(doc):  # pragma: no cover - needs a document
    """The level and building labels of a document (BIM BuildingParts by IfcType)."""
    found = {"levels": [], "buildings": []}
    for obj in getattr(doc, "Objects", ()):
        ifc = str(getattr(obj, "IfcType", ""))
        key = {"Building Storey": "levels", "Building": "buildings"}.get(ifc)
        if key:
            found[key].append((obj.Name, str(getattr(obj, "Label", obj.Name))))
    out = {}
    _SHOWN_NAME.clear()
    for key, pairs in found.items():
        shown = shown_names(pairs)
        _SHOWN_NAME.update(shown)
        out[key] = list(shown)
    return out


_LAST = {"level": None}  # the level last created into; the next panel defaults to it


def tool_prompt(tool_id: str) -> str:
    """PLAN-034 E0: the one line a BIM tool's panel shows (what to do now); the instructions are its hover tip."""
    return {
        "Level": tr("Type the elevation and storey height, choose the building, then Enter."),
        "Project": tr("Pick the project's sites in the view or the Structure tree."),
        "Site": tr("Pick the site's buildings in the view or the Structure tree."),
        "Building": tr("Pick the building's levels in the view or the Structure tree."),
        "Wall": tr("Click the wall's start and end in the view, or type them."),
        "Column": tr("Click the column's position in the view, or type it."),
        "Beam": tr("Click the beam's start and end in the view, or type them."),
        "Slab": tr("Click the slab's centre in the view, or pick its outline."),
        "Window": tr("Pick the wall, then set the window's position and size."),
        "Door": tr("Pick the wall, then set the door's position and size."),
        "Space": tr("Pick the walls and slabs around the room, then Enter."),
        "Roof": tr("Pick the closed outline the roof covers, then Enter."),
        "Stairs": tr("Click the foot of the stairs in the view, or type it."),
        "SectionPlane": tr("Click a point the plane passes through, choose its normal, then Enter."),
        "Grid": tr("Click the grid's origin, set the bays and spacing, then Enter."),
    }.get(tool_id, tr("Set the values, then Enter."))


def show_bim_panel(tool_id: str, chain_from=None):  # pragma: no cover - requires a GUI session
    """Open the options panel of one BIM tool on the active document.

    ``chain_from``: the values of the wall (or beam) just committed by view clicks; the new panel starts at its end
    and keeps taking clicks (A5-33).
    """
    import FoamApp
    import FoamGui

    from . import bim_points
    from .commands import invoke, preview as solve_preview
    from .options_host import OptionField, _set_raw, show_options
    from .statusbar import user_error, user_message

    tool = TOOLS[tool_id]
    if FoamApp.ActiveDocument is None:
        user_error(tr("[FoamCAD] %s: open or create a document first\n") % tool["title"])
        return None
    selection = [o.Name for o in FoamGui.Selection.getSelection()]
    filled = fill_choices(tool["fields"], _document_choices(FoamApp.ActiveDocument), _LAST["level"])
    fields = tuple(OptionField(f["name"], f["label"], f["kind"], filled.get(f["name"], ((), f["default"]))[1],
                               filled.get(f["name"], (tuple(f["choices"]),))[0],
                               f["minimum"], f["maximum"], f["help"], kinds=tuple(f["kinds"]), limit=f["limit"],
                               show_labels=f["kind"] == "pick")  # D-B087-4: picks drawn by label
                   for f in tool["fields"])
    by_name = {field.name: field for field in fields}
    state = {"dock": None, "from_click": False, "button": None}

    def alive():
        dock = state["dock"]
        try:
            return dock is not None and dock.isVisible()
        except RuntimeError:  # deleted with the panel
            return False

    def set_point(name, xyz):
        for suffix, value in zip(_XYZ, xyz):
            _set_raw(by_name[name + suffix], state["dock"]._foamcad_fields[name + suffix], (float(value), "mm"))

    def z_of(name):
        value = state["dock"]._foamcad_values()[name + "_z"]
        return float(value)  # a length field reads back a Quantity in its combo unit; float() is mm (BUG-2427)

    def commit_click():
        if alive():
            state["from_click"] = True
            state["dock"]._foamcad_apply()

    def status(text):
        if alive():
            state["dock"]._foamcad_status.setText(text)

    clicks = bim_points.PointClicks(tool["points"], set_point, z_of, commit_click, status)

    def apply(values):
        from_click, state["from_click"] = state["from_click"], False
        try:
            params = bim_params(tool_id, values, selection)
            _LAST["level"] = params.get("level", _LAST["level"])
        except ValueError as exc:
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc),
                                   artifacts=())

        def done(result):   # 2D.2: on the GUI thread once its worker ends
            if result is None or not result.succeeded:
                return
            user_message(tr("[FoamCAD] %s created\n") % tool["title"])
            if from_click and bim_points.chain_values(tool["points"], values):
                from PySide6 import QtCore
                QtCore.QTimer.singleShot(0, lambda: chain(dict(values)))

        return invoke(tool["op"], then=done, **params)

    def chain(values):
        """Walls chain: the next segment starts at this one's end, in this panel or a new one."""
        if alive() and clicks.active:
            clicks.chained(values)
        else:
            show_bim_panel(tool_id, chain_from=values)

    def show(values):
        first, last = (tool["points"] + ("", ""))[:2]
        if clicks.active and last and all(float(values[first + s]) == float(values[last + s]) for s in _XYZ[:2]):
            # a chained segment starts at the last end and waits for its end click: nothing to show, nothing wrong
            return SimpleNamespace(status="PLANNED", succeeded=True, needs_review=False,
                                   message=tr("Click the end point in the view."), artifacts=())
        try:
            params = bim_params(tool_id, values, selection)
        except ValueError:  # D-B086-1: a reference not picked yet is the next step, not an error
            if tool_id not in ("Window", "Door", "Roof"):
                raise
            return SimpleNamespace(status="PLANNED", succeeded=True, needs_review=False,
                                   message=tool_prompt(tool_id), artifacts=())
        return solve_preview(tool["op"], **params)

    def header(body):
        from PySide6 import QtWidgets
        button = QtWidgets.QPushButton(tr("Click points in the view"), body)
        button.setObjectName("FoamCADBimClickPoints")
        button.setCheckable(True)
        button.setToolTip(tr("Each click in the 3D view sets the next point on its Z plane; walls chain. "
                          "Esc in the view stops."))
        button.toggled.connect(lambda on: (clicks.start() or button.setChecked(False)) if on else clicks.stop())
        state["button"] = button
        return button

    instructions = ("Creates the element as one undo step. Pick references in the view"
                    + ("; click its points in the view (walls chain from the last end)" if tool["points"] else "")
                    + ". Enter creates; Esc cancels and creates nothing.")
    dock = show_options("Bim" + tool_id, tool["title"], fields, apply,
                        preview=show if tool.get("preview") else None,
                        header=header if tool["points"] else None, instructions=instructions,
                        prompt=tool_prompt(tool_id))
    state["dock"] = dock
    if dock is None:
        return None
    dock.destroyed.connect(lambda *_a: clicks.stop())
    if chain_from:
        first = tool["points"][0]
        set_point(first, [chain_from[tool["points"][-1] + s] for s in _XYZ])
    if state["button"] is not None and (chain_from or bim_points.clicks_by_default(tool_id)):
        state["button"].setChecked(True)
        if chain_from and clicks.active:
            clicks.filled = {tool["points"][0]}
            clicks.prompt()
    return dock


def element_edit_steps(name, sets, was, now):
    """The CAD.BATCH steps of one BIM element edit (pure, PLAN-021 A5-35): a CAD.FEATURE.SET per changed size
    (``sets``: [(property, value)]) and, when its level, IFC class or base changed (``was``/``now``: dicts of
    ``level`` (NO_LEVEL: none), ``ifc_type``, ``base``), one CAD.BIM.ELEMENT.SET. [] when nothing changed."""
    steps = [{"id": "set%d" % i, "operation": "CAD.FEATURE.SET",
              "params": {"object": name, "property": prop, "value": value}} for i, (prop, value) in enumerate(sets)]
    params = {}
    if now.get("level") != was.get("level"):
        if now.get("level") in (None, NO_LEVEL):
            params["no_level"] = True
        else:
            params["level"] = now["level"]
    if now.get("ifc_type") and now.get("ifc_type") != was.get("ifc_type"):
        params["ifc_type"] = now["ifc_type"]
    if now.get("base") and now.get("base") != was.get("base"):
        params["base"] = now["base"]
    if params:
        steps.append({"id": "element", "operation": "CAD.BIM.ELEMENT.SET", "params": {"element": name, **params}})
    return steps


#: D-B086-5: an element's stored size properties under the names its creating tool gives them (structure_plan:
#: a column/footing/slab is Length x Width in plan, a beam's Height is its depth, a wall's Width its thickness)
_EDIT_LABELS = {
    "Column": {"Length": "Width", "Width": "Depth"},
    "Footing": {"Length": "Width", "Width": "Depth"},
    "Slab": {"Length": "Width", "Width": "Depth", "Height": "Thickness"},
    "Beam": {"Height": "Depth"},
    "Wall": {"Width": "Thickness"},
}


def edit_label(ifc_type: str, prop: str) -> str:
    """The edit form's label of ``prop`` for an element of ``ifc_type`` (pure): the creating tool's word."""
    return _EDIT_LABELS.get(str(ifc_type), {}).get(prop, prop)


def _bim_element(obj):  # pragma: no cover - GUI
    """A BIM element: it has an IFC class (its level and class are always editable)."""
    return "IfcType" in (getattr(obj, "PropertiesList", ()) or ())


def _element_now(obj):  # pragma: no cover - GUI
    """The element's level (NO_LEVEL: none), IFC class and base name."""
    level = next((p.Name for p in getattr(obj, "InList", ()) or ()
                  if str(getattr(p, "IfcType", "")) == "Building Storey" and obj in (getattr(p, "Group", ()) or ())),
                 NO_LEVEL)
    base = getattr(obj, "Base", None)
    return {"level": level, "ifc_type": str(obj.IfcType), "base": getattr(base, "Name", "") if base else ""}


def open_element_edit(obj, _stored=None):  # pragma: no cover - GUI
    """A BIM element's edit form: its sizes (BIM_EDIT, where it has them), Level, IFC class and Base. Done commits
    every change as one CAD.BATCH (one undo step), Esc keeps them."""
    from . import feature_edit as FE  # noqa: PLC0415
    from .commands import invoke  # noqa: PLC0415
    from .drawing_panels import BIM_EDIT, editable_properties  # noqa: PLC0415
    from .options_host import OptionField, show_options  # noqa: PLC0415

    rows = editable_properties({n: obj.getTypeIdOfProperty(n) for n in obj.PropertiesList}, BIM_EDIT)

    def current(name, kind):
        value = getattr(obj, name)
        return float(value) if kind in ("length", "angle", "number") else value

    was = _element_now(obj)
    levels = tuple(n for n in _document_choices(obj.Document)["levels"] if _SHOWN_NAME.get(n) != obj.Name)
    shown_level = next((n for n in levels if _SHOWN_NAME.get(n) == was["level"]), was["level"])
    classes = tuple(obj.getEnumerationsOfProperty("IfcType") or ()) or (was["ifc_type"],)
    fields = [OptionField(name, tr(edit_label(was["ifc_type"], name)), kind, current(name, kind),
                          **({"minimum": -1.0e6, "maximum": 1.0e6} if kind != "bool" else {})) for name, kind in rows]
    fields.append(OptionField("level", "Level", "choice", shown_level, (NO_LEVEL,) + levels,
                              help="The level (storey) the element belongs to", remember=False))
    fields.append(OptionField("ifc_type", "IFC class", "choice", was["ifc_type"], classes,
                              help="The IFC class the element exports as", remember=False))
    if "Base" in obj.PropertiesList:
        fields.append(OptionField("base", "Base", "pick", was["base"], kinds=("Body",), limit=1, show_labels=True,
                                  help="Pick the sketch, wire or face the element is built on"))

    def apply(values):
        sets = [(name, FE._as_param(kind, values[name])) for name, kind in rows
                if name in values and not FE._same(kind, current(name, kind), values[name])]
        now = {k: values.get(k, was[k]) for k in was}
        now["level"] = _SHOWN_NAME.get(now["level"], now["level"])  # D-B086-2: the list shows labels
        now["base"] = str(now["base"] or "").split(".")[0]  # a whole-body pick names its object
        steps = element_edit_steps(obj.Name, sets, was, now)
        if not steps:
            return None
        return invoke("CAD.BATCH", steps=steps)

    from .feature_edit import edit_fields  # noqa: PLC0415 - BUG-3223: a re-edit recalls no other feature's value
    return show_options("FeatureEdit", tr("Edit {Label}").format(Label=obj.Label), edit_fields(fields), apply,
                        instructions="The BIM element %s: Done commits the changed values, level, IFC class and "
                                     "base as one undo step, Esc keeps them." % obj.Label,
                        prompt=tr("Change the values, then Done."))


def register_edits():  # pragma: no cover - GUI
    """PLAN-021 A5-35: Edit Feature / Fix Feature on a BIM element opens its edit form (sizes, offset, elevation,
    level, IFC class, base)."""
    from .drawing_panels import BIM_EDIT  # noqa: PLC0415
    from .feature_edit import register_editor  # noqa: PLC0415

    register_editor("CAD.BIM.WALL", BIM_EDIT, panel=open_element_edit, matches=_bim_element)
