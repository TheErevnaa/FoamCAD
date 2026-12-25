# SPDX-License-Identifier: LGPL-2.1-or-later
"""Wave D2: the CFD solver-prep commands (cap all openings, fan, porous jump, adjacent faces, size hints, solver export).

Each command opens the stock options dock on the selection: every option the operation supports is
visible with a default (these ops are not geometry-previewable, so no live preview), Enter/Done commits one command (one
undo step), Esc closes the dock and changes nothing. All of it goes through the facade
(`CFD.CAP_ALL_OPENINGS`, `CFD.FAN_SURFACE`, `CFD.POROUS_JUMP`, `SEM.SELECT_ADJACENT`, `CFD.SIZE_HINT`,
`CFD.PROXIMITY_HINTS`, `PUB.EXPORT_FOR_SOLVER`); nothing here edits a shape or meshes anything. The
numbers entered are intent for the mesher / solver, not a boundary condition FoamCAD sets.

The pure helpers take plain values so the unit tests run without Qt. Discovered by
`Gui.commands.discover_family_commands`.
"""

from __future__ import annotations

try:  # the shared "then=" helper (PLAN-019 P3)
    from .family_async import call
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from family_async import call  # type: ignore[no-redef]

import os

import FoamApp
import FoamGui

try:  # pragma: no cover - depends on how FoamCAD put us on sys.path
    from .commands import (_SelectionCommand, invoke, repair_budget_fields, repair_budget_params, scheduled,
                           show_result_in_inspect)
    from .options_host import FieldError
    from .statusbar import select_refs, user_error, user_message
except ImportError:  # pragma: no cover
    from commands import (_SelectionCommand, invoke, repair_budget_fields,  # type: ignore
                          repair_budget_params, scheduled, show_result_in_inspect)
    from options_host import FieldError  # type: ignore
    from statusbar import select_refs, user_error, user_message  # type: ignore
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

FAN_DIRECTIONS = ("normal", "reverse")
EXPORT_PRESETS = ("openfoam_snappy", "per_patch")
#: Export for Solver STL units / encodings (publish.cfd_geometry UNITS / FORMATS); "preset" keeps the preset's.
EXPORT_UNITS = ("preset", "mm", "cm", "m", "in")
EXPORT_FORMATS = ("preset", "ascii", "binary")


# ------------------------------------------------------------------ pure helpers


def _positive(value) -> bool:
    return value is not None and float(getattr(value, "value", value)) > 0.0


def _ratio(value):
    """A dimensionless panel number as the 'ratio' Quantity the facade requires (Contract A.3)."""
    from foamcad.facade import Quantity

    return Quantity(float(getattr(value, "value", value)), "ratio")


def cap_all_params(values, walls) -> dict:
    """CFD.CAP_ALL_OPENINGS parameters from the Cap All Openings panel."""
    params = {"walls": list(walls), "name_caps": bool(values.get("name_caps", True))}
    if values.get("name"):
        params["name"] = values["name"]
    if values.get("region_name"):
        params["region_name"] = values["region_name"]
    if _positive(values.get("extension")):
        params["extension"] = values["extension"]
    if _positive(values.get("leak_max_gap")):  # 0 keeps the extraction's own default
        params["leak_max_gap"] = values["leak_max_gap"]
    params.update(repair_budget_params(values))
    return params


def cap_all_fields():
    """The Cap All Openings form; the repair budget and leak gap sit in Advanced (PLAN-024 3-G)."""
    from .options_host import OptionField

    return (
        OptionField("extension", "Opening extension", default=0.0, minimum=0.0,
                    help="Grow the fluid straight out of every opening by this length (0 adds none). "
                         "Use it for a developed inlet or outlet profile."),
        OptionField("name_caps", "Name the end faces", "bool", True,
                    help="One surface region per opening end, role unclassified: which end is the inlet "
                         "and which the outlet is your call."),
        OptionField("name", "Fluid body name", "text", "Fluid", group="Names"),
        OptionField("region_name", "Fluid region name", "text", "Fluid", group="Names"),
        OptionField("leak_max_gap", "Largest gap to report as a leak (0 = default)", default=0.0, minimum=0.0,
                    group="Advanced", help="The extraction's leak search; 0 keeps its 10 mm default."),
    ) + repair_budget_fields()


