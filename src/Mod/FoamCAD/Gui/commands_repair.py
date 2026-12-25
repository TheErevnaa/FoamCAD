# SPDX-License-Identifier: LGPL-2.1-or-later
"""CF-2: the Repair tab collapsed to Check / Fix / Advanced.

Check opens the findings dock (per-finding Fix, Fix all, the export scorecard); Fix runs PREP.FIX on
the selection with a tolerance panel; Advanced lists the individual repair tools the tab used to
show side by side.  Every mutation is a facade call (PREP.FIX or the tool's own operation).
"""

from __future__ import annotations

import math

import FoamApp
import FoamGui

try:
    from .commands import _FoamCADCommand, _arm_tool, invoke, refuse_without_geometry, scheduled, preview
    from .statusbar import user_error
    from . import surface_keys_params as kp
except ImportError:  # pragma: no cover - FoamCAD's flat import path
    from commands import _FoamCADCommand, _arm_tool, invoke, refuse_without_geometry, scheduled, preview  # type: ignore
    from statusbar import user_error  # type: ignore[no-redef]
    import surface_keys_params as kp  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: The tools Advanced lists, label -> command, in the order the old Repair tab showed them.
ADVANCED_TOOLS = (
    ("Stitch", "FoamCAD_PrepSew"), ("Heal", "FoamCAD_PrepHeal"), ("Missing Faces", "FoamCAD_SurfaceFill"),
    ("Small Faces", "FoamCAD_PrepRemoveSmall"), ("Fix Orientation", "FoamCAD_OrientFix"),
    ("Duplicates", "FoamCAD_PrepRemoveDuplicates"), ("Extra Edges", "FoamCAD_PrepRemoveExtraEdges"),
    ("Inexact Edges", "FoamCAD_PrepFixInexactEdges"), ("Simplify", "FoamCAD_PrepSimplify"),
    ("Merge Faces", "FoamCAD_PrepMergeFaces"), ("Mesh to Solid", "FoamCAD_MeshToSolid"),
    ("Fill All Holes", "FoamCAD_PrepFillHoles"), ("Fix Topology", "FoamCAD_PrepFixTopology"),
)

#: PREP.FIX_TOPOLOGY `mode` values the panel offers, as it labels them.
TOPOLOGY_MODES = ("non_manifold", "self_intersection", "overlap", "gap")


def _refuse_and_arm(command, text):  # pragma: no cover - GUI
    """C-6: a wrong pick is explained and the tool stays armed for the right one, as with nothing selected
    (BUG-1573); it used to explain and vanish."""
    user_error(text)
    _arm_tool(command)


class RepairCheck(_FoamCADCommand):
    operation_id = "PREP.ANALYZE"
    icon_key = "checkgeo"
    menu_text = "Check"
    tool_tip = (
        "Check the selected body and list what stops it being ready for export, with a Fix on each "
        "finding that has an automatic fix and a Fix all. Read-only until you press Fix."
    )

    def Activated(self):  # pragma: no cover - GUI
        try:
            from .repair_check import show_check_panel
        except ImportError:
            from repair_check import show_check_panel  # type: ignore[no-redef]
        return show_check_panel()


def _mm(value):
    from foamcad.cad.units import to_mm  # noqa: PLC0415

    try:
        return to_mm(value)
    except Exception:  # noqa: BLE001 - not a length (a bare number from a test or an old form): as typed
        return float(getattr(value, "value", value) or 0.0)


def fix_tolerance_error(values):
    """BUG-3032: why Fix All's working tolerance cannot run (it is above the maximum deviation), or None."""
    tolerance, most = _mm(values.get("tolerance")), _mm(values.get("max_deviation"))
    if most > 0.0 and tolerance > most:
        return tr("%g mm is above the maximum deviation (%g mm): lower it, or raise the maximum") % (tolerance, most)
    return None


