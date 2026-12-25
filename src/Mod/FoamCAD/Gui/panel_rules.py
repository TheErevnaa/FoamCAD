# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Selection Rules dock: §12.8's predicate vocabulary, made reachable.

§12.8 lists eighteen families of predicate a rule-based named region must
support and closes with a requirement the GUI did not meet:

    Rules must be previewable and must report how many entities they match.

The engine has met the first half for some time -- `foamcad/semantic/rules.py`
registers a predicate for every family, `and`/`or`/`not` among them, and
`SelectionRuleDefinition.preview` is `evaluate` by construction. What was
missing was a way to *say* any of it. The Direct Edit toolbar offered one
predicate through a `QInputDialog` (pick a surface type), and its tooltip
admitted the rest were reachable only through the Facade's `rule=` parameter.
A capability reachable only by writing Python is, for a CAD user, not reachable.

Three decisions shape this file, and each is load-bearing rather than stylistic.

**The predicate list is read from the registry, never restated here.** The
selector is built from `registered_predicates()` and each term's parameter form
is built from that predicate's own dataclass fields. A hardcoded copy would
drift from the engine the first time a predicate gained a parameter, and the
drift would be silent: the form would keep offering the old field, the engine
would keep rejecting it, and the diagnosis would land on the user. It is also
how a predicate became unreachable in the first place -- the toolbar knew about
exactly one of them, because someone typed one in.

**Nothing here evaluates a predicate.** §3.5: the composed rule is serialized
to a dict and handed to `DIRECT.SELECT.RULE`, which is the only implementation
of what a rule means. A GUI that matched a face itself would be a second rule
engine, free to disagree with the certified one, and the disagreement would
reach the user as a selection they did not ask for. The panel does not even
call `Predicate.describe()`: the description shown after a preview is the one
the engine sent back, so what is on screen is the engine's reading of the rule
rather than the panel's.

**A predicate that cannot work here says so.** Offering all thirty-nine was
half the repair; the other half is that some of them read fields
`DIRECT.SELECT.RULE` cannot extract from a face -- an imported colour, a
layer, the feature that created it -- and will report 0 however the user fills
the form. §3.10 forbids presenting capability that is not there, so those
entries are marked in the picker and disclosed above their parameters. They are
*not* removed: the same predicate is perfectly matchable against an entity list
that carries the field, and deleting it from the vocabulary would trade an
overstatement for an understatement. Which ones they are is asked of the engine
(`unmatchable_predicates`), never listed here -- a list typed into a GUI would
go stale on the day a field starts being extracted, which is the day it matters.

**Preview is enforced, not offered.** The `Select the match` button stays
disabled until the rule in the tree has been previewed, and refuses if the rule
has changed since. This is the engine's own reasoning about `Predicate` being
frozen, applied one layer up: "previewing a rule and then applying a different
one is precisely the failure §12.8's preview requirement exists to prevent."
Selecting is the act here -- the handler changes no geometry, but it moves the
3D selection, and §12.8 wants the count seen before that happens.

The count is stated for every outcome including zero. A rule that matches
nothing is a real and frequently correct answer, and the failure mode worth
designing against is an empty table with no number under it, which reads as
"it worked" to everyone who sees it. Zero is therefore rendered as a sentence
and accompanied by the engine's own per-term `explain` breakdown, which is the
only thing that can say *which* term excluded everything.

Rendering follows `panel_query.py`'s idiom: walk the payload's own structure
rather than a hand-written column list per artifact kind, so a field the engine
starts reporting arrives on screen without this file learning about it.