def fan_params(values, obj, rise_enabled=True) -> dict:
    """CFD.FAN_SURFACE parameters; a zero rise means 'not stated'."""
    params = {"object": obj, "direction": "reverse" if values.get("direction") == "reverse" else "normal"}
    if values.get("name"):
        params["name"] = values["name"]
    if rise_enabled and _positive(values.get("pressure_rise_pa")):
        params["pressure_rise_pa"] = _ratio(values["pressure_rise_pa"])
    return params


def jump_params(values, obj) -> dict:
    """CFD.POROUS_JUMP parameters; a zero loss coefficient means 'not stated'."""
    params = {"object": obj}
    if values.get("name"):
        params["name"] = values["name"]
    if _positive(values.get("loss_coefficient")):
        params["loss_coefficient"] = _ratio(values["loss_coefficient"])
    return params


def adjacent_params(values, faces) -> dict:
    """SEM.SELECT_ADJACENT parameters from the Select Touching panel."""
    params = {"seed_faces": list(faces), "rings": int(values.get("rings", 1))}
    if values.get("save_as"):
        params["save_as"] = values["save_as"]
    return params


def adjacent_selection(seeds, picked, document, document_now, payload):
    """The `(document, object, sub)` refs a Select Touching reply selects, or None when it is stale (BUG-2599):
    a large shape's reply comes from a worker, so the user may have picked other faces or switched documents
    while it ran, and the reply must not overwrite that."""
    if document_now != document or set(picked) != set(seeds):
        return None
    return [(document,) + tuple(ref.rpartition(".")[::2]) for ref in payload.get("faces", ())]


#: M7 D-B032-1: the Region choice before one is made (no picked face lies in a region)
REGION_PROMPT = "Choose a region"


def region_choices(rows, picked=()):
    """(labels, default label, label -> sem_id) for the surface regions in `rows`.

    The region that already contains a picked face is the default. M7 D-B032-1: a label is the region's name
    (the stable id was cut off at the panel edge; a repeated name gets " (2)"), and with no such region the
    choice starts at `REGION_PROMPT`, which `region_id` refuses, so Done never puts the hint on the first region.
    """
    labels, ids, default = [], {}, None
    for row in rows:
        label, n = str(row["display_name"]), 1
        while label in ids:
            n += 1
            label = "%s (%d)" % (row["display_name"], n)
        labels.append(label)
        ids[label] = row["sem_id"]
        if default is None and any(str(member).split("#", 1)[-1] in picked for member in row.get("members", ())):
            default = label
    if default is None and labels:
        labels.insert(0, REGION_PROMPT)
        default = REGION_PROMPT
    return labels, default or "", ids


def region_id(ids, label) -> str:
    """The stable id of the chosen Region label; refuses the prompt entry (M7 D-B032-1)."""
    if label not in ids:
        raise ValueError(tr("choose the region the hint is for"))
    return ids[label]


def size_hint_params(values, sem_id) -> dict:
    """CFD.SIZE_HINT parameters; clear removes the hints, otherwise a size and/or a curvature count."""
    if values.get("clear"):
        return {"regions": [sem_id], "clear": True}
    params = {"regions": [sem_id]}
    if _positive(values.get("target_size")):
        params["target_size"] = values["target_size"]
    points = int(values.get("curvature_points", 0) or 0)
    if points > 0:
        params["curvature_points"] = points
    return params


def proximity_params(values, bodies) -> dict:
    """CFD.PROXIMITY_HINTS parameters from the Proximity Hints panel."""
    return {"bodies": list(bodies), "max_gap": values["max_gap"],
            "cells_across": int(values.get("cells_across", 3)), "apply": bool(values.get("apply", True))}


def export_params(values, directory) -> dict:
    """PUB.EXPORT_FOR_SOLVER parameters; raises ValueError for what the panel can tell without the kernel."""
    directory = str(directory or "").strip()
    if not directory:
        raise FieldError("folder", tr("choose the output folder with Browse... (or type it)"))
    params = {
        "output_dir": directory,
        "preset": values.get("preset", EXPORT_PRESETS[0]),
        "package": bool(values.get("package", True)),
        "require_fluid_volume": bool(values.get("require_fluid_volume", True)),
    }
    # A6-24: the rest of PUB.EXPORT_FOR_SOLVER; "preset" or an empty/zero value leaves the preset's own.
    if "combined" in values:
        params["combined"] = bool(values["combined"])
    for key in ("units", "format"):
        if values.get(key) and values[key] != "preset":
            params[key] = values[key]
    for key in ("combined_name", "project_id"):
        text = str(values.get(key) or "").strip()
        if text:
            params[key] = text
    regions = [name.strip() for name in str(values.get("regions") or "").split(",") if name.strip()]
    if regions:
        params["regions"] = regions
    deviation = values.get("deviation_mm")
    if deviation is not None and float(getattr(deviation, "value", deviation)) > 0:
        params["deviation_mm"] = deviation
    return params


