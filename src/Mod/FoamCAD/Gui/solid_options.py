# SPDX-License-Identifier: LGPL-2.1-or-later
"""Options panel for Pad and Pocket: the FT-1 minimum solid edits (plan II.4).

Pure data and mapping at the top (`fields`, `visible_fields`, `build_params`),
so they run under plain CPython (`Test/test_solid_options.py`); the Qt wiring is
at the bottom and runs only inside the application.

The panel exposes every Pad/Pocket facade option: end condition (dimension,
through all, up to first/last/face/vertex/body, symmetric, two sides), both
sides, per-side draft, up-to offset, thin feature, merge result (Pad) and
feature scope (Pocket). `build_params` turns the form into exactly those
`CAD.PAD` / `CAD.POCKET` params; nothing is edited here.

`FoamCAD_Pad` / `FoamCAD_Pocket` (Gui/commands.py) call `activate_pad` /
`activate_pocket` directly. Both always build in a PartDesign Body (P2.3), so
there is no body switch.
"""

from __future__ import annotations

from .options_host import NO_REFERENCE_ENDS, FieldError, OptionField
try:  # BUG-2459: display text follows the interface language
    from .i18n import inline, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import inline, tr  # type: ignore[no-redef]

END_CONDITIONS = ("Dimension", "Through All", "Up To First", "Up To Last", "Up To Face",
                  "Up To Vertex", "Up To Body", "Symmetric", "Two Sides")
THIN_SIDES = ("Inside", "Outside", "Both")
PROFILE_NORMAL = "Profile normal"
REFERENCE = "Reference"
DIRECTIONS = (PROFILE_NORMAL, "X", "Y", "Z", "-X", "-Y", "-Z", REFERENCE)
#: Pocket's Cut choice: the base, every Body it reaches ("all"), or the Scope bodies picks.
SCOPES = ("Base only", "Every body it reaches", "Picked bodies")

_SIZED = ("Dimension", "Symmetric", "Two Sides")
_UP_TO = ("Up To First", "Up To Face", "Up To Vertex", "Up To Body")


def _size_key(kind: str) -> str:
    return "length" if kind == "pad" else "depth"


def _second_key(kind: str) -> str:
    return "length2" if kind == "pad" else "depth2"