Qt is imported lazily and defensively, as in `panel.py` and `panel_query.py`:
this module must import in a session with no GUI, because the unit suite runs
on bare CPython and the pure half of this file is where the rule is composed.
"""

from __future__ import annotations

import dataclasses

import FoamApp

try:  # FoamCAD imports this package as `Gui.` or flat, depending on the path
    from .commands import invoke, preview
except ImportError:  # pragma: no cover - flat import path
    from commands import invoke, preview  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
    from .number_box import number_spin_box
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]


#: Object name of the singleton dock. Looked up through Qt rather than held in
#: a module global, for the reason `panel._find_dock` documents: a dock the
#: user closed leaves a live Python wrapper over a dead C++ object.
DOCK_NAME = "FoamCADSelectionRules"

#: The one Facade command this panel speaks to. §12.8 rules are also reachable
#: through `SEM.RULE.EVALUATE`, which answers the same question for the naming
#: side; this panel drives the direct-edit row because its result is a *3D
#: selection*, which is what a user in the Direct Edit workspace asked for.
OPERATION = "DIRECT.SELECT.RULE"  # i18n-ok: operation id
#: A6-31: how long the rule panel waits after an edit before it previews the match.
LIVE_PREVIEW_MS = 400

#: A6-31: the predicate picker speaks plain language; the wire name stays the item data (and the tooltip).
PLAIN_KINDS = {
    "adjacent_to_volume": "Touches a volume region", "always": "Everything", "and": "All of (and)",
    "area_equals": "Area equals", "area_range": "Area between", "axis_parallel_to": "Axis parallel to",
    "bounding_box_side": "On a side of the bounding box", "centroid_near": "Centre near a point",
    "centroid_range": "Centre inside a box", "color": "Colour", "connected_to_region": "Touches a named region",
    "coplanar_with": "In the same plane as", "created_by_feature": "Made by a feature",
    "created_by_operation": "Made by an operation", "distance_from_axis": "Distance from an axis",
    "distance_from_body": "Distance from a body", "distance_from_plane": "Distance from a plane",
    "distance_from_point": "Distance from a point", "entity_type": "Kind of entity", "free_edges": "Has open edges",
    "has_tag": "Has a tag", "is_internal": "Inside the solid", "is_opening": "Is an opening", "label": "Label",
    "layer": "Layer", "length_range": "Length between", "loop_count": "Number of edge loops",
    "member_of_region": "Already in a named region", "normal_direction": "Faces a direction",
    "normal_parallel_to_axis": "Normal parallel to an axis", "not": "None of (not)", "or": "Any of (or)",
    "parent_body": "Belongs to a body", "parent_component": "Belongs to a component",
    "radius_equals": "Radius equals", "radius_range": "Radius between", "reference_in": "One of these faces",
    "surface_type": "Surface type", "tangent_to": "Tangent to",
}

#: Appended to a predicate that faces read from the model cannot answer (see `limitation_note`).
UNMEASURED_MARK = "  (not measured on faces)"


def plain_kind(kind) -> str:
    """'Area between' for 'area_range'; an unlisted wire name reads as words ('new_kind' -> 'New kind')."""
    kind = str(kind or "")
    plain = PLAIN_KINDS.get(kind)
    return tr(plain) if plain else kind.replace("_", " ").capitalize()  # i18n-ok: an unlabelled code

#: Marks a dataclass field with no default, distinct from a default of None --
#: `float | None = None` means "unconstrained" and must be omitted from the
#: wire form, while a field with no default must always be sent or
#: `Predicate.from_params` raises KeyError inside the handler.
_NO_DEFAULT = object()

#: The tree's columns. Term and parameters, because a rule is a tree of named
#: things and its shape is the point -- an `or` nested inside an `and` is the
#: whole difference between two rules that list the same predicates.
_COLUMNS = ("Term", "Parameters")


def _qt():  # pragma: no cover - requires a GUI session
    from PySide import QtCore, QtGui  # noqa: PLC0415 - FoamCAD's Qt shim

    return QtCore, QtGui


# ======================================================================
# The registry seam. Everything below reads the engine; nothing restates it.
# ======================================================================


def _rules():
    from foamcad.semantic import rules  # noqa: PLC0415

    return rules


def predicate_kinds() -> tuple[str, ...]:
    """Every predicate wire name this build registered (§12.8).

    Straight from `registered_predicates()`. The boolean combinators are in
    here too and are not special-cased: §12.8 lists "boolean combinations of
    rules" as one of its families, the engine registers `and`, `or` and `not`
    as predicates like any other, and treating them as a separate GUI concept
    would mean this file deciding what composes -- a decision the engine has
    already made and expressed as data.
    """
    return _rules().registered_predicates()


def unmatchable_kinds() -> tuple[str, ...]:
    """Predicate kinds that cannot match anything against `OPERATION`'s data.

    §3.10 forbids presenting a capability as available when it is not, and a
    predicate that reports 0 for every value the user can type is exactly that.
    Removing them would be the wrong repair -- the same predicate matches
    perfectly well against an entity list from an import, which carries the
    colour and label a face record does not -- so they stay in the vocabulary
    and the limitation is stated instead.

    The answer is the engine's, not this file's: `unmatchable_predicates`
    intersects each predicate's declared `reads` with the fields
    `entity_from_face_info` can fill. A list typed in here would be a second
    opinion about the engine's own data, free to go stale the day a field
    starts being extracted -- which is the day it would matter most.
    """
    rules = _rules()
    return rules.unmatchable_predicates(rules.FACE_EXTRACTION_FIELDS)


def limitation_note(kind: str) -> str:
    """The disclosure for *kind* against `OPERATION`'s data, or "" if there is none.

    Names the fields, because "this will not work" without them is an
    assertion the user cannot check. The sentence is assembled from the
    engine's `reads` declaration; this file supplies grammar, not judgement.
    """
    if kind not in unmatchable_kinds():
        return ""
    cls = _predicate_classes().get(kind)
    fields = ", ".join(getattr(cls, "reads", ()) or (tr("the field it reads"),))
    return (
        tr("'%s' reads %s, which %s does not extract from a face. The rule is "
        "valid and will be evaluated, but it will report 0 against this "
        "target whatever you enter here.") % (kind, fields, OPERATION)
    )


def _predicate_classes() -> dict:
    """Wire name -> predicate class, for the build's registered names only.

    Resolved by scanning the module for `Predicate` subclasses and reading the
    `kind` the registration decorator stamped on them, then keyed by
    `registered_predicates()`. A name the scan cannot resolve is still offered
    -- see `field_specs` -- because a predicate the engine will accept must not
    disappear from the builder just because this file could not introspect it.
    """
    rules = _rules()
    by_kind = {}
    for value in vars(rules).values():
        if (
            isinstance(value, type)
            and issubclass(value, rules.Predicate)
            and getattr(value, "kind", "")
        ):
            by_kind[value.kind] = value
    return {kind: by_kind[kind] for kind in predicate_kinds() if kind in by_kind}


def field_specs(kind: str) -> tuple:
    """`(name, declared_type, default)` for each parameter of *kind*.

    Read off the predicate's own dataclass fields, so the form offers exactly
    the parameters the certified predicate takes. An unresolvable kind yields
    an empty tuple, which the panel renders as "no parameters this file could
    read" rather than as "no parameters" -- the two are different claims.

    `declared_type` is the annotation *string* (this module and `rules.py` both
    use `from __future__ import annotations`), which is sufficient: the whole
    vocabulary is fourteen strings and `widget_kind` maps every one of them.
    """
    cls = _predicate_classes().get(kind)
    if cls is None:
        return ()
    specs = []
    for field in dataclasses.fields(cls):
        default = (
            _NO_DEFAULT if field.default is dataclasses.MISSING else field.default
        )
        specs.append((field.name, str(field.type), default))
    return tuple(specs)


def container_field(kind: str):
    """`(field_name, is_sequence)` if *kind* holds other predicates, else None.

    Derived from the field types rather than from a list of the three
    combinators, so a future predicate that takes a sub-predicate becomes a
    container in the tree without this file being edited. `not` takes one
    (`term: Predicate`); `and` and `or` take many (`terms: tuple[Predicate, ...]`).
    """
    for name, declared, _default in field_specs(kind):
        if declared == "Predicate":
            return (name, False)
        if declared.startswith("tuple[Predicate"):
            return (name, True)
    return None


def enum_values(declared: str) -> tuple:
    """The permitted values of an enum-typed parameter, or ().

    The engine's own enums (`EntityKind`, `SurfaceType`, `DirectionMode`,
    `BoxSide`) are the vocabulary, so a combo box cannot offer a value
    `parse_*` would refuse -- which is the difference between a control that
    builds rules and one that builds rules the engine rejects.
    """
    import enum  # noqa: PLC0415

    candidate = getattr(_rules(), declared, None)
    if isinstance(candidate, type) and issubclass(candidate, enum.Enum):
        return tuple(member.value for member in candidate)
    return ()


def widget_kind(declared: str) -> str:
    """Classify a declared type into the editor it needs.

    One of: `bool`, `int`, `float`, `optional_int`, `optional_float`, `text`,
    `vector`, `enum`, `text_list`, `predicate`, `predicates`, or `unknown`.
    `unknown` is a real outcome and is shown as such: a parameter this file
    cannot type is edited as text and labelled, rather than hidden, because a
    hidden parameter is a predicate the user cannot fully express.
    """
    if declared == "bool":
        return "bool"
    if declared == "int":
        return "int"
    if declared == "float":
        return "float"
    if declared == "int | None":
        return "optional_int"
    if declared == "float | None":
        return "optional_float"
    if declared == "str":
        return "text"
    if declared == "Vector":
        return "vector"
    if declared == "Predicate":
        return "predicate"
    if declared.startswith("tuple[Predicate"):
        return "predicates"
    if declared.startswith("tuple[str"):
        return "text_list"
    if enum_values(declared):
        return "enum"
    return "unknown"


# ======================================================================
# The rule under construction. Plain dicts, no Qt -- this is the part the
# unit suite exercises, because this is where a rule is actually composed.
# ======================================================================


#: The "Normal parallel to" choices of the quick filters -> DIRECT.SELECT.RULE normal_parallel_to.
#: Shown as tr(key), carried as item data (i18n-ok on the keys).
NORMAL_AXES = {"Any": None, "X axis": [1.0, 0.0, 0.0], "Y axis": [0.0, 1.0, 0.0],  # i18n-ok: tr() at use
               "Z axis": [0.0, 0.0, 1.0]}


#: BUG-2777: the "Internal faces" choices of the Advanced filters -> DIRECT.SELECT.RULE internal.
INTERNAL_CHOICES = {"Any": None, "Internal (bores)": True, "External": False}  # i18n-ok: tr() at use
#: The "Surface type" entry that sends nothing.
ANY_SURFACE = "Any"  # i18n-ok: tr() at use


def legacy_filters(max_area=0.0, normal_axis="Any", min_area=0.0, min_radius=0.0, max_radius=0.0,
                   internal="Any", surface_type=ANY_SURFACE) -> dict:
    """The quick filters as DIRECT.SELECT.RULE's own keys, ANDed with the rule.  Pure.

    `max_area` / `min_area` in mm^2 and `min_radius` / `max_radius` in mm (0 = no bound; a dimensionless area
    is read as mm^2 by the operation); `normal_axis` a NORMAL_AXES label; `internal` an INTERNAL_CHOICES label;
    `surface_type` a SurfaceType value or ANY_SURFACE.
    """
    from foamcad.cad.units import Quantity

    params = {}
    for key, value, unit in (("max_area", max_area, "mm^2"), ("min_area", min_area, "mm^2"),
                             ("min_radius", min_radius, "mm"), ("max_radius", max_radius, "mm")):
        if value and float(value) > 0:
            params[key] = Quantity(float(value), unit)
    vector = NORMAL_AXES.get(normal_axis)
    if vector is not None:
        params["normal_parallel_to"] = list(vector)
    if INTERNAL_CHOICES.get(internal) is not None:
        params["internal"] = INTERNAL_CHOICES[internal]
    if surface_type and surface_type != ANY_SURFACE:
        params["surface_type"] = str(surface_type)
    return params


def advanced_filters_set(min_area=0.0, min_radius=0.0, max_radius=0.0, internal="Any",
                         surface_type=ANY_SURFACE) -> bool:
    """Whether any Advanced filter holds a value that is sent (the collapsed group is then marked).  Pure."""
    return bool(legacy_filters(min_area=min_area, min_radius=min_radius, max_radius=max_radius,
                               internal=internal, surface_type=surface_type))


class RuleBuildError(ValueError):
    """The tree is not yet a rule the engine could parse.

    Raised only for structural gaps the engine would answer with a KeyError
    from inside a handler -- an empty `not`, an `and` with no terms. Never
    raised for a rule that is merely unlikely to match anything: judging that
    is the engine's job and its answer is a count, not an error.
    """


def new_node(kind: str) -> dict:
    """A fresh term of *kind*, with its parameters at their seeded values."""
    params = {}
    for name, declared, default in field_specs(kind):
        style = widget_kind(declared)
        if style in ("predicate", "predicates"):
            continue  # held as tree children, not as a parameter value
        params[name] = seed_value(declared, default)
    return {"kind": str(kind), "params": params, "children": []}


def seed_value(declared: str, default):
    """The value a freshly added term starts at.

    The predicate's own default wherever it has one -- so `free_edges` starts
    at 1 and `label` starts case-insensitive, exactly as the engine documents.
    Two seeds are this file's own and are worth stating:

      * An optional bound seeds to None, i.e. *unconstrained*, and is omitted
        from the wire form entirely. §12.8's ranges are half-open in practice
        ("area over 100 mm2"), and a builder that sent 0.0 for the bound the
        user did not fill in would narrow a rule behind their back.
      * A `Vector` seeds to (0, 0, 1) rather than the origin. The declared type
        cannot distinguish a direction from a point -- `normal_direction.direction`
        and `centroid_near.point` are both `Vector` -- and the predicates that
        take a direction refuse a zero-length one. (0, 0, 1) is valid for both
        readings, so no term opens in a state the engine would reject.
    """
    style = widget_kind(declared)
    if style in ("optional_int", "optional_float"):
        return None
    if default is not _NO_DEFAULT:
        if isinstance(default, tuple):
            return list(default)
        return getattr(default, "value", default)  # enums serialize by value
    if style == "bool":
        return False
    if style == "int":
        return 0
    if style == "float":
        return 0.0
    if style == "vector":
        return [0.0, 0.0, 1.0]
    if style == "enum":
        return enum_values(declared)[0]
    if style == "text_list":
        return []
    return ""


def node_to_dict(node) -> dict:
    """Serialize one term (and its subtree) to the engine's wire form.

    The inverse of what `predicate_from_dict` expects, and the only place this
    file decides anything about a rule's shape. Two rules govern it:

      * A `None` parameter is *omitted*, never sent as null. To the engine an
        absent bound and a null bound are the same thing, and omitting keeps
        the payload readable as the rule the user actually stated.
      * Everything else is sent, blank strings included. A blank `parent_body`
        name is a rule that matches nothing, and the honest way to report that
        is the engine's count of zero with its per-term breakdown -- not a
        refusal invented here, which would be this file deciding what a rule
        means.
    """
    kind = str(node["kind"])
    payload = {"predicate": kind}

    holder = container_field(kind)
    for name, declared, _default in field_specs(kind):
        if widget_kind(declared) in ("predicate", "predicates"):
            continue
        value = node.get("params", {}).get(name, _NO_DEFAULT)
        if value is _NO_DEFAULT or value is None:
            continue
        payload[name] = value

    if holder is None:
        return payload

    name, is_sequence = holder
    children = [node_to_dict(child) for child in node.get("children", ())]
    if is_sequence:
        # An empty `and` is `always` and an empty `or` is `never`; both are
        # documented engine behaviour, so an empty combinator is a rule, not a
        # mistake, and is sent as written.
        payload[name] = children
    elif len(children) == 1:
        payload[name] = children[0]
    else:
        raise RuleBuildError(
            "'%s' takes exactly one term and has %d; add one term under it, or "
            "remove the extras" % (kind, len(children))
        )
    return payload


def rule_dict(node, entity_kind: str = "face", name: str = "") -> dict:
    """The `rule=` payload for `DIRECT.SELECT.RULE`.

    A full `SelectionRuleDefinition` mapping rather than a bare predicate: the
    handler accepts either, but the definition form is the one that carries the
    entity kind, so the rule that reaches the engine says what it selects
    instead of inheriting a default from the call site.
    """
    return {
        "predicate": node_to_dict(node),
        "entity_kind": str(entity_kind),
        "name": str(name),
    }


def node_summary(node) -> str:
    """A one-line rendering of a term's own parameters, for the tree.

    Deliberately *not* `Predicate.describe()`. Constructing an engine predicate
    to label a half-built tree would put a second describer in the GUI and give
    it a chance to disagree with the one that answers the preview; the
    authoritative sentence is `payload["description"]`, which arrives from the
    engine after a preview and is shown above the tree. This is a draft label
    for a draft rule, and it says only what the user typed.
    """
    parts = []
    for name, declared, _default in field_specs(str(node["kind"])):
        if widget_kind(declared) in ("predicate", "predicates"):
            continue
        value = node.get("params", {}).get(name, _NO_DEFAULT)
        if value is _NO_DEFAULT:
            continue
        if value is None:
            parts.append("%s=any" % name)  # unconstrained, not "empty"; i18n-ok: rule syntax
        elif isinstance(value, (list, tuple)):
            parts.append("%s=[%s]" % (name, ", ".join(str(v) for v in value)))
        elif isinstance(value, bool):
            parts.append("%s=%s" % (name, "true" if value else "false"))  # i18n-ok: rule syntax
        else:
            parts.append("%s=%s" % (name, value))
    return ", ".join(parts)


# ======================================================================
# Reporting the match. Pure, and unit-tested for that reason -- this is
# where a result could most easily be made to read as more than it is.
# ======================================================================


def match_headline(payload) -> str:
    """§12.8's "must report how many entities they match", as a sentence.

    Zero is stated in words rather than implied by an empty list. An empty
    table under no number reads as "it worked" to every user who has ever seen
    one, and a rule that matched nothing is the single most common thing a
    half-written rule does.
    """
    count = int(payload.get("count", 0) or 0)
    evaluated = int(payload.get("evaluated", 0) or 0)
    target = payload.get("target") or tr("(no target)")
    if evaluated == 0:
        return (
            tr("0 of 0 entities on %s. The rule was evaluated against nothing, so "
               "the count says nothing about the rule.") % (target,)
        )
    if count == 0:
        return (
            tr("0 of %d entity(ies) on %s match. The rule is valid and selects "
               "nothing; the term breakdown below says which term excluded "
               "everything.") % (evaluated, target)
        )
    return tr("%d of %d entity(ies) on %s match.") % (count, evaluated, target)


def explain_lines(payload) -> list:
    """The engine's per-term admission counts, one line each.

    `SelectionRuleDefinition.explain` reports, for every leaf term, how many
    candidates that term would admit on its own. It is the only thing that can
    diagnose an empty preview -- without it a user cannot tell whether the area
    range or the surface type is the term that excluded everything -- so the
    panel always asks for it and always shows it.
    """
    explain = payload.get("explain") or {}
    terms = explain.get("terms") or []
    if not terms:
        return []
    lines = [
        tr("%d candidate(s), %d of the declared entity kind:")
        % (
            int(explain.get("candidates", 0) or 0),
            int(explain.get("of_declared_kind", 0) or 0),
        )
    ]
    for term in terms:
        lines.append(
            tr("  %s admits %s on its own -- %s")
            % (
                term.get("predicate", "?"),
                term.get("admits", "?"),
                term.get("description", ""),
            )
        )
    return lines


def result_lines(result) -> list:
    """What the Facade said, before any payload is read.

    A dry run comes back PLANNED, not COMMITTED, so `succeeded` is False for
    every preview and must never be reported as a failure. A rule the engine
    refuses comes back ROLLED_BACK carrying its own message, and that message
    is shown verbatim: the engine's wording of why a rule is malformed is
    better than any this file could paraphrase, and paraphrasing it would put a
    second opinion about rule validity in the GUI.
    """
    if result is None:
        return [tr("no active document: there is nothing to evaluate a rule against")]
    lines = ["%s -- %s" % (result.command_id, result.status.value)]
    if result.message:
        lines.append(result.message)
    for warning in result.warnings:
        lines.append(tr("warning: %s") % warning)
    return lines


def match_payload(result):
    """The `selection_rule` artifact, or None if the command produced none."""
    if result is None:
        return None
    for artifact in result.artifacts:
        if artifact.kind == "selection_rule":
            return artifact.payload
    return None


# ======================================================================
# The dock
# ======================================================================


def show_rules_panel(target=""):  # pragma: no cover - requires a GUI session
    """Open (or focus) the Selection Rules dock, optionally on a target object."""
    QtCore, QtGui = _qt()
    import FoamGui  # noqa: PLC0415

    window = FoamGui.getMainWindow()
    if window is None:
        return None

    dock = window.findChild(QtGui.QDockWidget, DOCK_NAME)
    if dock is None:
        dock = _build(window)
        from .dock_style import add_right_dock  # noqa: PLC0415

        add_right_dock(window, dock)

    dock.show()
    dock.raise_()
    if target:
        dock._foamcad_target.setText(str(target))
        _invalidate_preview(dock)
    return dock


def _build(window):  # pragma: no cover - requires a GUI session
    """Construct the dock and its widgets, once."""
    QtCore, QtGui = _qt()

    dock = QtGui.QDockWidget(tr("FoamCAD Selection Rules"), window)
    dock.setObjectName(DOCK_NAME)
    body = QtGui.QWidget(dock)
    layout = QtGui.QVBoxLayout(body)

    form = QtGui.QFormLayout()

    target = QtGui.QLineEdit(body)
    target.setPlaceholderText(tr("Body or solid to search"))
    target.setToolTip(
        tr("The rule looks at the faces of one object. Pick it in the 3D view (the button beside this "
        "box), or type its name.")
    )
    # A6-31: a pick box. Pressed, it takes the next object picked in the 3D view (or the current
    # selection at once) and releases itself.
    from_selection = QtGui.QPushButton(tr("Pick in view"), body)
    from_selection.setObjectName("FoamCADRulesPickTarget")
    from_selection.setCheckable(True)
    from_selection.setToolTip(tr("Take the target from the next pick in the 3D view"))
    target_row = QtGui.QHBoxLayout()
    target_row.addWidget(target, 1)
    target_row.addWidget(from_selection)
    form.addRow(tr("Target"), target_row)

    entity_kind = QtGui.QComboBox(body)
    # From the engine's own EntityKind (§12.7: named selections may target
    # faces, edges, bodies, ...). The command supplies face records, so a rule
    # declaring another kind evaluates against them and reports 0 -- which the
    # explain breakdown states as `of_declared_kind: 0` rather than leaving the
    # user to guess.
    for value in enum_values("EntityKind"):
        entity_kind.addItem(tr(value), value)
    index = entity_kind.findData("face")
    if index >= 0:
        entity_kind.setCurrentIndex(index)
    entity_kind.setToolTip(
        tr("What the rule selects. %s extracts face records, so a rule declaring "
        "another entity kind will report a match of 0 against them.") % OPERATION
    )
    form.addRow(tr("Entity kind"), entity_kind)

    rule_name = QtGui.QLineEdit(body)
    rule_name.setPlaceholderText(tr("optional; travels with the rule"))
    form.addRow(tr("Rule name"), rule_name)

    # Quick filters: DIRECT.SELECT.RULE's own max_area / normal_parallel_to keys, ANDed with the
    # tree below.  The tree can say the same with area and normal predicates; these are one field
    # each for the two questions asked most.
    max_area = number_spin_box(body)
    max_area.setObjectName("FoamCADRulesMaxArea")
    max_area.setRange(0.0, 1.0e12)
    max_area.setDecimals(3)
    max_area.setSuffix(" mm^2")
    max_area.setSpecialValueText(tr("no limit"))
    max_area.setToolTip(tr("Only faces smaller than this area match (max_area). 'no limit' sends nothing."))
    form.addRow(tr("Faces smaller than"), max_area)
    normal_axis = QtGui.QComboBox(body)
    normal_axis.setObjectName("FoamCADRulesNormalAxis")
    for label in NORMAL_AXES:
        normal_axis.addItem(tr(label), label)
    normal_axis.setToolTip(tr("Only faces whose normal is parallel to this axis, either sense "
                           "(normal_parallel_to)."))
    form.addRow(tr("Normal parallel to"), normal_axis)
    layout.addLayout(form)

    # BUG-2777: the operation's other filters, in a collapsed Advanced group marked when one is set.
    advanced_toggle = QtGui.QToolButton(body)
    advanced_toggle.setObjectName("FoamCADRulesAdvanced")
    advanced_toggle.setCheckable(True)
    advanced_toggle.setChecked(False)
    advanced_toggle.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
    advanced_toggle.setArrowType(QtCore.Qt.RightArrow)
    advanced_toggle.setText(tr("Advanced filters"))
    advanced_toggle.setStyleSheet("QToolButton { border: none; }")
    layout.addWidget(advanced_toggle)
    advanced_box = QtGui.QWidget(body)
    advanced_box.setObjectName("FoamCADRulesAdvancedBox")
    advanced_form = QtGui.QFormLayout(advanced_box)
    advanced_form.setContentsMargins(12, 0, 0, 0)

    def bound(name, unit, tip):
        spin = number_spin_box(advanced_box)
        spin.setObjectName(name)
        spin.setRange(0.0, 1.0e12)
        spin.setDecimals(3)
        spin.setSuffix(" " + unit)
        spin.setSpecialValueText(tr("no limit"))
        spin.setToolTip(tip)
        return spin

    min_area = bound("FoamCADRulesMinArea", "mm^2",
                     tr("Only faces larger than this area match (min_area). 'no limit' sends nothing."))
    advanced_form.addRow(tr("Faces larger than"), min_area)
    min_radius = bound("FoamCADRulesMinRadius", "mm",
                       tr("Only faces with a radius of at least this match (min_radius); a face without a radius "
                          "(a plane) never matches a radius bound."))
    advanced_form.addRow(tr("Radius at least"), min_radius)
    max_radius = bound("FoamCADRulesMaxRadius", "mm", tr("Only faces with a radius up to this match (max_radius)."))
    advanced_form.addRow(tr("Radius at most"), max_radius)
    internal = QtGui.QComboBox(advanced_box)
    internal.setObjectName("FoamCADRulesInternal")
    for label in INTERNAL_CHOICES:
        internal.addItem(tr(label), label)
    internal.setToolTip(tr("Keep only internal (bore) faces, or only external ones (internal)."))
    advanced_form.addRow(tr("Internal faces"), internal)
    surface_type = QtGui.QComboBox(advanced_box)
    surface_type.setObjectName("FoamCADRulesSurfaceType")
    surface_type.addItem(tr(ANY_SURFACE), ANY_SURFACE)
    for value in enum_values("SurfaceType"):
        surface_type.addItem(tr(value), value)
    surface_type.setToolTip(tr("Only faces of this surface type (surface_type)."))
    advanced_form.addRow(tr("Surface type"), surface_type)
    advanced_box.setVisible(False)
    layout.addWidget(advanced_box)

    def advanced_shown(on):
        advanced_toggle.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)
        advanced_box.setVisible(bool(on))

    advanced_toggle.toggled.connect(advanced_shown)

    tree = QtGui.QTreeWidget(body)
    tree.setColumnCount(len(_COLUMNS))
    tree.setHeaderLabels([tr(c) for c in _COLUMNS])
    tree.setEditTriggers(QtGui.QAbstractItemView.NoEditTriggers)
    tree.setSelectionMode(QtGui.QAbstractItemView.SingleSelection)
    layout.addWidget(tree)

    kind_row = QtGui.QHBoxLayout()
    kind_box = QtGui.QComboBox(body)
    dead = set(unmatchable_kinds())
    for index, kind in enumerate(predicate_kinds()):
        # Marked in the list itself, not only once the term has been added.
        # §3.10: a user choosing between predicates is choosing between
        # capabilities, and one that cannot answer against this target has to
        # say so while the choice is still being made. Still offered -- the
        # same predicate works against an entity list that carries the field.
        label = plain_kind(kind) + (tr(UNMEASURED_MARK) if kind in dead else "")
        kind_box.addItem(label, kind)
        kind_box.setItemData(index, limitation_note(kind) or kind, QtCore.Qt.ToolTipRole)
    kind_box.setToolTip(
        tr("The condition to add. 'All of', 'Any of' and 'None of' combine the conditions you add "
        "under them. Entries marked 'not measured on faces' need data a face read from the model "
        "does not carry; they are valid but match nothing here.")
    )
    add_button = QtGui.QPushButton(tr("Add term"), body)
    remove_button = QtGui.QPushButton(tr("Remove term"), body)
    kind_row.addWidget(kind_box, 1)
    kind_row.addWidget(add_button)
    kind_row.addWidget(remove_button)
    layout.addLayout(kind_row)

    editor_label = QtGui.QLabel("", body)
    editor_label.setWordWrap(True)
    layout.addWidget(editor_label)

    editor_host = QtGui.QWidget(body)
    QtGui.QFormLayout(editor_host)
    layout.addWidget(editor_host)

    headline = QtGui.QLabel(tr("No preview yet. Nothing has been selected."), body)
    headline.setWordWrap(True)
    headline.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
    layout.addWidget(headline)

    detail = QtGui.QTreeWidget(body)
    detail.setColumnCount(len(_COLUMNS))
    detail.setHeaderLabels([tr("Field"), tr("Value")])
    detail.setEditTriggers(QtGui.QAbstractItemView.NoEditTriggers)
    layout.addWidget(detail)

    buttons = QtGui.QHBoxLayout()
    preview_button = QtGui.QPushButton(tr("Preview"), body)
    preview_button.setToolTip(
        tr("Evaluate the rule without acting on it (a dry run through the same "
        "handler that applies it). Changes nothing, moves nothing, and reports "
        "how many entities match.")
    )
    apply_button = QtGui.QPushButton(tr("Select the match"), body)
    apply_button.setToolTip(
        tr("Reflect the previewed match into the 3D selection. No geometry "
        "changes. Enabled only for a rule that has been previewed as it "
        "currently stands.")
    )
    apply_button.setEnabled(False)
    copy_button = QtGui.QPushButton(tr("Copy rule JSON"), body)
    copy_button.setToolTip(
        tr("The rule exactly as it is sent, for pasting into a Facade call's "
        "rule= parameter or a bug report.")
    )
    region_button = QtGui.QPushButton(tr("Create region from match"), body)
    region_button.setObjectName("FoamCADRuleCreateRegion")
    region_button.setToolTip(
        tr("Name the previewed match as one surface region (one undo step), "
        "called by the rule name when it has one.")
    )
    region_button.setEnabled(False)
    save_button = QtGui.QPushButton(tr("Save as selection"), body)
    save_button.setObjectName("FoamCADRuleSaveSelection")
    save_button.setToolTip(tr("Keep the previewed match as a saved selection that remembers this rule "
                           "(one undo step), called by the rule name when it has one."))
    save_button.setEnabled(False)
    buttons.addWidget(preview_button)
    buttons.addWidget(apply_button)
    buttons.addWidget(region_button)
    buttons.addWidget(save_button)
    buttons.addWidget(copy_button)
    layout.addLayout(buttons)

    dock.setWidget(body)
    dock._foamcad_target = target
    dock._foamcad_entity_kind = entity_kind
    dock._foamcad_rule_name = rule_name
    dock._foamcad_max_area = max_area
    dock._foamcad_normal_axis = normal_axis
    dock._foamcad_min_area = min_area
    dock._foamcad_min_radius = min_radius
    dock._foamcad_max_radius = max_radius
    dock._foamcad_internal = internal
    dock._foamcad_surface_type = surface_type
    dock._foamcad_advanced_toggle = advanced_toggle
    # BUG-2777: the operation key each control sets, as the options panel names its fields (ui_state "field")
    dock._foamcad_fields = {"target": target, "entity_kind": entity_kind, "name": rule_name,
                            "max_area": max_area, "normal_parallel_to": normal_axis, "min_area": min_area,
                            "min_radius": min_radius, "max_radius": max_radius, "internal": internal,
                            "surface_type": surface_type}
    dock._foamcad_tree = tree
    dock._foamcad_kind_box = kind_box
    dock._foamcad_editor_label = editor_label
    dock._foamcad_editor_host = editor_host
    dock._foamcad_editors = {}
    dock._foamcad_editing = None
    dock._foamcad_headline = headline
    dock._foamcad_detail = detail
    dock._foamcad_apply = apply_button
    dock._foamcad_region_button = region_button
    dock._foamcad_save_button = save_button
    dock._foamcad_pick_target = from_selection
    dock._foamcad_previewed = None
    dock._foamcad_asked = None
    dock._foamcad_landed = None
    dock._foamcad_match = None
    # A6-31: the match follows the rule as it is edited (debounced, as the options panel does);
    # the Preview button stays for an immediate run.
    live = QtCore.QTimer(dock)
    live.setSingleShot(True)
    live.setInterval(LIVE_PREVIEW_MS)
    live.timeout.connect(lambda: preview_rule(dock, live=True))
    dock._foamcad_live_preview = live

    # The root is an `and` with no terms, which the engine documents as
    # `always`: an unconstrained rule selects everything of its entity kind,
    # which is what a user who has not yet stated a condition should see when
    # they press Preview. Starting from `never` would make the first preview a
    # lie about the geometry.
    dock._foamcad_root = new_node("and")
    _rebuild_tree(dock)

    tree.currentItemChanged.connect(
        lambda current, previous: _on_term_changed(dock, current, previous)
    )
    add_button.clicked.connect(lambda: _add_term(dock))
    remove_button.clicked.connect(lambda: _remove_term(dock))
    from_selection.toggled.connect(lambda on: _arm_target_pick(dock, on))
    preview_button.clicked.connect(lambda: preview_rule(dock))
    apply_button.clicked.connect(lambda: apply_rule(dock))
    region_button.clicked.connect(lambda: create_region_from_match(dock))
    save_button.clicked.connect(lambda: save_match_as_selection(dock))
    copy_button.clicked.connect(lambda: _copy_rule(dock))
    entity_kind.currentIndexChanged.connect(lambda *_: _invalidate_preview(dock))
    rule_name.textChanged.connect(lambda *_: _invalidate_preview(dock))
    max_area.valueChanged.connect(lambda *_: _invalidate_preview(dock))
    normal_axis.currentIndexChanged.connect(lambda *_: _invalidate_preview(dock))
    for spin in (min_area, min_radius, max_radius):
        spin.valueChanged.connect(lambda *_: (_mark_advanced(dock), _invalidate_preview(dock)))
    for combo in (internal, surface_type):
        combo.currentIndexChanged.connect(lambda *_: (_mark_advanced(dock), _invalidate_preview(dock)))
    target.textChanged.connect(lambda *_: _invalidate_preview(dock))
    # The first tree build ran before these connections existed, so the root's
    # form was never shown. Show it now: a panel that opens with an empty
    # parameter area reads as "this term takes no parameters".
    _show_form(dock, dock._foamcad_root)
    return dock


# -- the tree ----------------------------------------------------------


def node_at(root, path):
    """The node *path* addresses, or None. Pure.

    A term is identified by its position in the tree -- `(0, 2)` is the third
    child of the first -- rather than by holding the dict itself in the Qt
    item. That is not a style preference: `QTreeWidgetItem.setData` round-trips
    a Python dict through a QVariant, and the object that comes back out is a
    *copy*. Storing the node there meant every edit landed on a copy and the
    rule the user could see was not the rule that got sent, which is precisely
    the failure a preview cannot catch -- the preview would have evaluated the
    same wrong rule.
    """
    node = root
    for index in path:
        children = node.get("children", ())
        if index >= len(children):
            return None
        node = children[index]
    return node


def _rebuild_tree(dock, select=()):  # pragma: no cover - requires a GUI session
    """Redraw the tree from the node model and reselect the term at *select*.

    Rebuilt wholesale rather than patched. The model is a handful of nested
    dicts and a rule is a small tree; a partial update that got out of step
    with the model would produce a rule whose displayed shape is not the shape
    that gets sent.
    """
    QtCore, QtGui = _qt()
    tree = dock._foamcad_tree
    tree.blockSignals(True)
    tree.clear()

    chosen = [None]

    def _add(parent, node, path):
        item = QtGui.QTreeWidgetItem(parent, [plain_kind(node["kind"]), node_summary(node)])  # A6-31
        item.setData(0, QtCore.Qt.UserRole, list(path))
        item.setExpanded(True)
        if tuple(path) == tuple(select):
            chosen[0] = item
        for index, child in enumerate(node.get("children", ())):
            _add(item, child, path + (index,))
        return item

    _add(tree, dock._foamcad_root, ())
    tree.blockSignals(False)
    tree.setCurrentItem(chosen[0] or tree.topLevelItem(0))
    for column in range(len(_COLUMNS)):
        tree.resizeColumnToContents(column)


def _path_of(item):  # pragma: no cover - requires a GUI session
    QtCore, _ = _qt()
    if item is None:
        return None
    stored = item.data(0, QtCore.Qt.UserRole)
    return tuple(stored) if stored is not None else ()


def _current_path(dock):  # pragma: no cover - requires a GUI session
    return _path_of(dock._foamcad_tree.currentItem())


def _current_node(dock):  # pragma: no cover - requires a GUI session
    path = _current_path(dock)
    return node_at(dock._foamcad_root, path) if path is not None else None


def can_accept(node) -> bool:
    """Whether another term can be added under *node*. Pure.

    Arity, not just containerhood. `not` takes exactly one term, and a builder
    that let a second one be dropped into it would produce a tree the engine
    cannot parse -- which is the "control that builds rules the engine will
    reject" failure, arrived at one click at a time.
    """
    holder = container_field(str(node["kind"]))
    if holder is None:
        return False
    _name, is_sequence = holder
    return bool(is_sequence) or not node.get("children")


def insertion_path(root, path):
    """Where a term added while *path* is selected actually goes. Pure.

    Walks up from the selected term to the nearest ancestor that can take
    another operand. Selecting an `or` and adding puts the term inside it;
    selecting one of its operands and adding puts the next one beside that
    operand, which is what "add another alternative" means when a user is
    looking at the first one. A full `not` is stepped over for the same reason.
    Returns None only if nothing in the ancestry can hold a term.
    """
    path = tuple(path or ())
    while True:
        node = node_at(root, path)
        if node is not None and can_accept(node):
            return path
        if not path:
            return None
        path = path[:-1]


def _add_term(dock):  # pragma: no cover - requires a GUI session
    """Add the selected predicate kind, where `insertion_path` says it goes."""
    _collect_form(dock)
    kind = dock._foamcad_kind_box.currentData() or dock._foamcad_kind_box.currentText()
    path = insertion_path(dock._foamcad_root, _current_path(dock))
    if path is None:
        dock._foamcad_headline.setText(
            tr("Nothing in the selected branch can hold another term. Add an "
            "'and' or 'or' first, then add terms under it.")
        )
        return

    parent = node_at(dock._foamcad_root, path)
    parent.setdefault("children", []).append(new_node(str(kind)))
    _invalidate_preview(dock)
    _rebuild_tree(dock, select=path + (len(parent["children"]) - 1,))


def _remove_term(dock):  # pragma: no cover - requires a GUI session
    path = _current_path(dock)
    if not path:
        dock._foamcad_headline.setText(
            tr("The root term is the rule; it cannot be removed. Change what it "
            "holds instead.")
        )
        return
    parent = node_at(dock._foamcad_root, path[:-1])
    if parent is not None:
        del parent["children"][path[-1]]
    dock._foamcad_editing = None
    _invalidate_preview(dock)
    _rebuild_tree(dock, select=path[:-1])


def _on_term_changed(dock, current, previous):  # pragma: no cover - GUI session
    """Write the form back into the term it was editing, then show the next.

    Write-back on navigation rather than a signal per widget: a spin box that
    updates the model on every keystroke would invalidate the preview halfway
    through a typed number, and the preview state is what gates the apply.
    """
    path = _path_of(previous)
    node = node_at(dock._foamcad_root, path) if path is not None else None
    if node is not None:
        _collect_form(dock, node)
        previous.setText(1, node_summary(node))
    path = _path_of(current)
    _show_form(dock, node_at(dock._foamcad_root, path) if path is not None else None)


# -- the parameter form ------------------------------------------------


def _show_form(dock, node):  # pragma: no cover - requires a GUI session
    """Build the editor for *node* from its predicate's own fields."""
    _, QtGui = _qt()
    host = dock._foamcad_editor_host
    layout = host.layout()
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
    dock._foamcad_editors = {}
    dock._foamcad_editing = node

    if node is None:
        dock._foamcad_editor_label.setText("")
        return

    kind = str(node["kind"])
    specs = field_specs(kind)
    holder = container_field(kind)
    if holder is not None:
        dock._foamcad_editor_label.setText(
            tr("'%s' combines the terms under it in the tree (§12.8: boolean "
            "combinations of rules).") % kind
        )
    elif not specs:
        # Either the predicate genuinely takes no parameters, or this file
        # could not read its fields. Both are stated, because "no parameters"
        # and "no parameters I could find" are different claims (§3.10).
        dock._foamcad_editor_label.setText(
            tr("'%s' takes no parameters that could be read from the engine's "
            "registry.") % kind
        )
    else:
        dock._foamcad_editor_label.setText(tr("Parameters of '%s':") % kind)

    # Stated again over the form the user is about to fill in. The picker's
    # marker is easy to pass without reading; a sentence above the fields they
    # are typing into is where the disclosure has to land for it to have been
    # made (§3.10).
    note = limitation_note(kind)
    if note:
        dock._foamcad_editor_label.setText(
            "%s\n%s" % (dock._foamcad_editor_label.text(), note)
        )

    for name, declared, _default in specs:
        style = widget_kind(declared)
        if style in ("predicate", "predicates"):
            continue
        widget = _editor(host, style, declared, node["params"].get(name))
        if widget is None:
            continue
        label = name
        if style == "unknown":
            # Named rather than hidden. A parameter the form cannot type is
            # still a parameter the engine takes, and a user who can only edit
            # it as text can still express the predicate.
            label = tr("%s (%s, as text)") % (name, declared)
        elif style in ("optional_int", "optional_float"):
            label = tr("%s (unticked = unconstrained)") % name
        layout.addRow(label, widget)
        dock._foamcad_editors[name] = (style, widget)
        # Touching an editor retires the preview immediately, rather than at
        # the next write-back. The apply gate holds either way -- it recomposes
        # and compares before acting -- but a button that stays enabled over a
        # rule that has changed is an affordance saying "this count is still
        # yours", and it is not.
        _on_change(style, widget, lambda *_: _invalidate_preview(dock))


