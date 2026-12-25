# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 3, lane 3-D (BUG-2777): the Advanced controls of the Surface, Repair and Regions tools.

``ADVANCED`` lists, per facade operation, the keys its panel had no control for. `specs(op, present)` turns them
into field specs (one collapsed "Advanced" group; a field already on the panel is left alone), `option_fields`
into the panel's OptionFields, and `params(op, values)` gives the keys the user set: a key left at its opening
value is not sent, so the operation's own default applies and an untouched panel sends what it sent before.
``MCP_ONLY`` lists, with the reason, the keys of these operations the GUI never offers (PLAN-024 decision D8).

Choices and default names come from the facade's own parameter table (`param_spec.SPEC`), so the panel and
the operation cannot disagree. Pure: no Qt, no document.
"""

from __future__ import annotations

from dataclasses import dataclass

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: The group every field of this table goes in (collapsed; marked when it holds a remembered value, BUG-2739).
GROUP = "Advanced"
#: A choice left here sends nothing: the operation decides.
UNSET = "(default)"  # i18n-ok: a choice value, shown through tr()


@dataclass(frozen=True)
class Key:
    """One key of one operation as a panel field."""

    name: str
    label: str
    #: name, text, choice, bool, int, number, length, angle, indices, points, point, vector, words, body, faces
    kind: str
    default: object = None
    help: str = ""
    minimum: float = 0.0
    maximum: float = 1.0e6
    #: A choice's values; empty: the operation's own enum (`param_spec`).
    choices: tuple = ()


def _name(label="Name"):
    return Key("name", label, "name")


_POLICY = Key("policy", "Repair policy", "choice",
              help="How far the repair may move geometry: structural_only moves nothing, kernel_tolerance only "
                   "within the modelling kernel's tolerance, declared_tolerance within Maximum deviation; "
                   "unbounded always lands in review")
_TOLERANCE = Key("tolerance", "Working tolerance (0 = operation default)", "length",
                 help="The tolerance the repair runs at (sewing and fix precision); 0 leaves it to the policy")
_MAX_DEVIATION = Key("max_deviation", "Maximum deviation (0 = policy)", "length",
                     help="The farthest the result may move geometry; 0 leaves the policy's own budget")
_ANGULAR = Key("angular_tolerance", "Angular tolerance (0 = exact faces only)", "angle", maximum=90.0,
               help="Also merge faces whose surfaces differ by up to this angle (and by up to the working "
                    "tolerance in distance)")
_DESCRIPTION = Key("description", "Description", "text", help="Free text stored on the new region")
_INTENT = Key("intent", "Publish intent", "choice", help="Whether and how the region is published downstream")
_EXPORT_NAME = Key("export_name", "Export name", "text",
                   help="The mesh patch name downstream; empty: made from the region name")
_ROLE = Key("role", "Role", "choice", help="Engineering role of the new region")

ADVANCED = {
    # ---- Surface tab
    "CAD.CURVE.BLEND": (_name(),),
    "CAD.CURVE.CREATE": (_name(),),
    "CAD.CURVE.INTERSECT": (_name(),),
    "CAD.CURVE.MESH_SECTION": (_name(),),
    "CAD.CURVE.OFFSET": (_name(),),
    "CAD.CURVE.ON_SURFACE": (_name(),),
    "CAD.CURVE.PROJECT": (_name(),),
    "CAD.CURVE.TRIM": (_name(),),
    "CAD.SURFACE.BLEND": (_name(),),
    "CAD.SURFACE.BOUNDARY": (_name(),),
    "CAD.SURFACE.DEFORM": (_name(),),
    "CAD.SURFACE.DELETE_FACE": (_name(),),
    "CAD.SURFACE.DEVIATION": (
        Key("points", "Reference points (x, y, z; ...)", "points",
            help="Measure these points (mm, in the checked body's frame) to the surface instead of a reference "
                 "body"),),
    "CAD.SURFACE.EXTEND": (_name(),),
    "CAD.SURFACE.FAIR": (_name(),),
    "CAD.SURFACE.FILL": (_name(),),
    "CAD.SURFACE.FLATTEN": (_name(),),
    "CAD.SURFACE.MATCH": (_name(),),
    "CAD.SURFACE.NETWORK": (
        _name(),
        Key("max_degree", "Max degree (Constrained)", "int", 8, minimum=1, maximum=25,
            help="Fill type Constrained: the largest degree of the boundary fill"),
        Key("max_segments", "Max segments (Constrained)", "int", 9, minimum=1, maximum=100,
            help="Fill type Constrained: the most segments of the boundary fill"),
        Key("tolerance_3d", "3D tolerance (Constrained; 0 = 1e-4 mm)", "length",
            help="Fill type Constrained: the largest distance from a boundary to the surface"),
        Key("tolerance_g1", "G1 tolerance (Constrained; 0 = 0.57 deg)", "angle", maximum=45.0,
            help="Fill type Constrained: the largest tangent angle along a boundary")),
    "CAD.SURFACE.OFFSET": (_name(),),
    "CAD.SURFACE.ORIENT": (_name(),),
    "CAD.SURFACE.PLANAR": (_name(),),
    "CAD.SURFACE.PROFILE": (_name(),),
    "CAD.SURFACE.REBUILD": (_name(),),
    "CAD.SURFACE.RULED": (_name(),),
    "CAD.SURFACE.SEW": (_name(),),
    "CAD.SURFACE.SWEEP2": (_name(),),
    "CAD.SURFACE.SYMMETRIC": (_name(),),
    "CAD.SURFACE.TO_NURBS": (_name(),),
    "CAD.SURFACE.TRANSFORM": (_name(),),
    "CAD.SURFACE.TRIM": (_name(),),
    "CAD.SURFACE.UNTRIM": (_name(),),
    # ---- Repair tab
    "PREP.ANALYZE": (
        Key("min_feature", "Smallest feature (0 = from the size)", "length",
            help="Edges shorter than this are short edges and faces thinner than it slivers"),
        # BUG-3491: the thresholds' basis and the thin-gap check between the body's solids
        Key("target_size", "Mesh cell size (0 = from the size)", "length",
            help="Intended mesh cell size: the short-edge, sliver and gap thresholds are scaled to it"),
        Key("gap", "Thin gap (0 = from the size)", "length",
            help="Gaps between the body's solids narrower than this are reported"),
        Key("surface_quality", "Surface quality maps", "words", choices=("curvature", "draft", "deviation"),
            help="Also make these read-only maps: curvature, draft, deviation (comma separated)"),
        Key("samples", "Quality samples per face side", "int", 8, minimum=1, maximum=64),
        Key("min_draft", "Minimum draft (0 = 1 deg)", "angle", maximum=89.0,
            help="Draft map: the angle a face must reach to count as drafted"),
        Key("pull_direction", "Pull direction (x, y, z)", "vector",
            help="Draft map: the direction the part is pulled out of its mould"),
        Key("reference", "Deviation reference body", "body",
            help="Deviation map: the body the sampled distances are measured to")),
    "PREP.FILL_HOLES": (_name(), _POLICY, _TOLERANCE, _MAX_DEVIATION),
    "PREP.FIX": (
        _name(),
        Key("min_feature", "Smallest feature (0 = from the size)", "length",
            help="Check reports, and the small-feature stage removes, edges and faces below this size")),
    "PREP.FIX_INEXACT_EDGES": (_name(), _POLICY),
    "PREP.FIX_TOPOLOGY": (_name(), _POLICY, _TOLERANCE, _MAX_DEVIATION),
    "PREP.HEAL": (_name(), _POLICY),
    "PREP.MERGE_FACES": (_name(), _POLICY, _MAX_DEVIATION),
    "PREP.MESH_TO_SOLID": (_name(), _POLICY, _TOLERANCE, _MAX_DEVIATION),
    "PREP.ORIENT_FIX": (_name(),),
    "PREP.REMOVE_DUPLICATES": (_name(), _POLICY, _TOLERANCE, _MAX_DEVIATION, _ANGULAR),
    "PREP.REMOVE_EXTRA_EDGES": (_name(), _POLICY, _TOLERANCE, _MAX_DEVIATION, _ANGULAR),
    "PREP.REMOVE_SMALL": (
        _name(), _POLICY, _TOLERANCE,
        Key("faces", "Only these faces (numbers)", "indices",
            help="1-based face numbers the face pass may remove, e.g. 3, 7; empty: every small face")),
    "PREP.SEW": (_name(), _POLICY, _TOLERANCE, _MAX_DEVIATION),
    "PREP.SIMPLIFY": (_name(), _POLICY, _MAX_DEVIATION),
    # ---- Regions tab
    "DIRECT.SELECT.RULE": (),  # the Selection Rules dock has its own controls (panel_rules)
    "SEM.BOUNDARY_GROUP.CREATE": (_DESCRIPTION, _INTENT),
    "SEM.BULK_RENAME": (
        Key("start", "First number", "int", 1, minimum=-1.0e6, help="Number sequentially: the first index"),
        Key("step", "Step", "int", 1, minimum=-1.0e6, help="Number sequentially: the increment (not 0)"),
        Key("overwrite", "Replace existing names", "choice", choices=("Yes", "No"),
            help="Copy imported names / generate export names: replace names already set")),
    "SEM.CELL_ZONE_INTENT.CREATE": (_DESCRIPTION, _INTENT),
    "SEM.FACE_ZONE_INTENT.CREATE": (_DESCRIPTION, _INTENT),
    "SEM.INTERFACE.CREATE": (
        _DESCRIPTION, _EXPORT_NAME, _INTENT, _ROLE,
        Key("members", "Members", "faces", help="Faces the new interface region starts with; empty: none")),
    "SEM.REVIEW.LIST": (
        Key("state", "Review state", "choice", help="List only regions in this state; default: pending review "
                                                    "and invalidated"),),
    "SEM.SELECTION.SAVE": (_DESCRIPTION,),
    "SEM.SURFACE.CREATE": (
        _DESCRIPTION, _INTENT,
        Key("remainder_of", "Remainder of (objects)", "words",
            help="Rule-based membership: every face of these objects no other region claims (comma separated "
                 "object names)")),
    "SEM.SURFACE.SPLIT": (_DESCRIPTION, _EXPORT_NAME, _INTENT, _ROLE),
    "SEM.VALIDATE": (
        Key("stage", "Gate set", "choice", help="publication blocks on completeness gates; authoring only warns"),
        Key("require_fluid_volume", "Require a fluid volume", "bool", True,
            help="At least one published fluid volume for the model to be publishable")),
    "SEM.VOLUME.CREATE": (
        _DESCRIPTION,
        Key("lock_after_review", "Lock after review", "bool", False,
            help="Lock the new region as a reviewed definition (its names and role cannot change until it is "
                 "unlocked)")),
    # PLAN-024 lane 3-B (BUG-2764): the Loft / Sweep keys the panels lack. The centreline-loft keys act only with
    # a Centreline picked; a choice left at (default) sends nothing, so a plain loft is unchanged.
    "CAD.LOFT": (
        _name(),
        Key("check_compatibility", "Align section wires (plain loft)", "bool", True,
            help="Plain loft: let the kernel align the sections' edge count, direction and start first; clear it "
                 "to loft the wires exactly as drawn"),
        Key("mode", "Section orientation (centreline)", "choice",
            help="Centreline loft: how the sections are turned along the curve (as Sweep's Orientation)"),
        Key("binormal", "Fixed binormal x, y, z (centreline, Binormal)", "vector",
            help="Centreline loft, orientation binormal: the direction the sections keep"),
        Key("auxiliary", "Auxiliary spine (centreline, Auxiliary)", "body",
            help="Centreline loft, orientation auxiliary: a second curve the sections' orientation follows"),
        Key("transition", "Corner transition (centreline)", "choice",
            help="Centreline loft: how the sections turn at sharp corners of the curve"),
        Key("profile_orientation", "Section placement (centreline)", "choice",
            choices=("as_drawn", "normal_to_path"),
            help="Centreline loft: as_drawn sweeps each section where it lies; normal_to_path turns it square to "
                 "the curve")),
    "CAD.SWEEP": (
        _name(),
        Key("guide_scale", "Two-guide scaling", "choice", choices=("uniform", "across"),
            help="Two guide curves only: uniform scales the whole profile with the guides' distance; across "
                 "stretches it only along the line between the guides"),
        Key("helix_origin", "Helix axis origin x, y, z (mm)", "point",
            help="Helix sweep: a point the X / Y / Z helix axis passes through; empty: the origin")),
    "SEMANTIC.REFERENCES.CHECK": (
        Key("region", "Only this region (stable ID)", "text", help="Empty: every region with face members"),),
}

#: PLAN-024 D8: keys of this lane's operations with no GUI control, op -> {key: reason}. For the owner's sign-off.
MCP_ONLY = {
    "CAD.CURVATURE": {
        "teeth": "the comb-teeth channel the Curvature display asks for itself while it draws; not a user value",
        "vertices": "the per-point channel the Curvature display asks for itself; not a user value"},
    "SEM.REMAP": {
        "after": "the revision's face signatures; the GUI reconciles against the document as it is now",
        "lineage": "operation lineage the reconciler is fed by other operations, not typed by a user",
        "rule_matches": "rule re-evaluation results fed by the reconciler's own run, not typed by a user",
        "force": "not supported by the operation: any true value is refused, so there is nothing to offer"},
    "SEM.RULE.EVALUATE": {
        "previous": "an earlier result's reference list to diff against; the GUI shows the current match"},
    "SEM.BULK_RENAME": {
        "values": "a per-region override map {stable id: {field: value}}; the GUI renames one region at a time "
                  "in the Named Regions list"},
    "DIRECT.SELECT.RULE": {
        "previous": "an earlier result's reference list to diff against; the dock previews the current match"},
    "PREP.FIX": {
        "exclude": "a list of {finding, element}; the Check dock's Exclude on a finding row sends it",
        "instances": "a list of {finding, element}; the Check dock's Fix on one instance sends it",
        "findings": "finding ids; the Check dock's Fix on a finding row sends it"},
    "CAD.LOFT": {
        "frenet": "legacy switch for orientation frenet; Section orientation (centreline) offers frenet",
        "target": "re-lofts an existing loft in place over normalized copies of its own sections (a scripted "
                  "repair); the panel builds a new loft"},
    "CAD.SWEEP": {
        "frenet": "legacy switch for mode frenet; the Orientation field offers Frenet"},
    "CAD.SURFACE.THICKEN": {
        "thickness": "legacy alias of offset1 (First Offset); sending both is refused",
        "side": "legacy alias of the offset sides (First / Second Offset, Reverse); sending both is refused"},
}
_FRAME_REASON = ("the GUI decides it from the picks: picked points are converted into the target's frame, and "
                 "frame='world' is sent when the picks sit in different frames (BUG-2491)")
for _op in ("CAD.CURVE.OFFSET", "CAD.CURVE.PROJECT", "CAD.CURVE.TRIM", "CAD.SURFACE.DEFORM",
            "CAD.SURFACE.DEVIATION", "CAD.SURFACE.FILL", "CAD.SURFACE.TRANSFORM", "CAD.SURFACE.TRIM"):
    MCP_ONLY.setdefault(_op, {})["frame"] = _FRAME_REASON
_ALIAS = "a one-group shorthand of moves; the GUI sends every pole move as moves"
for _op, _keys in (("CAD.CURVE.EDIT", ("delta",)), ("CAD.CURVE.STYLE", ("delta",)),
                   ("CAD.SURFACE.EDIT", ("delta", "normal"))):
    for _key in _keys:
        MCP_ONLY.setdefault(_op, {})[_key] = _ALIAS


def _spec(op, key):
    from foamcad.facade.param_spec import SPEC  # noqa: PLC0415

    return SPEC.get(op, {}).get(key)


def _quoted(text):
    """A spec default written as a quoted value ("'Blend'") -> Blend; anything else (prose) -> None."""
    text = str(text or "").strip()
    if len(text) >= 2 and text[0] == text[-1] == "'" and "'" not in text[1:-1]:
        return text[1:-1]
    return None


def enum_default(op, key):
    """The operation's default for an enum key, or None when it has none (or it depends on other keys)."""
    param = _spec(op, key)
    return _quoted(param.default) if param is not None else None