def _diagonal(selection) -> float:
    from foamcad.cad.partdesign import world_shape  # noqa: PLC0415 - bodies in moved containers, where they stand

    box = world_shape(selection[0]).BoundBox
    for extra in selection[1:]:
        box = box.united(world_shape(extra).BoundBox)
    return max(box.DiagonalLength, 1.0)


def default_max_gap(gaps, diagonal) -> float:
    """D-B031-7: Proximity Hints' starting Largest gap: a quarter above the widest gap between the picked bodies
    (diagonal/50 gave 1.9 mm for blocks 4 mm apart, which found nothing); diagonal/50 when they all touch."""
    apart = [g for g in gaps if g > 1e-9]
    return round(1.25 * max(apart), 6) if apart else round(diagonal / 50.0, 6)


def _measure_gaps(dock, bodies, diagonal):  # pragma: no cover - GUI
    """BUG-4816: the Largest gap of an open Proximity Hints card, from CAD.CLEARANCE through the scheduler: heavy
    bodies are measured in a worker while the card stands, small ones at once. Returns ``pending()``: whether the
    card still shows its provisional value. A value the user typed is never replaced."""
    from uuid import uuid4

    from . import job_host, unit_override
    from .commands import receipt_result, session
    from .options_host import decimals_for
    from foamcad.facade import Actor, Command, Source

    widget, units = dock._foamcad_fields["max_gap"]

    def shown():
        return widget.value(), str(units.currentText()) if units is not None else "mm"

    opened, running = shown(), [None]

    def measured(result):
        running[0] = None
        report = next((a.payload for a in getattr(result, "artifacts", ()) if a.kind == "clearance_report"), None)
        if getattr(dock, "_foamcad_retired", False):
            return
        dock._foamcad_status.setText("")
        if report is None or shown() != opened:
            return
        gap = default_max_gap([pair["clearance_mm"] for pair in report["pairs"]], diagonal)
        value = unit_override.convert(gap, "length", "mm", opened[1])
        blocked = widget.blockSignals(True)
        try:
            widget.setDecimals(max(widget.decimals(), decimals_for(value)))
            widget.setValue(value)
        finally:
            widget.blockSignals(blocked)
        dock._foamcad_rebase_field(widget, late_default=True)

    document = FoamApp.ActiveDocument
    facade = session(document)
    command = Command(command_id="CAD.CLEARANCE", actor=Actor.USER, source=Source.GUI, expected_revision=facade.head,
                      idempotency_key="gaps-" + uuid4().hex, params={"targets": list(bodies)})
    if job_host.mode() != "scheduled":
        measured(facade.execute(command))
        return lambda: False
    running[0] = receipt = job_host.host().submit(document, facade, command)
    receipt.add_done_callback(lambda done: measured(receipt_result(done)))
    if running[0] is not None:
        dock._foamcad_status.setText(tr("Measuring the gaps between the bodies…"))
        dock.destroyed.connect(lambda *_a: receipt.cancel())  # a closed card needs no measurement

    def pending():
        if running[0] is None or shown() != opened:
            receipt.cancel()  # a typed value needs no measurement (done already: nothing to cancel)
            return False
        return True

    return pending


def _picked_faces(object_name=None):
    refs = []
    for entry in FoamGui.Selection.getSelectionEx():
        if object_name is not None and entry.ObjectName != object_name:
            continue
        refs += ["%s.%s" % (entry.ObjectName, sub) for sub in entry.SubElementNames
                 if sub.startswith("Face") and sub[4:].isdigit()]
    return refs


def _surface_rows():  # pragma: no cover - GUI
    from .commands import session

    document = FoamApp.ActiveDocument
    if document is None:
        return []
    return [row for row in session(document).named_regions() if row["kind"] == "surfreg"]


