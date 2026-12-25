# SPDX-License-Identifier: LGPL-2.1-or-later
"""GP7 GUI adapters for diagnostics, repairs, intents, and Pull Up To.

Every mutating action in this module stops at ``commands.invoke``.  Selection
and exact-entry forms belong here; geometry, repair policy, semantic identity,
and lifecycle governance remain behind the Facade.
"""

from __future__ import annotations

import FoamApp
import FoamGui
from foamcad.facade import Quantity
try:  # status-bar feedback for refusals (TI-B-011)
    from .statusbar import user_error, user_message
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error, user_message  # type: ignore[no-redef]

try:
    from .commands import (
        _FoamCADCommand,
        _arm_tool,
        _selected_face_refs,
        invoke,
        invoke_each,
        refuse_without_geometry,
        scheduled,
        preview,
        show_result_in_inspect,
    )
    from . import follow_model
    from .family_async import call
    from .options_host import OptionField, show_options, _event_filter
except ImportError:  # pragma: no cover - FoamCAD flat import path
    import follow_model  # type: ignore
    from family_async import call  # type: ignore
    from commands import (  # type: ignore
        _FoamCADCommand,
        _arm_tool,
        _selected_face_refs,
        invoke,
        invoke_each,
        refuse_without_geometry,
        scheduled,
        preview,
        show_result_in_inspect,
    )
    from options_host import OptionField, show_options, _event_filter  # type: ignore
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr, trn
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr, trn  # type: ignore[no-redef]


def analyse_bodies(objects, then):  # pragma: no cover - requires a GUI session
    """PREP.ANALYZE once per body, for the Faults / Free Edges views (TD-L5-015).

    The bodies run one after another (each may be routed to a worker, 2D.2); ``then([(obj, result)])`` runs once,
    on the GUI thread, when every body's command has ended. ``Gui/panel_query.py`` only presents them.
    """
    pairs = []

    def step(index):
        if index == len(objects):
            then(pairs)
            return
        obj = objects[index]

        def done(result):
            pairs.append((obj, result))
            step(index + 1)

        if invoke("PREP.ANALYZE", target=obj.Name, then=done) is None:  # no active document: nothing runs
            then(pairs)

    step(0)


def _selected_objects(minimum=1):
    objects = []
    seen = set()
    for obj in FoamGui.Selection.getSelection():
        if obj.Name in seen:
            continue
        seen.add(obj.Name)
        objects.append(obj)
    if len(objects) < minimum:
        user_error(
            tr("[FoamCAD] select at least %d distinct object(s) first\n") % minimum
        )
        return []
    return objects


def _selected_object_and_faces():
    entries = FoamGui.Selection.getSelectionEx()
    if not entries:
        user_error(tr("[FoamCAD] select a shaped object or its faces first\n"))
        return None, []
    obj = entries[0].Object
    faces = []
    for entry in entries:
        if entry.Object is not obj:
            continue
        for subname in entry.SubElementNames:
            if str(subname).startswith("Face"):
                try:
                    faces.append(int(str(subname)[4:]))
                except ValueError:
                    pass
    return obj, sorted(set(faces))


def pair_summary(title, result):
    """BUG-3626: the answer of Interference or Clearance in one line for the status bar, or "" (pure)."""
    if result is None or not getattr(result, "succeeded", False):
        return ""
    for artifact in getattr(result, "artifacts", ()):
        payload = artifact.payload
        if artifact.kind == "interference_report":
            worst = max(payload["pairs"], key=lambda row: row["common_volume_mm3"] or 0.0)
            failed = sum(bool(row.get("comparison_failed")) for row in payload["pairs"])
            if payload["interference_count"] and not worst["common_volume_mm3"]:  # BUG-4909: they overlap, by how much?
                worst = next(row for row in payload["pairs"] if row.get("interferes"))
                text = tr("{left} / {right} overlap; the shared volume could not be measured").format(
                    left=worst["left"], right=worst["right"])
            elif payload["interference_count"]:
                text = tr("{left} / {right} share {volume:.2f} mm³").format(
                    left=worst["left"], right=worst["right"], volume=worst["common_volume_mm3"])
            elif failed:
                text = tr("the comparison failed for {count} pair(s)").format(count=failed)
            elif payload["contact_count"]:
                text = tr("no interference, the bodies touch")
            else:
                text = tr("no interference and no contact")
            if len(payload["pairs"]) > 1:
                text = tr("{text} ({count} of {pairs} pairs interfere)").format(
                    text=text, count=payload["interference_count"], pairs=len(payload["pairs"]))
            return "%s: %s" % (title, text)
        if artifact.kind == "clearance_report":
            return tr("{title}: minimum {value:.4g} mm").format(title=title, value=payload["minimum_clearance_mm"])
    return ""


def clearance_lines(result, quantity) -> tuple:
    """BUG-3837: Clearance's witness lines for the canvas, ((p, q), text) per pair (pure); () without a report.
    A pair that touches is labelled at its contact point; several pairs name their bodies."""
    if result is None or not getattr(result, "succeeded", False):
        return ()
    for artifact in getattr(result, "artifacts", ()):
        if artifact.kind != "clearance_report":
            continue
        rows = [row for row in artifact.payload["pairs"] if len(row.get("witness_points_mm") or ()) == 2]
        return tuple(((tuple(row["witness_points_mm"][0]), tuple(row["witness_points_mm"][1])),
                      quantity(row["clearance_mm"]) if len(rows) == 1
                      else "%s / %s %s" % (row["left"], row["right"], quantity(row["clearance_mm"])))
                     for row in rows)
    return ()


def _report_pair(command, result, doc, bodies=(), read=None):  # pragma: no cover - GUI
    show_result_in_inspect(command.menu_text, result, command.tool_tip)
    text = pair_summary(command.menu_text, result)
    if text:
        from .statusbar import user_message  # noqa: PLC0415

        user_message(text + "\n")
    _draw_clearance(command, result, doc, bodies, read)