def _editor(parent, style, declared, value):  # pragma: no cover - GUI session
    """One widget (or composite) for one parameter."""
    _, QtGui = _qt()

    if style == "bool":
        box = QtGui.QCheckBox(parent)
        box.setChecked(bool(value))
        return box

    if style == "enum":
        combo = QtGui.QComboBox(parent)
        for option in enum_values(declared):
            combo.addItem(tr(option), option)
        index = combo.findData(value)
        combo.setCurrentIndex(index if index >= 0 else 0)
        return combo

    if style in ("int", "float", "optional_int", "optional_float"):
        row = QtGui.QWidget(parent)
        line = QtGui.QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        optional = style.startswith("optional")
        if style.endswith("int"):
            spin = QtGui.QSpinBox(row)
            spin.setRange(-1000000, 1000000)
        else:
            spin = number_spin_box(row)
            # Six decimals and a wide range: §6.3 asks for exact entry, and the
            # engine's own tolerances live at 1e-6, so a spin box that could
            # not express one would make a tolerance uneditable.
            spin.setDecimals(6)
            spin.setRange(-1.0e9, 1.0e9)
        if optional:
            tick = QtGui.QCheckBox(tr("constrain"), row)
            tick.setChecked(value is not None)
            spin.setEnabled(value is not None)
            tick.toggled.connect(spin.setEnabled)
            line.addWidget(tick)
            row._foamcad_tick = tick
        spin.setValue(float(value) if value is not None else 0.0)
        line.addWidget(spin, 1)
        row._foamcad_spin = spin
        return row

    if style == "vector":
        row = QtGui.QWidget(parent)
        line = QtGui.QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        spins = []
        current = list(value or (0.0, 0.0, 0.0))
        while len(current) < 3:
            current.append(0.0)
        for index in range(3):
            spin = number_spin_box(row)
            spin.setDecimals(6)
            spin.setRange(-1.0e9, 1.0e9)
            spin.setValue(float(current[index]))
            line.addWidget(spin, 1)
            spins.append(spin)
        row._foamcad_spins = spins
        return row

    if style == "text_list":
        edit = QtGui.QLineEdit(parent)
        edit.setPlaceholderText(tr("comma separated"))
        edit.setText(", ".join(str(v) for v in (value or ())))
        return edit

    edit = QtGui.QLineEdit(parent)
    edit.setText("" if value is None else str(value))
    return edit


