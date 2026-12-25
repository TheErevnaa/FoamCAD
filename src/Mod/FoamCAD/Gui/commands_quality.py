# SPDX-License-Identifier: LGPL-2.1-or-later
"""Quality Report (G1, CR-09): continuity gap, angle and curvature with located failures.

Select edges (a sewn edge compares its two faces, a free edge is paired with the
nearest free edge of another face) or whole bodies, choose the thresholds and the
class every edge must reach, and Done runs ``CAD.ANALYZE.CONTINUITY``: adaptive
stations along each edge, B-Rep validity, everything stored on the document. The
result opens in the Quality Report dock, where a row selects the edge in the model
and marks its worst point. With nothing selected the command reopens the report
stored on the document. Discovered by `Gui.commands.discover_family_commands`.
"""

from __future__ import annotations

import FoamApp
import FoamGui

try:  # pragma: no cover - depends on how FoamCAD put us on sys.path
    from .commands import _FoamCADCommand, invoke
    from .options_host import OptionField, show_options
    from .statusbar import user_error
    from . import quality_panel
except ImportError:  # pragma: no cover
    from commands import _FoamCADCommand, invoke  # type: ignore
    from options_host import OptionField, show_options  # type: ignore
    from statusbar import user_error  # type: ignore
    import quality_panel  # type: ignore

from foamcad.cad import quality_report as qr
from foamcad.cad import surface_analysis as sa
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def scope_from_selection(entries):
    """({"target": [...], "edges": [...]}) from [(object name, [sub-element names])].

    A picked edge is measured on its own; an object picked whole, or through its faces, is
    measured edge by edge."""
    target, edges = [], []
    for name, subs in entries:
        picked = [s for s in subs if s.startswith("Edge")]
        edges += ["%s.%s" % (name, s) for s in picked]
        if not picked and name not in target:
            target.append(name)
    return {"target": target, "edges": edges}


def selection_scope():  # pragma: no cover - GUI
    entries = []
    for entry in FoamGui.Selection.getSelectionEx():
        if hasattr(entry.Object, "Shape") and not entry.Object.Shape.isNull():
            entries.append((entry.Object.Name, list(entry.SubElementNames or ())))
    return scope_from_selection(entries)


def fields():
    return QualityReport.fields()


def payload(scope, values):
    out = {k: values[k] for k in ("g0_tolerance", "g1_tolerance", "search_tolerance")}
    out.update({"min_class": values["min_class"], "validity": bool(values["validity"]),
                "g2_absolute_per_mm": float(values["g2_absolute_per_mm"]),
                "g2_relative": float(values["g2_relative"]), "stations": int(values["stations"]),
                "refine_levels": int(values["refine_levels"]), "worst": int(values["worst"]),
                "max_edges": int(values["max_edges"])})
    if values.get("time_budget_s") is not None:
        out["time_budget_s"] = float(values["time_budget_s"])
    if values.get("store") is False:
        out["store"] = False  # the default (True) is sent as nothing
    if scope["target"]:
        out["target"] = list(scope["target"])
    if scope["edges"]:
        out["edge_refs"] = list(scope["edges"])
    return out


#: PLAN-021 A4-21: the thresholds Continuity (Surface tab, one seam) shares with the Quality Report (many edges).
#: Both run `surface_analysis.continuity`; both offer these fields from this one table, so the same seam reads
#: the same in either.
SEAM_FIELDS = ("g0_tolerance", "g1_tolerance", "g2_absolute_per_mm", "g2_relative", "search_tolerance",
               "stations", "refine_levels", "worst")