def _draw_clearance(command, result, document, bodies, read) -> bool:  # pragma: no cover - GUI
    """BUG-3837: the witness line and value, as Measure draws a pair; measured again after an edit of
    *bodies* (F-10-14), whose `follow_model.state` was *read*."""
    from . import analysis_overlay, measure_overlay, measure_zone  # noqa: PLC0415

    lines = clearance_lines(result, measure_zone.quantity)
    if not lines or not measure_overlay.show(document.Name, lines):
        return False

    def again(wanted):
        now = follow_model.state(document.Name, bodies)

        def landed(result):
            if wanted() and not _draw_clearance(command, result, document, bodies, now):
                follow_model.out_of_date(command.menu_text)

        invoke(command.operation_id, targets=bodies, then=landed)

    analysis_overlay.follow(document.Name, measure_overlay.CHANNEL, command.menu_text,
                            [document.getObject(name) for name in bodies], again, read)
    return True


class _PairDiagnostic(_FoamCADCommand):
    minimum = 2

    def Activated(self):  # pragma: no cover - GUI
        objects = _selected_objects(self.minimum)
        if not objects:
            return
        invoke(self.operation_id, targets=[obj.Name for obj in objects],
               then=lambda result: show_result_in_inspect(self.menu_text, result, self.tool_tip))


class Interference(_PairDiagnostic):
    operation_id = "CAD.INTERFERENCE"
    menu_text = "Interference"
    tool_tip = "Report exact common volume and surface contact for selected object pairs"
    icon_key = "interference"

    def Activated(self):  # pragma: no cover - GUI
        # PLAN-021 A4-12/A4-03: the bodies are a pick slot in the form, filled from the selection and
        # re-pickable there; nothing has to be selected first.
        show_options(
            "Interference",
            self.menu_text,
            (_bodies_field(),) + interference_fields(),
            lambda values: self._run(_picked_bodies(values), values),
            instructions=(
                tr("An overlap thinner on average than the contact tolerance (or no "
                "larger than the minimum volume, when set) is numeric noise from "
                "touching faces and is reported as contact (BUG-058).")
            ),
            prompt=tr("Pick the bodies to check, then Done."),
        )

    def _run(self, targets, values):  # pragma: no cover - GUI
        if len(targets) < self.minimum:
            raise ValueError(tr("pick at least two bodies"))
        doc = FoamApp.ActiveDocument
        return invoke(self.operation_id, **interference_params(targets, values),
                      then=lambda result: _report_pair(self, result, doc))


def _bodies_field():  # pragma: no cover - GUI
    """A4-12: the pair diagnostics' "Bodies" pick slot, filled with the selected objects."""
    names = [obj.Name for obj in FoamGui.Selection.getSelection()]
    try:
        from .open_part import component_base  # noqa: PLC0415
    except ImportError:  # FoamCAD's flat module path
        from open_part import component_base  # type: ignore[no-redef]  # noqa: PLC0415
    # BUG-3687/3863: a part picked in the view inside another file's part is listed as its component
    names = tuple(dict.fromkeys(component_base({"targets": names}, FoamApp.ActiveDocument,
                                               FoamGui.Selection.getSelectionEx("", 0))["targets"]))
    return OptionField("bodies", "Bodies", "pick", names, kinds=("Body",), limit=0,
                       help="Two or more bodies; every pair is checked")


def _picked_bodies(values):
    """The object names in the Bodies slot (a ref may name a sub-element: its object counts)."""
    value = values.get("bodies") or ()
    refs = (value,) if isinstance(value, str) else tuple(value)
    return list(dict.fromkeys(ref.partition(".")[0] for ref in refs if ref))


def interference_fields():
    """Options of the Interference tool: the BUG-058 noise threshold."""
    from foamcad.prep.policy import DEFAULT_TOLERANCE_MM  # noqa: PLC0415

    return (
        OptionField("tolerance", "Contact tolerance", default=DEFAULT_TOLERANCE_MM, minimum=0.0,
                    help="Overlaps whose mean depth (2 x volume / area) is below this are contact"),
        OptionField("min_volume", "Minimum interference volume (mm³, 0 = from tolerance)",
                    kind="number", default=0.0, minimum=0.0, maximum=1.0e9,
                    help="When set, overlaps up to this volume are contact"),
    )


def interference_params(targets, values):
    """CAD.INTERFERENCE parameters from the options form values."""
    params = {"targets": list(targets), "tolerance": values["tolerance"]}
    if float(values.get("min_volume") or 0.0) > 0.0:
        params["min_volume"] = Quantity(float(values["min_volume"]), "mm3")
    return params


class Clearance(_PairDiagnostic):
    operation_id = "CAD.CLEARANCE"
    menu_text = "Clearance"
    tool_tip = "Report the exact closest distance and witness points for selected object pairs"
    icon_key = "clearance"

    def Activated(self):  # pragma: no cover - GUI
        """A4-12: a Bodies slot in a form (re-pickable; no preselection needed); Done reports."""
        def run(values):
            targets = _picked_bodies(values)
            if len(targets) < self.minimum:
                raise ValueError(tr("pick at least two bodies"))
            doc = FoamApp.ActiveDocument
            read = follow_model.state(doc.Name, targets)
            return invoke(self.operation_id, targets=targets,
                          then=lambda result: _report_pair(self, result, doc, targets, read))

        show_options("Clearance", self.menu_text, (_bodies_field(),), run,
                     instructions=tr("The closest distance and witness points of every pair of the picked bodies."),
                     prompt=tr("Pick the bodies to measure between, then Done."))


def measuring_text(tool, label) -> str:
    """BUG-3760: a read-only check with no panel says it started; on a large body the answer takes a while and
    the click looked ignored."""
    return tr("[FoamCAD] {tool}: measuring {label}; the result opens in Inspect when it is ready "
              "(large bodies take a while)\n").format(tool=tool, label=label)


class WallThickness(_FoamCADCommand):
    operation_id = "CAD.WALL_THICKNESS"
    menu_text = "Wall Thickness"
    tool_tip = "Report a conservative minimum non-adjacent-face separation"
    icon_key = "wallth"

    def Activated(self):  # pragma: no cover - GUI
        if not FoamGui.Selection.getSelection():
            if _arm_tool(self):  # A4-13: arm and wait for the bodies rather than refuse
                return
        objects = _selected_objects()
        if not objects or refuse_without_geometry(self.menu_text, objects):
            return
        # A4-13: every selected body is read, not only the first. M7 D-B046-3: Inspect shows every body read so
        # far in one report (it used to show each in turn, so only the last stayed).
        reports = []

        def show(result, label):
            if result is None:
                return
            reports.append((label, result))
            show_result_in_inspect("%s: %s" % (tr(self.menu_text), ", ".join(name for name, _ in reports)),
                                   combined_result(r for _, r in reports), self.tool_tip)

        for obj in objects:
            user_message(measuring_text(tr(self.menu_text), obj.Label))  # BUG-3760: said while it runs
            call(invoke, self.operation_id, lambda result, label=obj.Label: show(result, label), target=obj.Name)


