# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI commands for the Parameters workspace (Master Plan §5.5, FC8).

§5.5's purpose is "expose and manage geometry variables", and until now the
capability matrix promised nine `PARAM.*` rows with `gui=required` behind zero
buttons. That is the §3.10 failure stated the other way round: a matrix that
claims a GUI surface which does not exist is as dishonest as a toolbar that
claims certification it does not have.

Same rule as `commands.py`, which this file sits beside rather than inside
(`discover_family_commands` merges it): **a command collects input and calls
`invoke`.** There is no expression evaluation here, no unit arithmetic, and no
reading of the parameter registry behind the Facade's back. The parameter table
the panel renders is `Facade.parameters()` -- §15.9's read model, the Facade's
own statement of what is registered -- for the same reason the Feature Browser
renders `feature_tree()` instead of walking `doc.Objects` (§3.5, §15.9). It is
a read: refreshing the dock commits nothing and advances no revision, which is
why it is no longer `PARAM.STUDY_CONTRACT`'s payload. That is a command, and
merely looking at the table used to cost a revision.

Two rows in this family need more than a thin wrapper, and both are handled in
`panel_param.py` where the Qt lives:

  * **`PARAM.BIND.DIRECT_EDIT`** is `review_required` and carries a certified
    refusal path (corpus/param/bind_direct_edit). A §14.4 binding is refused at
    *bind* time when the node does not carry the named property, because a
    study binds once and sweeps for hours -- a refusal deferred to the first
    design point arrives after the setup it was meant to catch. The GUI shows
    that refusal in a modal dialog at the moment of binding, and shows §14.4's
    "not recovered CAD intent" warning even when the bind succeeds.

  * **`PARAM.SET` and `PARAM.REGENERATE`** declare `semantic_impact=modifies`.
    §3.8 forbids silent geometry modification, so neither runs without first
    telling the user which parameters move, which document properties they
    drive, and which of them are declared as possibly changing topology.
    Regenerate additionally brackets the rebuild with `PARAM.COMPARE`, which is
    §3.8's "before/after measurements" taken by the committed query rather than
    measured in the GUI.

The pure helpers at the top of this file are presentation only -- they choose a
payload type, format a number the Facade computed, or write a sentence. They
are deliberately free of FoamCAD so the disclosure logic is testable on a bare
interpreter (`Test/test_param_gui.py`).