def fields(kind: str, direction_pick: str | None = None, up_to: str = "") -> tuple:
    """The OptionFields of Pad (`kind="pad"`) or Pocket (`"pocket"`).

    `direction_pick` ("Obj.EdgeN", a picked straight edge) fills the Direction reference box and is chosen;
    `up_to` ("Obj.FaceN" / "Obj.VertexN" / "Obj") fills the Up to box. Both boxes take view picks while the
    tool is open (BUG-2339, A2-02), so nothing has to be picked before the tool starts."""
    pad = kind == "pad"
    noun = "Pad" if pad else "Pocket"
    out = [
        OptionField(_size_key(kind), "Length" if pad else "Depth", default=10.0 if pad else 5.0,
                    minimum=0.0001),
        OptionField("end_condition", "End", "choice", "Dimension", END_CONDITIONS,
                    help=tr("How far the %s runs. Up To Face / Vertex / Body: pick the limit in the "
                            "Up to box") % inline(noun), remember=NO_REFERENCE_ENDS),
        OptionField("up_to", "Up to", "pick", up_to or "", kinds=("Face", "Vertex", "Body"), limit=1,
                    help=tr("The face, vertex or body the %s runs up to: pick it in the view") % inline(noun)),
        OptionField(_second_key(kind), "Second length" if pad else "Second depth", default=10.0 if pad else 5.0,
                    minimum=0.0001, help="Size on the other side of the profile (Two Sides)"),
        OptionField("reversed", "Reverse direction", "bool", False),
        OptionField("direction", "Direction", "choice", REFERENCE if direction_pick else PROFILE_NORMAL,
                    DIRECTIONS,
                    help="Extrude along the profile normal, a global axis, or a reference picked in "
                         "the view (a straight edge, or a planar face for its normal)", remember=False),
        OptionField("direction_ref", "Direction reference", "pick", direction_pick or "",
                    kinds=("Edge", "Face"), limit=1,
                    help="A straight edge, or a planar face (its normal), picked in the view"),
        OptionField("start_offset", "Start offset", default=0.0, minimum=-1.0e4, maximum=1.0e4,
                    help=tr("Start the %s this far from the profile plane, along the direction "
                            "(negative starts behind it)") % inline(noun)),
        OptionField("symmetric", "Symmetric (total distance)", "bool", False,  # D27 (BUG-3808)
                    help="Extend half each way about the profile plane; with Through All it cuts "
                         "through in both directions"),
        OptionField("taper", "Taper angle", "angle", 0.0, minimum=-89.0, maximum=89.0,
                    help="Draft of the side walls; for Two Sides, the first side"),
        OptionField("taper2", "Second-side taper", "angle", 0.0, minimum=-89.0, maximum=89.0,
                    help="Draft of the second side (Two Sides only)"),
        OptionField("up_to_offset", "Offset from limit", default=0.0, minimum=-1.0e4, maximum=1.0e4,
                    help="Run past (+) or stop short of (-) the face, vertex or body"),
        OptionField("thin", "Thin feature", "bool", False,
                    help="Build a wall from the profile instead of filling it", remember=False),
        OptionField("thin_thickness", "Wall thickness", default=2.0, minimum=0.0001, remember=False),
        OptionField("thin_side", "Wall side", "choice", "Inside", THIN_SIDES,
                    help="Which side of the profile the wall grows (an open profile is centred)", remember=False),
    ]
    if pad:
        out.append(OptionField("merge", "Merge with body", "bool", True,
                               help="Untick to make the pad its own new Body and leave the base alone"))
    else:
        # A2-18 / A2-03: the scope is a choice plus a whole-body pick box, never typed names.
        out.append(OptionField("scope", "Cut", "choice", SCOPES[0], SCOPES,
                               help="The base only, every Body the pocket reaches, or the Bodies picked below",
                               remember=False))
        out.append(OptionField("scope_bodies", "Scope bodies", "pick", (), kinds=("Body",),
                               help="The Bodies the pocket cuts, picked in the view"))
    # BUG-3418: the new feature's name (CAD.PAD / CAD.POCKET `name`); blank keeps the default.
    out.append(OptionField("name", "Name", "text", "", group="Advanced", remember=False,
                           help=tr("Name of the new %s; blank keeps the default (%s)") % (tr(noun), noun)))
    return tuple(out)


def visible_fields(kind: str, values) -> set:
    """Names of the fields worth showing for the current end condition and thin setting."""
    end = str(values.get("end_condition", "Dimension"))
    shown = {"end_condition", "reversed", "symmetric", "taper", "thin", "start_offset", "name"}
    if end not in ("Up To Vertex", "Up To Body"):
        shown.add("direction")
        if values.get("direction") == REFERENCE:
            shown.add("direction_ref")
    if end in _PICKED_LIMITS:
        shown.add("up_to")
    shown.add("merge" if kind == "pad" else "scope")
    if kind != "pad" and values.get("scope") == SCOPES[2]:
        shown.add("scope_bodies")
    if end in _SIZED:
        shown.add(_size_key(kind))
    if end == "Two Sides":
        shown.update({_second_key(kind), "taper2"})
    if end in _UP_TO:
        shown.add("up_to_offset")
    if values.get("thin"):
        shown.update({"thin_thickness", "thin_side"})
    return shown


def _nonzero(value) -> bool:
    return abs(float(getattr(value, "value", value))) > 1e-12


#: End condition -> (facade key, noun, sub-element prefix of an accepted pick; "" takes the pick's object).
_PICKED_LIMITS = {"Up To Face": ("up_to_face", "face", "Face"),
                  "Up To Vertex": ("up_to_vertex", "vertex", "Vertex"),
                  "Up To Body": ("up_to_body", "body", "")}
#: BUG-2459: the refusals of an Up To pick, worded whole per end condition (translated where raised).
_PICKED_WRONG = {"Up To Face": "Up To Face needs a face: {picked} is not one; pick a face in the Up to box",
                 "Up To Vertex": "Up To Vertex needs a vertex: {picked} is not one; pick a vertex in the Up to box",
                 "Up To Body": "Up To Body needs a body: {picked} is not one; pick a body in the Up to box"}
_PICKED_MISSING = {"Up To Face": "Up To Face needs a face: pick it in the Up to box",
                   "Up To Vertex": "Up To Vertex needs a vertex: pick it in the Up to box",
                   "Up To Body": "Up To Body needs a body: pick it in the Up to box"}