def _on_change(style, widget, slot):  # pragma: no cover - requires a GUI session
    """Connect *slot* to whatever "this editor changed" means for its style."""
    if style == "bool":
        widget.toggled.connect(slot)
    elif style == "enum":
        widget.currentIndexChanged.connect(slot)
    elif style in ("int", "float", "optional_int", "optional_float"):
        widget._foamcad_spin.valueChanged.connect(slot)
        tick = getattr(widget, "_foamcad_tick", None)
        if tick is not None:
            tick.toggled.connect(slot)
    elif style == "vector":
        for spin in widget._foamcad_spins:
            spin.valueChanged.connect(slot)
    else:
        widget.textChanged.connect(slot)


def _collect_form(dock, node=None):  # pragma: no cover - requires a GUI session
    """Read the visible editors back into the node they belong to.

    Only a value that actually changed retires the preview. Reading the form
    back happens on every navigation and before every action, so invalidating
    unconditionally would mean clicking a term to look at it disabled the
    apply -- and a gate that fires when nothing changed is a gate users learn
    to work around.
    """
    node = node if node is not None else dock._foamcad_editing
    if node is None:
        return
    changed = False
    for name, (style, widget) in dock._foamcad_editors.items():
        value = _editor_value(style, widget)
        if node["params"].get(name, _NO_DEFAULT) != value:
            node["params"][name] = value
            changed = True
    if changed:
        _invalidate_preview(dock)