def choices_of(op, key: Key):
    """(choices, default) of a choice key: the operation's enum, led by UNSET when it has no plain default."""
    if key.choices:
        values = tuple(key.choices)
        default = None
    else:
        values = tuple(getattr(_spec(op, key.name).type, "values", ()) or ())
        default = enum_default(op, key.name)
    if default in values:
        return values, default
    return (UNSET,) + values, UNSET


def default_name(op):
    """The name the operation gives a new object when none is sent (for the field's help), or ''."""
    param = _spec(op, "name")
    return _quoted(param.default) or "" if param is not None else ""


def specs(op, present=()):
    """The table's keys of *op* the panel does not already show (field names in *present*)."""
    taken = set(present)
    return tuple(key for key in ADVANCED.get(op, ()) if key.name not in taken)


def field_kwargs(op, key: Key) -> dict:
    """OptionField keyword arguments for *key* (name, label, kind, default, ...), all in the Advanced group."""
    common = {"name": key.name, "label": key.label, "group": GROUP}
    if key.kind == "name":
        made = default_name(op)
        hint = (tr("Name of the new object; empty: %s") % made) if made else tr("Name of the new object")
        return dict(common, kind="text", default="", help=hint, remember=False)
    if key.kind in ("text", "indices", "points", "point", "vector", "words"):
        return dict(common, kind="text", default="", help=key.help, remember=False)
    if key.kind == "choice":
        values, default = choices_of(op, key)
        return dict(common, kind="choice", default=default, choices=values, help=key.help)
    if key.kind == "bool":
        return dict(common, kind="bool", default=bool(key.default), help=key.help)
    if key.kind in ("int", "number"):
        return dict(common, kind=key.kind, default=key.default if key.default is not None else 0,
                    minimum=key.minimum, maximum=key.maximum, help=key.help)
    if key.kind in ("length", "angle"):
        return dict(common, kind=key.kind, default=0.0, minimum=0.0, maximum=key.maximum, help=key.help)
    if key.kind == "body":
        return dict(common, kind="pick", default="", kinds=("Body",), limit=1, help=key.help, remember=False)
    if key.kind == "faces":
        return dict(common, kind="pick", default=(), kinds=("Face",), limit=0, help=key.help, remember=False)
    raise ValueError("unknown key kind %r" % key.kind)  # i18n-ok: a programming error, never shown