def combined_result(results):
    """One result for Inspect holding the artifacts and warnings of several (M7 D-B046-3: Wall Thickness on
    several bodies); the status of a single result is kept, a mix reads as the first that did not commit."""
    from types import SimpleNamespace  # noqa: PLC0415

    results = list(results)
    if len(results) == 1:
        return results[0]
    statuses = [getattr(r, "status", None) for r in results]
    odd = [s for s in statuses if str(getattr(s, "value", s)) != "COMMITTED"]
    return SimpleNamespace(status=odd[0] if odd else statuses[0],
                           message="; ".join(str(getattr(r, "message", "") or "") for r in results
                                             if getattr(r, "message", "")),
                           artifacts=tuple(a for r in results for a in getattr(r, "artifacts", ()) or ()),
                           warnings=tuple(w for r in results for w in getattr(r, "warnings", ()) or ()))


class Curvature(_FoamCADCommand):
    operation_id = "CAD.CURVATURE"
    menu_text = "Curvature"
    # BUG-3761: read as a display; it reports numbers only.
    tool_tip = ("Sample principal curvature at the parameter midpoint of selected faces, as numbers in Inspect. "
                "It draws nothing on the model; Curvature Map colours the faces.")
    icon_key = "curvature"
    pick_kinds = ("Face", "Body")
    selection_hint = "the faces or a body"

    def Activated(self):  # pragma: no cover - GUI
        if not FoamGui.Selection.getSelection():
            if _arm_tool(self):  # A4-07: arm and wait for the faces rather than refuse
                return
        obj, faces = _selected_object_and_faces()
        if obj is None:
            return
        from foamcad.cad.curvature_map import GRID_SAMPLES_RANGE  # noqa: PLC0415
        try:
            from .commands_surface import _live_reading  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD flat import path
            from commands_surface import _live_reading  # type: ignore  # noqa: PLC0415

        low, high = GRID_SAMPLES_RANGE
        fields = (OptionField("samples", "Grid samples per side", "int", 8, minimum=low, maximum=high,
                              help="The n x n parameter grid searched for each face's curvature extremes"),)
        dock = show_options(
            "Curvature",
            self.menu_text,
            fields,
            lambda values: self._run(obj.Name, faces, values),
            instructions=tr("Reports each face's mid-parameter curvature and its extremes to Inspect; "
                         "it reads again when the samples change."),
            prompt=tr("Change the samples to read the curvature again."),
        )
        if dock is not None:
            _live_reading(dock, lambda values: self._run(obj.Name, faces, values))  # A4-07: no Done needed

    def _run(self, target, faces, values):  # pragma: no cover - GUI
        # A4-07: read-only, so the answer arrives through then= (worker when routed), never a GUI-thread wait.
        return call(invoke, self.operation_id,
                    lambda result: show_result_in_inspect(self.menu_text, result, self.tool_tip),
                    target=target, faces=faces, samples=int(dict(values)["samples"]))


def _repair_objects(command):  # pragma: no cover - GUI
    """A2-12: with nothing picked a Repair tool arms and waits for the body; else the picked objects."""
    if not FoamGui.Selection.getSelection() and _arm_tool(command):
        return []
    return _selected_objects()


class _StructuralRepair(_FoamCADCommand):
    """A previewed same-domain repair on one selected object."""

    pick_kinds = ("Body",)
    selection_hint = "the body to repair"

    def Activated(self):  # pragma: no cover - GUI
        objects = _repair_objects(self)
        if not objects:
            return
        target = objects[0].Name
        from . import surface_keys_params as kp  # BUG-2777: the op's keys (Advanced)

        fields = kp.option_fields(self.operation_id)
        show_options(
            "Repair",
            self.menu_text,
            fields,
            lambda values: scheduled(invoke, self.operation_id, target=target, **kp.params(self.operation_id, values)),
            preview=lambda values: preview(self.operation_id, target=target, **kp.params(self.operation_id, values)),
            instructions=(
                tr("Preview the topology delta first. The repair creates a governed "
                "replacement and preserves the source as lineage.")
            ),
            prompt=tr("Preview the change first, then Done."),
        )


class RemoveDuplicates(_StructuralRepair):
    operation_id = "PREP.REMOVE_DUPLICATES"
    menu_text = "Remove Duplicates"
    tool_tip = "Remove duplicate same-domain boundaries under zero-deviation policy"
    icon_key = "duplicates"


class RemoveExtraEdges(_StructuralRepair):
    operation_id = "PREP.REMOVE_EXTRA_EDGES"
    menu_text = "Remove Extra Edges"
    tool_tip = "Merge redundant same-domain edge splits under zero-deviation policy"
    icon_key = "extraedges"


def merge_params(values) -> dict:
    """Merge Faces / Simplify panel -> params: no angle (or 0) is the exact same-domain merge."""
    angle = values.get("angular_tolerance")
    degrees = float(getattr(angle, "value", angle) or 0.0)
    if degrees <= 0.0:
        return {}
    params = {"angular_tolerance": angle}
    if values.get("tolerance") is not None:
        params["tolerance"] = values["tolerance"]
    return params


class _TolerantRepair(_StructuralRepair):
    """R4-B7: same-domain merge with an optional angular tolerance and a live face-count preview."""

    def Activated(self):  # pragma: no cover - GUI
        objects = _repair_objects(self)
        if not objects:
            return
        target = objects[0].Name
        fields = (
            OptionField("angular_tolerance", "Merge faces within angle", "angle", 0.0, minimum=0.0, maximum=30.0,
                        help="0 merges only faces on exactly one surface; an angle also merges "
                             "near-coplanar / near-tangent faces."),
            OptionField("tolerance", "Merge faces within distance", default=0.01, minimum=0.0,
                        help="Used with an angle: the distance within which faces count as one surface."),
        )
        from . import surface_keys_params as kp  # BUG-2777: the op's other keys (Advanced)

        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)

        def run(values, dispatcher):
            return dispatcher(self.operation_id, target=target,
                              **kp.with_advanced(self.operation_id, merge_params(values), values, own))

        show_options(
            "Repair",
            self.menu_text,
            fields,
            lambda values: run(values, invoke),
            preview=lambda values: run(values, preview),
            instructions=(
                tr("Preview shows the faces before -> after. The repair creates a governed "
                "replacement and preserves the source as lineage; a merge by angle must stay "
                "within the distance given.")
            ),
            prompt=tr("Set the tolerances, preview, then Done."),
        )