def _editor_value(style, widget):  # pragma: no cover - requires a GUI session
    if style == "bool":
        return bool(widget.isChecked())
    if style == "enum":
        return widget.currentData() or widget.currentText()
    if style in ("optional_int", "optional_float"):
        tick = getattr(widget, "_foamcad_tick", None)
        if tick is not None and not tick.isChecked():
            return None  # unconstrained; omitted from the wire form entirely
        value = widget._foamcad_spin.value()
        return int(value) if style.endswith("int") else float(value)
    if style == "int":
        return int(widget._foamcad_spin.value())
    if style == "float":
        return float(widget._foamcad_spin.value())
    if style == "vector":
        return [float(spin.value()) for spin in widget._foamcad_spins]
    if style == "text_list":
        return [part.strip() for part in widget.text().split(",") if part.strip()]
    return widget.text()


# -- preview, apply, and the count -------------------------------------


def _invalidate_preview(dock):  # pragma: no cover - requires a GUI session
    """Any change to the rule retires the preview that approved it."""
    dock._foamcad_previewed = None
    dock._foamcad_asked = None  # BUG-2629: a preview still in flight is for the old rule
    dock._foamcad_apply.setEnabled(False)
    if getattr(dock, "_foamcad_region_button", None) is not None:
        dock._foamcad_match = None
        dock._foamcad_region_button.setEnabled(False)
    if getattr(dock, "_foamcad_save_button", None) is not None:
        dock._foamcad_save_button.setEnabled(False)
    if getattr(dock, "_foamcad_live_preview", None) is not None:
        dock._foamcad_live_preview.start()