def option_fields(op, present=()):  # pragma: no cover - needs the options host (GUI); field_kwargs is tested
    """The panel's OptionFields for the keys of *op* it lacks."""
    try:
        from .options_host import OptionField  # noqa: PLC0415
    except ImportError:
        from options_host import OptionField  # type: ignore[no-redef]  # noqa: PLC0415
    return tuple(OptionField(**field_kwargs(op, key)) for key in specs(op, present))


def _magnitude(value):
    return float(getattr(value, "value", value) or 0.0)


def _numbers(text, label):
    from foamcad.cad.number_text import read_list  # noqa: PLC0415

    try:
        return read_list(str(text))
    except ValueError:
        raise ValueError(tr("%s: numbers separated by commas") % tr(label)) from None


def parse(key: Key, value):
    """The facade value of *key* typed as *value*, or None when it is left at its opening value (not sent).
    Raises ValueError naming the field for text that is not that kind of value."""
    from foamcad.facade import Quantity  # noqa: PLC0415

    kind = key.kind
    if kind in ("name", "text"):
        text = str(value or "").strip()
        return text or None
    if kind == "bool":
        return None if bool(value) == bool(key.default) else bool(value)
    if kind in ("int", "number"):
        return None if value == key.default else (int(value) if kind == "int" else float(value))
    if kind in ("length", "angle"):
        return value if _magnitude(value) > 0.0 else None
    if kind == "choice":
        return None if value in (UNSET, None, "") else value
    if kind == "indices":
        numbers = _numbers(value, key.label)
        if any(n != int(n) or n < 1 for n in numbers):
            raise ValueError(tr("%s: whole numbers from 1") % tr(key.label))
        return [int(n) for n in numbers] or None
    if kind == "vector":
        numbers = _numbers(value, key.label)
        if not numbers:
            return None
        if len(numbers) != 3:
            raise ValueError(tr("%s: three numbers x, y, z") % tr(key.label))
        return numbers
    if kind == "points":
        text = str(value or "").strip()
        if not text:
            return None
        points = []
        for chunk in text.split(";"):
            numbers = _numbers(chunk.replace(";", ""), key.label)
            if len(numbers) != 3:
                raise ValueError(tr("%s: each point is x, y, z; separate points with ';'") % tr(key.label))
            points.append([Quantity(n, "mm") for n in numbers])
        return points
    if kind == "point":  # one point of three lengths (mm), e.g. a helix axis origin
        points = parse(Key(key.name, key.label, "points"), value)
        if points is not None and len(points) != 1:
            raise ValueError(tr("%s: one point x, y, z") % tr(key.label))
        return points[0] if points else None
    if kind == "words":
        words = [part.strip() for part in str(value or "").split(",") if part.strip()]
        unknown = [w for w in words if key.choices and w.lower() not in key.choices]
        if unknown:
            raise ValueError(tr("%s: one or more of %s") % (tr(key.label), ", ".join(key.choices)))
        if not words:
            return None
        return [w.lower() for w in words] if key.choices else words
    if kind == "body":
        return str(value or "").strip() or None
    if kind == "faces":
        refs = [str(ref) for ref in (value if isinstance(value, (list, tuple)) else (value,)) if ref]
        return refs or None
    raise ValueError("unknown key kind %r" % kind)  # i18n-ok: a programming error, never shown