class Simplify(_TolerantRepair):
    operation_id = "PREP.SIMPLIFY"
    menu_text = "Simplify"
    tool_tip = "Simplify same-domain topology without inferring design features"
    icon_key = "simplify"


class MergeFaces(_TolerantRepair):
    operation_id = "PREP.MERGE_FACES"
    menu_text = "Merge Faces"
    tool_tip = "Merge same-domain faces; optionally near-coplanar faces within an angle"
    icon_key = "mergefaces"


class FixInexactEdges(_FoamCADCommand):
    operation_id = "PREP.FIX_INEXACT_EDGES"
    menu_text = "Fix Inexact Edges"
    tool_tip = "Run ShapeFix within an explicit working and maximum tolerance"
    icon_key = "inexact"
    pick_kinds = ("Body",)
    selection_hint = "the body to repair"

    def Activated(self):  # pragma: no cover - GUI
        objects = _repair_objects(self)
        if not objects:
            return
        target = objects[0].Name
        fields = (
            OptionField("tolerance", "Working tolerance", default=0.01, minimum=0.0),
            OptionField("max_deviation", "Maximum deviation", default=0.01, minimum=0.0),
        )
        from . import surface_keys_params as kp  # BUG-2777: the op's other keys (Advanced)

        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)

        from .commands_repair import fit_fix_tolerance, fix_tolerance_error  # noqa: PLC0415
        from .options_host import FieldError  # noqa: PLC0415

        def params(values):
            reason = fix_tolerance_error(values)
            if reason:  # BUG-3492: refused beside the field with its reason, as Fix All does (BUG-3032)
                raise FieldError("tolerance", reason)
            return kp.with_advanced(self.operation_id, {name: values[name] for name in own}, values, own)

        dock = show_options(
            "Repair",
            self.menu_text,
            fields,
            lambda values: scheduled(invoke, self.operation_id, target=target, **params(values)),
            preview=lambda values: preview(self.operation_id, target=target, **params(values)),
            instructions=tr("The Facade rejects any measured deviation above the declared maximum."),
            prompt=tr("Set the tolerance and its maximum, preview, then Done."),
        )
        if dock is not None:
            fit_fix_tolerance(dock)  # BUG-3492: a tolerance typed above the maximum is refused as it is typed


_BOUNDARY_ROLES = (
    "wall", "inlet", "outlet", "symmetry", "farfield", "ground",
    "interface_side", "periodic_side", "baffle", "thin_wall",
    "porous_jump", "fan_disk", "external_boundary", "analysis_group",
)
_CELL_ROLES = (
    "fluid_volume", "solid_volume", "rotating_volume", "stationary_volume",
    "porous_volume", "refinement_volume", "overset_volume",
    "auxiliary_volume", "exclusion_volume",
)


class _IntentCommand(_FoamCADCommand):
    member_kind = "faces"
    roles = ()
    default_role = ""

    def _members(self):
        if self.member_kind == "faces":
            members = _selected_face_refs()
            if not members:
                user_error(
                    tr("[FoamCAD] %s: select one or more faces first\n") % tr(self.menu_text)
                )
            return members
        objects = _selected_objects()
        return [objects[0].Name] if objects else []

    def Activated(self):  # pragma: no cover - GUI
        members = self._members()
        if not members:
            return
        fields = (
            OptionField("name", "Display name", "text", self.menu_text),
            OptionField("export_name", "Export name", "text", ""),
            OptionField("role", "Role", "choice", self.default_role, self.roles),
        )
        from . import surface_keys_params as kp  # BUG-2777: the op's other keys (Advanced)

        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)
        show_options(
            "Name",
            self.menu_text,
            fields,
            lambda values: invoke(self.operation_id, members=members, **kp.with_advanced(
                self.operation_id, {name: values[name] for name in own}, values, own)),
            # An intent object changes no geometry: nothing to preview (TI-E-012).
            instructions=(
                tr("This creates an explicit unreviewed intent object. Solver physics "
                "is not inferred from the geometry.")
            ),
            prompt=tr("Fill in the fields, then Done."),
        )


class BoundaryGroup(_IntentCommand):
    operation_id = "SEM.BOUNDARY_GROUP.CREATE"
    menu_text = "Boundary Group"
    tool_tip = "Create an explicit published boundary group over selected faces"
    roles = _BOUNDARY_ROLES
    default_role = "wall"
    icon_key = "boundarygrp"


class CellZoneIntent(_IntentCommand):
    operation_id = "SEM.CELL_ZONE_INTENT.CREATE"
    menu_text = "Cell-Zone Intent"
    tool_tip = "Create an explicit volume mesh intent over the selected body"
    member_kind = "objects"
    roles = _CELL_ROLES
    default_role = "fluid_volume"
    icon_key = "cellzone"


class FaceZoneIntent(_IntentCommand):
    operation_id = "SEM.FACE_ZONE_INTENT.CREATE"
    menu_text = "Face-Zone Intent"
    tool_tip = "Create an explicit face mesh intent over selected faces"
    roles = _BOUNDARY_ROLES
    default_role = "analysis_group"
    icon_key = "facezone"


def up_to_picks(entries):
    """Source faces and the target face from a selection, or None.

    The last picked face is the target. Selection groups sub-elements by
    object, so a source and a target on the same body arrive as one entry
    with several faces (TI-A-27); on different bodies, as two entries.
    """
    picks = [(entry.Object.Name, int(str(name)[4:]))
             for entry in entries for name in entry.SubElementNames
             if str(name).startswith("Face") and str(name)[4:].isdigit()]
    if len(picks) < 2:
        return None
    target, target_face = picks[-1]
    base = picks[0][0]
    faces = [index for name, index in picks[:-1] if name == base]
    found = {"base": base, "faces": faces, "target": target, "target_face": target_face}
    more = [(name, index) for name, index in picks[:-1] if name != base]
    if more:  # PLAN-027 B (BUG-3950): faces to pull on other bodies are kept, not dropped
        found["more"] = more
    return found