def _advanced(dock) -> dict:  # pragma: no cover - requires a GUI session
    return {"min_area": dock._foamcad_min_area.value(), "min_radius": dock._foamcad_min_radius.value(),
            "max_radius": dock._foamcad_max_radius.value(), "internal": dock._foamcad_internal.currentData(),
            "surface_type": dock._foamcad_surface_type.currentData()}


def _mark_advanced(dock):  # pragma: no cover - requires a GUI session
    """The collapsed Advanced group says so when it holds a filter that is sent."""
    dock._foamcad_advanced_toggle.setText(
        tr("Advanced filters (set)") if advanced_filters_set(**_advanced(dock)) else tr("Advanced filters"))


def _quick_filters(dock) -> dict:  # pragma: no cover - requires a GUI session
    return legacy_filters(dock._foamcad_max_area.value(), dock._foamcad_normal_axis.currentData(), **_advanced(dock))


def _compose(dock):  # pragma: no cover - requires a GUI session
    """The rule as it currently stands, or None with the reason on screen."""
    _collect_form(dock)
    try:
        return rule_dict(
            dock._foamcad_root,
            entity_kind=dock._foamcad_entity_kind.currentData()
            or dock._foamcad_entity_kind.currentText(),
            name=dock._foamcad_rule_name.text().strip(),
        )
    except RuleBuildError as exc:
        dock._foamcad_headline.setText(tr("The rule is not complete: %s") % kernel_words(exc))
        return None