def fit_fix_tolerance(dock):  # pragma: no cover - GUI
    """BUG-3032: a recalled working tolerance above the recalled maximum deviation (1.01 over 0.1 mm made every
    run refused) opens lowered to the maximum, so the form opens ready to run; a tolerance typed above it is
    refused beside the field as it is typed (the form's own typed-value check, so Enter and Done are held too)."""
    from foamcad.facade import Quantity  # noqa: PLC0415

    widget, units = dock._foamcad_fields["tolerance"]
    values = dock._foamcad_values()
    if fix_tolerance_error(values) is not None:
        if units is not None:
            units.setCurrentIndex(units.findText("mm"))
        widget.setValue(min(0.01, _mm(values.get("max_deviation"))))
    own = getattr(widget, "_foamcad_problem", None)

    def problem():
        reason = own() if own is not None else ""
        if reason:
            return reason
        typed = widget.valueFromText(widget.cleanText())
        unit = units.currentText() if units is not None else "mm"
        return fix_tolerance_error(dict(dock._foamcad_values(), tolerance=Quantity(typed, unit))) or ""

    widget._foamcad_problem = problem


class RepairFixAll(_FoamCADCommand):
    operation_id = "PREP.FIX"
    icon_key = "fixall"
    menu_text = "Fix All"
    tool_tip = (
        "Fix every finding of the selected body that has an automatic fix (heal, stitch, remove small "
        "faces) in one undo step, then show whether it is ready for export."
    )

    def Activated(self):  # pragma: no cover - GUI
        selection = FoamGui.Selection.getSelection()
        if len(selection) != 1:
            _refuse_and_arm(self, tr("[FoamCAD] select the one body to fix\n"))
            return None
        if refuse_without_geometry(self.menu_text, selection):
            _arm_tool(self)
            return None
        from .options_host import FieldError, OptionField, show_options

        target = selection[0].Name
        fields = (
            OptionField("tolerance", "Working tolerance", default=0.01, minimum=0.0,
                        help="At most the maximum deviation"),
            OptionField("max_deviation", "Maximum deviation per fix", default=0.1, minimum=0.0),
        )
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)  # BUG-2777: name, smallest feature (Advanced)

        def apply(values):
            # BUG-2623: one routed run, no DRY_RUN first (that analysed and ran every stage on the GUI thread,
            # 134 s on the pavilion). W2 N9-14c: a run that would change nothing is refused by the operation
            # itself, so no empty undo step; the host keeps the form open with the reason beside it.
            values = dict(values)
            reason = fix_tolerance_error(values)
            if reason:
                raise FieldError("tolerance", reason)  # BUG-3032: refused beside the field, not by the op
            sent = kp.with_advanced(self.operation_id, {name: values[name] for name in own}, values, own)
            return invoke(self.operation_id, target=target, refuse_unchanged=True, **sent)

        dock = show_options(
            "RepairFix", self.menu_text, fields, apply,
            instructions=tr("Fixes what Check lists, within the declared deviation. Enter commits one undo step "
            "and keeps the original; Esc cancels."),
            prompt=tr("Fix what Check lists; Enter applies and keeps the original."),
        )
        if dock is not None:
            fit_fix_tolerance(dock)
        return dock


class RepairAdvanced(_FoamCADCommand):
    operation_id = "PREP.HEAL"
    icon_key = "repairadv"
    menu_text = "Advanced"
    tool_tip = "The individual repair tools: stitch, heal, small faces, orientation, duplicates, edges, simplify, merge."

    def Activated(self):  # pragma: no cover - GUI
        from PySide import QtGui, QtWidgets  # noqa: PLC0415

        from .options_host import run_once  # noqa: PLC0415 - OD-1: one use

        menu = QtWidgets.QMenu(FoamGui.getMainWindow())
        menu.setObjectName("FoamCADRepairAdvancedMenu")
        for label, command in ADVANCED_TOOLS:
            action = menu.addAction(tr(label))
            action.triggered.connect(lambda _c=False, name=command: run_once(name))
        menu.exec(QtGui.QCursor.pos())


def topology_params(values) -> dict:
    """Fix Topology panel -> PREP.FIX_TOPOLOGY params; `close_gaps` travels only with mode gap."""
    mode = str(values.get("mode") or "non_manifold")
    params = {"mode": mode}
    if mode == "gap":
        params["close_gaps"] = values["close_gaps"]
        if int(values.get("anchor") or 0) > 0:  # BUG-1022/1023: 0 keeps the first body in place
            params["anchor"] = int(values["anchor"])
    return params