#: Pull Up To's Result choice -> the facade's result_policy (BUG-2339).
UP_TO_RESULTS = {"Modify": "modify", "New body": "new_body", "Join": "join", "Cut": "cut",
                 "New component": "new_component"}


def up_to_fields(arguments=None, bodies=()):
    """The Pull Up To form (BUG-2339, A1-16): source faces and target face are pick boxes, filled from the
    selection when there is one and re-pickable while the tool is open; offset and Result as in Pull."""
    arguments = arguments or {}
    sources = tuple("%s.Face%d" % (arguments["base"], index) for index in arguments.get("faces", ()))
    sources += tuple("%s.Face%d" % pick for pick in arguments.get("more", ()))  # PLAN-027 B (BUG-3950)
    target = ("%s.Face%d" % (arguments["target"], arguments["target_face"])) if arguments.get("target") else ""
    return (
        OptionField("faces", "Faces to pull", "pick", sources, kinds=("Face",),
                    help="The planar faces to pull; faces on several bodies are pulled together, one undo step."),
        OptionField("up_to", "Up to", "pick", target, kinds=("Face",), limit=1,
                    help="The face to pull up to: planar at any angle or curved, on this body or another."),
        OptionField("offset", "Offset from face", "length", 0.0, minimum=-1e6,
                    help="Stop this far short of the face (negative: past it)."),
        OptionField("result_policy", "Result", "choice", "Modify", tuple(UP_TO_RESULTS),
                    help="Modify adds to the body; New body keeps the pulled volume separate; Join / Cut "
                         "merge it into or cut it from the Target body."),
        OptionField("target_body", "Target body", "choice", "", ("",) + tuple(bodies), remember=False),
        OptionField("component_name", "Component name", "text", "Component"),
        # 3-B (BUG-2764): the new stack node's name; blank keeps the operation's DirectEdit
        OptionField("name", "Name", "text", "", group="Advanced", remember=False,
                    help="Name of the new edit; empty: DirectEdit"),
    )


def _up_to_sources(values):
    refs = values.get("faces") or ()
    refs = (refs,) if isinstance(refs, str) else tuple(refs)
    sources = []
    for ref in refs:
        name, _, sub = str(ref).partition(".")
        if sub.startswith("Face") and sub[4:].isdigit():
            sources.append((name, int(sub[4:])))
    if not sources:
        raise ValueError(tr("pick the faces to pull"))
    return sources


def up_to_requests(values):
    """PLAN-027 B (BUG-3950): one DIRECT.PULL.UP_TO parameter set per body that holds faces to pull, in pick
    order, so faces on several bodies are all pulled up to the face (one CAD.BATCH, one undo step)."""
    sources = _up_to_sources(values)
    bases = list(dict.fromkeys(name for name, _ in sources))
    return [up_to_request(dict(values, faces=tuple("%s.Face%d" % pick for pick in sources if pick[0] == base)))
            for base in bases]


def up_to_request(values):
    """The DIRECT.PULL.UP_TO parameters of the form's values; ValueError says what is missing."""
    sources = _up_to_sources(values)
    bases = sorted({name for name, _ in sources})
    if len(bases) > 1:
        raise ValueError(tr("the faces to pull are on %d bodies (%s); Pull Up To acts on one body")
                         % (len(bases), ", ".join(bases)))
    target, _, sub = str(values.get("up_to") or "").partition(".")
    if not target or not sub.startswith("Face") or not sub[4:].isdigit():
        raise ValueError(tr("pick the face to pull up to"))
    policy = UP_TO_RESULTS.get(values.get("result_policy") or "Modify", "modify")
    params = {"base": bases[0], "faces": [index for _, index in sources], "target": target,
              "target_face": int(sub[4:]), "result_policy": policy}
    offset = values.get("offset")
    if offset is not None and abs(float(getattr(offset, "value", offset))) > 1e-12:
        params["offset"] = offset
    if policy in ("join", "cut"):
        if not values.get("target_body"):
            raise ValueError(tr("Join and Cut need a Target body"))
        params["target_body"] = values["target_body"]
    if policy == "new_component":
        params["component_name"] = values.get("component_name") or "Component"
    if str(values.get("name") or "").strip():
        params["name"] = str(values["name"]).strip()
    return params


class PullUpTo(_FoamCADCommand):
    operation_id = "DIRECT.PULL.UP_TO"
    menu_text = "Pull Up To"
    tool_tip = ("Pull faces up to another face: planar at any angle or curved, on the same body or another; "
                "with an offset, merged or kept separate")
    icon_key = "upto"

    def Activated(self):  # pragma: no cover - GUI
        # BUG-2339 / A1-16 / A2-02: the faces and the target are pick boxes, so the tool opens on a partial
        # selection (one face: the target is then picked in the form); nothing selected arms the tool as before.
        entries = FoamGui.Selection.getSelectionEx()
        if not entries and _arm_tool(self):
            return
        document = FoamApp.ActiveDocument
        if document is None:
            user_error(tr("[FoamCAD] Pull Up To: no active document\n"))
            return
        arguments = up_to_picks(entries)
        if arguments is None:  # one face (or faces of one body) picked: they are the faces to pull
            faces = [(entry.Object.Name, int(str(name)[4:])) for entry in entries
                     for name in entry.SubElementNames if str(name).startswith("Face") and str(name)[4:].isdigit()]
            if faces:
                arguments = {"base": faces[0][0], "faces": [i for n, i in faces if n == faces[0][0]]}
        bodies = tuple(obj.Name for obj in document.Objects
                       if hasattr(obj, "Shape") and len(getattr(obj.Shape, "Solids", ())) == 1)

        def run(values, dispatcher):
            requests = up_to_requests(values)
            if len(requests) == 1:
                return dispatcher(self.operation_id, **requests[0])
            if dispatcher is preview:  # as Offset Face: several bodies commit together, preview is for one
                from foamcad.facade import CommandResult, LifecycleState  # noqa: PLC0415
                return CommandResult(LifecycleState.PLANNED, self.operation_id, message=tr(
                    "Faces on %d bodies are pulled together on Done, one undo step; preview is for one body")
                    % len(requests))
            return invoke_each([(self.operation_id, params) for params in requests])

        dock = show_options(
            "Pull Up To",
            self.menu_text,
            up_to_fields(arguments, bodies),
            lambda values: run(values, invoke),
            preview=lambda values: run(values, preview),
            instructions=(
                tr("Pick the faces to pull, then the face to stop at (any shape, any body). A parallel plane "
                "keeps an exact Direct Edit Stack distance. Done applies; Esc cancels.")
            ),
            prompt=tr("Pick the faces to pull, then the face to stop at."),
        )
        if dock is not None:
            choice = dock._foamcad_fields["result_policy"][0]

            def update(*_):
                dock._foamcad_show_field("target_body", choice.currentText() in ("Join", "Cut"))
                dock._foamcad_show_field("component_name", choice.currentText() == "New component")

            choice.currentIndexChanged.connect(update)
            update()