def live_repeat(asked, in_flight, landed, revision):
    """BUG-2647: what the debounced live preview does with the request `asked` (target, rule, filters).

    "skip" when that exact request is in flight or landed and still current (`in_flight`); "reuse" when it is the
    one whose result last landed, on the same document revision (an edit that left the rule as it was); "run"
    otherwise. Only a run puts "calculating" on the headline, so an unchanged rule never flickers."""
    if in_flight is not None and in_flight == asked:
        return "skip"
    if landed is not None and landed[0] == asked and revision is not None and landed[1] == revision:
        return "reuse"
    return "run"


def _revision():  # pragma: no cover - requires a GUI session
    """(document, head revision) of the active document: a landed result is only reused on the revision it read."""
    try:
        from .commands import session
    except ImportError:  # pragma: no cover - flat import path
        from commands import session  # type: ignore[no-redef]
    doc = FoamApp.ActiveDocument
    try:
        return (doc.Name, session(doc).head) if doc is not None else None
    except Exception:  # noqa: BLE001 - no facade for this document: never reuse
        return None


def preview_rule(dock=None, live=False):  # pragma: no cover - requires a GUI session
    """§12.8: preview the rule and report how many entities it matches.

    A DRY_RUN through `Gui.commands.preview`, which is the same handler the
    apply runs -- §15.2's dry run exists so a panel does not have to write a
    second evaluation to show one, and a preview implemented separately from
    the application is a preview that can disagree with it.

    `live` is the debounced preview the rule's edits start (A6-31); an explicit
    Preview stops it, so it cannot land after the click and replace its answer
    (BUG-2647).
    """
    dock = dock if dock is not None else _dock()
    if dock is None:
        return None
    timer = getattr(dock, "_foamcad_live_preview", None)
    if timer is not None:
        timer.stop()

    rule = _compose(dock)
    if rule is None:
        return None

    target = dock._foamcad_target.text().strip()
    if not target:
        dock._foamcad_headline.setText(
            tr("No target. The rule looks at the faces of one object: press Pick in view "
            "and click it, or type its name.")
        )
        return None

    filters = _quick_filters(dock)
    # BUG-2629: the rule reads every face (4 s on the 2,172-face pavilion), so the dry run goes to the preview lane's
    # worker process and the answer arrives in `completed`; only the request still current when it lands is shown.
    asked = (target, _canonical(rule), repr(sorted(filters.items())))
    if live:
        landed = getattr(dock, "_foamcad_landed", None)
        action = live_repeat(asked, dock._foamcad_asked, landed, _revision() if landed is not None else None)
        if action == "skip":
            return None
        if action == "reuse":
            dock._foamcad_asked = asked
            _preview_landed(dock, target, asked, landed[2])
            return landed[2]
    dock._foamcad_asked = asked

    def completed(result):
        try:
            current = dock._foamcad_asked is asked
        except RuntimeError:  # the dock was deleted meanwhile
            return
        if current:
            _preview_landed(dock, target, asked, result)

    def pending(text):
        try:
            dock._foamcad_headline.setText(text)
            dock._foamcad_headline.repaint()
        except RuntimeError:
            pass

    try:
        from .preview_jobs import asynchronous
    except ImportError:  # pragma: no cover - flat import path
        from preview_jobs import asynchronous  # type: ignore[no-redef]
    from foamcad.facade.envelope import LifecycleState

    with asynchronous(completed, pending):
        result = preview(OPERATION, target=target, rule=rule, explain=True, **filters)
    if result is not None and result.status is LifecycleState.RUNNING:
        dock._foamcad_headline.setText(kernel_words(result.message))
        return result
    _preview_landed(dock, target, asked, result)
    return result


def _preview_landed(dock, target, asked, result):  # pragma: no cover - requires a GUI session
    """Show a finished rule preview and, when it produced a match, approve exactly that rule for Apply."""
    _render_result(dock, result)
    dock._foamcad_landed = (asked, _revision(), result)  # BUG-2647: an unchanged rule's live preview reuses it
    payload = match_payload(result)
    if payload is not None:
        # The exact rule this count belongs to, so the apply can refuse if the
        # user edits the tree afterwards.
        dock._foamcad_previewed = asked
        dock._foamcad_apply.setEnabled(True)
        dock._foamcad_match = (target, payload)
        dock._foamcad_region_button.setEnabled(bool(match_members(target, payload)))
        if getattr(dock, "_foamcad_save_button", None) is not None:
            dock._foamcad_save_button.setEnabled(bool(match_members(target, payload)))
    done = getattr(dock, "_foamcad_preview_done", None)
    if done is not None:  # the live checks read the final outcome here
        done(result)


def match_members(target, payload) -> list:
    """`Object.FaceN` members of a rule match, for SEM.SURFACE.CREATE."""
    target = str((payload or {}).get("target") or target or "")
    return ["%s.%s" % (target, ref) for ref in (payload or {}).get("faces", ()) if str(ref).startswith("Face")]


def create_region_from_match(dock=None):  # pragma: no cover - requires a GUI session
    """A6-31: name the previewed match as one surface region (one operation, one undo step)."""
    dock = dock if dock is not None else _dock()
    if dock is None or dock._foamcad_match is None:
        return None
    target, payload = dock._foamcad_match
    members = match_members(target, payload)
    if not members:
        dock._foamcad_headline.setText(tr("The match has no faces to name."))
        return None
    name = dock._foamcad_rule_name.text().strip() or "Rule match"  # i18n-ok: region name sent

    def done(result):
        if result is not None and getattr(result, "succeeded", False):
            dock._foamcad_headline.setText(tr("Named %d face(s) as region '%s'.") % (len(members), name))
        elif result is not None:
            dock._foamcad_headline.setText(tr("Region not created: %s") % kernel_words(result.message or result.status))

    return invoke("SEM.SURFACE.CREATE", name=name, members=members, then=done)