def _field_error(name, text):
    """D9: a refusal the options form shows beside field *name* (options_host.FieldError; a plain ValueError
    with ``field`` / ``text`` where the options host cannot be imported, as in the unit tests)."""
    try:
        from .options_host import FieldError  # noqa: PLC0415
    except ImportError:
        try:
            from options_host import FieldError  # type: ignore[no-redef]  # noqa: PLC0415
        except ImportError:
            error = ValueError(text)
            error.field, error.text = name, text
            return error
    return FieldError(name, text)


def params(op, values, present=()):
    """The table's keys of *op* the user set in *values*, as facade parameters (fields in *present* are the
    panel's own and are not read here). Raises a ValueError naming the field (shown beside it) for text that
    is not its kind of value."""
    out = {}
    for key in specs(op, present):
        if key.name not in values:
            continue
        try:
            value = parse(key, values[key.name])
        except ValueError as exc:
            raise _field_error(key.name, str(exc)) from None
        if key.kind == "choice" and key.choices == ("Yes", "No") and value is not None:
            value = value == "Yes"
        if value is not None:
            out[key.name] = value
    return out


def with_advanced(op, payload, values, present=()):
    """*payload* with the Advanced keys the user set; a value set there wins over what the panel derived."""
    return {**payload, **params(op, values, present)}