# ------------------------------------------------------------------ commands


class CapAllOpenings(_SelectionCommand):
    operation_id = "CFD.CAP_ALL_OPENINGS"
    menu_text = "Cap All Openings"
    tool_tip = (
        "Detect every opening of the selected duct walls, cap them all and extract the fluid in one "
        "step; optionally grow an inlet/outlet extension out of each opening"
    )
    icon_key = "capall"
    required_selection = None

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection:
            return
        from .options_host import show_options

        walls = [o.Name for o in selection]
        diagonal = _diagonal(selection)
        fields = cap_all_fields()
        show_options(
            "Cap All Openings", "Cap All Openings", fields,
            lambda values: scheduled(invoke, self.operation_id, **cap_all_params(values, walls)),
            instructions=tr("Walls: %s (model about %.4g mm across). Every proposed opening is capped; one needing "
                         "review is left open and named in the result.") % (", ".join(walls), diagonal),
            prompt=tr("Set the options, then Done caps every opening."),
        )


class FanSurface(_SelectionCommand):
    operation_id = "CFD.FAN_SURFACE"
    menu_text = "Fan Surface"
    tool_tip = "Declare the selected disc or sheet a fan surface, with a direction and a pressure-rise intent"
    icon_key = "fansurface"

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        obj = selection[0].Name
        fields = (
            OptionField("direction", "Flow direction", "choice", "normal", FAN_DIRECTIONS,
                        help="normal pushes along the face normal, reverse against it.", remember=False),
            OptionField("pressure_rise_pa", "Pressure rise (Pa)", "number", 0.0, minimum=0.0,
                        help="Recorded as intent text for the solver; 0 states none."),
            OptionField("name", "Name", "text", "Fan"),
        )
        show_options(
            "Fan Surface", "Fan Surface", fields,
            lambda values: invoke(self.operation_id, **fan_params(values, obj)),
            instructions=tr("Surface: %s. A fan is a surface the flow crosses; the solver applies the fan model.") % obj,
            prompt=tr("Set the fan's direction and pressure rise, then Done."),
        )


class PorousJump(_SelectionCommand):
    operation_id = "CFD.POROUS_JUMP"
    menu_text = "Porous Jump"
    tool_tip = "Declare the selected sheet a porous jump (a screen or filter), with a loss-coefficient intent"
    icon_key = "porousjump"

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        obj = selection[0].Name
        fields = (
            OptionField("loss_coefficient", "Loss coefficient K", "number", 0.0, minimum=0.0,
                        help="Recorded as intent text for the solver; 0 states none."),
            OptionField("name", "Name", "text", "Porous jump"),
        )
        show_options(
            "Porous Jump", "Porous Jump", fields,
            lambda values: invoke(self.operation_id, **jump_params(values, obj)),
            instructions=tr("Surface: %s. The jump model and its coefficients are the solver's.") % obj,
            prompt=tr("Set the loss coefficient, then Done."),
        )


class SelectAdjacent(_SelectionCommand):
    operation_id = "SEM.SELECT_ADJACENT"
    menu_text = "Select Touching Faces"
    tool_tip = "Select the faces touching the picked faces, ring by ring (and optionally save the selection)"
    icon_key = "seltouch"
    required_selection = None

    def Activated(self):  # pragma: no cover - GUI
        faces = _picked_faces()
        if not faces:
            user_error(tr("[FoamCAD] Select Touching Faces: pick one or more faces first\n"))
            return
        from .options_host import OptionField, show_options

        fields = (
            OptionField("rings", "Rings", "int", 1, minimum=1, maximum=20,
                        help="1 takes the faces sharing an edge with the picked ones, 2 the next ring, ..."),
            OptionField("save_as", "Save selection as", "text", "",
                        help="Blank only selects; a name also stores a named selection, listed in the "
                             "Groups tab of the Structure panel."),  # M7 D-B031-11
        )

        document = FoamApp.ActiveDocument.Name

        def done(result):
            if result is None or not result.succeeded:
                return
            payload = next((a.payload for a in result.artifacts if a.kind == "adjacent_faces"), {})
            active = FoamApp.ActiveDocument
            refs = adjacent_selection(faces, _picked_faces(), document, active and active.Name, payload)
            if refs is None:
                user_message(tr("[FoamCAD] Select Touching Faces: the selection changed while it ran; "
                                "the result was dropped\n"))
                return

            def reselect():
                # closing the dock clears the selection, so the result is applied after it, as one change
                active = FoamApp.ActiveDocument
                if active is None or active.Name != document:
                    return
                from .options_host import command_selection

                with command_selection():  # M7 D-B031-8: the tool's result, not a new pick for its open panel
                    FoamGui.Selection.clearSelection()
                    select_refs(refs)

            from PySide6 import QtCore
            QtCore.QTimer.singleShot(100, reselect)
            user_message(tr("[FoamCAD] %d face(s) touch the selection\n") % payload.get("count", 0))

        def run(values):
            return call(invoke, self.operation_id, done, **adjacent_params(values, faces))

        show_options(
            "Select Touching Faces", "Select Touching Faces", fields, run,
            instructions=tr("Seed: %s. Done selects the neighbouring faces; nothing in the model changes.") %
                         ", ".join(faces[:4]) + (" ..." if len(faces) > 4 else ""),
            prompt=tr("Set how far to grow the selection, then Done."),
        )