def up_to_target(end, picked="", up_to_face=None, up_to_vertex=None, up_to_body=None):
    """The limit an Up To Face / Vertex / Body end condition runs to: the Up to box's pick (``picked``), else the
    one found in the selection the tool opened on; None for other end conditions. ValueError when the pick is
    missing or of the wrong kind."""
    if end not in _PICKED_LIMITS:
        return None
    _key, _noun, prefix = _PICKED_LIMITS[end]
    picked = str(picked or "").strip()
    if picked:
        name, _, sub = picked.partition(".")
        if not prefix:
            return name  # a body: a face or vertex picked on it names the body
        if sub.startswith(prefix) and sub[len(prefix):].isdigit():
            return picked
        raise FieldError("up_to", tr(_PICKED_WRONG[end]).format(picked=picked))
    target = {"Up To Face": up_to_face, "Up To Vertex": up_to_vertex, "Up To Body": up_to_body}[end]
    if not target:
        raise FieldError("up_to", tr(_PICKED_MISSING[end]))
    return target


def build_params(kind: str, values, up_to_face=None, up_to_vertex=None, up_to_body=None) -> dict:
    """Form values -> `CAD.PAD` / `CAD.POCKET` params (ValueError when a needed pick is missing)."""
    values = dict(values)
    size, second = _size_key(kind), _second_key(kind)
    end = str(values["end_condition"])
    key = end.lower().replace(" ", "_")
    payload = {"body": True, "end_condition": key}
    direction = str(values.get("direction") or PROFILE_NORMAL)
    if direction == REFERENCE and end not in ("Up To Vertex", "Up To Body"):
        reference = str(values.get("direction_ref") or "").strip()
        if reference:  # PLAN-021 3A: a cleared reference pick returns to the profile normal
            payload["direction"] = reference
    elif direction != PROFILE_NORMAL and end not in ("Up To Vertex", "Up To Body"):
        payload["direction"] = direction
    if _nonzero(values.get("start_offset", 0.0)):
        payload["start_offset"] = values["start_offset"]
    if values.get("reversed"):
        payload["reversed"] = True
    if values.get("symmetric") and key != "symmetric":
        payload["symmetric"] = True
    if _nonzero(values.get("taper", 0.0)):
        payload["taper"] = values["taper"]
    if end == "Two Sides" and _nonzero(values.get("taper2", 0.0)):
        payload["taper2"] = values["taper2"]
    if end in _SIZED:
        payload[size] = values[size]
    if end == "Two Sides":
        payload[second] = values[second]
    target = up_to_target(end, values.get("up_to"), up_to_face, up_to_vertex, up_to_body)
    if target is not None:
        payload[_PICKED_LIMITS[end][0]] = target
    if end in _UP_TO and _nonzero(values.get("up_to_offset", 0.0)):
        payload["up_to_offset"] = values["up_to_offset"]
    if values.get("thin"):
        payload["thin"] = True
        payload["thin_thickness"] = values["thin_thickness"]
        payload["thin_side"] = str(values.get("thin_side", "Inside")).lower()
    if kind == "pad" and values.get("merge") is False:
        payload["merge"] = False
    if kind == "pocket":
        scope = values.get("scope") or SCOPES[0]
        bodies = [str(n) for n in values.get("scope_bodies") or () if str(n).strip()]
        if scope == SCOPES[1]:
            payload["scope"] = "all"
        elif scope == SCOPES[2]:
            if not bodies:
                raise FieldError("scope_bodies", tr("Scope bodies: pick the Bodies to cut, or choose Base only"))
            payload["scope"] = bodies
    if str(values.get("name", "") or "").strip():
        payload["name"] = str(values["name"]).strip()
    return payload


def up_to_face_base(payload, solid_of):
    """BUG-3803: the solid a lone Pad merges into when it runs Up To Face: the one owning that face, which the
    pad ends on. None with Merge off, an Up to offset (the pad stops short and would not touch it), another end
    condition, or a face whose owner `solid_of(name)` does not name as a solid."""
    if (payload.get("end_condition") != "up_to_face" or payload.get("merge") is False
            or _nonzero(payload.get("up_to_offset", 0.0))):
        return None
    name = str(payload.get("up_to_face") or "").partition(".")[0]
    return solid_of(name) if name else None