Architecture Contract 7: Gui-side. `foamcad/` must never import this.
"""

from __future__ import annotations

import re

import FoamApp
import FoamGui

from foamcad.facade import Quantity

# FoamCAD's import path varies: `discover_family_commands` imports this module
# as `Gui.commands_param` when the package is on the path and as bare
# `commands_param` when only `Gui/` is. The relative form has to come first --
# under the package it is the one that resolves to the same module object the
# rest of the GUI already holds.
try:  # pragma: no cover - exercised by whichever path FoamCAD takes
    from .commands import _FoamCADCommand, invoke, session, session_if_ready
except ImportError:  # pragma: no cover
    from commands import _FoamCADCommand, invoke, session, session_if_ready
try:  # pragma: no cover
    from .statusbar import user_warning
except ImportError:  # pragma: no cover
    from statusbar import user_warning
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]


# ----------------------------------------------------------- pure helpers
#
# Presentation, not logic. Nothing below evaluates a formula, converts a unit,
# or decides whether an operation may run -- those answers all come from behind
# the Facade, and a second opinion formed here is exactly what §3.5 forbids.

#: Units the value entry offers, per §14.2 dimension. Every string is a key of
#: `foamcad.cad.units`'s conversion tables; the panel puts the chosen one in a
#: Quantity and never converts anything itself, so "1 in" becomes 25.4 mm in
#: the one place that knows the factor.
UNITS_BY_DIMENSION: dict[str, tuple[str, ...]] = {  # i18n-ok: unit symbols
    "length": ("mm", "cm", "m", "in", "ft"),
    "angle": ("deg", "rad"),
    "area": ("mm2", "cm2", "m2", "in2"),
    "volume": ("mm3", "cm3", "m3", "in3"),
    "scalar": ("", "count", "ratio"),
}


def canonical_unit(row: dict) -> str:
    """The unit a parameter's stored value is actually in.

    Not `row["unit"]`, and the difference matters. `unit` is what the author
    wrote; `value` is what `param/handlers._canonical` stored, which is always
    FoamCAD's own -- millimetres for a length, degrees for an angle. A
    parameter authored in inches has `unit="in"` and `value=25.4`, so labelling
    that value "in" would misreport it by a factor of 25.4 without a single
    arithmetic operation being performed anywhere.
    """
    return UNITS_BY_DIMENSION.get(
        str(row.get("dimension", "")) or "scalar", ("",)
    )[0]


def units_for(row: dict) -> tuple[str, ...]:
    """The unit choices for entering a value, canonical first.

    Canonical first because the field opens on the current value, which is
    stored canonically (see `canonical_unit`). The rest are offered because
    entry in inches is genuinely useful and costs nothing: the string goes into
    a Quantity and `foamcad.cad.units` resolves it.
    """
    return UNITS_BY_DIMENSION.get(str(row.get("dimension", "")) or "scalar", ("",))


def value_payload(row: dict, raw, unit: str = ""):
    """The value to send for `row`, typed as its §14.2 parameter type.

    A dimensional value rides in a Quantity so `foamcad.cad.units` resolves it
    (Contract A.3). A count, a flag, or a category does not: `Quantity(3,
    "count")` for a boolean would be noise, and `Parameter.coerce` refuses a
    float where an integer was declared rather than rounding it into a design
    point nobody chose.
    """
    kind = str(row.get("type", "continuous"))
    if kind == "boolean":
        return bool(raw)
    if kind == "integer":
        return int(raw)
    if kind == "categorical":
        return str(raw)
    return Quantity(float(raw), unit or canonical_unit(row))


def cell_value(row: dict, text: str):
    """`(payload, display)` for a value typed into the Parameters table.

    TI-F-018: the table cell is the entry field, so what the Set and Generate
    Variant dialogs read off a spin box and a unit combo is read off one
    string: ``70``, ``70 mm``, ``2 in``. A unit must be one `units_for` offers
    and is handed over unconverted, as the dialogs did (Contract A.3).
    Raises ValueError with the reason for anything else.
    """
    kind = str(row.get("type", "continuous"))
    words = str(text).split()
    if not words:
        raise ValueError(tr("enter a value"))
    if kind == "boolean":
        flag = words[0].lower()
        if flag not in ("true", "false", "yes", "no", "on", "off", "1", "0"):
            raise ValueError(tr("enter true or false"))
        value = flag in ("true", "yes", "on", "1")
        return value, str(value)
    if kind == "categorical":
        choice = " ".join(words)
        choices = [str(c) for c in row.get("choices", ())]
        if choices and choice not in choices:
            raise ValueError(tr("choose one of: %s") % ", ".join(choices))
        return choice, choice
    from .number_box import cell_text  # noqa: PLC0415

    words = re.sub(r"^([-+]?[0-9.]+(?:[eE][-+]?[0-9]+)?)(?=[^\s0-9.])", r"\1 ", cell_text(text)).split()  # 70mm
    if kind == "integer":
        if len(words) != 1 or not re.fullmatch("[-+]?[0-9]+", words[0]):
            raise ValueError(tr("enter a whole number"))
        return int(words[0]), words[0]
    if len(words) > 2:
        raise ValueError(tr("enter a number and an optional unit"))
    unit = words[1] if len(words) == 2 else canonical_unit(row)
    allowed = units_for(row)
    if unit not in allowed:
        raise ValueError(tr("unit must be one of: %s") % ", ".join(u or "(none)" for u in allowed))
    try:
        number = float(words[0])
    except ValueError:
        raise ValueError(tr("'{text}' is not a number.").format(text=words[0])) from None
    return value_payload(row, number, unit), "%g %s" % (number, unit or "(dimensionless)")


def editability(row: dict) -> tuple[bool, str]:
    """Whether a parameter may be given a value, and why not when it may not.

    §14.1 makes an expression-driven parameter one the user must not edit
    directly, and the Feature Browser already marks those with a "Driven by"
    column. Offering a control that wrote over a formula would be the same
    defect with a spin box on it: the next evaluation reverts the value and the
    user is left believing they set it.
    """
    formula = str(row.get("formula", ""))
    if formula:
        return False, (
            tr("driven by the formula %r; change the formula, or the parameters it "
            "reads (§14.1)") % (formula,)
        )
    return True, ""


def rename_payload(row: dict, text: str):
    """PARAM.RENAME parameters for a Parameter cell typed in place, or None when nothing changes (BUG-2331).

    The parameter is named by its id (or export name): the display name being replaced is the one
    thing about it that is about to stop identifying it.
    """
    new_name = str(text).strip()
    if not new_name or new_name == str(row.get("display_name", "")).strip():
        return None
    return {"parameter": str(row.get("param_id") or row.get("export_name", "")), "new_name": new_name}


#: Units a batch line may carry after its number: every dimensional unit the value entry offers (`units_for`).
_BATCH_UNITS = {unit for dimension, units in UNITS_BY_DIMENSION.items() if dimension != "scalar" for unit in units}
_BATCH_NUMBER = re.compile(r"^([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*([A-Za-z][A-Za-z0-9]*)?$")
_BATCH_DIMENSION = re.compile(r"\s*\[\s*([A-Za-z]+)\s*\]\s*$")


def batch_entries(text: str) -> list[dict]:
    """PARAM.REGISTER.BATCH entries from the panel's batch box, one parameter per line (BUG-2329).

    ``width = 40 mm`` registers a value (with its unit), ``depth = 2*width + 10 mm`` a formula; a
    trailing ``[length]`` names the dimension (a formula's is otherwise left to the handler). Blank lines
    and ``#`` comments are skipped. Raises ValueError naming the line for anything else, so one bad line
    sends nothing -- as the operation itself registers all or none.
    """
    entries: list[dict] = []
    seen: set[str] = set()
    for number, line in enumerate(str(text).splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        name, equals, rhs = line.partition("=")
        name, rhs = name.strip(), rhs.strip()
        if not equals or not name or not rhs:
            raise ValueError(tr("line %d: write name = value (or name = formula)") % number)
        if name.lower() in seen:
            raise ValueError(tr("line %d: %s is named twice") % (number, name))
        seen.add(name.lower())
        entry: dict = {"name": name}
        dimension = _BATCH_DIMENSION.search(rhs)
        if dimension:
            if dimension.group(1).lower() not in UNITS_BY_DIMENSION:
                raise ValueError(tr("line %d: dimension must be one of: %s") % (number, ", ".join(UNITS_BY_DIMENSION)))
            entry["dimension"] = dimension.group(1).lower()
            rhs = rhs[:dimension.start()].strip()
        literal = _BATCH_NUMBER.match(rhs)
        if literal and (literal.group(2) is None or literal.group(2) in _BATCH_UNITS):
            value, unit = float(literal.group(1)), literal.group(2)
            entry["value"] = Quantity(value, unit) if unit else value
        else:
            entry["formula"] = rhs
        entries.append(entry)
    if not entries:
        raise ValueError(tr("type one parameter per line, e.g. width = 40 mm"))
    return entries


def binding_summary(row: dict) -> str:
    """One line naming what a parameter actually writes to."""
    binding = row.get("binding") or {}
    kind = str(binding.get("kind", "none"))
    if kind == "none":
        return tr("unbound")
    return "%s -> %s.%s" % (
        kind,
        binding.get("object_name", "?"),
        binding.get("target", "?"),
    )


def change_disclosure(rows: list[dict], design_point: dict) -> list[str]:
    """§3.8, in sentences: what this operation is about to change.

    `design_point` maps export name -> the new value *as the user wrote it*,
    unit included, because the current value is canonical and the new one need
    not be. Printing "12.0 -> 1.0" for a millimetre becoming an inch would be a
    disclosure that misleads more than silence.

    Every line is a restatement of something the Facade already said in the
    study contract -- the current value, the binding, the topology
    declaration. Nothing here predicts geometry; a GUI that predicted the
    rebuilt shape would be the second implementation §3.5 forbids, and it would
    be the one that drifts.
    """
    by_name = {str(r.get("export_name", "")): r for r in rows}
    lines: list[str] = []

    for name in sorted(design_point):
        row = by_name.get(name, {})
        lines.append(
            "%s: %s %s -> %s"
            % (
                row.get("display_name", name),
                row.get("value", "?"),
                canonical_unit(row),
                design_point[name],
            )
        )
        lines.append(tr("    writes: %s") % binding_summary(row))
        if row.get("may_change_topology"):
            lines.append(tr(
                "    declared as possibly changing topology: named regions may "
                "need review before this point can be published (§12.15)"
            ))
        if row.get("may_invalidate_names"):
            lines.append(tr(
                "    declared as possibly invalidating names: a critical "
                "boundary name may not survive this point"
            ))
        if row.get("requires_remeshing"):
            lines.append(tr("    requires remeshing downstream"))

    driven = sorted(
        str(r.get("display_name", "")) for r in rows if r.get("formula")
    )
    if driven:
        lines.append(
            tr("re-evaluated from their formulas: %s") % ", ".join(driven)
        )
    return lines


def comparison_lines(payload: dict) -> list[str]:
    """Render a `geometry_comparison` artifact. Formatting only -- no measuring.

    The deltas were computed by `PARAM.COMPARE` against a snapshot it also
    took. Recomputing a volume here to "check" it would produce a second number
    with no authority, and the first time the two disagreed the user would have
    no way to tell which was the model.
    """
    lines: list[str] = []
    for name in sorted(payload.get("objects", {})):
        delta = payload["objects"][name]
        if "status" in delta and len(delta) == 1:
            lines.append("%s: %s" % (name, tr(delta["status"])))
            continue
        lines.append(
            (tr("%s: %s  dV %+.6g mm^3  dA %+.6g mm^2  faces %+d  TOPOLOGY CHANGED")
             if delta.get("topology_changed") else tr("%s: %s  dV %+.6g mm^3  dA %+.6g mm^2  faces %+d"))
            % (
                name,
                delta.get("status", "?"),
                delta.get("volume_delta_mm3", 0.0),
                delta.get("area_delta_mm2", 0.0),
                delta.get("face_delta", 0),
            )
        )
    for sem_id in sorted(payload.get("regions", {})):
        drift = payload["regions"][sem_id]
        if "status" in drift and len(drift) == 1:
            lines.append(tr("region %s: %s") % (sem_id, drift["status"]))
            continue
        lines.append(
            tr("region %s: members %+d  area %+.6g mm^2  (%s)")
            % (
                sem_id,
                drift.get("member_delta", 0),
                drift.get("area_delta_mm2", 0.0),
                drift.get("review_state", "?"),
            )
        )
    if not lines:
        lines.append(tr("no measurable difference"))
    return lines


def artifact_payload(result, kind: str) -> dict | None:
    """The payload of `result`'s first artifact of `kind`, or None.

    By kind rather than by index: a handler that grows a second artifact would
    otherwise silently start feeding the panel the wrong dictionary.
    """
    for artifact in getattr(result, "artifacts", ()) or ():
        if getattr(artifact, "kind", "") == kind:
            return artifact.payload
    return None


def outcome_text(result) -> str:
    """One line describing what a CommandResult actually did.

    `CommandResult` has no `ok`: it has `succeeded`, `needs_review`, and a
    status that distinguishes a rollback from a review. Collapsing the three
    into a boolean is how a revision that entered review gets reported as
    committed.
    """
    if result is None:
        return tr("no active document")
    if result.succeeded:
        return tr("committed")
    if result.needs_review:
        return tr("requires review — %s") % (kernel_words(result.message) or tr("see the report view"),)
    return "%s — %s" % (
        getattr(result.status, "value", result.status),
        result.message or tr("see the report view"),
    )


# ---------------------------------------------------------------- commands


def _capability(operation_id: str):
    registry = getattr(FoamApp, "__foamcad_capabilities__", None)
    if registry is None or operation_id not in registry:
        return None
    return registry.get(operation_id)


class _ParamCommand(_FoamCADCommand):
    """Base for the Parameters workspace commands.

    Availability and the §3.10 certification disclosure are `_FoamCADCommand`'s
    and are inherited rather than restated. What is added is a *different*
    fact: whether the row is certified for unattended execution. A parameter
    operation is the one a user is most likely to hand to a sweep, and
    `PARAM.BIND.DIRECT_EDIT` is `review_required` -- certified for a human at a
    GUI, not for a study running overnight. The wording is the registry's own,
    so there is one statement of it rather than a paraphrase that can drift.
    """

    def GetResources(self):
        resources = super().GetResources()
        capability = _capability(self.operation_id)
        if capability is not None and not capability.is_automation_safe:
            registry = getattr(FoamApp, "__foamcad_capabilities__", None)
            _, reason = registry.is_permitted(self.operation_id, actor="study")
            resources["ToolTip"] = "%s\n\n%s" % (resources["ToolTip"], reason)
        return resources


class _PanelCommand(_ParamCommand):
    """A command whose whole body is "open this dialog"."""

    #: Name of the `panel_param` entry point to call.
    entry_point = ""

    def Activated(self):  # pragma: no cover - requires a GUI session
        try:
            from .panel_param import entry_points  # noqa: PLC0415
        except ImportError:  # pragma: no cover
            from panel_param import entry_points  # noqa: PLC0415

        entry_points()[self.entry_point]()


class ParametersPanel(_PanelCommand):
    operation_id = "PARAM.REGISTER"
    menu_text = "Parameters Panel"
    tool_tip = (
        "Open the Parameters panel: every registered parameter with its range, "
        "formula, binding, and topology declaration (§5.5)"
    )
    entry_point = "panel"


class RegisterParameter(_PanelCommand):
    operation_id = "PARAM.REGISTER"
    menu_text = "Register Parameter"
    tool_tip = (
        "Declare a geometry variable with its unit, range, formula, and impact "
        "(§14.2)"
    )
    entry_point = "register"


class ReplaceParameter(_PanelCommand):
    operation_id = "PARAM.REPLACE"
    menu_text = "Edit Parameter Definition"
    tool_tip = (
        "Change a registered parameter's formula, range, default, choices, "
        "constraints, or description. Its name, type and binding stay (§14.2)."
    )
    entry_point = "replace"


class UnregisterParameter(_PanelCommand):
    operation_id = "PARAM.UNREGISTER"
    menu_text = "Unregister Parameter"
    tool_tip = (
        "Remove a registered parameter and its binding. The value it drove "
        "stays in the model (§14.2)."
    )
    entry_point = "unregister"


class RegisterBatch(_PanelCommand):
    operation_id = "PARAM.REGISTER.BATCH"
    menu_text = "Register Several"
    tool_tip = (
        "Register many parameters at once: one per line in the Parameters panel, "
        "e.g. width = 40 mm or depth = 2*width. All are registered in one undo "
        "step, or none is (BUG-2329)."
    )
    icon_key = "registerbatch"  # BUG-4726: its own picture, not Paste's
    entry_point = "register_batch"


class RenameParameter(_PanelCommand):
    operation_id = "PARAM.RENAME"
    menu_text = "Rename Parameter"
    tool_tip = (
        "Rename the selected parameter in place in the Parameters panel (F2 or "
        "double-click its name). Its export name follows; bindings and "
        "formulas keep working (BUG-2331)."
    )
    icon_key = "renameexport"
    entry_point = "rename"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return super().IsActive() and registered_parameter_count(poll=True) > 0


class BindProperty(_PanelCommand):
    operation_id = "PARAM.BIND.PROPERTY"
    menu_text = "Bind Property"
    tool_tip = (
        "Drive a document property with a parameter — pad length, pocket "
        "depth, revolve angle, fillet radius (§14.1)"
    )
    entry_point = "bind_property"


class BindSketch(_PanelCommand):
    operation_id = "PARAM.BIND.SKETCH"
    menu_text = "Bind Sketch Constraint"
    tool_tip = (
        "Drive a named sketch constraint with a parameter. Only named "
        "constraints can be driven: an index moves when the sketch is edited "
        "(§14.1)"
    )
    entry_point = "bind_sketch"


class BindSpreadsheet(_PanelCommand):
    operation_id = "PARAM.BIND.SPREADSHEET"
    menu_text = "Bind Spreadsheet Alias"
    tool_tip = "Drive a spreadsheet alias with a parameter (§14.1)"
    entry_point = "bind_spreadsheet"


class BindDirectEdit(_PanelCommand):
    """§14.4's binding, with its refusal in front of the user.

    The dialog behind this button is the one place in the family that must
    argue rather than merely collect: it offers only the properties the
    selected node actually carries, it says in the panel that this is a
    FoamCAD parameter wrapped around a direct edit rather than recovered CAD
    intent, and it puts a refusal in a modal box instead of the report view.

    That last part is the point of the whole row. The refusal is certified at
    bind time (corpus/param/bind_direct_edit/*_refused_at_bind), and a refusal
    printed to a console the user is not reading is, for a study that then runs
    for six hours, the same as no refusal at all.
    """

    operation_id = "PARAM.BIND.DIRECT_EDIT"
    menu_text = "Bind Direct Edit"
    tool_tip = (
        "Wrap a parameter around a direct edit's dimension (§14.4). The "
        "imported model has no feature tree: this drives the direct-edit "
        "record FoamCAD added, not recovered design intent."
    )
    entry_point = "bind_direct_edit"


def registered_parameter_count(poll=False) -> int:
    """How many parameters the active document has registered; 0 with no document.

    The ribbon asks on its 350 ms refresh, so this reads the cached Facade's
    registry and builds nothing but the rows' count (STALE-TOOLS row 49).
    With *poll* (the ribbon's IsActive), a document whose session is not built
    yet counts 0 while its history restores in slices (BUG-4523).
    """
    document = FoamApp.ActiveDocument
    if document is None:
        return 0
    facade = session_if_ready(document) if poll else session(document)
    return len(facade.parameters()) if facade is not None else 0


NO_PARAMETERS = "Register a parameter first (Parameters > Register)"


class _NeedsParameter(_PanelCommand):
    """A panel command that edits a parameter's value, so it needs one to exist."""

    def unavailable_reason(self):
        if FoamApp.ActiveDocument is None:
            return "open a document first"
        return NO_PARAMETERS

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return super().IsActive() and registered_parameter_count(poll=True) > 0

    def Activated(self):  # pragma: no cover - requires a GUI session
        if registered_parameter_count() == 0:
            user_warning("[FoamCAD] %s: %s\n" % (tr(self.menu_text), tr(NO_PARAMETERS)))
            return
        super().Activated()


class SetParameter(_NeedsParameter):
    operation_id = "PARAM.SET"
    menu_text = "Set Parameter"
    tool_tip = (
        "Give a parameter a value. Shows what changes before it changes: this "
        "row modifies the model (§3.8)."
    )
    entry_point = "set_value"


class Regenerate(_NeedsParameter):
    operation_id = "PARAM.REGENERATE"
    menu_text = "Generate Variant"
    tool_tip = (
        "Apply a design point and rebuild. Confirms the change first and "
        "measures the model before and after (§3.8, §14.3)."
    )
    entry_point = "regenerate"


class ConfigActivate(_PanelCommand):
    operation_id = "PARAM.CONFIG.ACTIVATE"
    menu_text = "Activate Configuration"
    tool_tip = (
        "Switch the part to a named configuration: its parameter values and "
        "feature suppression, in one undo step. A configuration that does not "
        "rebuild is refused and the current one stays (PM-5)."
    )
    entry_point = "config_activate"


class ConfigAdd(_PanelCommand):
    operation_id = "PARAM.CONFIG.ADD"
    menu_text = "Add Configuration"
    tool_tip = (
        "Name the current parameter values as a configuration, or duplicate "
        "the selected one (PM-5)."
    )
    entry_point = "config_add"


class ConfigEdit(_PanelCommand):
    operation_id = "PARAM.CONFIG.UPDATE"
    menu_text = "Edit Configuration"
    tool_tip = (
        "Rename a configuration and set its part number, description and "
        "material. Values and suppression are edited in the panel table (PM-5)."
    )
    entry_point = "config_edit"


class ConfigDelete(_PanelCommand):
    operation_id = "PARAM.CONFIG.DELETE"
    menu_text = "Delete Configuration"
    tool_tip = "Forget a configuration. The active one is kept while others remain (PM-5)."
    entry_point = "config_delete"


class ConfigFromTable(_PanelCommand):
    operation_id = "PARAM.CONFIG.FROM_TABLE"
    menu_text = "Configurations from Table"
    tool_tip = (
        "Paste or load a CSV design table: one row per configuration, its "
        "parameter values in columns. Every row is added or updated, or none "
        "is (D6)."
    )
    icon_key = "import"
    entry_point = "config_import_table"


class StudyRun(_NeedsParameter):
    operation_id = "PARAM.STUDY.RUN"
    menu_text = "Run Parameter Study"
    tool_tip = (
        "Sweep parameters over a range or grid of design points, optionally in "
        "every configuration. Each point rebuilds and records volume, area and "
        "status; a failing point is marked and skipped and the model ends as it "
        "started. Results export to CSV or JSON (PM-9)."
    )
    entry_point = "study_run"


class CompareRevisions(_PanelCommand):
    operation_id = "PARAM.COMPARE"
    menu_text = "Compare Variants"
    tool_tip = (
        "Measure the model, or compare it with the captured baseline: volume, "
        "area, face count, and named-region drift (§5.5)"
    )
    entry_point = "compare"


class StudyContract(_PanelCommand):
    operation_id = "PARAM.STUDY_CONTRACT"
    menu_text = "Study Contract"
    tool_tip = (
        "Write the parameter, impact, and provenance contract FoamStudy "
        "consumes (Gate G)"
    )
    entry_point = "study_contract"


#: GUI command name -> class, merged into the curated set by
#: `commands.discover_family_commands`. One command per `gui=required` matrix
#: row in this family, plus the panel that hosts them.
COMMANDS: dict[str, type] = {
    "FoamCAD_ParametersPanel": ParametersPanel,
    "FoamCAD_ParamRegister": RegisterParameter,
    "FoamCAD_ParamReplace": ReplaceParameter,
    "FoamCAD_ParamUnregister": UnregisterParameter,
    "FoamCAD_ParamRegisterBatch": RegisterBatch,
    "FoamCAD_ParamRename": RenameParameter,
    "FoamCAD_ParamBindProperty": BindProperty,
    "FoamCAD_ParamBindSketch": BindSketch,
    "FoamCAD_ParamBindSpreadsheet": BindSpreadsheet,
    "FoamCAD_ParamBindDirectEdit": BindDirectEdit,
    "FoamCAD_ParamSet": SetParameter,
    "FoamCAD_ParamRegenerate": Regenerate,
    "FoamCAD_ParamCompare": CompareRevisions,
    "FoamCAD_ParamStudyContract": StudyContract,
    "FoamCAD_ParamStudyRun": StudyRun,
    "FoamCAD_ParamConfigActivate": ConfigActivate,
    "FoamCAD_ParamConfigAdd": ConfigAdd,
    "FoamCAD_ParamConfigEdit": ConfigEdit,
    "FoamCAD_ParamConfigDelete": ConfigDelete,
    "FoamCAD_ParamConfigFromTable": ConfigFromTable,
}

#: The Parameters workspace toolbar (§5.5), in the order §5.5 lists its tools:
#: register, bind, then vary and compare. "Add Formula", "Define Range" and
#: "Define Constraint" are fields of the Register dialog rather than separate
#: buttons -- the matrix has no row for them, and a button that mapped to no
#: committed operation is precisely what §3.10 forbids.
PARAMETERS_TOOLBAR = (
    "FoamCAD_ParametersPanel",
    "FoamCAD_ParamRegister",
    "FoamCAD_ParamReplace",
    "FoamCAD_ParamUnregister",
    "FoamCAD_ParamRegisterBatch",
    "FoamCAD_ParamRename",
    "FoamCAD_ParamBindProperty",
    "FoamCAD_ParamBindSketch",
    "FoamCAD_ParamBindSpreadsheet",
    "FoamCAD_ParamBindDirectEdit",
    "FoamCAD_ParamSet",
    "FoamCAD_ParamRegenerate",
    "FoamCAD_ParamCompare",
    "FoamCAD_ParamStudyContract",
    "FoamCAD_ParamStudyRun",
    "FoamCAD_ParamConfigActivate",
    "FoamCAD_ParamConfigAdd",
    "FoamCAD_ParamConfigEdit",
    "FoamCAD_ParamConfigDelete",
    "FoamCAD_ParamConfigFromTable",
)


# ----------------------------------------------------------- Spreadsheet Import / Export CSV (BUG-3403)

#: The stock Import/Export preferences (Preferences > Spreadsheet), read as Sheet::getCharsFromPrefs reads them.
SPREADSHEET_PREFERENCES = "User parameter:BaseApp/Preferences/Mod/Spreadsheet"
CSV_FILTER = "CSV (*.csv *.CSV);;All (*)"


def spreadsheet_chars(group) -> dict:
    """The delimiter, quote and escape preferences as CAD.SPREADSHEET.IMPORT/EXPORT params (the facade checks them)."""
    return {"delimiter": group.GetString("ImportExportDelimiter", "tab") or "tab",
            "quote": group.GetString("ImportExportQuoteCharacter", '"') or '"',
            "escape": group.GetString("ImportExportEscapeCharacter", "\\") or "\\"}


_SEPARATORS = {"tab": "\t", "comma": ",", "semicolon": ";"}


def file_delimiter(first_line: str, preferred: str) -> str:
    """D-B061-3: the separator the file uses. The preference (stock default tab) wins when the file's first line
    has it; else the most used of tab, comma and semicolon, so a comma file no longer lands whole in column A."""
    mark = _SEPARATORS.get(str(preferred).lower(), "\t" if preferred == "\\t" else preferred)
    if mark in first_line:
        return preferred
    counts = {name: first_line.count(char) for name, char in _SEPARATORS.items()}
    best = max(counts, key=counts.get)
    return best if counts[best] else preferred


def _first_line(path) -> str:  # pragma: no cover - file access
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as handle:
            return handle.readline()
    except OSError:
        return ""


def _csv_dialog(mode, caption, name=""):  # pragma: no cover - GUI
    try:
        from .options_host import file_dialog
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import file_dialog  # type: ignore[no-redef]
    return file_dialog(mode, FoamGui.getMainWindow(), caption, CSV_FILTER, key="csv", name=name)


def spreadsheet_import():  # pragma: no cover - GUI
    """The ribbon's Import CSV: FoamCAD's file dialog (one the input tools can drive), then CAD.SPREADSHEET.IMPORT
    (one undo step; the stock command opened the platform dialog and added the sheet outside any transaction)."""
    if FoamApp.ActiveDocument is None:
        user_warning(tr("[FoamCAD] Import CSV: open a document first\n"))
        return None
    path = _csv_dialog("open", tr("Import file"))
    if not path:
        return None
    chars = spreadsheet_chars(FoamApp.ParamGet(SPREADSHEET_PREFERENCES))
    chars["delimiter"] = file_delimiter(_first_line(path), chars["delimiter"])
    return invoke("CAD.SPREADSHEET.IMPORT", path=str(path), **chars)


def spreadsheet_create():  # pragma: no cover - GUI
    """D-B061-4: the ribbon's New Sheet as CAD.SPREADSHEET.CREATE (one "FoamCAD:" undo step, as the agent's)."""
    if FoamApp.ActiveDocument is None:
        user_warning(tr("[FoamCAD] New Sheet: open a document first\n"))
        return None
    return invoke("CAD.SPREADSHEET.CREATE")


def spreadsheet_alias():  # pragma: no cover - GUI
    """D-B061-4: the ribbon's Set Alias as CAD.SPREADSHEET.ALIAS for the one selected cell of the sheet in front."""
    sheet = active_sheet()
    if sheet is None:
        user_warning(tr("[FoamCAD] Set Alias: open a spreadsheet first (double-click one in the tree)\n"))
        return None
    cells = list(FoamGui.activeView().selectedCells() or ())
    if len(cells) != 1:
        user_warning(tr("[FoamCAD] Set Alias: select one cell of the sheet first\n"))
        return None
    cell = str(cells[0])
    from PySide import QtWidgets  # noqa: PLC0415

    from .options_host import document_left  # noqa: PLC0415

    before = FoamApp.ActiveDocument  # BUG-5047
    alias, accepted = QtWidgets.QInputDialog.getText(
        FoamGui.getMainWindow(), tr("Set Alias"), tr("Alias of %s (empty clears it):") % cell,
        QtWidgets.QLineEdit.Normal, sheet.getAlias(cell) or "")
    if not accepted or document_left(before):
        return None
    return invoke("CAD.SPREADSHEET.ALIAS", sheet=sheet.Name, cell=cell, alias=alias.strip())


def active_sheet():  # pragma: no cover - GUI
    """The spreadsheet of the active sheet view, or None."""
    try:
        view = FoamGui.activeView()
        return view.getSheet() if hasattr(view, "getSheet") else None
    except Exception:  # noqa: BLE001 - no view, or not a sheet view
        return None


def spreadsheet_export():  # pragma: no cover - GUI
    """The ribbon's Export CSV: the active sheet view's sheet through FoamCAD's file dialog and CAD.SPREADSHEET.EXPORT
    (the dialog already asked before replacing a file)."""
    sheet = active_sheet()
    if sheet is None:
        user_warning(tr("[FoamCAD] Export CSV: open a spreadsheet first (double-click one in the tree)\n"))
        return None
    path = _csv_dialog("save", tr("Export file"), name=sheet.Label + ".csv")
    if not path:
        return None
    return invoke("CAD.SPREADSHEET.EXPORT", sheet=sheet.Name, path=str(path), overwrite=True,
                  **spreadsheet_chars(FoamApp.ParamGet(SPREADSHEET_PREFERENCES)))


def parameter_rows():  # pragma: no cover - requires an active document
    """Every registered parameter, as the Facade states it.

    `Facade.parameters()` is §15.9's read model for this panel, exactly as
    `Facade.named_regions()` is for the Named Regions panel: the GUI renders
    what the Facade says a parameter is rather than reaching into the registry
    the handlers keep, so it cannot hold a second opinion (§3.5).

    It used to be `PARAM.STUDY_CONTRACT`'s payload -- the right data reached
    the wrong way. STUDY_CONTRACT is a command, so *opening* the Parameters
    dock branched a revision, journalled an entry and advanced the head, and
    every Refresh advanced it again. §15.9's read side exists so that looking
    at the model is not an act; a panel that costs a revision to read is the
    plainest possible violation of that.

    Returns [] with no document rather than raising, like `region_rows()`: a
    dock opened with nothing loaded should say "no parameters", not traceback.
    """
    document = FoamApp.ActiveDocument
    if document is None:
        return []
    return session(document).parameters()


def configuration_rows():  # pragma: no cover - requires an active document
    """The part configurations, as the registry states them (read-only, PM-5).

    The Facade has no read-side method for them (dispatch.py is not ours to
    extend), so this reads the registry's rows through `param.configs.rows`;
    nothing is evaluated or written here.
    """
    document = FoamApp.ActiveDocument
    if document is None:
        return []
    from foamcad.param import configs  # noqa: PLC0415

    return configs.rows(session(document)._regions, document)


def suppressible_features():  # pragma: no cover - requires an active document
    document = FoamApp.ActiveDocument
    if document is None:
        return []
    from foamcad.param import configs  # noqa: PLC0415

    return configs.suppressible(document)


def study_request(axes: list[dict], param_rows: list[dict]) -> dict:
    """The grid for PARAM.STUDY.RUN from the panel's axis table (presentation only).

    An axis is {"parameter": export name, "start": text, "stop": text, "count": n}; the texts are
    read like a Parameters-table cell (``10``, ``2 in``), so units reach the Facade as Quantities
    and nothing is converted here. Raises ValueError naming the axis that cannot be read.
    """
    if not axes:
        raise ValueError(tr("add at least one parameter to sweep"))
    by_name = {r["export_name"]: r for r in param_rows}
    grid: dict = {}
    for number, axis in enumerate(axes, 1):
        name = str(axis.get("parameter", ""))
        row = by_name.get(name)
        label = tr("axis %d (%s)") % (number, name or tr("no parameter"))
        if row is None:
            raise ValueError(tr("%s: choose a registered parameter") % label)
        if name in grid:
            raise ValueError(tr("%s: %s is swept twice") % (label, name))
        if row.get("formula"):
            raise ValueError(tr("%s: driven by a formula; sweep what it reads") % label)
        try:
            count = int(str(axis.get("count", "")).strip())
        except ValueError:
            raise ValueError(tr("%s: steps must be a whole number") % label) from None
        if count < 1:
            raise ValueError(tr("%s: steps must be at least 1") % label)
        try:
            start = cell_value(row, axis.get("start", ""))[0]
            stop = start if count == 1 else cell_value(row, axis.get("stop", ""))[0]
        except ValueError as exc:
            raise ValueError("%s: %s" % (label, exc)) from None
        grid[name] = {"start": start, "stop": stop, "count": count}
    return grid


def study_table(payload: dict) -> tuple[list[str], list[dict]]:
    """Header labels and display rows of a study result: [{"cells", "failed", "tip"}]."""
    from foamcad.param import study  # noqa: PLC0415

    rows = payload.get("rows", [])
    head = study.columns(rows)
    out = []
    for row in rows:
        cells = []
        for column in head:
            value = study.cell(row, column)
            cells.append("%.6g" % value if isinstance(value, float) else str(value))
        out.append({"cells": cells, "failed": row.get("status") != "ok",
                    "tip": row.get("reason", "")})
    return head, out


def run_study(params: dict, token=None, then=None):
    """PARAM.STUDY.RUN with a cancellation token (`invoke` has no slot for one).

    With a scheduler attached the study is submitted (`Facade.submit`) and this returns its `Receipt` at once;
    `then(result)` runs on this thread when the study has been adopted. The token cannot cross to a worker
    process: cancelling is `receipt.cancel()`, which kills the worker and leaves the document untouched. The GUI
    (`panel_param.study_run`) submits a scheduled study as chunks (`StudyRun`), so a cancel keeps the
    finished chunks. Without a
    scheduler (headless, `FOAMCAD_EXECUTION=inline`) the study runs here, polling the token, and `then` is called
    with the result before this returns.
    """
    import os  # noqa: PLC0415
    from uuid import uuid4  # noqa: PLC0415

    from foamcad.facade import Actor, Command, Source  # noqa: PLC0415

    doc = FoamApp.ActiveDocument
    if doc is None:
        return None
    facade = session(doc)
    try:
        from .history_observer import install as install_history, suspend  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from history_observer import install as install_history, suspend  # noqa: PLC0415
    install_history().reconcile(doc, "Native changes before modeling command")
    command = Command(command_id="PARAM.STUDY.RUN", actor=Actor.USER, source=Source.GUI,
                      expected_revision=facade.head, idempotency_key="gui-%s-%s" % (doc.Name, uuid4().hex),
                      params=params, cancellation_token=token)
    if (then is not None and getattr(facade, "scheduler", None) is not None
            and os.environ.get("FOAMCAD_EXECUTION", "") != "inline"):
        return facade.submit(command, then=then)
    with suspend(doc):
        result = facade.execute(command)
    if then is not None:
        then(result)
    return result


def config_matrix(param_rows: list[dict], config_rows: list[dict], features: list[str]) -> list[dict]:
    """The configuration table as rows, one cell per configuration (presentation only).

    Parameter rows first (settable parameters only; a driven one follows its
    formula), then one suppression row per feature that can be suppressed or
    that some configuration already suppresses, then the three properties.
    Each row: {"kind": "param"|"suppress"|"property", "key", "label", "cells"}
    where `cells` maps configuration name -> display text or bool.
    """
    out: list[dict] = []
    for row in param_rows:
        if row.get("formula"):
            continue
        key = row.get("export_name", "")
        out.append({"kind": "param", "key": key,
                    "label": "%s [%s]" % (row.get("display_name", key), canonical_unit(row) or "-"),
                    "row": row,
                    "cells": {c["name"]: "%g" % c["values"][key] if isinstance(c["values"].get(key), (int, float))
                              and not isinstance(c["values"].get(key), bool) else str(c["values"].get(key, ""))
                              for c in config_rows}})
    names = sorted(set(features) | {n for c in config_rows for n in c["suppressed"]})
    for name in names:
        out.append({"kind": "suppress", "key": name, "label": tr("Suppress") + " " + name,
                    "cells": {c["name"]: name in c["suppressed"] for c in config_rows}})
    for key, label in (("part_number", "Part number"), ("description", "Description"),
                       ("material", "Material")):
        out.append({"kind": "property", "key": key, "label": tr(label),
                    "cells": {c["name"]: c["properties"].get(key, "") for c in config_rows}})
    return out


# ------------------------------------------------- PLAN-024 W3-H: option parity
#
# Pure readers for the fields the Register, Configuration and Study forms gained so every key of their
# operation has a control (wave rule, D8). Each one turns what was typed into the Facade's payload or raises
# ValueError with the reason, which the form shows beside itself (D9: invalid refused with a reason).

#: PARAM.REGISTER `impact`: the §14.5 ImpactDeclaration flags, in the order the Register form lists them.
IMPACT_FLAGS: tuple[tuple[str, str], ...] = (  # i18n-ok: keys sent; labels shown through tr()
    ("authoring_recompute", "Authoring recompute"),
    ("exact_geometry", "Exact geometry"),
    ("semantic_membership", "Semantic membership"),
    ("geometry_validation", "Geometry validation"),
    ("publication", "Publication"),
    ("tessellation", "Tessellation"),
    ("mesh_generation", "Mesh generation"),
    ("solver_setup", "Solver setup"),
    ("solver_execution", "Solver execution"),
    ("result_extraction", "Result extraction"),
    ("report_generation", "Report generation"),
)


def impact_payload(checked: dict) -> dict | None:
    """The `impact` mapping for PARAM.REGISTER, or None when every flag is on.

    Every flag on is the Facade's own default (`ImpactDeclaration.everything()`, §3.14), so it is not sent:
    the form and an MCP call that leaves `impact` out register the same parameter.
    """
    flags = {key: bool(checked.get(key, True)) for key, _ in IMPACT_FLAGS}
    return None if all(flags.values()) else flags


def name_list(text: str) -> list[str]:
    """Names separated by commas or new lines, blanks dropped, each kept once in the order typed."""
    out: list[str] = []
    for part in re.split(r"[,\n]", str(text or "")):
        name = part.strip()
        if name and name not in out:
            out.append(name)
    return out


def _settable(name: str, param_rows: list[dict]) -> dict:
    by_name = {r.get("export_name"): r for r in param_rows}
    by_name.update({r.get("display_name"): r for r in param_rows if r.get("display_name") not in by_name})
    row = by_name.get(name)
    if row is None:
        raise ValueError(tr("%s is not a registered parameter") % name)
    if row.get("formula"):
        raise ValueError(tr("%s is driven by a formula; set what it reads") % name)
    return row


def assignment_map(text: str, param_rows: list[dict]) -> dict:
    """`name = value` pairs (comma or line separated) -> {export_name: payload}.

    The value is read like a Parameters-table cell (`cell_value`), so a unit reaches the Facade as typed.
    Raises ValueError naming the pair that cannot be read.
    """
    out: dict = {}
    for part in re.split(r"[\n;]|,(?=[^,=]*=|\s*$)", str(text or "")):  # the comma in "Width = 2,5" is decimal
        if not part.strip():
            continue
        name, sep, raw = part.partition("=")
        name = name.strip()
        if not sep or not name:
            raise ValueError(tr("%r: write name = value") % part.strip())
        row = _settable(name, param_rows)
        try:
            out[row["export_name"]] = cell_value(row, raw.strip())[0]
        except ValueError as exc:
            raise ValueError("%s: %s" % (name, exc)) from None
    return out


def study_points(text: str, param_rows: list[dict]) -> list[dict]:
    """PARAM.STUDY.RUN `points`: one design point per line, `a = 10, b = 2 in`. Raises ValueError naming the line."""
    points: list[dict] = []
    for number, line in enumerate(str(text or "").splitlines(), 1):
        if not line.strip():
            continue
        try:
            point = assignment_map(line, param_rows)
        except ValueError as exc:
            raise ValueError(tr("point %d: %s") % (number, exc)) from None
        points.append(point)
    return points


def export_path_problem(path: str) -> str:
    """Why `path` cannot be PARAM.STUDY.RUN's `export_path` (empty: it can, or none is given)."""
    text = str(path or "").strip()
    if not text:
        return ""
    if not text.lower().endswith((".csv", ".json")):
        return tr("the export file must end in .csv or .json")
    return ""


#: PARAM.CONFIG.ADD / UPDATE `properties`: the configuration's BOM identity, as the Facade names them.
CONFIG_PROPERTIES: tuple[tuple[str, str], ...] = (  # i18n-ok: keys sent; labels shown through tr()
    ("part_number", "Part number"),
    ("description", "Description"),
    ("material", "Material"),
)


def config_request(name: str, *, values: str = "", suppressed=(), properties: dict | None = None,
                   from_config: str = "", param_rows: list[dict] | None = None, base: dict | None = None) -> dict:
    """PARAM.CONFIG.ADD (``base`` None) or PARAM.CONFIG.UPDATE (``base`` = the configuration's row) params.

    Only what the form changed is sent, so an untouched form and the MCP call without those keys agree.
    Raises ValueError with the reason.
    """
    name = str(name or "").strip()
    if not name:
        raise ValueError(tr("enter a configuration name"))
    params: dict = {}
    assigned = assignment_map(values, list(param_rows or []))
    wanted_suppressed = sorted({str(n) for n in suppressed})
    wanted_props = {k: str(v).strip() for k, v in dict(properties or {}).items() if k in dict(CONFIG_PROPERTIES)}
    if base is None:
        params["name"] = name
        if from_config:
            params["from_config"] = str(from_config)
        if assigned:
            params["values"] = assigned
        if wanted_suppressed:
            params["suppressed"] = wanted_suppressed
        props = {k: v for k, v in wanted_props.items() if v}
        if props:
            params["properties"] = props
        return params
    params["name"] = str(base.get("name", ""))
    if name != params["name"]:
        params["new_name"] = name
    if assigned:
        params["values"] = assigned
    if wanted_suppressed != sorted(str(n) for n in base.get("suppressed", ())):
        params["suppressed"] = wanted_suppressed
    old = dict(base.get("properties", {}))
    changed = {k: v for k, v in wanted_props.items() if v != str(old.get(k, ""))}
    if changed:
        params["properties"] = changed
    if len(params) == 1:
        raise ValueError(tr("nothing to change: edit the name, a value, a suppression or a property"))
    return params


#: Hidden carriers FoamCAD keeps in a document (the undo record of region names, the named-camera store):
#: never a binding target, so a Bind form does not offer them (BUG-2974).
INTERNAL_OBJECTS = ("FoamCADSemantics", "FoamCADCameras", "FoamCADMaterials")  # i18n-ok: object names

#: The object type a Bind form looks for first when nothing usable is selected.
_BIND_TYPES = {"sketch": "Sketcher::SketchObject", "spreadsheet": "Spreadsheet::Sheet"}  # i18n-ok: type ids


def bind_default(kind: str, entries: list[tuple], selected: str = "") -> int:
    """Which object a Bind form preselects. ``entries`` are (name, type id, has targets) in combo order.

    The selection when it is offered; else the first object of the kind's type that offers a target (a
    sketch with a named constraint, a sheet with an alias); else the first that offers any target; else 0.
    """
    names = [str(e[0]) for e in entries]
    if selected and selected in names:
        return names.index(selected)
    wanted = _BIND_TYPES.get(kind, "")
    for index, (_name, type_id, has_targets) in enumerate(entries):
        if has_targets and (not wanted or str(type_id) == wanted):
            return index
    for index, (_name, _type, has_targets) in enumerate(entries):
        if has_targets:
            return index
    return 0