def seam_fields():
    """The continuity threshold fields, in the order `SEAM_FIELDS` names them."""
    return (
        OptionField("g0_tolerance", "Gap tolerance (G0)", default=sa.DEFAULT_G0_MM, minimum=1e-6,
                    help="Largest positional gap that still counts as joined, in model units"),
        OptionField("g1_tolerance", "Tangent angle (G1)", "angle", sa.DEFAULT_G1_DEG, minimum=1e-6,
                    help="Largest angle between the face normals that still counts as tangent"),
        OptionField("g2_absolute_per_mm", "Curvature absolute (1/mm)", "number", sa.DEFAULT_G2_ABSOLUTE,
                    minimum=0.0, maximum=1.0, group="Thresholds"),
        OptionField("g2_relative", "Curvature relative", "number", sa.DEFAULT_G2_RELATIVE, minimum=0.0,
                    maximum=1.0, group="Thresholds"),
        OptionField("search_tolerance", "Pairing distance", default=sa.DEFAULT_SEARCH_MM, minimum=1e-6,
                    group="Thresholds", help="How far apart two free edges may be and still be one seam"),
        OptionField("stations", "Stations per edge", "int", sa.MIN_STATIONS, minimum=sa.MIN_STATIONS,
                    maximum=4096, group="Sampling"),
        OptionField("refine_levels", "Refine levels", "int", sa.DEFAULT_REFINE_LEVELS, minimum=0, maximum=12,
                    group="Sampling", help="Bisect intervals where a value still varies"),
        OptionField("worst", "Worst stations listed", "int", sa.DEFAULT_WORST, minimum=1, maximum=100,
                    group="Sampling"),
    )


class QualityReport(_FoamCADCommand):
    operation_id = "CAD.ANALYZE.CONTINUITY"
    menu_text = "Quality Report"
    tool_tip = (
        "Measure the gap, tangent angle and curvature mismatch along the selected edges or whole bodies, "
        "check the B-Rep, and list every failure with its edge, parameter and 3D point. The report is saved "
        "in the document; click a row to find the spot. With nothing selected, reopen the saved report."
    )
    icon_key = "qualityreport"  # M7 D-B044-5: its own icon

    @staticmethod
    def fields():
        seam = seam_fields()
        return seam[:2] + (
            OptionField("min_class", "Required class", "choice", "G1", ("G0", "G1", "G2"),
                        help="Every measured edge must reach this class. Use G0 for a body with intended sharp edges"),
            OptionField("validity", "B-Rep validity check", "bool", True,
                        help="BRepCheck and the OCCT BOP check, with failing faces and edges located"),
        ) + seam[2:] + (
            OptionField("max_edges", "Most edges measured", "int", qr.DEFAULT_MAX_EDGES, minimum=1, maximum=100000,
                        group="Sampling", help="Edges beyond this are listed as not measured"),
            OptionField("time_budget_s", "Time budget (s)", "number", qr.DEFAULT_TIME_BUDGET_S, minimum=0.0,
                        group="Sampling", help="After this many seconds the remaining edges are listed as unsampled"),
            OptionField("store", "Save the report in the document", "bool", True, group="Sampling",
                        help="Off runs the check without writing it into the document"),
        )

    def Activated(self):  # pragma: no cover - GUI
        scope = selection_scope()
        if not scope["target"] and not scope["edges"]:
            stored = qr.load_reports(FoamApp.ActiveDocument)
            if not stored:
                user_error(tr("[FoamCAD] Quality Report: select edges or bodies to analyse first\n"))
                return
            quality_panel.show_report(stored[0])
            return
        holder = {}

        def run(values):
            # Routed: the stored report comes back as the worker's doc_props (2D.4, changeset_gaps_check). The report
            # opens when it ends (2D.2).
            def done(result):
                report = quality_panel.artifact_payload(result) if result is not None else None
                if report is not None:
                    holder["panel"] = quality_panel.show_report(report)

            return invoke(self.operation_id, then=done, **payload(scope, values))

        show_options(
            "FoamCAD_QualityReport", self.menu_text, self.fields(), run,
            instructions=(
                tr("Edges: %d, bodies: %d. Done measures them, stores the report on the document and opens the "
                "Quality Report dock; Esc cancels. Nothing in the model changes.") % (
                    len(scope["edges"]), len(scope["target"]))),
            prompt=tr("Set the options, then Done measures and opens the report."))


#: GUI command name -> class, merged by `Gui.commands.discover_family_commands`.
COMMANDS: dict[str, type] = {
    "FoamCAD_QualityReport": QualityReport,
}