class SizeHint(_SelectionCommand):
    operation_id = "CFD.SIZE_HINT"
    menu_text = "Size Hint"
    tool_tip = "Ask the mesher for a target cell size and/or curvature resolution on a surface region (intent only)"
    icon_key = "sizehint"
    required_selection = None

    def Activated(self):  # pragma: no cover - GUI
        rows = _surface_rows()
        if not rows:
            user_error(tr("[FoamCAD] Size Hint: name the boundary faces first (Regions tab); a hint rides on a "
                       "surface region\n"))
            return
        from .options_host import OptionField, show_options

        labels, default, ids = region_choices(rows, _picked_faces())
        selection = self._selected() or []
        diagonal = _diagonal(selection) if selection else 100.0
        fields = (
            OptionField("region", "Region", "choice", default, tuple(labels), remember=False),
            OptionField("target_size", "Target cell size", default=round(diagonal / 100.0, 6), minimum=0.0,
                        help="The size asked of the mesher on this region; 0 states none."),
            OptionField("curvature_points", "Cells around a circle", "int", 0, minimum=0, maximum=360,
                        help="Cells the mesher is asked to put around a full circle of curved faces "
                             "(4 to 360; 0 states none)."),
            OptionField("clear", "Remove the hints from the region", "bool", False),
        )

        def params(values):
            return size_hint_params(values, region_id(ids, values["region"]))

        show_options(
            "Size Hint", "Size Hint", fields,
            lambda values: invoke(self.operation_id, **params(values)),
            instructions=tr("Intent only: FoamCAD does not mesh. The hint travels in the CFD Geometry manifest."),
            prompt=tr("Set the target size, then Done. Nothing is meshed here."),
        )


class ProximityHints(_SelectionCommand):
    operation_id = "CFD.PROXIMITY_HINTS"
    menu_text = "Proximity Hints"
    tool_tip = "Turn thin gaps between the selected bodies into per-region target cell sizes (intent only)"
    icon_key = "proximity"
    required_selection = None

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection:
            return
        if len(selection) < 2:
            user_error(tr("[FoamCAD] Proximity Hints: select two or more bodies\n"))
            return
        from .options_host import OptionField, show_options

        bodies = [o.Name for o in selection]
        diagonal, pending = _diagonal(selection), lambda: False
        fields = (
            OptionField("max_gap", "Largest gap", default=default_max_gap((), diagonal),
                        minimum=0.0001,
                        help="Gaps up to this width (but not touching) become hints."),
            OptionField("cells_across", "Cells across a gap", "int", 3, minimum=1, maximum=100,
                        help="Target size = gap / cells."),
            OptionField("apply", "Write the hints to the regions", "bool", True,
                        help="Off only reports the gaps and sizes."),
        )

        def done(result):
            if result is not None:
                show_result_in_inspect("Proximity hints", result,
                                       "Gaps found between the bodies and the size each asks of the mesher.")

        def run(values):
            if pending():
                raise FieldError("max_gap", tr("the gaps are still being measured: wait a moment, or type a value"))
            return call(invoke, self.operation_id, done, **proximity_params(values, bodies))

        dock = show_options(
            "Proximity Hints", "Proximity Hints", fields, run,
            instructions=tr("Bodies: %s. Intent only: nothing is meshed.") % ", ".join(bodies),
            prompt=tr("Set the gap limits, then Done. Nothing is meshed here."),
        )
        if dock is not None:
            pending = _measure_gaps(dock, bodies, diagonal)