def measured_gap(obj):
    """BUG-1023: the widest gap between the body's solids (`repair_extra.widest_gap`), or None."""
    from foamcad.prep.repair_extra import widest_gap  # noqa: PLC0415

    try:
        solids = list(obj.Shape.Solids)
        return widest_gap(solids)
    except Exception:  # noqa: BLE001 - no shape / OCCT failure: keep the typed default
        return None


def gap_frame(dock, gap):  # pragma: no cover - GUI
    """BUG-1023: the Close-gaps handle starts on one side of the widest gap and runs across it."""
    if gap is None or gap[0] <= 0.0:
        return
    distance, a, b = gap
    direction = tuple((q - p) / distance for p, q in zip(a, b))

    def frame(handle, name):
        return (tuple(a), direction) if name == "close_gaps" else None

    dock._foamcad_frame = frame
    handle = getattr(dock, "_foamcad_handle", None)
    if handle is not None:
        handle.rebuild()


def fill_holes_params(values) -> dict:
    """Fill Holes panel -> PREP.FILL_HOLES params; a 0 limit means every hole."""
    limit = values.get("max_hole_size")
    return {"max_hole_size": limit} if float(getattr(limit, "value", limit) or 0.0) > 0.0 else {}


class PrepFillHoles(_FoamCADCommand):
    operation_id = "PREP.FILL_HOLES"
    icon_key = "removeholes"
    menu_text = "Fill All Holes"
    tool_tip = (
        "Close every hole (loop of free edges) in the selected body, or only the ones up to a size, "
        "with planar or fitted patches. Closed holes make a solid when the shell closes."
    )

    def Activated(self):  # pragma: no cover - GUI
        selection = FoamGui.Selection.getSelection()
        if len(selection) != 1:
            _refuse_and_arm(self, tr("[FoamCAD] select the one body whose holes to fill\n"))
            return None
        if refuse_without_geometry(self.menu_text, selection):
            _arm_tool(self)
            return None
        from .options_host import OptionField, show_options

        target = selection[0].Name
        fields = (
            OptionField("max_hole_size", "Fill holes up to (0 = every hole)", default=0.0, minimum=0.0,
                        help="The size is the hole's bounding-box diagonal; larger openings stay open."),
        )
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)  # BUG-2777: name, policy, tolerances (Advanced)

        def run(values, dispatcher):
            sent = kp.with_advanced(self.operation_id, fill_holes_params(values), values, own)
            return dispatcher(self.operation_id, target=target, **sent)

        return show_options(
            "FillHoles", self.menu_text, fields,
            lambda values: run(values, invoke),
            preview=lambda values: run(values, preview),
            instructions=tr("Fills the holes and shows the result in the Check dock. Enter commits one undo step; "
            "Esc cancels."),
            prompt=tr("Type the largest hole to fill, then press Enter."),
        )