#: PLAN-021 A4-21: one tool per analysis.  Surface Quality opens the tool that owns the chosen analysis, so
#: both ribbon entries offer the same options and give the same result from one implementation.
QUALITY_TOOLS = {"Curvature": "FoamCAD_CurvatureMap", "Draft": "FoamCAD_DraftAnalysis",
                 "Deviation": "FoamCAD_SurfaceDeviation"}


#: PLAN-024 W3-H (BUG-2860): the surface-quality kind -> the tool that draws it in the view (Show in the view).
_QUALITY_VIEW = {"curvature": "Curvature", "draft": "Draft", "deviation": "Deviation"}


class SurfaceQuality(_FoamCADCommand):
    """IA-A-12 / BUG-2860: PREP.ANALYZE's surface-quality checks (curvature, draft, deviation) on the selected
    body, with every key of the operation: surface_quality, samples, min_draft, pull_direction, reference.
    The report goes to Inspect; "Show in the view" also opens the tool that colours the chosen analysis."""

    operation_id = "PREP.ANALYZE"
    menu_text = "Surface Quality"
    tool_tip = (
        "Check curvature, draft against a pull direction, or deviation from a reference body on the selected "
        "body (PREP.ANALYZE surface quality); the report goes to Inspect."
    )
    icon_key = "colorby"

    def Activated(self):  # pragma: no cover - GUI
        try:
            from .commands import analyze_params, invoke_then, surface_quality_fields  # noqa: PLC0415
            from .options_host import FieldError  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD flat import path
            from commands import analyze_params, invoke_then, surface_quality_fields  # type: ignore  # noqa: PLC0415
            from options_host import FieldError  # type: ignore  # noqa: PLC0415

        quality = surface_quality_fields("Inputs", default="curvature")
        fields = (
            OptionField("surface_quality", "Analysis", "choice", "curvature",
                        tuple(c for c in quality[0].choices if c != "None"),
                        help="Curvature, draft against the pull direction, deviation from the reference body"),
        ) + quality[1:] + (
            OptionField("show_in_view", "Show in the view", "bool", True, group="Inputs",
                        help="Also open the tool that colours the chosen analysis on the body"),
        )

        def run(values):
            selection = FoamGui.Selection.getSelection()
            if not selection:
                raise FieldError("surface_quality", tr("select the body to check first"))
            params = analyze_params(dict(values, interference=True))
            kinds = params.get("surface_quality") or []

            def shown(result):
                show_result_in_inspect("Surface Quality", result, "PREP.ANALYZE surface quality")
                if values.get("show_in_view") and len(kinds) == 1 and result is not None and result.succeeded:
                    command = QUALITY_TOOLS[_QUALITY_VIEW[kinds[0]]]
                    open_tool = {  # literal command names: the non-facade gate (G2) reads them
                        "FoamCAD_CurvatureMap": lambda: FoamGui.runCommand("FoamCAD_CurvatureMap", 0),
                        "FoamCAD_DraftAnalysis": lambda: FoamGui.runCommand("FoamCAD_DraftAnalysis", 0),
                        "FoamCAD_SurfaceDeviation": lambda: FoamGui.runCommand("FoamCAD_SurfaceDeviation", 0),
                    }[command]
                    from PySide import QtCore  # noqa: PLC0415

                    reference = FoamApp.ActiveDocument.getObject(str(params.get("reference") or "").partition(".")[0]) \
                        if command == "FoamCAD_SurfaceDeviation" and FoamApp.ActiveDocument is not None else None
                    if reference is not None:  # M7 D-B045-5: the Against slot takes the second pick: the reference
                        def open_tool(run=open_tool, reference=reference):
                            FoamGui.Selection.addSelection(reference)
                            run()

                    QtCore.QTimer.singleShot(0, open_tool)  # after this form has retired; the selection stays

            return invoke_then(self.operation_id, shown, target=selection[0].Name, **params)

        show_options(
            "SurfaceQuality", self.menu_text, fields, run,
            instructions=tr("Select the body, choose the analysis and Done: the report goes to Inspect. Draft "
                         "needs a pull direction, deviation a reference body (Inputs)."),
            prompt=tr("Select the body, choose the analysis, then Done."),
            follows_selection=True,
        )


_ZEBRA_STYLES = {"Zebra (reflection)": "zebra", "Isophote (normal)": "isophote"}
_ZEBRA_DIRECTIONS = {"Screen horizontal": "screen_x", "Screen vertical": "screen_y",
                     "Toward viewer": "view", "World X": "x", "World Y": "y", "World Z": "z"}


def zebra_values(values):
    """The option-panel values as `foamcad.cad.zebra` options."""
    return {"style": _ZEBRA_STYLES[values["style"]],
            "direction": _ZEBRA_DIRECTIONS[values["direction"]],
            "stripes": int(values["stripes"]), "width": float(values["width"])}