class ExportForSolver(_SelectionCommand):
    operation_id = "PUB.EXPORT_FOR_SOLVER"
    menu_text = "Export for Solver"
    tool_tip = "Validate, then write the per-region geometry set and the package into one folder"
    icon_key = "solverexport"
    required_selection = None

    def Activated(self):  # pragma: no cover - GUI
        document = FoamApp.ActiveDocument
        if document is None:
            user_error(tr("[FoamCAD] Export for Solver: open or create a document first\n"))
            return
        from .options_host import OptionField, dialog_folder, show_options

        start = os.path.join(os.path.dirname(document.FileName) if document.FileName else os.path.expanduser("~"),
                             "solver_export")
        fields = (
            # A6-24: a path field (line edit + Browse, remembered "solver" folder). Not required=True: the
            # export creates a folder that does not exist yet; export_params refuses an empty one on the field.
            OptionField("folder", "Output folder", "path", dialog_folder("solver") or start,
                        path_mode="folder", folder_key="solver",
                        help="Receives the region STL set, foamcad_package/ and export_for_solver.json. "
                        "Browse... picks it."),
            OptionField("preset", "Preset", "choice", EXPORT_PRESETS[0], EXPORT_PRESETS,
                        help="openfoam_snappy: constant/triSurface in metres. per_patch: flat, millimetres."),
            OptionField("package", "Also write the package", "bool", True,
                        help="The exact STEP + STL + manifest package in foamcad_package/."),
            OptionField("require_fluid_volume", "Require a fluid volume", "bool", True,
                        help="Refuse a model with no published fluid volume."),
            OptionField("combined", "Also write one combined STL", "bool", True, group="Advanced"),
            OptionField("combined_name", "Combined STL name (empty = preset's)", "text", "", group="Advanced"),
            OptionField("units", "STL units", "choice", "preset", EXPORT_UNITS, group="Advanced"),
            OptionField("format", "STL encoding", "choice", "preset", EXPORT_FORMATS, group="Advanced"),
            OptionField("deviation_mm", "Maximum deviation, mm (0 = preset)", "number", 0.0, minimum=0.0,
                        group="Advanced"),
            OptionField("regions", "Only these regions (export names, comma separated)", "text", "",
                        group="Advanced", help="Empty writes every published region."),
            OptionField("project_id", "Project ID in the manifest", "text", "foamcad", group="Advanced"),
        )

        def run(values):
            try:
                params = export_params(values, values.get("folder"))
            except FieldError:
                raise  # the form marks the field (FRAMEWORK-API section 12)
            except ValueError as exc:
                user_error(tr("[FoamCAD] Export for Solver: %s\n") % kernel_words(exc))
                return None

            def done(result):
                if result is not None and not result.succeeded:
                    user_error(tr("[FoamCAD] Export for Solver refused: %s\n") % kernel_words(
                        result.message or result.status))
                elif result is not None:
                    user_message(tr("[FoamCAD] solver export written to %s\n") % params["output_dir"])

            try:
                from .commands_publish import invoke_background  # noqa: PLC0415
            except ImportError:  # pragma: no cover - flat module path
                from commands_publish import invoke_background  # type: ignore  # noqa: PLC0415
            return invoke_background(self.operation_id, then=done, **params)

        show_options(
            "Export for Solver", "Export for Solver", fields, run,
            instructions=tr("Runs the package validation, the CFD geometry set and the package in one step. "
                         "A refusal writes nothing and names the face or region at fault."),
            prompt=tr("Choose the folder, then Done validates and writes."),
        )


COMMANDS = {
    "FoamCAD_CapAllOpenings": CapAllOpenings,
    "FoamCAD_FanSurface": FanSurface,
    "FoamCAD_PorousJump": PorousJump,
    "FoamCAD_SelectAdjacent": SelectAdjacent,
    "FoamCAD_SizeHint": SizeHint,
    "FoamCAD_ProximityHints": ProximityHints,
    "FoamCAD_ExportForSolver": ExportForSolver,
}