class PrepFixTopology(_FoamCADCommand):
    operation_id = "PREP.FIX_TOPOLOGY"
    icon_key = "meshevaluate"
    menu_text = "Fix Topology"
    tool_tip = (
        "Repair B-Rep topology Check flags: split non-manifold edges, fuse crossing surface lumps, trim "
        "overlapping bodies, or close gaps between bodies up to a width."
    )

    def Activated(self):  # pragma: no cover - GUI
        selection = FoamGui.Selection.getSelection()
        if len(selection) != 1:
            _refuse_and_arm(self, tr("[FoamCAD] select the one body to repair\n"))
            return None
        if refuse_without_geometry(self.menu_text, selection):
            _arm_tool(self)
            return None
        from .options_host import OptionField, show_options

        target = selection[0].Name
        gap = measured_gap(selection[0])  # BUG-1023: default the limit to the widest measured gap
        solids = len(getattr(selection[0].Shape, "Solids", []) or [])
        limit = math.ceil(gap[0] * 1.001 * 1e4) / 1e4 if gap else 0.1
        fields = (
            OptionField("mode", "Repair", "choice", "non_manifold", TOPOLOGY_MODES,
                        help="non_manifold: split edges shared by 3+ faces; self_intersection: fuse crossing "
                             "surface lumps; overlap: trim later bodies against earlier ones; gap: snap "
                             "bodies together."),
            OptionField("close_gaps", "Close gaps up to (mode gap)", default=limit, minimum=0.0,
                        help=tr("Defaults to the widest gap measured between the body's solids {gap}; "
                                "drag the arrow across the gap or type a limit.").format(
                                    gap=f"({gap[0]:.6g} mm)" if gap else tr("(none found)"))),  # i18n-ok: unit
            OptionField("anchor", "Anchor solid (mode gap; 0 = first)", "int", 0, minimum=0,
                        maximum=max(solids, 1),
                        help="The solid that stays put; the others snap nearest-first onto it."),
        )
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)  # BUG-2777: name, policy, tolerances (Advanced)

        def run(values, dispatcher):
            sent = kp.with_advanced(self.operation_id, topology_params(values), values, own)
            return dispatcher(self.operation_id, target=target, **sent)

        dock = show_options(
            "FixTopology", self.menu_text, fields,
            lambda values: run(values, invoke),
            preview=lambda values: run(values, preview),
            instructions=tr("Each repair keeps the original and refuses when it cannot make the body better. "
            "Enter commits one undo step; Esc cancels."),
            prompt=tr("Choose the repair, then press Enter."),
        )
        if dock is not None:
            gap_frame(dock, gap)
        return dock


class MeshToSolid(_FoamCADCommand):
    operation_id = "PREP.MESH_TO_SOLID"
    icon_key = "meshsolid"
    menu_text = "Mesh to Solid"
    tool_tip = (
        "Repair a triangle mesh file (STL, OBJ, PLY, OFF) and build a solid from it: duplicates, "
        "small holes, orientation. The result is tessellated, not exact geometry, and a mesh that "
        "is still open is refused. This repairs a mesh; it does not generate one."
    )

    def Activated(self):  # pragma: no cover - GUI
        from .options_host import OptionField, file_dialog, show_options  # noqa: PLC0415

        if FoamApp.ActiveDocument is None:
            user_error(tr("[FoamCAD] Mesh to Solid: no active document\n"))
            return None
        # 2B FILE-DIALOG-SITES: the folder is remembered under the `mesh` key.
        path = file_dialog("open", FoamGui.getMainWindow(), tr("Mesh to Solid"),
                           "Mesh files (*.stl *.obj *.ply *.off)", key="mesh")
        if not path:
            return None
        from foamcad.prep.handlers import MESH_HOLE_EDGES

        fields = (
            OptionField("max_hole_edges", "Largest hole to fill (edges)", "int", MESH_HOLE_EDGES, minimum=0,
                        maximum=100000,
                        help="Holes bounded by up to this many edges are filled first; a larger "
                        "opening stays open and the conversion is refused."),
            OptionField("refine", "Merge coplanar triangles", "bool", True),
        )
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)  # BUG-2777: name, policy, tolerances (Advanced)

        def apply(values):
            own_params = {"path": str(path), "max_hole_edges": int(values["max_hole_edges"]),
                          "refine": bool(values["refine"])}
            sent = kp.with_advanced(self.operation_id, own_params, values, own)
            return scheduled(invoke, self.operation_id, **sent)

        return show_options(
            "MeshToSolid", tr("Mesh to Solid: %s") % path.replace("\\", "/").rsplit("/", 1)[-1], fields, apply,
            instructions=tr("Repairs the mesh and builds a solid, then Done. Esc cancels."),
            prompt=tr("Set the largest hole to fill; Done builds the solid."),
        )


COMMANDS = {
    "FoamCAD_PrepFillHoles": PrepFillHoles,
    "FoamCAD_PrepFixTopology": PrepFixTopology,
    "FoamCAD_MeshToSolid": MeshToSolid,
    "FoamCAD_RepairCheck": RepairCheck,
    "FoamCAD_RepairFixAll": RepairFixAll,
    "FoamCAD_RepairAdvanced": RepairAdvanced,
}