class Zebra(_FoamCADCommand):
    """SM-31: zebra / isophote stripes on the shaded bodies. A view effect only.

    There is no facade operation: nothing in the document changes, so the
    command is available whenever a document is open.
    """

    menu_text = "Zebra Stripes"
    tool_tip = (
        "Show reflection (zebra) or isophote stripes on the selected bodies, or on "
        "every body when nothing is selected, to judge surface continuity: stripes "
        "run on across a smooth seam and break at a crease. Press again to remove them."
    )
    icon_key = "zebra"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None

    def Activated(self):  # pragma: no cover - GUI
        try:
            from . import zebra
        except ImportError:  # FoamCAD flat import path
            import zebra  # type: ignore[no-redef]
        from types import SimpleNamespace  # noqa: PLC0415

        document = FoamApp.ActiveDocument
        if zebra.clear(document.Name):
            FoamGui.updateGui()
            return
        view = FoamGui.ActiveDocument.ActiveView
        names = {obj.Name for obj in FoamGui.Selection.getSelection()} or None
        objects = zebra.shape_objects(document, names)
        if not objects:
            user_error(tr("Zebra Stripes: no shaded body to show stripes on."))
            return
        fields = (
            OptionField("style", "Style", "choice", "Zebra (reflection)", tuple(_ZEBRA_STYLES),
                        help="Zebra reflects a striped room; isophotes band equal angle to a light."),
            OptionField("direction", "Stripe direction", "choice", "Screen horizontal",
                        tuple(_ZEBRA_DIRECTIONS),
                        help="Screen directions follow the camera; world axes stay on the model."),
            OptionField("stripes", "Stripes", "int", 10, minimum=1, maximum=100,
                        help="Dark stripes per half turn of the reflected or normal direction."),
            OptionField("width", "Dark fraction", "number", 0.5, minimum=0.05, maximum=0.95,
                        help="Share of each stripe period drawn dark."),
        )
        state = {"committed": False}

        def apply(values, keep):
            try:
                display = zebra.show(document, view, objects, zebra_values(values))
            except ValueError as exc:
                return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False,
                                       message=str(exc), artifacts=())
            if keep:
                state["committed"] = True
            return SimpleNamespace(
                status="COMMITTED", succeeded=True, needs_review=False, artifacts=(),
                message=trn("Stripes on %d body; the document is unchanged.",
                            "Stripes on %d bodies; the document is unchanged.", len(display.objects))
                        % len(display.objects))

        dock = show_options(
            "Zebra", self.menu_text, fields,
            lambda values: apply(values, True),
            preview=lambda values: apply(values, False),
            instructions=(
                tr("Stripes update live. Smooth (G2) seams keep the stripes continuous, a "
                "tangent break (G1) kinks them and a crease (G0) offsets them. Done keeps "
                "them until you press Zebra Stripes again; Cancel removes them.")
            ),
            prompt=tr("Adjust the stripes; Done keeps them, Cancel removes them."),
        )
        if dock is None:
            return
        from PySide import QtCore  # noqa: PLC0415

        def remove_on_cancel(watched, event):
            if (event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide)
                    and not state["committed"]):
                zebra.clear(document.Name)
            return False

        dock._foamcad_zebra_restore = _event_filter(remove_on_cancel, dock)  # BUG-215
        dock.installEventFilter(dock._foamcad_zebra_restore)


_CURVATURE_QUANTITIES = {"Mean": "mean", "Gaussian": "gaussian", "Max principal": "max",
                         "Min principal": "min"}


def curvature_map_values(values):
    """The option-panel values as `foamcad.cad.curvature_map` options."""
    return {"quantity": _CURVATURE_QUANTITIES[values["quantity"]],
            "range": None if values["auto_range"] else [float(values["low"]), float(values["high"])],
            "combs": bool(values["combs"]), "comb_samples": int(values["comb_samples"]),
            "comb_scale": float(values["comb_scale"]) if float(values["comb_scale"]) > 0 else None}


def _selected_edges():
    """{object name: [edge index]} of the edges picked in the 3D view."""
    edges = {}
    for entry in FoamGui.Selection.getSelectionEx():
        for subname in entry.SubElementNames:
            if str(subname).startswith("Edge") and str(subname)[4:].isdigit():
                edges.setdefault(entry.Object.Name, []).append(int(str(subname)[4:]))
    return edges