def _solid_named(name):  # pragma: no cover - reads the document
    """BUG-3803: the merge target an Up To face's object stands for: its PartDesign Body, or itself when solid."""
    import FoamApp

    obj = FoamApp.ActiveDocument.getObject(name) if FoamApp.ActiveDocument is not None else None
    if obj is None:
        return None
    owner = obj.getParentGeoFeatureGroup() if hasattr(obj, "getParentGeoFeatureGroup") else None
    if owner is not None and str(getattr(owner, "TypeId", "")) == "PartDesign::Body":
        return owner.Name
    shape = getattr(obj, "Shape", None)
    return obj.Name if shape is not None and getattr(shape, "Solids", None) else None


# ------------------------------------------------------------ Qt (in-app only)


def _picked(selection_ex, prefix, skip):
    """First picked sub-element "Obj.<prefix>N" of an object not in `skip`."""
    for entry in selection_ex:
        if entry.ObjectName in skip:
            continue
        for name in entry.SubElementNames:
            if name.startswith(prefix) and name[len(prefix):].isdigit():
                return "%s.%s" % (entry.ObjectName, name)
    return None


def _picked_direction(selection_ex, skip):
    """First picked edge of an object other than the profile: a direction reference."""
    for entry in selection_ex:
        if entry.ObjectName in skip:
            continue
        for name in entry.SubElementNames:
            if name.startswith("Edge") and name[4:].isdigit():
                return "%s.%s" % (entry.ObjectName, name)
    return None


def _picked_body(selection, skip):
    """First selected object (not in `skip`) that is a Body or a solid: the Up To Body target."""
    for obj in selection:
        if obj.Name in skip:
            continue
        shape = getattr(obj, "Shape", None)
        if str(getattr(obj, "TypeId", "")) == "PartDesign::Body" or (shape is not None and shape.Solids):
            return obj.Name
    return None


def _note(kind, up_to_face, up_to_vertex, up_to_body):
    picks = [text for text in (up_to_face and "face " + up_to_face, up_to_vertex and "vertex " + up_to_vertex,
                               up_to_body and "body " + up_to_body) if text]
    if picks:
        return tr("Picked limit: %s.") % "; ".join(picks)
    return tr("For Up To Face / Vertex / Body, pick the limit in the Up to box.")


def _wire(dock, kind):  # pragma: no cover - needs a GUI session
    if dock is None:
        return
    widgets = dock._foamcad_fields

    def current():
        return {"end_condition": widgets["end_condition"][0].currentText(),
                "direction": widgets["direction"][0].currentText(),
                "thin": widgets["thin"][0].isChecked(),
                "scope": widgets["scope"][0].currentText() if "scope" in widgets else None}

    def update(*_):
        shown = visible_fields(kind, current())
        for name in widgets:
            dock._foamcad_show_field(name, name in shown)

    direction = widgets["direction"][0]

    def follow_reference(text):
        # A picked reference selects Reference; clearing it goes back to the profile normal.
        wanted = REFERENCE if text.strip() else PROFILE_NORMAL
        if (direction.currentText() == REFERENCE) != (wanted == REFERENCE):
            direction.setCurrentIndex(direction.findText(wanted))

    widgets["end_condition"][0].currentIndexChanged.connect(update)
    direction.currentIndexChanged.connect(update)
    widgets["thin"][0].toggled.connect(update)
    if "scope" in widgets:
        widgets["scope"][0].currentIndexChanged.connect(update)
    if "direction_ref" in widgets:
        widgets["direction_ref"][0].textChanged.connect(follow_reference)
    update()


def pad_bases(picked, own):
    """(Pad base, Up To Body default) from the whole-body pick `picked` (a name or None) and the sketch's own solid
    `own` (or None). BUG-1512: a picked body is the merge target and also stays usable as the Up To Body limit.
    BUG-3886: with no pick the sketch merges into the solid it is drawn on or touches, as Pocket cuts it
    (BUG-2835), and that solid is never also a limit."""
    if picked is not None:
        return picked, picked
    return (own.Name if own is not None else None), None