def save_selection_params(name, members, rule) -> dict:
    """A6-31: SEM.SELECTION.SAVE parameters for a previewed match: its faces and the rule they came from."""
    return {"name": str(name or "").strip() or tr("Rule selection"), "members": list(members), "rule": rule}


def save_match_as_selection(dock=None):  # pragma: no cover - requires a GUI session
    """A6-31: keep the previewed match as a saved selection with its rule (one operation, one undo step)."""
    dock = dock if dock is not None else _dock()
    if dock is None or dock._foamcad_match is None:
        return None
    target, payload = dock._foamcad_match
    members = match_members(target, payload)
    rule = payload.get("rule")  # BUG-4785: the rule the preview ran, its quick filters included
    if not members or rule is None:
        dock._foamcad_headline.setText(tr("Preview a rule that matches faces first."))
        return None
    params = save_selection_params(dock._foamcad_rule_name.text(), members, rule)

    def done(result):
        if result is not None and getattr(result, "succeeded", False):
            dock._foamcad_headline.setText(tr("Saved %d face(s) as selection '%s'.") % (len(members), params["name"]))
        elif result is not None:
            dock._foamcad_headline.setText(tr("Selection not saved: %s") % kernel_words(
                result.message or result.status))

    return invoke("SEM.SELECTION.SAVE", then=done, **params)


_TARGET_PICK = [None]


def _arm_target_pick(dock, on):  # pragma: no cover - requires a GUI session
    """A6-31 pick box: the current selection fills the target at once; else the next pick does."""
    import FoamGui  # noqa: PLC0415

    if _TARGET_PICK[0] is not None:
        FoamGui.Selection.removeObserver(_TARGET_PICK[0])
        _TARGET_PICK[0] = None
    if not on:
        return
    if FoamGui.Selection.getSelection():
        _fill_from_selection(dock)
        dock._foamcad_pick_target.setChecked(False)
        return
    dock._foamcad_headline.setText(tr("Click the object to search in the 3D view."))
    QtCore, _ = _qt()

    class _TargetPick:
        def addSelection(self, *_args):  # noqa: N802 - FoamCAD API
            # Leave the observer callback first: the release removes this observer.
            QtCore.QTimer.singleShot(0, lambda: (_fill_from_selection(dock),
                                                 dock._foamcad_pick_target.setChecked(False)))

    _TARGET_PICK[0] = _TargetPick()
    FoamGui.Selection.addObserver(_TARGET_PICK[0])


def apply_rule(dock=None):  # pragma: no cover - requires a GUI session
    """Run the rule for real and reflect the match into the 3D selection.

    Changes no geometry -- `DIRECT.SELECT.RULE` is read-only -- but moving the
    selection is the act §12.8 wants a count seen before, so this refuses a
    rule that is not the previewed one.
    """
    import FoamGui  # noqa: PLC0415

    dock = dock if dock is not None else _dock()
    if dock is None:
        return None

    # Read the approval *before* composing: composing reads the form back, and
    # an edit still sitting in a widget must retire the approval it was not
    # part of.
    approved = dock._foamcad_previewed
    rule = _compose(dock)
    if rule is None:
        return None
    target = dock._foamcad_target.text().strip()

    filters = _quick_filters(dock)
    if approved != (target, _canonical(rule), repr(sorted(filters.items()))):
        _invalidate_preview(dock)
        dock._foamcad_headline.setText(
            tr("The rule has changed since the preview. Preview it again: a count "
            "you approved for a different rule has approved nothing (§12.8).")
        )
        return None

    doc = FoamApp.ActiveDocument

    def done(result):   # 2D.2: once its worker ends
        _render_result(dock, result)
        payload = match_payload(result)
        if payload is None or doc is not FoamApp.ActiveDocument:   # F-17-1
            return

        obj = doc.getObject(payload.get("target", "")) if doc is not None else None
        FoamGui.Selection.clearSelection()
        if obj is None:
            return
        for reference in payload.get("faces", ()):
            FoamGui.Selection.addSelection(doc.Name, obj.Name, str(reference))
        FoamApp.Console.PrintMessage(
            "[FoamCAD] Select by Rule: %s selected in the 3D view\n"
            % (match_headline(payload),)
        )

    return invoke(OPERATION, target=target, rule=rule, explain=True, then=done, **filters)


def _render_result(dock, result):  # pragma: no cover - requires a GUI session
    """Put the outcome on screen: the count first, then everything else."""
    detail = dock._foamcad_detail
    detail.clear()

    payload = match_payload(result)
    lines = list(result_lines(result))
    if payload is None:
        # Deliberately no rows. An empty tree under a failed command would read
        # as "the rule matched nothing", which is a different and false claim.
        lines.append(tr(
            "No match was produced, so there is no count. The rule was not "
            "evaluated; nothing above is a statement about the geometry."
        ))
        dock._foamcad_headline.setText("\n".join(lines))
        return

    lines.insert(0, match_headline(payload))
    if payload.get("description"):
        # The engine's own reading of the rule, not the panel's.
        lines.insert(1, tr("rule as the engine read it: %s") % payload["description"])
    lines.extend(explain_lines(payload))
    dock._foamcad_headline.setText("\n".join(lines))

    _render(detail, {k: v for k, v in payload.items() if k != "explain"})
    for column in range(2):
        detail.resizeColumnToContents(column)


def _render(parent, value, key=""):  # pragma: no cover - requires a GUI session
    """Put *value* under *parent*, following the payload's own structure.

    The `panel_query.py` idiom, and for the same reason: a renderer with a
    hand-written field list can only show what its author thought to list, so a
    field the engine starts reporting -- a diff after a reinvoke, a statistic --
    would be dropped on its way to the screen.
    """
    _, QtGui = _qt()

    if isinstance(value, dict):
        item = QtGui.QTreeWidgetItem(parent, [key, ""]) if key else parent
        for name in value:
            _render(item, value[name], name)
        return item
    if isinstance(value, (list, tuple)):
        item = QtGui.QTreeWidgetItem(parent, ["%s (%d)" % (key, len(value)), ""])
        for index, entry in enumerate(value):
            if isinstance(entry, dict):
                _render(item, entry, "[%d]" % index)
            else:
                QtGui.QTreeWidgetItem(item, ["[%d]" % index, _text(entry)])
        return item
    return QtGui.QTreeWidgetItem(parent, [key, _text(value)])


def _text(value):
    """A scalar as display text, distinguishing absent from empty.

    `None` is `(none)` rather than a blank cell: in these payloads it means
    "not measured", and a blank cell reads as zero.
    """
    if value is None:
        return tr("(none)")
    if isinstance(value, bool):
        return tr("true") if value else tr("false")
    return str(value)


def _canonical(rule):
    """A stable text form of a rule, for comparing two of them.

    Sorted keys, so two dicts that differ only in insertion order compare
    equal. What must *not* compare equal is two rules that would select
    different faces, which is why this is the whole rule and not a hash of the
    predicate kinds in it.
    """
    import json  # noqa: PLC0415

    return json.dumps(rule, sort_keys=True, default=str)


def _dock():  # pragma: no cover - requires a GUI session
    _, QtGui = _qt()
    import FoamGui  # noqa: PLC0415

    window = FoamGui.getMainWindow()
    return window.findChild(QtGui.QDockWidget, DOCK_NAME) if window else None


def _fill_from_selection(dock):  # pragma: no cover - requires a GUI session
    """Put the first selected object in the target box.

    Reading the 3D selection is interaction, which is the GUI's own job. What
    the rule then means for that object is still decided behind the Facade.
    """
    import FoamGui  # noqa: PLC0415

    selection = FoamGui.Selection.getSelection()
    if not selection:
        dock._foamcad_headline.setText(tr("Nothing is selected in the 3D view."))
        return
    dock._foamcad_target.setText(selection[0].Name)


def _copy_rule(dock):  # pragma: no cover - requires a GUI session
    """Put the composed rule on the clipboard, exactly as it is sent."""
    import json  # noqa: PLC0415

    _, QtGui = _qt()
    rule = _compose(dock)
    if rule is None:
        return
    QtGui.QApplication.clipboard().setText(json.dumps(rule, indent=2, default=str))
    FoamApp.Console.PrintMessage(
        "[FoamCAD] Select by Rule: the rule was copied to the clipboard. It is "
        "the rule= parameter of %s.\n" % OPERATION
    )