class CurvatureMap(_FoamCADCommand):
    """SM-32: curvature colour map and combs on the selected bodies. A view effect only.

    There is no facade operation: nothing in the document changes, so the
    command is available whenever a document is open. ``CAD.CURVATURE``
    reports the same values as numbers.
    """

    menu_text = "Curvature Map"
    tool_tip = (
        "Colour the selected bodies (every visible body when nothing is selected) by "
        "mean, Gaussian or principal curvature, and draw curvature combs on the "
        "selected edges or curves. Press again to remove them."
    )
    icon_key = "curvaturemap"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None

    def Activated(self):  # pragma: no cover - GUI
        try:
            from . import curvature_map
        except ImportError:  # FoamCAD flat import path
            import curvature_map  # type: ignore[no-redef]
        from types import SimpleNamespace  # noqa: PLC0415

        document = FoamApp.ActiveDocument
        if curvature_map.clear(document.Name):
            FoamGui.updateGui()
            return
        names = {obj.Name for obj in FoamGui.Selection.getSelection()} or None
        objects = curvature_map.shape_objects(document, names)
        if not objects:
            user_error(tr("Curvature Map: no visible shape to analyse."))
            return
        edges = _selected_edges() or None
        fields = (
            OptionField("quantity", "Quantity", "choice", "Mean", tuple(_CURVATURE_QUANTITIES),
                        help="Mean and Gaussian combine both principal curvatures; convex is positive."),
            OptionField("auto_range", "Automatic colour range", "bool", True,
                        help="Blue to red across the 2nd to 98th percentile of the values."),
            OptionField("low", "Blue at (1/mm)", "number", -0.1, minimum=-1.0e3, maximum=1.0e3),
            OptionField("high", "Red at (1/mm)", "number", 0.1, minimum=-1.0e3, maximum=1.0e3),
            OptionField("combs", "Curvature combs", "bool", bool(edges),
                        help="Teeth along the selected edges (every edge when none is selected), "
                             "curvature times the scale, pointing away from the centre."),
            OptionField("comb_samples", "Teeth per edge", "int", 40, minimum=2, maximum=500),
            OptionField("comb_scale", "Comb scale (mm per 1/mm, 0 = auto)", "number", 0.0,
                        minimum=0.0, maximum=1.0e9),
        )
        # BUG-2653: the principal curvatures at the view-mesh vertices are read in a worker (CAD.CURVATURE with
        # vertices, `curvature_map.MapRequest`) and kept per mesh; the GUI thread only colours them.
        state = {"committed": False, "dock": None, "text": None, "request": None, "commit": None, "failure": ""}

        def show_key():
            dock = state["dock"]
            if dock is None or state["text"] is None:
                return
            try:
                dock._foamcad_curvature_legend.setText(state["text"])
            except (AttributeError, RuntimeError):  # the dock has retired
                pass

        def refused(message):
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False,
                                   message=message, artifacts=())

        def landed(request):
            """The worker's read ended, on this thread: draw the committed map, or show the preview again."""
            if state["request"] is request:
                state["request"] = None
            if request.failure:
                state["failure"] = request.failure
            if state["commit"] is not None:
                return refused(state["failure"]) if state["failure"] else draw(state["commit"], True)
            dock = state["dock"]
            if dock is not None:
                from PySide import QtCore  # noqa: PLC0415

                QtCore.QTimer.singleShot(0, getattr(dock, "_foamcad_request_preview", lambda: None))
            return None

        def apply(values, keep, again=True):
            try:
                missing = curvature_map.reads(objects, curvature_map_values(values), edges)
            except ValueError as exc:
                return refused(str(exc))
            if state["failure"]:
                return refused(tr("Curvature Map: the curvature read failed: %s") % state["failure"])
            if not missing:
                return draw(values, keep)
            if keep:
                state["commit"] = values
            request = state["request"]
            if request is None:
                request = curvature_map.MapRequest(missing, landed, invoke)
                state["request"] = None if request.done else request
            if keep:
                return request  # the card waits for it ("Working in the background…") and Esc cancels it
            if request.done:  # read in this call (no scheduler): the cache is filled
                return apply(values, keep, False) if again else refused(tr("Curvature Map: nothing was read"))
            count = sum(getattr(ask, "count", 0) for ask in missing)
            return SimpleNamespace(
                status="RUNNING", succeeded=False, needs_review=False, artifacts=(),
                message=trn("Reading curvature at %d vertex in the background…",
                            "Reading curvature at %d vertices in the background…", count) % count
                if count else tr("Reading curvature combs in the background…"))

        def out_of_date():
            curvature_map.clear(document.Name)
            state["text"] = follow_model.out_of_date_text()
            show_key()

        def repeat(values, wanted):
            """F-10-14: the shape has changed: its values are read again, the map drawn when they are there."""
            def ready(request):
                if not wanted():
                    return
                if request is not None and request.failure or edge_counts() != counted:
                    follow_model.out_of_date(self.menu_text)
                else:
                    draw(values, False)

            missing = curvature_map.reads(objects, curvature_map_values(values), edges)
            if missing and edge_counts() == counted:
                curvature_map.MapRequest(missing, ready, invoke)
            else:
                ready(None)

        def edge_counts():  # combs on picked edges: other edges carry their numbers when some come or go
            return [obj.Shape.countElement("Edge") for obj in objects if obj.Name in (edges or ())]

        counted = edge_counts()

        def draw(values, keep):
            try:
                display = curvature_map.show(document, objects, curvature_map_values(values), edges)
            except ValueError as exc:
                return refused(str(exc))
            if keep:
                state["committed"] = True
            follow_model.follow(("curvature_map", document.Name), self.menu_text, document.Name,
                                [obj.Name for obj in objects], out_of_date,
                                lambda wanted: repeat(values, wanted), place=False)
            state["text"] = display.legend()
            from PySide import QtCore  # noqa: PLC0415

            QtCore.QTimer.singleShot(0, show_key)
            return SimpleNamespace(
                status="COMMITTED", succeeded=True, needs_review=False, artifacts=(),
                message=trn("Curvature on %d object; the document is unchanged.",
                            "Curvature on %d objects; the document is unchanged.",
                            len(display.objects)) % len(display.objects))

        dock = show_options(
            "CurvatureMap", self.menu_text, fields,
            lambda values: apply(values, True),
            preview=lambda values: apply(values, False),
            instructions=(
                tr("The map updates live: blue low, green middle, red high, grey where "
                "curvature is undefined. A colour step at a seam is a curvature (G2) "
                "break; a step in a comb's envelope is one too. Done keeps the display "
                "until you press Curvature Map again; Cancel removes it.")
            ),
            prompt=tr("Adjust the map; Done keeps it, Cancel removes it."),
        )
        if dock is None:
            return
        from PySide import QtCore, QtWidgets  # noqa: PLC0415

        legend = QtWidgets.QLabel("", dock.widget())
        legend.setWordWrap(True)
        legend.setObjectName("FoamCADCurvatureLegend")
        layout = dock.widget().layout()
        at = layout.indexOf(dock._foamcad_status)
        layout.insertWidget(at + 1 if at >= 0 else layout.count(), legend)
        dock._foamcad_curvature_legend = legend
        state["dock"] = dock
        show_key()
        auto, combs = dock._foamcad_fields["auto_range"][0], dock._foamcad_fields["combs"][0]

        def update_fields(*_):
            for name in ("low", "high"):
                dock._foamcad_show_field(name, not auto.isChecked())
            for name in ("comb_samples", "comb_scale"):
                dock._foamcad_show_field(name, combs.isChecked())

        auto.toggled.connect(update_fields)
        combs.toggled.connect(update_fields)
        update_fields()

        def remove_on_cancel(watched, event):
            if (event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide)
                    and not state["committed"]):
                request, state["request"] = state["request"], None
                if request is not None:
                    request.cancel()
                curvature_map.clear(document.Name)
            return False

        dock._foamcad_curvature_restore = _event_filter(remove_on_cancel, dock)  # BUG-215
        dock.installEventFilter(dock._foamcad_curvature_restore)


COMMANDS = {
    "FoamCAD_SurfaceQuality": SurfaceQuality,
    "FoamCAD_Zebra": Zebra,
    "FoamCAD_CurvatureMap": CurvatureMap,
    "FoamCAD_Interference": Interference,
    "FoamCAD_Clearance": Clearance,
    "FoamCAD_WallThickness": WallThickness,
    "FoamCAD_Curvature": Curvature,
    "FoamCAD_PrepRemoveDuplicates": RemoveDuplicates,
    "FoamCAD_PrepRemoveExtraEdges": RemoveExtraEdges,
    "FoamCAD_PrepFixInexactEdges": FixInexactEdges,
    "FoamCAD_PrepSimplify": Simplify,
    "FoamCAD_PrepMergeFaces": MergeFaces,
    "FoamCAD_BoundaryGroup": BoundaryGroup,
    "FoamCAD_CellZoneIntent": CellZoneIntent,
    "FoamCAD_FaceZoneIntent": FaceZoneIntent,
    "FoamCAD_DirectPullUpTo": PullUpTo,
}


__all__ = ["COMMANDS"]