def _activate(command, kind):  # pragma: no cover - needs a GUI session
    import FoamGui

    from . import commands as base
    from .options_host import show_options, target_subs
    from .statusbar import user_error

    selection = FoamGui.Selection.getSelection()
    entries = FoamGui.Selection.getSelectionEx()
    own = None  # BUG-3886: the solid a lone Pad sketch merges into, not a pick
    limit = None
    if kind == "pad":
        if not selection:
            user_error(tr("[FoamCAD] select a profile to pad\n"))
            return
        if base.refuse_without_geometry(command.menu_text, selection):
            return
        profile = base.profile_and_base(selection)[1]
        sketch = base.imprint_source(profile)  # BUG-4112: the region selected after Close is the sketch's imprint
        stand_in = (profile.Name,) if sketch is not profile else ()
        profile = sketch
        # BUG-1512: a whole-body pick is the merge target. A picked
        # face/edge still denotes a limit/direction, not a new base.
        subselected = {entry.ObjectName for entry in entries if entry.SubElementNames}
        picked = _picked_body((obj for obj in selection if obj.Name not in subselected), (profile.Name,) + stand_in)
        own = base.own_solid(profile) if picked is None else None
        base_name, limit = pad_bases(picked, own)
    else:
        selected = command._selected()
        if not selected:
            return
        solid, profile = base.profile_and_base(selected)
        base_name = solid.Name
        stand_in = ()
    profile_name = profile.Name
    skip = (profile_name,) + stand_in + ((base_name,) if base_name else ())
    up_to_face = _picked(entries, "Face", (profile_name,) + stand_in)
    up_to_vertex = _picked(entries, "Vertex", (profile_name,) + stand_in)
    up_to_body = _picked_body(selection, skip)
    if kind == "pad" and up_to_body is None:
        up_to_body = limit
    direction_pick = _picked_direction(entries, (profile_name,) + stand_in)
    # R1-B5: faces picked on a sketch's region surface pad just those regions of the sketch.
    region_faces = []
    source = getattr(profile, "SourceSketch", None)
    if kind == "pad" and source is not None:
        for entry in entries:
            if entry.ObjectName == profile_name:
                region_faces = [int(n[4:]) for n in entry.SubElementNames if n.startswith("Face") and n[4:].isdigit()]
    pad_profile = source.Name if region_faces else profile_name

    def params(values):
        payload = build_params(kind, values, up_to_face, up_to_vertex, up_to_body)
        payload["profile"] = pad_profile
        if region_faces:
            payload["profile_faces"] = region_faces
        merge_base = (kind != "pad" or (values.get("merge") is not False
                      and not (values.get("end_condition") == "Up To Body"
                               and payload.get("up_to_body") == base_name)))
        if base_name and merge_base:
            payload["base"] = base_name
        elif kind == "pad" and not base_name:
            target = up_to_face_base(payload, _solid_named)  # BUG-3803: merge with the body it pads up to
            if target and target != profile_name:
                payload["base"] = target
        return payload

    def refusal(exc):
        # BUG-1550: None means "no active document" to the shared
        # host. Preserve the actual field/target refusal instead.
        from foamcad.facade import CommandResult, LifecycleState
        return CommandResult(status=LifecycleState.FAILED, command_id=command.operation_id,
                             error_code="INVALID_INPUT",
                             message="%s: %s" % (command.operation_id, exc))

    def apply(values):
        try:
            return base.invoke(command.operation_id, **params(values))
        except ValueError as exc:
            user_error("[FoamCAD] %s: %s\n" % (command.menu_text, exc))
            return refusal(exc)

    def preview(values):
        try:
            return base.preview(command.operation_id, **params(values))
        except ValueError as exc:
            return refusal(exc)

    title = command.menu_text
    dock = show_options(title, title, fields(kind, direction_pick, up_to_face or up_to_vertex or ""), apply,
                        preview=preview,
                        instructions=((tr("Padding sketch region(s) %s only. ") % target_subs(map(str, region_faces))  # BUG-4115
                                       if region_faces else "")
                                      + base.merges_note(own)
                                      + _note(kind, up_to_face, up_to_vertex, up_to_body)),
                        prompt=((tr("Padding sketch region(s) %s only.") % target_subs(map(str, region_faces)) + " "
                                 if region_faces else "")
                                + base.merges_note(own) + tr("Drag or type the size.")))
    _wire(dock, kind)


def activate_pad(self):  # pragma: no cover - needs a GUI session
    _activate(self, "pad")


def activate_pocket(self):  # pragma: no cover - needs a GUI session
    _activate(self, "pocket")
