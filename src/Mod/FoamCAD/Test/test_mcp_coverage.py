# SPDX-License-Identifier: LGPL-2.1-or-later
"""Ribbon -> MCP route coverage and the GUI option -> operation input map (MCP plan P0).

Promotes Plan/artifacts/mcp-coverage-20261001/mcp_coverage.py into a test.

- Every ribbon control gets a route: a typed facade op, a read-only query, a
  layout/workbench control, a deliberate exclusion (``EXCLUDED``, plan §5), or a
  listed gap (``Test/mcp_coverage/ribbon_routes.csv``, route ``gap``). A new
  control with none of these fails; so does a listed gap that has since gained
  a route (remove it from the list).
- For every GUI command class with an ``operation_id``, each ``OptionField``
  is mapped to the operation input it sets (same name, or traced through
  ``values[...]``, directly or via one local variable, into a keyword or dict
  key). ``Test/mcp_coverage/option_inputs.csv`` holds the map. Static tracing
  is conservative: an option it cannot trace (``untraced``) is either a real
  MCP gap or a composite the GUI builds in code (x/y/z -> position); each one
  needs a look (plan P6). A new untraced option that is not already listed
  fails; a listed one that now maps fails too (shrink the list).

Regenerate both CSVs after a deliberate change:
    python Test/test_mcp_coverage.py --write
Print the plan §2.2 table:
    python Test/test_mcp_coverage.py --table
"""

from __future__ import annotations

import ast
import csv
import os
import re
import sys
import unittest
from collections import Counter, defaultdict
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui import ribbon_spec  # noqa: E402
from foamcad.agent.mcp import TOOLS as MCP_TOOLS  # noqa: E402
from foamcad.facade.params import DECLARED  # noqa: E402
from foamcad.query import QUERIES  # noqa: E402

DATA = Path(__file__).resolve().parent / "mcp_coverage"
ROUTES_CSV = DATA / "ribbon_routes.csv"
OPTIONS_CSV = DATA / "option_inputs.csv"

#: Plan §5 deliberate exclusions, plus the panels plan P6 keeps GUI-only.
#: Spreadsheet buttons are NOT here: PLAN-024 4-D gave them typed ops (MCP_ROUTES).
EXCLUDED = {
    **dict.fromkeys(("FoamCAD_PairsPanel", "FoamCAD_CfdDataPanel"),
                    "P6: panels stay GUI-only (FoamMesh hand-off F14/F24; their ops have routes)"),
    **dict.fromkeys(("Std_DlgMacroExecute", "Std_DlgMacroExecuteDirect", "Std_DlgMacroRecord",
                     "Std_SceneInspector", "FoamCAD_DependencyGraph", "Std_DlgParameter"),
                    "§5 Advanced › Developer: arbitrary code or internal access"),
    **dict.fromkeys(("Std_DlgCustomize", "Std_WhatsThis", "FoamCAD_StartAgentSession"),
                    "§5 Advanced › Governance: GUI configuration or the human starting the session"),
    **dict.fromkeys(("ui:3d-mode",),
                    "§5 human_decision interaction state (UI.MODE.*)"),
    **dict.fromkeys(("Draft_Snap_Lock", "Draft_Snap_Angle", "Draft_Snap_Extension", "Draft_Snap_Parallel",
                     "Draft_Snap_Special", "Draft_Snap_Dimensions", "Draft_Snap_WorkingPlane", "Draft_Snap_Endpoint",
                     "Draft_Snap_Midpoint", "Draft_Snap_Center", "Draft_Snap_Intersection", "Draft_Snap_Perpendicular",
                     "Draft_Snap_Near", "Draft_Snap_Ortho", "Draft_Snap_Grid", "Draft_ToggleConstructionMode"),
                    "C1 DR-6: Draft interaction state (snaps, working plane, point editing) or a settings dialog"),
    **dict.fromkeys(("Sketcher_EditSketch", "Sketcher_LeaveSketch", "Sketcher_Grid", "Sketcher_Snap",
                     "Std_UnitsCalculator", "FoamCAD_SketchSnapToGrid"),  # BUG-3199: the Sketcher snap preference
                    "§5 interaction state or utility with no model effect"),
    **dict.fromkeys(("FoamCAD_QuickStart", "FoamCAD_CommandSearch", "FoamCAD_KeyboardShortcuts",
                     "FoamCAD_NamedRegionsPanel", "FoamCAD_PublishPanel"),
                    "P6: panels and help stay GUI-only"),
    **dict.fromkeys(("Std_Print", "Std_PrintPdf", "Std_PrintPreview", "FoamCAD_CheckForUpdates"),
                    "A10: GUI view state, printing or application chrome with no model effect"),
    **dict.fromkeys(("FoamCAD_SelectEdgeLoop", "FoamCAD_SelectEdgeRing", "FoamCAD_SelectBySize",
                     "FoamCAD_SelectByColour"),
                    "D8: selection-only (a GUI pick helper); an agent names the entities it wants"),
    **dict.fromkeys(("FoamCAD_MacroRecord", "FoamCAD_MacroPlay"),
                    "D8: records and replays Facade calls; an agent already issues them itself"),
    **dict.fromkeys(("FoamCAD_SupportBundle",),
                    "D8: writes a local diagnostics zip for the user; application chrome"),
    **dict.fromkeys(("FoamCAD_DocumentRecovery",),
                    "D8: reviews recovery checkpoints; restoring makes a new file, application chrome"),
    **dict.fromkeys(("FoamCAD_RepairAdvanced",),
                    "PLAN-024 BUG-2851: opens the Advanced menu only; each entry carries its own op"),
}

def _routes(kind_, target, note, *actions):
    return dict.fromkeys(actions, (kind_, target, note))


#: Controls whose button calls no facade op but whose effect an agent reaches
#: another way (plan P3, P4, P7): a `view_*` tool (ADR-MCP-001), another MCP
#: tool, or a facade op the button's native command is equivalent to.
#: action -> (route, target, note). Targets are checked to exist.
MCP_ROUTES = {
    **_routes("equivalent_op", "DOC.SAVE", "P3", "Std_Save"),
    **_routes("equivalent_op", "DOC.SAVE_AS", "P3", "Std_SaveAs"),
    **_routes("equivalent_op", "DOC.REVERT", "P3", "FoamCAD_Revert"),
    **_routes("equivalent_op", "DOC.RECOMPUTE", "P3", "Std_Refresh"),
    **_routes("equivalent_op", "DOC.HISTORY.UNDO", "P3, ADR-MCP-002: facade-journaled steps only", "Std_Undo"),
    **_routes("equivalent_op", "DOC.HISTORY.REDO", "P3, ADR-MCP-002: facade-journaled steps only", "Std_Redo"),
    **_routes("mcp_tool", "document_open", "P3: DOC.OPEN stays on the app endpoint", "Std_Open",
              "FoamCAD_OpenPart"),
    **_routes("mcp_tool", "document_list", "PLAN-032 F2: scope all / project / samples, then document_open",
              "FoamCAD_RecentFiles", "FoamCAD_ProjectFiles", "FoamCAD_Samples"),
    **_routes("equivalent_op", "DOC.EXPORT.*", "the Export dialog's formats", "FoamCAD_Export",
              "FoamCAD_ExportWithOptions"),
    **_routes("equivalent_op", "CAD.ASSEMBLY.DUPLICATE", "P3: copy + paste linked is one op",
              "FoamCAD_AssemblyPasteLinked"),  # PLAN-035 A1: Copy left the ribbon (tree menu)
    **_routes("equivalent_op", "CAD.ASSEMBLY.COPY.INDEPENDENT", "P3", "FoamCAD_AssemblyPasteIndependent"),
    **_routes("equivalent_op", "CAD.VISIBILITY.SET", "isolate / visible",
              "FoamCAD_AssemblyIsolate", "FoamCAD_AssemblyIsolateTransparent", "FoamCAD_AssemblyExitIsolation"),
    **_routes("view_tool", "view_style", "PLAN-024 BUG-2858: random_color runs Std_RandomColor", "Std_RandomColor"),
    **_routes("view_tool", "view_select", "PLAN-024 BUG-2858 / BUG-2961: select all / visible",
              "FoamCAD_SelectAll", "Std_SelectVisibleObjects"),
    **_routes("view_tool", "view_focus", "PLAN-024 BUG-2783: mode / scope / exit", "FoamCAD_FocusFaces",
              "FoamCAD_FocusFacesWireframe", "FoamCAD_FocusOtherFaces", "FoamCAD_FocusFacesTransparent",
              "FoamCAD_ExitFocus"),
    **_routes("view_tool", "view_set", "P4 camera", "Std_ViewIsometric", "Std_ViewDimetric", "Std_ViewTrimetric",
              "Std_ViewFront", "Std_ViewTop", "Std_ViewRight", "Std_ViewRear", "Std_ViewBottom", "Std_ViewLeft",
              "Std_ViewHome", "Std_ViewFitAll", "Std_ViewFitSelection", "FoamCAD_AlignToSelection",
              "Std_ViewRotateRight", "Std_ViewZoomIn", "Std_ViewZoomOut"),
    **_routes("view_tool", "view_set", "PLAN-024 BUG-2857 / BUG-2962: region, the dragged box", "Std_ViewBoxZoom"),
    **_routes("view_tool", "view_named", "PLAN-024 BUG-2779: list / apply / save / delete / rename, one store with "
              "CAD.CAMERA.*", "FoamCAD_NamedViews", "FoamCAD_SaveNamedView"),
    **_routes("view_tool", "view_turntable", "PLAN-024 BUG-2859", "FoamCAD_Turntable"),
    **_routes("mcp_tool", "scene_gui", "PLAN-028 MCP lane: action turntable_start / turntable_stop / turntable_status",
              "FoamCAD_TurntableLive"),
    # PLAN-028 PC (SM01-SM04): the SpaceMouse switches (Spaceball Motion parameters, no model effect)
    **_routes("mcp_tool", "scene_spacemouse", "PLAN-028 PC: action set values lock_rotation / lock_translation / lock_horizon / orbit_selection",
              "FoamCAD_SpaceMouseLockRotation", "FoamCAD_SpaceMouseLockTranslation",
              "FoamCAD_SpaceMouseLockHorizon", "FoamCAD_SpaceMouseOrbitSelection"),
    **_routes("mcp_tool", "param_slider", "PLAN-028 MCP lane: the panel's sliders (list / begin / set / commit / "
              "cancel) and range preview", "FoamCAD_ParametersPanel"),
    **_routes("view_tool", "view_section", "PLAN-024 BUG-3208: one plane at any point / normal (the dialog's X, Y, Z "
              "or view plane); ui_state section_plane.planes reads the dialog's planes back", "Std_ToggleClipPlane"),
    **_routes("view_tool", "view_set", "P4: align_to the sketch", "Sketcher_ViewSketch"),
    **_routes("view_tool", "view_style", "P4", "Std_DrawStyleShaded", "Std_DrawStyleFlatLines",
              "Std_DrawStyleWireframe", "Std_DrawStyleHiddenLine", "Std_DrawStyleNoShading", "Std_DrawStylePoints",
              "Std_DrawStyleAsIs", "Std_ToggleTransparency"),
    **_routes("view_tool", "view_style", "PLAN-028 A3: shadows / shadow_catcher / ambient_occlusion, one CAD.SCENE.SET",
              "FoamCAD_SceneShadows", "FoamCAD_SceneShadowCatcher", "FoamCAD_SceneAmbientOcclusion"),
    **_routes("view_tool", "view_overlay", "P4", "Draft_ToggleGrid", "Std_AxisCross"),
    **_routes("view_tool", "view_overlay", "P4: per-object bounding_box, not the selection-highlight preference",
              "FoamCAD_BoundingBox"),
    **_routes("view_tool", "view_section", "P4", "FoamCAD_SectionPanel"),
    **_routes("view_tool", "view_section", "P4: at the sketch", "Sketcher_ViewSection"),
    **_routes("view_tool", "view_regions", "P4: UI.REGION.*", "ui:color-by-region", "ui:show-unassigned",
              "ui:isolate-domain", "ui:interface-xray"),
    **_routes("mcp_tool", "view_capture", "P4", "Std_ViewScreenShot"),
    # A10 (UX-3, IO-6): the capture dialog is the screenshot tool at a chosen size; the camera
    # projection is part of the view camera.
    **_routes("mcp_tool", "view_capture", "A10 IO-6", "FoamCAD_CaptureImage"),
    **_routes("view_tool", "view_set", "PLAN-024 BUG-2780: projection", "Std_PerspectiveCamera",
              "Std_OrthographicCamera"),
    # SK-1: the Sketcher's own edits and relations are reachable as typed sketch ops.
    **_routes("equivalent_op", "CAD.LOFT", "PLAN-024 BUG-2852: the tool picks CAD.LOFT, CAD.SWEEP, CAD.SURFACE.FILL or "
              "CAD.SURFACE.NETWORK from the picked curves", "FoamCAD_SurfaceFromCurves"),
    **_routes("equivalent_op", "CAD.SKETCH.TRIM", "SK-1", "Sketcher_Trimming"),
    **_routes("equivalent_op", "CAD.SKETCH.EXTEND", "SK-1", "Sketcher_Extend"),
    **_routes("equivalent_op", "CAD.SKETCH.OFFSET", "SK-1", "Sketcher_Offset"),
    **_routes("equivalent_op", "CAD.SKETCH.CONSTRAINT.ADD", "SK-1", "Sketcher_ConstrainPointOnObject",
              "Sketcher_ConstrainSymmetric", "Sketcher_ConstrainTangent", "Sketcher_ConstrainEqual",
              "Sketcher_ConstrainLock", "Sketcher_ConstrainCoincident", "Sketcher_ConstrainHorizontal",
              "Sketcher_ConstrainVertical", "Sketcher_ConstrainParallel", "Sketcher_ConstrainPerpendicular"),
    **_routes("mcp_tool", "view_capture", "display=zebra / curvature", "FoamCAD_Zebra", "FoamCAD_CurvatureMap"),
    # A1 (SK-1/SK-2): the native move, turn, scale and array tools are the typed sketch transform ops.
    **_routes("equivalent_op", "CAD.SKETCH.MOVE", "A1 SK-1", "Sketcher_Translate"),
    **_routes("equivalent_op", "CAD.SKETCH.ROTATE", "A1 SK-1", "Sketcher_Rotate"),
    **_routes("equivalent_op", "CAD.SKETCH.SCALE", "A1 SK-1", "Sketcher_Scale"),
    **_routes("equivalent_op", "CAD.SKETCH.PATTERN.LINEAR", "A1 SK-1", "Sketcher_RectangularArray"),
    # PLAN-021 A3-06 / A3-14: the stock tools now on the ribbon, and the named patterns.
    **_routes("equivalent_op", "CAD.SKETCH.PATTERN.LINEAR", "PLAN-021 A3-14", "FoamCAD_SketchLinearPattern"),
    **_routes("equivalent_op", "CAD.SKETCH.PATTERN.CIRCULAR", "PLAN-021 A3-14", "FoamCAD_SketchCircularPattern"),
    **_routes("equivalent_op", "CAD.SKETCH.MIRROR", "PLAN-021 A3-06", "Sketcher_Symmetry"),
    **_routes("equivalent_op", "CAD.SKETCH.GEOMETRY.CREATE", "PLAN-024 4-C: circle/arc through three points",
              "Sketcher_Create3PointCircle", "Sketcher_Create3PointArc"),
    **_routes("equivalent_op", "CAD.SKETCH.CONSTRAINT.ADD", "PLAN-021 A3-06: diameter", "Sketcher_ConstrainDiameter"),
    # C1 (DR-6): the stock Draft tools on the Drafting tab are the typed DRAFT.* ops.
    **_routes("equivalent_op", "DRAFT.DRAW", "C1 DR-6", "Draft_Line", "Draft_Wire", "Draft_Rectangle", "Draft_Circle",
              "Draft_Arc", "Draft_Arc_3Points", "Draft_Polygon", "Draft_Ellipse", "Draft_BSpline", "Draft_Point",
              "Draft_Text", "Draft_Dimension"),
    **_routes("equivalent_op", "DRAFT.MODIFY", "C1 DR-6", "Draft_Move", "Draft_Rotate", "Draft_Scale", "Draft_Offset",
              "Draft_Mirror", "Draft_Clone", "Draft_Fillet", "Draft_Join", "Draft_Upgrade", "Draft_Downgrade",
              "Draft_OrthoArray", "Draft_PolarArray"),
    **_routes("equivalent_op", "DRAFT.HATCH", "C1 DR-6", "Draft_Hatch"),
    **_routes("equivalent_op", "DRAFT.LAYER", "C1 DR-6", "Draft_Layer", "Draft_AddToLayer"),
    # E2 (BUG-801/990/991): the native rectangle methods, Trim/Extend, Stretch, Split, the path/point arrays,
    # Bezier, Label and ShapeString have typed equivalents.
    **_routes("equivalent_op", "CAD.SKETCH.RECTANGLE", "E2 BUG-801", "FoamCAD_SketchRectangle3",
              "FoamCAD_SketchRectangle3Center"),
    **_routes("equivalent_op", "DRAFT.MODIFY", "E2 BUG-990/991", "Draft_Trimex", "Draft_Stretch", "Draft_Split",
              "Draft_PathArray", "Draft_PointArray"),
    **_routes("equivalent_op", "DRAFT.DRAW", "E2 BUG-991", "Draft_BezCurve", "Draft_Label", "Draft_ShapeString"),
    # mcp-coverage-20261108: native Sketcher tools whose result one typed sketch op makes.
    **_routes("equivalent_op", "CAD.SKETCH.GEOMETRY.CREATE", "20261108: geometry line/circle/arc/ellipse/bspline",
              "Sketcher_CreateLine", "Sketcher_CreateCircle", "Sketcher_CreateEllipseByCenter",
              "Sketcher_CreateArcOfEllipse", "Sketcher_CreateArc", "Sketcher_CreateBSpline",
              "Sketcher_CreateBSplineByInterpolation", "Sketcher_CreatePeriodicBSplineByInterpolation",
              "Sketcher_CreatePeriodicBSpline"),
    **_routes("equivalent_op", "CAD.SKETCH.RECTANGLE", "20261108: mode corner / centre", "Sketcher_CreateRectangle",
              "Sketcher_CreateRectangle_Center"),
    **_routes("equivalent_op", "CAD.SKETCH.CONSTRAINT.ADD", "20261108: distance/distance_x/distance_y/radius/"
              "angle/block", "Sketcher_Dimension", "Sketcher_ConstrainDistance", "Sketcher_ConstrainDistanceX",
              "Sketcher_ConstrainDistanceY", "Sketcher_ConstrainRadius", "Sketcher_ConstrainAngle",
              "Sketcher_ConstrainBlock"),
    **_routes("equivalent_op", "CAD.SKETCH.CONVERT", "20261108: mode project, link true", "Sketcher_Projection"),
    **_routes("equivalent_op", "CAD.SKETCH.STATUS", "20261108: the solver's verdict, read only",
              "FoamCAD_SketchValidate"),
    **_routes("equivalent_op", "CAD.SKETCH.GEOMETRY.REPLACE", "20261108: one rebuild via replacements (BUG-083)",
              "FoamCAD_HoldRebuild"),
    **_routes("mcp_tool", "workflow_state", "20261108: with workflow_edit / workflow_run / workflow_suppress",
              "FoamCAD_WorkflowHistory"),
    **_routes("mcp_tool", "document_inspect", "20261108: features and their parameters", "FoamCAD_FeatureBrowser"),
    # PLAN-024 4-C (BUG-2765): the Sketch tab's stock tools that had no typed route.
    **_routes("equivalent_op", "CAD.SKETCH.ATTACH", "PLAN-024 4-C: support + mode", "Sketcher_MapSketch"),
    **_routes("equivalent_op", "CAD.SKETCH.REORIENT", "PLAN-024 4-C: plane/reverse/offset",
              "Sketcher_ReorientSketch"),
    **_routes("equivalent_op", "CAD.SKETCH.MERGE", "PLAN-024 4-C", "Sketcher_MergeSketches"),
    **_routes("equivalent_op", "CAD.SKETCH.MIRROR_SKETCH", "PLAN-024 4-C: about x_axis/y_axis/origin",
              "Sketcher_MirrorSketch"),
    **_routes("equivalent_op", "CAD.SKETCH.RECTANGLE", "PLAN-024 4-C: corner_radius", "Sketcher_CreateOblong"),
    **_routes("equivalent_op", "CAD.SKETCH.GEOMETRY.CREATE", "PLAN-024 4-C: geometry point",
              "Sketcher_CreatePoint"),
    **_routes("equivalent_op", "CAD.SKETCH.SLOT", "PLAN-024 4-C", "Sketcher_CreateSlot"),
    **_routes("equivalent_op", "CAD.SKETCH.ARC_SLOT", "PLAN-024 4-C: ends round/flat", "Sketcher_CreateArcSlot"),
    **_routes("equivalent_op", "CAD.SKETCH.POLYGON", "PLAN-024 4-C: sides", "Sketcher_CreateRegularPolygon"),
    **_routes("equivalent_op", "CAD.SKETCH.POLYLINE", "PLAN-024 4-C: line segments, closed",
              "Sketcher_CreatePolyline"),
    **_routes("equivalent_op", "CAD.SKETCH.SPLIT", "PLAN-024 4-C", "Sketcher_Split"),
    **_routes("equivalent_op", "CAD.SKETCH.JOIN", "PLAN-024 4-C: continuity g0/g1/auto", "Sketcher_JoinCurves"),
    **_routes("equivalent_op", "CAD.SKETCH.CARBON_COPY", "PLAN-024 4-C", "Sketcher_CarbonCopy"),
    **_routes("equivalent_op", "CAD.SKETCH.CONSTRUCTION", "PLAN-024 4-C: set or toggle",
              "Sketcher_ToggleConstruction"),
    **_routes("equivalent_op", "CAD.SKETCH.CONSTRAINT.DRIVING", "PLAN-024 4-C: set or toggle",
              "Sketcher_ToggleDrivingConstraint"),
    # PLAN-024 4-D (BUG-2765 Draft half, BUG-3008): the native buttons' typed ops. A clipboard is GUI state an
    # agent cannot share, so copy + paste is one op (plan revision 6).
    **_routes("equivalent_op", "DRAFT.EDIT", "PLAN-024 4-D: node move / insert / delete", "Draft_Edit"),
    **_routes("equivalent_op", "DRAFT.ANNOTATION_STYLE", "PLAN-024 4-D: create / update / rename / delete / apply",
              "Draft_AnnotationStyleEditor"),
    **_routes("equivalent_op", "DRAFT.DRAW", "PLAN-024 4-D: plane XY / XZ / YZ / a face, plane_offset",
              "Draft_SelectPlane"),
    **_routes("equivalent_op", "DRAFT.LAYER", "PLAN-024 4-D: the manager's create / add / lock; 4-D FU: its row "
              "(name, on/off, colours, width, draw style, transparency) is create and set", "Draft_LayerManager"),
    **_routes("equivalent_op", "CAD.OBJECT.COPY", "PLAN-024 4-D: copy + paste is one op", "FoamCAD_Copy",
              "FoamCAD_Paste", "Std_DuplicateSelection"),
    **_routes("equivalent_op", "CAD.SKETCH.GEOMETRY.COPY", "PLAN-024 4-D: copy / cut + paste is one op",
              "Sketcher_CopyClipboard", "Sketcher_Cut", "Sketcher_Paste"),
    **_routes("equivalent_op", "CAD.SKETCH.CONSTRAINT.AUTO", "PLAN-024 4-D: the constraints the toggle adds",
              "FoamCAD_SketchAutoConstraints"),
    # PLAN-035 A1: Assembly_ActivateAssembly left the ribbon for the tree menu, so it needs no route here.
    **_routes("equivalent_op", "CAD.SPREADSHEET.CREATE", "PLAN-024 4-D", "Spreadsheet_CreateSheet"),
    **_routes("equivalent_op", "CAD.SPREADSHEET.IMPORT", "PLAN-024 4-D", "Spreadsheet_Import"),
    **_routes("equivalent_op", "CAD.SPREADSHEET.ALIAS", "PLAN-024 4-D", "Spreadsheet_SetAlias"),
    **_routes("equivalent_op", "CAD.SPREADSHEET.EXPORT", "PLAN-024 4-D", "Spreadsheet_Export"),
    **_routes("equivalent_op", "CAD.BIM.AXIS", "PLAN-024 4-D", "Arch_Axis"),
    **_routes("equivalent_op", "CAD.BIM.AXIS_SYSTEM", "PLAN-024 4-D", "Arch_AxisSystem"),
    **_routes("equivalent_op", "CAD.BIM.CLASSIFICATION", "PLAN-024 4-D", "BIM_Classification"),
    **_routes("equivalent_op", "CAD.BIM.IFC_PROPERTIES", "PLAN-024 4-D", "BIM_IfcProperties"),
    **_routes("equivalent_op", "CAD.BIM.IFC_ELEMENTS", "PLAN-024 4-D", "BIM_IfcElements"),
    **_routes("equivalent_op", "CAD.BIM.LEVEL", "PLAN-024 4-D: the Levels & Views dock lists and edits levels; "
              "rename / show are CAD.OBJECT.RENAME / CAD.VISIBILITY.SET", "BIM_Views"),
}


#: The plan's §2.2 column order; `kind` reproduces mcp_coverage.py exactly.
KINDS = ("facade op", "query", "native FoamCAD cmd", "FoamCAD GUI cmd (no op)",
         "UI mode (no op)", "layout/workbench")


def kind(button, declared=DECLARED, queries=QUERIES) -> str:
    """The baseline script's classification (Plan/artifacts/mcp-coverage-20261001)."""
    if button.facade in declared:
        return "facade op"
    if button.facade in queries:
        return "query"
    if button.facade.startswith("UI."):
        return "UI mode (no op)"
    if button.action.startswith(("ui:", "wb:")):
        return "layout/workbench"
    if button.status == "native":
        return "native FoamCAD cmd"
    return "FoamCAD GUI cmd (no op)"


def route(button, declared=DECLARED, queries=QUERIES) -> str:
    """typed_op / query / MCP_ROUTES route / layout / excluded / unrouted (a gap unless listed)."""
    k = kind(button, declared, queries)
    if k == "facade op":
        return "typed_op"
    if k == "query":
        return "query"
    if button.action in MCP_ROUTES:
        return MCP_ROUTES[button.action][0]
    if button.action in EXCLUDED:
        return "excluded"
    if k == "layout/workbench":
        return "layout"
    return "unrouted"


def ribbon_rows(spec=ribbon_spec, declared=DECLARED, queries=QUERIES) -> list[dict]:
    rows = []
    for tab, group, button in spec.iter_buttons():
        r = route(button, declared, queries)
        rows.append({"tab": tab.label, "group": group.label, "label": button.label,
                     "action": button.action, "status": button.status, "facade": button.facade,
                     "kind": kind(button, declared, queries),
                     "route": "gap" if r == "unrouted" else r,
                     "reason": EXCLUDED.get(button.action, "") or (
                         "{1} ({2})".format(*MCP_ROUTES[button.action]) if button.action in MCP_ROUTES else "")})
    return rows


def table(rows) -> str:
    per_tab = defaultdict(Counter)
    for r in rows:
        per_tab[r["tab"]][r["kind"]] += 1
    lines = ["| Tab | All | Typed op | Query | Native FoamCAD | FoamCAD GUI, no op | UI mode, no op | Layout |",
             "|---|---|---|---|---|---|---|---|"]
    total = Counter()
    for tab, counts in per_tab.items():
        total.update(counts)
        lines.append(f"| {tab} | {sum(counts.values())} | " + " | ".join(str(counts[k]) for k in KINDS) + " |")
    lines.append(f"| **Total** | **{sum(total.values())}** | "
                 + " | ".join(f"**{total[k]}**" for k in KINDS) + " |")
    routes = Counter(r["route"] for r in rows)
    lines.append("")
    lines.append(f"routes: {dict(sorted(routes.items()))}; distinct actions "
                 f"{len({r['action'] for r in rows})}; ops {len(DECLARED)}, "
                 f"declared keys {sum(len(v) for v in DECLARED.values())}")
    return "\n".join(lines)


# -- GUI option -> operation input map ---------------------------------------

_GUI_FILES = tuple(sorted((MODULE / "Gui").glob("commands*.py"))) + (MODULE / "Gui" / "dimension_edit.py",
                                                                     # PLAN-024 1-I: the camera panels
                                                                     MODULE / "Gui" / "camera_panel.py")
_VALUES = ("values", "v", "vals", "options", "opts")


def _parents(tree):
    parent = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parent[child] = node
    return parent


def _option_fields(node):
    """(name, kind) of every OptionField(...) call with a literal name under `node`."""
    for call in ast.walk(node):
        if isinstance(call, ast.Call) and getattr(call.func, "id", None) == "OptionField" and call.args \
                and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
            field_kind = "length"
            if len(call.args) > 2 and isinstance(call.args[2], ast.Constant):
                field_kind = call.args[2].value
            for kw in call.keywords:
                if kw.arg == "kind" and isinstance(kw.value, ast.Constant):
                    field_kind = kw.value.value
            yield call.args[0].value, field_kind


def _value_reads(node):
    """Subscript/get reads of a values dict: values["x"], values.get("x")."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Subscript) and isinstance(sub.value, ast.Name) and sub.value.id in _VALUES \
                and isinstance(sub.slice, ast.Constant) and isinstance(sub.slice.value, str):
            yield sub, sub.slice.value
        elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "get" \
                and isinstance(sub.func.value, ast.Name) and sub.func.value.id in _VALUES \
                and sub.args and isinstance(sub.args[0], ast.Constant) and isinstance(sub.args[0].value, str):
            yield sub, sub.args[0].value


def _target_key(node, parent):
    """The keyword or dict key a values[...] read ends up in, climbing expressions."""
    child = node
    while child in parent:
        up = parent[child]
        if isinstance(up, ast.keyword) and up.arg:
            return up.arg
        if isinstance(up, ast.Dict):
            for key, value in zip(up.keys, up.values):
                if value is child and isinstance(key, ast.Constant) and isinstance(key.value, str):
                    return key.value
            return None
        if isinstance(up, ast.Assign):
            for target in up.targets:
                if isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant) \
                        and isinstance(target.slice.value, str):
                    return target.slice.value
            return None
        if isinstance(up, (ast.stmt, ast.Lambda, ast.comprehension)):
            return None
        child = up
    return None


def _variable_uses(node, parent):
    """{local name: keywords/dict keys it is passed as}: `d = values["x"]; f(distance=d)`."""
    uses = defaultdict(set)
    for name in ast.walk(node):
        if isinstance(name, ast.Name) and isinstance(name.ctx, ast.Load):
            key = _target_key(name, parent)
            if isinstance(key, str):
                uses[name.id].add(key)
    return uses


def _literal_keys(node):
    """Keyword names and dict-literal keys anywhere under `node`: what the command sets."""
    keys = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.keyword) and sub.arg:
            keys.add(sub.arg)
        elif isinstance(sub, ast.Dict):
            keys.update(k.value for k in sub.keys if isinstance(k, ast.Constant) and isinstance(k.value, str))
        elif isinstance(sub, ast.Assign):
            for target in sub.targets:
                if isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant) \
                        and isinstance(target.slice.value, str):
                    keys.add(target.slice.value)
    return keys


def _command_classes():
    """{class name: (file, ClassDef, module functions, parent map)} across the GUI command files."""
    classes, functions = {}, {}
    for path in _GUI_FILES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parent = _parents(tree)
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                classes[node.name] = (path.name, node, parent)
            elif isinstance(node, ast.FunctionDef):
                functions[node.name] = (node, parent)
    return classes, functions


def _operation_id(name, classes, seen=()):
    if name not in classes or name in seen:
        return ""
    node = classes[name][1]
    for stmt in node.body:
        if isinstance(stmt, ast.Assign) and any(getattr(t, "id", "") == "operation_id" for t in stmt.targets) \
                and isinstance(stmt.value, ast.Constant):
            return stmt.value.value
    for base in node.bases:
        found = _operation_id(getattr(base, "id", ""), classes, seen + (name,))
        if found:
            return found
    return ""


def _scopes(node, parent, functions):
    """The class body plus every module-level helper function it calls (transitively)."""
    scopes, pending, seen = [(node, parent)], [node], set()
    while pending:
        current = pending.pop()
        for call in ast.walk(current):
            name = getattr(call.func, "id", None) if isinstance(call, ast.Call) else None
            if name in functions and name not in seen:
                seen.add(name)
                scopes.append(functions[name])
                pending.append(functions[name][0])
    return scopes


#: PLAN-021 3E A6-09: commands that hand the edit to the Named Regions list (Gui/panel.py), which builds the
#: request. command -> (module-level function in Gui/panel.py that builds it). The keys that function sets
#: are read from its source, like a command's own literal keys, so a renamed input still shows up here.
SET_IN_REGION_LIST = {"MergeRegions": "merge_request", "RenameExport": "rename_request"}

#: PLAN-021 3E A6-24: the ribbon's single-file publish buttons run the Validate and Publish panel's generator
#: (Gui/panel_publish.py generate_from_ribbon); the request is built there. command -> (file, functions).
SET_IN_PANEL = {
    **{name: ("panel.py", (function,)) for name, function in SET_IN_REGION_LIST.items()},
    **{name: ("panel_publish.py", ("generate_from_ribbon", "_generate", "_generate_tessellation", "package_params"))
       for name in ("GenerateExact", "GenerateTessellation", "GenerateManifest")},
}


def _region_list_keys(command):
    where = SET_IN_PANEL.get(command)
    if not where:
        return set()
    filename, names = where
    tree = ast.parse((MODULE / "Gui" / filename).read_text(encoding="utf-8"))
    return set().union(set(), *(_literal_keys(node) for node in tree.body
                                if isinstance(node, ast.FunctionDef) and node.name in names))


#: BUG-265: GUI options the static tracer cannot follow, read one by one against the declared inputs.
#: (operation, option) -> the declared input(s) of that operation (``a;b``), another operation that
#: carries it (``op:ID``), or the MCP display tool (``view:zebra``). Each target is checked below.
COMPOSITES = {
    ("CAD.LOFT", "start_weight"): "start", ("CAD.LOFT", "end_weight"): "end",
    ("CAD.LOFT", "interior_weight"): "interior", ("CAD.LOFT", "fit_tolerance"): "tolerance",
    ("CAD.LOFT", "thin_wall"): "thin",
    **{("CAD.SURFACE.EDIT", f"lock_{s}"): "locks" for s in ("u0", "u1", "v0", "v1")},
    ("CAD.SURFACE.EDIT", "zebra"): "view:zebra",
    ("CAD.SURFACE.EXTEND", "until"): "to_face;to_point;length",
    **{(op, key): "regions" for op in ("DIRECT.COMBINE.MERGE", "DIRECT.COMBINE.INTERSECT",
                                       "DIRECT.COMBINE.SUBTRACT")
       for key in ("keep_overlap", "keep_first", "keep_second")},
    **{(op, "body_merge"): "op:CAD.BODY.MERGE" for op in (
        "DIRECT.COMBINE.MERGE", "DIRECT.COMBINE.INTERSECT", "DIRECT.COMBINE.SUBTRACT")},
    **{(op, "suggest_walls"): "op:SEM.SUGGEST_NAMES" for op in (
        "DIRECT.COMBINE.MERGE", "DIRECT.COMBINE.INTERSECT", "DIRECT.COMBINE.SUBTRACT")},
    ("SEMANTIC.REFERENCES.CHECK", "auto_safe"): "op:SEMANTIC.REFERENCES.REPAIR",
    ("SEM.VOLUME.CREATE", "publish"): "intent",
    # PLAN-021 3E A6-04: a picked planar face / axis element sets the cut's plane / the sector's axis
    # (Gui/commands_cfd_cuts.py plane_of, axis_of); MCP passes the same inputs directly.
    ("CFD.SYMMETRY_CUT", "plane_from"): "plane;normal;offset",
    ("CFD.PERIODIC_SECTOR", "axis_from"): "axis;base",
    ("PUB.EXPORT_FOR_SOLVER", "folder"): "output_dir",
    ("DIRECT.PULL.PLANAR", "no_merge"): "result_policy",
    # AFU (BUG-3195): the Pull card on a sketch sends Second side length to the sketch-region pull
    ("DIRECT.PULL.PLANAR", "length2"): "op:DIRECT.PULL.SKETCH_REGION",
    ("DIRECT.PULL.PLANAR", "promote"): "op:PARAM.BIND.DIRECT_EDIT",
    # PLAN-021 3C: the picked bodies become `targets` (Gui/commands_gp7.py _picked_bodies); the tick box
    # chooses between the picked centre and the bounding-box centre (surface_params._centre)
    ("CAD.INTERFERENCE", "bodies"): "targets", ("CAD.CLEARANCE", "bodies"): "targets",
    ("CAD.SURFACE.TRANSFORM", "center_at"): "center", ("CAD.SURFACE.DEFORM", "center_at"): "center",
    # PLAN-021 3D A5-09: the Mate References card's Delete choice is the reference MATEREF.DELETE removes
    ("CAD.ASSEMBLY.MATEREF.LIST", "name"): "op:CAD.ASSEMBLY.MATEREF.DELETE",
    # A5-10: the Save configuration form's tick boxes become the `states` list (commands_assembly_config.save_answer)
    ("CAD.ASSEMBLY.CONFIG.SAVE", "joints"): "states", ("CAD.ASSEMBLY.CONFIG.SAVE", "appearance"): "states",
    # PLAN-021 3A: pick boxes and helpers the tracer cannot follow (Gui/commands.py unless named)
    ("CAD.DATUM.CREATE", "references"): "reference",  # datum_picked -> datum_create_params
    ("CAD.SKETCH.CREATE", "face"): "support;support_face",  # sketch_face_pick
    ("CAD.DRAFT", "pull"): "pull_direction",  # commands_direct.Draft params
    ("CAD.HOLE", "centre"): "position;positions", ("CAD.HOLE", "more_vertices"): "positions",  # hole_centres
    ("CAD.HOLE", "size_other"): "size",  # hole_size
    **{("CAD.HOLE", key): "from_edges" for key in ("edge1", "edge1_distance", "edge2", "edge2_distance")},  # BUG-4218
    ("CAD.MIRROR", "plane_ref"): "plane",  # mirror_plane
    ("DIRECT.PULL.PLANAR", "direction_flip"): "distance",  # pull_flipped: the sign of the distance
    ("DIRECT.PULL.PLANAR", "up_to"): "op:DIRECT.PULL.UP_TO",  # a pull up to a face runs PULL.UP_TO
    ("DIRECT.PULL.PLANAR", "up_to_offset"): "op:DIRECT.PULL.UP_TO",  # ... its `offset`
    ("DIRECT.PULL.UP_TO", "up_to"): "target;target_face",  # commands_gp7 pull_up_to_params
    ("CAD.REVOLVE", "axis_ref"): "axis", ("CAD.REVOLVE", "up_to"): "up_to_face",  # revolve_axis_choice / _up_to
    ("CAD.REVOLVE", "axis_direction"): "axis", ("CAD.REVOLVE", "axis_point"): "axis_base",  # BUG-2480, same helper
    ("CAD.SHELL", "open_faces"): "faces",  # shell_open_faces
    **{("CAD.PRIMITIVE.CREATE", key): "position" for key in ("x", "y", "z")},  # _PrimitiveCommand params
    # PLAN-021 3B: the scrape files every card in Gui/commands_drafting.py under the bridge commands. The
    # Fillet card (A3-24, drafting_panels.fillet_params) runs DRAFT.MODIFY fillet: edges -> objects, radius,
    # chamfer; the New Layer card (A3-22, new_layer_params) runs DRAFT.LAYER create: line_width. Its `current`
    # sets no input (Draft's current layer is draftToolBar GUI state): see GUI_ONLY.
    **{("DRAFT.SKETCH.BRIDGE", key): "op:DRAFT.MODIFY" for key in ("edges", "radius", "chamfer")},
    **{("DRAFT.SKETCH.BRIDGE", key): "op:DRAFT.MODIFY" for key in ("count", "align", "link")},  # M7 OD-7: Path Array card
    ("DRAFT.SKETCH.BRIDGE", "line_width"): "op:DRAFT.LAYER",
    # BUG-3365 (W7-X3): the New Layer card's colour choices run DRAFT.LAYER create: line_color, shape_color
    **{("DRAFT.SKETCH.BRIDGE", key): "op:DRAFT.LAYER" for key in ("line_colour", "face_colour")},
    # BUG-2472: the Sweep panel's Scale law text becomes the `scale` table (Gui/surface_params.scale_law)
    ("CAD.SWEEP", "scale_law"): "scale",
    # PLAN-024 1-I: the camera panels (Gui/camera_panel.py camera_params, render_params, solve_params)
    ("CAD.CAMERA.SET", "fit_objects"): "fit", ("CAD.CAMERA.SET", "photo_opacity"): "photo",
    ("CAD.CAMERA.RENDER", "scale_bar_length"): "scale_bar", ("CAD.CAMERA.SOLVE", "opacity"): "photo",
    # PLAN-024 3-G: CFD domain and region panels (Gui/commands.py enclosure_params, overset_params,
    # _refinement_flow_named, zone_params; commands_publish.enclosure_sphere_params; commands_volume.volume_base_params)
    ("CFD.ENCLOSURE.BOX", "sphere_size"): "op:CFD.ENCLOSURE.SPHERE", ("CFD.ENCLOSURE.BOX", "radius"): "op:CFD.ENCLOSURE.SPHERE",
    ("CFD.ENCLOSURE.SPHERE", "size_by"): "radius;clearance",
    **{("CFD.OVERSET_REGION", key): "margins" for key in ("cushion", "upstream", "downstream", "side", "top", "bottom")},
    **{("CFD.REFINEMENT_VOLUME", "margin_" + key): "margins" for key in ("upstream", "downstream", "side", "top", "bottom")},
    **{("CFD.ROTATING_REGION", "lengths_" + a): "lengths" for a in "xyz"},
    **{("CFD.ROTATING_REGION", "position_" + a): "position" for a in "xyz"},
    ("CFD.ROTATING_REGION", "zone_body"): "zone",
    ("CFD.EXTRACT_INTERNAL", "use_outside"): "outside",
    # BUG-3723 (D18): Scale about Coordinate system / Anchor point (solid_feature_params.scale_about)
    ("CAD.SCALE", "frame"): "about", ("CAD.SCALE", "anchor"): "about",
    # PLAN-024 3-B (BUG-2764): Pull on edges (Round Edge) runs DIRECT.PULL.EDGE_ROUND with the Fillet options
    # (Gui/commands.py round_edge_fields -> Gui/fillet_stations.edge_round_request)
    **{("DIRECT.PULL.PLANAR", key): "op:DIRECT.PULL.EDGE_ROUND" for key in (
        "radius_mode", "width", "distance1", "distance2", "rho", "setback", "hold_line", "radius_rows",
        "keep_features", "propagate", "method")},
    # BUG-265 (W7-X24): the rest of the untraced rows, each read in its helper (file: function)
    **{("CAD.ANALYZE.DRAFT", key): "pull_direction" for key in ("pull", "pull_x", "pull_y", "pull_z")},  # datum_analysis
    **{("CAD.ASSEMBLY.EXPLODE", key): "center" for key in ("center_x", "center_y", "center_z", "custom_center")},
    **{("CAD.ASSEMBLY.EXPLODE", key): "moves" for key in ("position_x", "position_y", "position_z")},
    ("CAD.ASSEMBLY.EXPLODE", "mode"): "factor;moves",  # commands_assembly_config: Radial factor or Offset moves
    ("CAD.ASSEMBLY.LIGHTWEIGHT", "scope"): "targets",  # commands_assembly_scale: selected or every component
    ("CAD.CURVE.BLEND", "start_continuity"): "continuity", ("CAD.CURVE.BLEND", "end_continuity"): "continuity",
    ("CAD.CURVE.BLEND", "start_tension"): "tension", ("CAD.CURVE.BLEND", "end_tension"): "tension",  # surface_params
    **{("CAD.CURVE.CREATE", key): "position" for key in ("x", "y", "z")},  # surface_params helix
    ("CAD.CURVE.CREATE", "points_are"): "points;poles",  # surface_params spline: through points or poles
    **{(op, key): "delta" for op in ("CAD.CURVE.EDIT", "CAD.CURVE.STYLE") for key in ("dx", "dy", "dz")},
    **{(op, key): "preserve" for op in ("CAD.CURVE.EDIT", "CAD.CURVE.STYLE")
       for key in ("preserve_start", "preserve_end")},  # style_session / surface_params move_poles
    ("CAD.CURVE.EDIT", "mode"): "action", ("CAD.CURVE.STYLE", "mode"): "action",
    ("CAD.CURVE.STYLE", "tangent_dir"): "direction", ("CAD.CURVE.STYLE", "tangent_length"): "length",
    ("CAD.CURVE.STYLE", "tension_length"): "length",  # style_session end_tangent / match
    ("CAD.DISPLAY.SET", "auto"): "properties", ("CAD.DISPLAY.SET", "spacing"): "properties",  # sketchgrid GridAuto/Size
    ("CAD.FILLET", "distance1"): "distances", ("CAD.FILLET", "distance2"): "distances",  # fillet_stations
    ("CAD.FILLET", "radius_rows"): "rows",  # fillet_panel -> fillet_stations.parse_rows
    **{("CAD.FILLET", key): "op:CAD.FILLET.VARIABLE" for key in ("radius_start", "radius_end", "stations")},
    ("CAD.FILLET", "radius_mode"): "radius;distances;width;hold_line;full_round;face_fillet;op:CAD.FILLET.VARIABLE",
    ("CAD.HOLE", "more_points"): "positions", ("CAD.HOLE", "pipe_thread"): "thread",  # hole_centres / hole thread
    ("CAD.LOFT", "guide_weight"): "guide_tangents", ("CAD.SURFACE.NETWORK", "guide_weight"): "guide_tangents",
    **{("CAD.PATTERN.CIRCULAR", "centre_" + a): "centre" for a in "xyz"},
    **{("CAD.PATTERN.LINK_CIRCULAR", "centre_" + a): "centre" for a in "xyz"},  # PLAN-029 D3, as Circular Pattern
    **{(op, "pattern_faces"): "faces" for op in ("CAD.PATTERN.CIRCULAR", "CAD.PATTERN.DRIVEN", "CAD.PATTERN.LINEAR")},
    ("CAD.REFERENCE.IMAGE", "distance"): "scale",  # underlay_panel: two picks and a real distance calibrate
    ("CAD.REVOLVE", "operation"): "groove",
    ("CAD.SHELL", "direction"): "inward", ("CAD.SHELL", "openings"): "faces",  # Shell: None = closed skin
    ("CAD.SKETCH.CREATE", "axis"): "station",  # SketchAtStation station()
    **{("CAD.SKETCH3D.EDIT", key): "constraint" for key in ("axis", "first", "second", "value", "number")},
    ("CAD.SURFACE.BOUNDARY", "scale"): "boundary", ("CAD.SURFACE.BOUNDARY", "supports"): "boundary",  # surface_b3
    **{("CAD.SURFACE.DEFORM", key): "handles" for key in ("point_i", "point_j", "point_k",
                                                         "shift_x", "shift_y", "shift_z")},
    **{("CAD.SURFACE.EDIT", key): "delta" for key in ("dx", "dy", "dz")},
    ("CAD.SURFACE.EDIT", "distance"): "delta;normal", ("CAD.SURFACE.EDIT", "mode"): "action",  # _PoleTool
    ("CAD.SURFACE.FILL", "constrained"): "method", ("CAD.SURFACE.FILL", "swap_uv"): "boundaries",
    ("CAD.SURFACE.THICKEN", "preset"): "offset1;offset2",  # surface_params.thicken_preset_offsets
    **{("CAD.SURFACE.TRANSFORM", key): "offset" for key in ("dx", "dy", "dz")},
    **{("CAD.SURFACE.TRANSFORM", key): "factor" for key in ("scale_x", "scale_y", "scale_z")},
    ("CAD.SURFACE.TRIM", "mode"): "keep;discard", ("CAD.SURFACE.TRIM", "points"): "keep;discard",  # sp.trim
    ("CAD.SURFACE.TRIM", "piece"): "keep;discard",  # BUG-4203: sp.trim
    ("CAD.SWEEP", "orientation"): "profile_orientation", ("CAD.SWEEP", "thin_wall"): "thin",
    # Gui/commands.py enclosure_request / enclosure_tag_faces
    **{("CFD.ENCLOSURE.BOX", key): "margins" for key in ("upstream", "downstream", "side", "top", "bottom")},
    **{("CFD.ENCLOSURE.BOX", "pad_" + key): "padding" for key in ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")},
    ("CFD.ENCLOSURE.BOX", "clearance_mode"): "margins;padding",
    ("CFD.ENCLOSURE.BOX", "shape"): "op:CFD.ENCLOSURE.CYLINDER;op:CFD.ENCLOSURE.SPHERE",
    **{("CFD.ENCLOSURE.BOX", key): "tag_faces" for key in ("tag_ground", "tag_symmetry", "tag_flow_ends", "tag_rest")},
    ("CFD.ENCLOSURE.BOX", "suggest_farfield"): "op:SEM.SUGGEST_NAMES",
    **{("CFD.ENCLOSURE.CYLINDER", key): "margins" for key in ("upstream", "downstream", "side")},
    ("CFD.ENCLOSURE.CUSTOM", "source"): "bounds;shape",
    **{("CFD.EXTRACT_INTERNAL", key): "op:CFD.EXTRACT_PREPARED" for key in ("cap_openings", "name_caps")},
    ("CFD.EXTRACT_INTERNAL", "use_seed"): "seed",  # extract_leak_params
    ("CFD.OVERSET_REGION", "margin"): "margins",  # overset_params: one margin on every side
    **{("CFD.REFINEMENT_VOLUME", "margin_" + key): "padding" for key in (
        "xmin", "xmax", "ymin", "ymax", "zmin", "zmax")},
    ("CFD.REFINEMENT_VOLUME", "extend_upstream"): "extend", ("CFD.REFINEMENT_VOLUME", "extend_downstream"): "extend",
    ("CFD.REFINEMENT_VOLUME", "uniform"): "margins;padding",
    ("CFD.REFINEMENT_VOLUME", "reverse_flow"): "flow_axis;flow_ref",
    **{("CFD.ROTATING_REGION", "base_" + a): "base" for a in "xyz"},
    ("CFD.SIZE_HINT", "region"): "regions",  # commands_cfd_solver.size_hint_params
    **{("CFD.SYMMETRY_CUT", "normal_" + a): "normal" for a in "xyz"},
    **{(op, "operation"): "op:DIRECT.COMBINE.MERGE;op:DIRECT.COMBINE.INTERSECT;op:DIRECT.COMBINE.SUBTRACT"
       for op in ("DIRECT.COMBINE.MERGE", "DIRECT.COMBINE.INTERSECT", "DIRECT.COMBINE.SUBTRACT")},
    **{(op, "swap"): "base;tool" for op in ("DIRECT.COMBINE.MERGE", "DIRECT.COMBINE.INTERSECT",
                                            "DIRECT.COMBINE.SUBTRACT")},  # commands_direct.combine_request
    ("DIRECT.FILL.FACE_SET", "variant"): "op:DIRECT.FILL.HOLE;op:DIRECT.FILL.ROUND;op:DIRECT.FILL.LOOP_PATCH",
    **{(op, "remap"): "op:SEM.REMAP" for op in ("DIRECT.FILL.FACE_SET", "PREP.SEW")},  # FoamCAD_RemapNames after
    # MoveFace params(): Face / Feature / Body / Component
    ("DIRECT.MOVE.FACE", "target"): "faces;feature;op:DIRECT.MOVE.BODY;op:DIRECT.MOVE.COMPONENT",
    ("DIRECT.MOVE.FACE", "face_motion"): "distance;rotation",
    **{("DIRECT.MOVE.FACE", "feature_" + a): "translation" for a in "xyz"},
    **{("DIRECT.MOVE.FACE", key): "op:DIRECT.MOVE.BODY" for key in (
        "position_x", "position_y", "position_z", "frame", "reference")},
    ("DIRECT.MOVE.FACE", "mode"): "translation;pitch_diameter;op:DIRECT.PULL.CYLINDRICAL",  # relation_request
    ("DIRECT.PULL.CONICAL", "operation"): "distance",  # conical_params: Cut is a negative distance
    ("DIRECT.PULL.PLANAR", "direction_ref"): "direction", ("DIRECT.PULL.PLANAR", "draft"): "taper",
    ("DIRECT.PULL.PLANAR", "mode"): ("op:DIRECT.PULL.EDGE_ROUND;op:CAD.CHAMFER;op:DIRECT.PULL.CYLINDRICAL;"
                                     "op:DIRECT.PULL.SKETCH_REGION"),
    ("DIRECT.PULL.REVOLVE", "direction"): "angle", ("DIRECT.PULL.REVOLVE", "operation"): "cut",  # revolve_params
    ("DIRECT.PULL.SWEEP", "operation"): "cut",
    ("DIRECT.REPLACE_FACE.ANALYTIC", "mode"): "target;target_face",
    ("DIRECT.REPLACE_FACE.ANALYTIC", "target_ref"): "target;target_face",
    ("DIRECT.REPLACE_FACE.NURBS", "replacement_ref"): "replacement;replacement_face",
    ("PUB.IFC_CLASSIFY", "selected_only"): "objects",
    **{("PUB.IFC_EXPORT", key): "site_offset" for key in (
        "custom_site_offset", "site_offset_x", "site_offset_y", "site_offset_z")},  # commands_publish_ifc
    ("SEM.BULK_RENAME", "match"): "regex;ignore_case", ("SEM.SURFACE.SPLIT", "source"): "region",
    ("CAD.SCENE.GRID.SET", "height"): "placement",  # PLAN-028 PC (GR02): the Placement z of the grid panel
}

#: BUG-265 (W7-X24): GUI options that set no operation input by design, each with the reason. MCP passes the
#: operation's own inputs and reads results itself; these act on the GUI session only.
GUI_ONLY = {
    ("CAD.MATERIAL.SET", "kind"): "narrows the panel's material list to solids or fluids (PLAN-034 R4b)",
    ("CAD.MATERIAL.USER.SET", "edit"): "fills the form from one of the user's materials (BUG-4719); MCP gives the name",
    ("CAD.MEASURE", "show_com"): "draws a centre-of-mass marker in the 3D view",
    ("CAD.MEASURE", "whole_body"): "reads view picks as their bodies (BUG-4250); MCP names the body in target",
    ("CAD.SURFACE.DEVIATION", "show_map"): "colours the deviation map in the 3D view",
    ("PREP.ANALYZE", "show_in_view"): "shows the quality overlay in the 3D view",
    ("CAD.CURVE.STYLE", "comb"): "shows the curvature comb in the 3D view (comb_samples/comb_scale are inputs)",
    ("DIRECT.SELECT", "selection_rules"): "opens the select-by-rule GUI tool on the result",
    ("DIRECT.SELECT", "save_selection"): "opens the save-selection GUI tool on the result",
    ("DRAFT.SKETCH.BRIDGE", "current"): "makes the new layer current in the Draft toolbar (GUI state; MCP names "
                                        "the layer on each create)",
    ("DRAFT.ANNOTATION_STYLE", "all"): "fills Objects with every text and dimension of the model (M7 OD-5); MCP "
                                       "lists them in objects",
    ("CFD.EXTRACT_INTERNAL", "classify_fluid"): "a disabled read-only row: the op always creates governed "
                                                "fluid-volume intent",
}


def composite_problems(composites=COMPOSITES, declared=DECLARED) -> list[str]:
    """Why a COMPOSITES target is not real, else an empty list."""
    bad = []
    mcp_source = (MODULE / "foamcad" / "agent" / "mcp.py").read_text(encoding="utf-8")
    for (op, option), target in composites.items():
        if op not in declared:
            bad.append(f"{op}: not an operation")
            continue
        for key in target.split(";"):  # W7-X24: a choice may pick inputs and other operations together
            if key.startswith("op:"):
                if key[3:] not in declared:
                    bad.append(f"{op} {option}: {key[3:]} is not an operation")
            elif key.startswith("view:"):
                if f'"{key[5:]}"' not in mcp_source:
                    bad.append(f"{op} {option}: the MCP display tool has no {key[5:]!r}")
            elif key not in declared[op]:
                bad.append(f"{op} {option}: {key} is not a declared input")
    return bad


def gui_only_problems(gui_only=None, rows=None) -> list[str]:
    """Why a GUI_ONLY entry is not a real option with a reason, else an empty list."""
    gui_only = GUI_ONLY if gui_only is None else gui_only
    options = {(r["operation_id"], r["field"]) for r in (rows if rows is not None else option_rows())
               if r["side"] == "gui_option"}
    return [f"{op} {option}: " + ("no reason given" if not str(reason).strip() else "not a GUI option")
            for (op, option), reason in gui_only.items()
            if not str(reason).strip() or (op, option) not in options]


def option_rows() -> list[dict]:
    classes, functions = _command_classes()
    rows = []
    for name in sorted(classes):
        op = _operation_id(name, classes)
        if not op:
            continue
        path, node, parent = classes[name]
        declared = DECLARED.get(op, frozenset())
        scopes = _scopes(node, parent, functions)
        traced = defaultdict(set)
        for scope, scope_parent in scopes:
            uses = _variable_uses(scope, scope_parent)
            for sub, field in _value_reads(scope):
                key = _target_key(sub, scope_parent)
                keys = uses.get(key[1], set()) if isinstance(key, tuple) else {key}
                traced[field].update(keys & declared)
        set_keys = set().union(_region_list_keys(name), *(_literal_keys(scope) for scope, _ in scopes)) & declared
        fields, mapped = {}, set()
        for scope, _ in scopes:
            for field, field_kind in _option_fields(scope):
                fields.setdefault(field, field_kind)
        for field, field_kind in sorted(fields.items()):
            if field in declared:
                inputs, mapping = [field], "same_name"
            elif traced.get(field):
                inputs, mapping = sorted(traced[field]), "renamed"
            elif (op, field) in COMPOSITES:
                target = COMPOSITES[(op, field)]
                inputs = [key for key in target.split(";") if not key.startswith(("op:", "view:"))]
                mapping = "composite"
            elif (op, field) in GUI_ONLY:
                inputs, mapping = [], "gui_only"
            else:
                inputs, mapping = [], "untraced"
            if mapping == "composite":
                inputs_text = COMPOSITES[(op, field)]
            elif mapping == "gui_only":
                inputs_text = "gui: " + GUI_ONLY[(op, field)]
            else:
                inputs_text = ";".join(inputs)
            mapped.update(inputs)
            rows.append({"file": path, "command": name, "operation_id": op, "side": "gui_option",
                         "field": field, "field_kind": field_kind, "input": inputs_text,
                         "mapping": mapping})
        for key in sorted(declared - mapped):
            rows.append({"file": path, "command": name, "operation_id": op, "side": "op_input",
                         "field": "", "field_kind": "", "input": key,
                         "mapping": "set_by_command" if key in set_keys else "not_set_in_gui_code"})
    return rows


def _read(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _write(path, rows):
    path.parent.mkdir(exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


class TestRibbonRoutes(unittest.TestCase):
    def test_every_control_has_a_route_or_is_a_listed_gap(self):
        rows = ribbon_rows()
        listed = {r["action"] for r in _read(ROUTES_CSV) if r["route"] == "gap"}
        gaps = {r["action"] for r in rows if r["route"] == "gap"}
        self.assertEqual(sorted(gaps - listed), [],
                         "ribbon controls with no MCP route: give them an op/query, add them to "
                         "EXCLUDED with a plan reason, or (deliberately) --write the gap list")
        self.assertEqual(sorted(listed - gaps), [],
                         "these listed gaps now have a route; regenerate with --write")

    def test_snap_to_grid_is_excluded_like_the_sketcher_snap(self):
        """BUG-3199: Snap to Grid flips the Sketcher snap preference (no model effect), as Sketcher_Snap does."""
        row = next(r for r in _read(ROUTES_CSV) if r["action"] == "FoamCAD_SketchSnapToGrid")
        self.assertEqual(row["route"], "excluded")
        self.assertEqual(EXCLUDED.get("FoamCAD_SketchSnapToGrid"), EXCLUDED["Sketcher_Snap"])

    def test_exclusions_name_real_controls(self):
        actions = {button.action for _t, _g, button in ribbon_spec.iter_buttons()}
        self.assertEqual(sorted(set(EXCLUDED) - actions), [])
        self.assertEqual(sorted(set(MCP_ROUTES) - actions), [])
        self.assertEqual(sorted(set(MCP_ROUTES) & set(EXCLUDED)), [])

    def test_mcp_routes_name_real_targets(self):
        tools = {row[0] for row in MCP_TOOLS}
        for action, (route_kind, target, _note) in MCP_ROUTES.items():
            with self.subTest(action=action):
                if route_kind == "equivalent_op":
                    prefix = target.removesuffix("*")
                    self.assertTrue(target in DECLARED or (target.endswith("*") and any(
                        op.startswith(prefix) for op in DECLARED)), target)
                else:
                    self.assertIn(route_kind, ("view_tool", "mcp_tool"))
                    self.assertIn(target, tools)

    def test_route_table_matches_the_committed_csv(self):
        key = lambda r: (r["tab"], r["group"], r["label"], r["action"])  # noqa: E731
        committed = {key(r): (r["kind"], r["route"]) for r in _read(ROUTES_CSV)}
        current = {key(r): (r["kind"], r["route"]) for r in ribbon_rows()}
        self.assertEqual({k: v for k, v in current.items() if committed.get(k) != v}, {},
                         "ribbon_routes.csv is stale; regenerate with --write")
        self.assertEqual(sorted(set(committed) - set(current)), [])
        print("\n" + table(ribbon_rows()))


class TestOptionInputMap(unittest.TestCase):
    def test_gui_options_without_an_input_are_listed(self):
        def gaps(rows):
            return {(r["command"], r["field"]) for r in rows
                    if r["side"] == "gui_option" and r["mapping"] == "untraced"}
        current, committed = gaps(option_rows()), gaps(_read(OPTIONS_CSV))
        self.assertEqual(sorted(current - committed), [],
                         "new GUI options that set no operation input (an MCP gap)")
        self.assertEqual(sorted(committed - current), [],
                         "listed GUI-option gaps that now map or are gone; regenerate with --write")

    def test_composite_options_name_real_targets(self):
        """BUG-265: every option classed as a composite points at a declared input, operation or view."""
        self.assertEqual(composite_problems(), [])

    def test_gui_only_options_are_real_and_say_why(self):
        """BUG-265 (W7-X24): a GUI-only sign-off names an existing option and gives its reason."""
        self.assertEqual(gui_only_problems(), [])
        rows = [{"side": "gui_option", "operation_id": "CAD.MEASURE", "field": "show_com"}]
        self.assertEqual(len(gui_only_problems({("CAD.MEASURE", "show_com"): " ", ("CAD.MEASURE", "nope"): "x"},
                                               rows)), 2)

    def test_every_gui_option_is_mapped_or_signed_off(self):
        """BUG-265 (W7-X24): no GUI option is left untraced; each sets an input or is a GUI-only sign-off."""
        self.assertEqual(sorted((r["operation_id"], r["field"]) for r in option_rows()
                                if r["side"] == "gui_option" and r["mapping"] == "untraced"), [])

    def test_composite_check_refuses_a_bad_target(self):
        bad = composite_problems({("CAD.LOFT", "x"): "no_such_input", ("NO.SUCH.OP", "y"): "a",
                                  ("CAD.LOFT", "z"): "op:NO.OTHER"})
        self.assertEqual(len(bad), 3)

    def test_lock_after_review_is_a_declared_input(self):
        for op in ("SEM.SURFACE.CREATE", "SEM.VOLUME.CREATE"):
            self.assertIn("lock_after_review", DECLARED[op])

    def test_cfd_geometry_panel_options_are_listed(self):
        """BUG-502: the module-level CFD Geometry panel is traced and its rows are committed."""
        def rows(source):
            return {(r["command"], r["side"], r["field"] or r["input"], r["mapping"])
                    for r in source if r["operation_id"] == "PUB.CFD_GEOMETRY"}
        current, committed = rows(option_rows()), rows(_read(OPTIONS_CSV))
        self.assertTrue({c for c in current if c[1] == "gui_option"}, "the tracer sees no CFD Geometry option")
        self.assertEqual(sorted(current - committed), [], "option_inputs.csv does not list the CFD Geometry panel")
        self.assertEqual(sorted(committed - current), [])

    def test_tracer_follows_the_scheduled_call_helpers(self):
        """BUG-2255: W3-INVOKE's `scheduled(invoke, op, ...)`, `invoke_scheduled(op, ...)` and
        `invoke_then(op, then, ...)` carry the option values as keywords like `invoke(op, ...)` does."""
        sources = (
            'scheduled(invoke, "OP", policy=values["policy"], regions=values.get("regions"))',
            'invoke_scheduled("OP", policy=values["policy"], regions=values.get("regions"))',
            'invoke_then("OP", then, policy=values["policy"], regions=values.get("regions"))',
            'call(invoke, "OP", no_follow_up, policy=values["policy"], regions=values.get("regions"))',
            'invoke("OP", **dict(policy=values["policy"], regions=values.get("regions")))',
        )
        for source in sources:
            with self.subTest(source=source):
                tree = ast.parse(source)
                parent = _parents(tree)
                traced = {field: _target_key(sub, parent) for sub, field in _value_reads(tree)}
                self.assertEqual(traced, {"policy": "policy", "regions": "regions"})

    def test_converted_sites_keep_their_inputs_in_the_committed_map(self):
        """BUG-2255: the sites W3-INVOKE moved to the scheduled helpers still map their options to inputs."""
        committed = {(r["command"], r["side"], r["field"] or r["input"]): r["mapping"] for r in _read(OPTIONS_CSV)}
        current = {(r["command"], r["side"], r["field"] or r["input"]): r["mapping"] for r in option_rows()}
        regressed = sorted(k for k, v in committed.items()
                           if v in ("same_name", "renamed", "composite", "set_by_command")
                           and current.get(k) == "not_set_in_gui_code")
        self.assertEqual(regressed, [], "a traced option lost its input after a call-site conversion")

    def test_map_covers_every_command_with_an_operation(self):
        rows = option_rows()
        self.assertTrue(rows)
        self.assertTrue(all(r["operation_id"] in DECLARED for r in rows))



# -- PLAN-028 MCP lane: every control PLAN-028 added has an MCP route ------------------------------------------

SHOWROOM_CSV = DATA / "showroom_routes.csv"
SHOWROOM_COLUMNS = ["parity_id", "item", "status", "mcp_tool", "arguments", "note"]
#: mcp_tool values that are not a tool -> the parity status the row must have (None: any status, with a reason)
SHOWROOM_MARKERS = {"pending-parity": "Missing", "left-out-by-plan": "Left out by plan", "not-a-control": None}
ROUTED_STATUSES = ("Same", "Changed", "Improved")
PARITY_JSON = Path("artifacts") / "plan-028-20261126" / "showroom-parity.json"

#: PLAN-028 operation -> (the MCP tool that runs it, the op inputs that tool fills itself from the live view or its
#: own arguments rather than taking under the input's name).
PLAN028_TOOLS = {
    "CAD.SCENE.ENSURE": ("session_execute", ()),  # every scene_set / scene_light / scene_grid call ensures it too
    "CAD.SCENE.SET": ("scene_set", ()),
    "CAD.SCENE.RESET": ("scene_set", ("factory",)),  # reset=preferences / factory
    "CAD.SCENE.LIGHT.ADD": ("scene_light", ("scene_box",)),
    "CAD.SCENE.LIGHT.SET": ("scene_light", ()),
    "CAD.SCENE.LIGHT.DELETE": ("scene_light", ()),
    "CAD.SCENE.RIG": ("scene_light", ("view_direction", "view_up")),
    "CAD.SCENE.GRID.SET": ("scene_grid", ("scene_box",)),
    "PARAM.EDIT.BEGIN": ("param_slider", ()),
    "PARAM.EDIT.COMMIT": ("param_slider", ()),
    "PARAM.EDIT.CANCEL": ("param_slider", ()),
    "PARAM.REGENERATE": ("param_slider", ("coalesce",)),  # token
}
#: one call per operation that must reach it
PLAN028_CALLS = {
    "CAD.SCENE.SET": {"shadows": True},
    "CAD.SCENE.RESET": {"reset": "factory"},
    "CAD.SCENE.LIGHT.ADD": {"action": "add", "kind": "Spot"},
    "CAD.SCENE.LIGHT.SET": {"action": "set", "light": "FoamCADLight", "sun_preset": "Noon"},
    "CAD.SCENE.LIGHT.DELETE": {"action": "delete", "light": "FoamCADLight"},
    "CAD.SCENE.RIG": {"action": "rig", "rig": "Studio"},
    "CAD.SCENE.GRID.SET": {"fit": True},
    "PARAM.EDIT.BEGIN": {"action": "begin", "parameters": ["span"]},
    "PARAM.EDIT.COMMIT": {"action": "commit", "token": "t"},
    "PARAM.EDIT.CANCEL": {"action": "cancel", "token": "t"},
    "PARAM.REGENERATE": {"action": "set", "token": "t", "values": {"span": 20.0}},
}
#: the ribbon areas PLAN-028 added to or drives: (tab, group or None for the whole tab)
PLAN028_RIBBON = (("Display", "Scene"), ("Parameters", None))
_ROUTED = ("typed_op", "query", "equivalent_op", "view_tool", "mcp_tool")


def plan028_ops(declared=DECLARED) -> set:
    from foamcad.scene.model import OPERATIONS

    return {*OPERATIONS, *(op for op in declared if op.startswith("PARAM.EDIT.")), "PARAM.REGENERATE"}


def _tools() -> dict:
    return {row[0]: row for row in MCP_TOOLS}


class _Recording:
    """A tool context that records the commands a contributed tool sends (no document)."""

    live = False
    ROWS = [{"export_name": "span", "display_name": "Span", "type": "continuous", "value": 10.0, "minimum": 5.0,
             "maximum": 100.0, "dimension": "length"}]

    def __init__(self):
        self.sent = []

    def command(self, operation_id, params):
        self.sent.append((operation_id, params))
        return {"ok": True, "operation": operation_id, "status": "COMMITTED", "message": "", "revision": "r1",
                "warnings": [], "artifacts": [{"kind": "parameter_edit", "payload": {"token": "t"}}]}

    def read(self, fn):
        from types import SimpleNamespace

        return fn(SimpleNamespace(parameters=lambda: list(self.ROWS)))

    def gui(self, target, args=None):
        raise AssertionError(f"{target}: a command route must not need the GUI")


def emitted(op) -> list:
    """The operations PLAN028_CALLS[op] sends through its tool."""
    from foamcad.agent import tool_hooks, view_tools

    tool, args = PLAN028_TOOLS[op][0], PLAN028_CALLS[op]
    if tool in view_tools.SCENE_TOOLS:
        view_tools.validate(tool, args)
        view = {"view_direction": [0, 1, 0], "view_up": [0, 0, 1], "eye": [0, -5, 0], "target": [0, 0, 0],
                "scene_box": [0, 0, 0, 1, 1, 1], "kind": "Directional"}
        return [view_tools.scene_command(tool, args, view)[0]]
    ctx = _Recording()
    tool_hooks.run(ctx, tool, args)
    return [sent[0] for sent in ctx.sent]


def plan028_op_problems(declared=DECLARED, routes=None) -> list[str]:
    """Why a PLAN-028 operation, or one of its inputs, has no MCP route."""
    routes = PLAN028_TOOLS if routes is None else routes
    tools, bad = _tools(), []
    for op in sorted(plan028_ops(declared)):
        if op not in routes:
            bad.append(f"{op}: no MCP tool (add it to PLAN028_TOOLS)")
            continue
        tool, fills = routes[op]
        if tool not in tools:
            bad.append(f"{op}: {tool} is not an MCP tool")
            continue
        if tool == "session_execute":
            continue  # it takes every declared operation and its inputs
        loose = sorted(set(declared.get(op, ())) - set(tools[tool][2]) - set(fills))
        if loose:
            bad.append(f"{op}: {tool} takes no {', '.join(loose)}")
    return bad


def parity_json():
    """The Plan's showroom-parity.json: FOAMCAD_PLAN_DIR, a parent of this tree, or a parent of the main checkout
    a worktree's .git file points at. None when it cannot be found (an installed tree)."""
    import json

    roots = [Path(os.environ["FOAMCAD_PLAN_DIR"])] if os.environ.get("FOAMCAD_PLAN_DIR") else []
    roots += [p / "Plan" for p in MODULE.parents]
    link = next((p / ".git" for p in MODULE.parents if (p / ".git").is_file()), None)
    if link is not None:
        text = link.read_text(encoding="utf-8")
        if "gitdir:" in text:
            roots += [p / "Plan" for p in Path(text.split("gitdir:", 1)[1].strip()).parents]
    for root in roots:
        if (root / PARITY_JSON).is_file():
            return {row["id"]: row for row in json.loads((root / PARITY_JSON).read_text(encoding="utf-8"))}
    return None


def argument_problems(tool, arguments, tools=None) -> list[str]:
    """Why one showroom row's `arguments` ("key", "key=value", "params.key", "values.key") do not fit `tool`."""
    from foamcad.agent import scene_tools

    tools = _tools() if tools is None else tools
    schema, bad, operation = tools[tool][2], [], None
    for token in arguments.split():
        key, _eq, value = token.partition("=")
        head, _dot, leaf = key.partition(".")
        if head not in schema:
            bad.append(f"{tool} takes no {head}")
        elif value and "enum" in schema[head] and value not in schema[head]["enum"]:
            bad.append(f"{tool} {head}={value}: not one of {schema[head]['enum']}")
        if tool == "session_execute" and key == "operation_id":
            operation = value
            if value not in DECLARED:
                bad.append(f"{value} is not an operation")
        if leaf and tool == "session_execute" and head == "params" and leaf not in DECLARED.get(operation, ()):
            bad.append(f"{operation} takes no {leaf}")
        if leaf and tool == "scene_preferences" and head == "values" and leaf not in scene_tools.preference_keys():
            bad.append(f"scene_preferences has no preference {leaf}")
    return bad


def showroom_problems(rows, parity=None, tools=None) -> list[str]:
    """Why showroom_routes.csv does not route the parity rows; `parity` (the Plan json) also checks the statuses."""
    tools = _tools() if tools is None else tools
    bad = []
    for row in rows:
        pid, tool, status = row["parity_id"], row["mcp_tool"], row["status"]
        if tool in SHOWROOM_MARKERS:
            want = SHOWROOM_MARKERS[tool]
            if want is not None and status != want:
                bad.append(f"{pid}: {tool} but the parity status is {status!r}: route it to an MCP tool")
            if tool == "not-a-control" and not row["note"].strip():
                bad.append(f"{pid}: not-a-control needs the reason in note")
        elif tool not in tools:
            bad.append(f"{pid}: {tool!r} is not an MCP tool")
        else:
            if status not in ROUTED_STATUSES:
                bad.append(f"{pid}: routed to {tool} but the parity status is {status!r}")
            bad.extend(f"{pid}: {problem}" for problem in argument_problems(tool, row["arguments"], tools))
        if status == "Missing" and tool != "pending-parity":
            bad.append(f"{pid}: Missing rows are pending-parity")
    if parity is not None:
        ids = [row["parity_id"] for row in rows]
        bad += [f"{pid}: listed twice" for pid, n in Counter(ids).items() if n > 1]
        bad += [f"{pid}: in showroom-parity.json, not in showroom_routes.csv" for pid in sorted(set(parity) - set(ids))]
        bad += [f"{pid}: not in showroom-parity.json" for pid in sorted(set(ids) - set(parity))]
        bad += [f"{row['parity_id']}: status {row['status']!r} here, {parity[row['parity_id']]['status']!r} in the "
                "Plan (the parity lane changed it: route the row)" for row in rows
                if row["parity_id"] in parity and parity[row["parity_id"]]["status"] != row["status"]]
    return bad


def scene_preference_rows() -> list[str]:
    """The keys of the Scene rows of Gui/preferences_page.SETTINGS and of its PLAN-028 PB rows (``_pb_settings``),
    read from the source: no Qt here. A key given as ``m.NAME`` is read off `foamcad.scene.model`."""
    from foamcad.scene import model as scene_model

    tree = ast.parse((MODULE / "Gui" / "preferences_page.py").read_text(encoding="utf-8"))
    keys = []

    def rows(items):
        for item in items:
            if isinstance(item, ast.Tuple) and getattr(item.elts[0], "value", None) == "/Scene":
                key = item.elts[1]
                keys.append(getattr(scene_model, key.attr) if isinstance(key, ast.Attribute) else key.value)

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "SETTINGS" for t in node.targets):
            rows(node.value.elts)
        elif isinstance(node, ast.FunctionDef) and node.name == "_pb_settings":
            rows(next(n.value.elts for n in ast.walk(node) if isinstance(n, ast.Return)))
    return keys


class TestPlan028McpRoutes(unittest.TestCase):
    """PLAN-028 MCP lane: every op, ribbon control, option input, preference and ShowRoom parity control PLAN-028
    added is reachable through an MCP tool."""

    def test_every_plan028_operation_and_input_has_a_tool(self):
        self.assertEqual(plan028_op_problems(), [])
        self.assertEqual(sorted(set(PLAN028_TOOLS) - plan028_ops()), [], "PLAN028_TOOLS names a gone operation")

    def test_the_route_check_refuses_a_missing_tool_or_input(self):
        routes = dict(PLAN028_TOOLS)
        routes.pop("CAD.SCENE.RIG")
        routes["CAD.SCENE.GRID.SET"] = ("scene_grid", ())  # scene_box no longer filled by the tool
        bad = plan028_op_problems(routes=routes)
        self.assertTrue(any(b.startswith("CAD.SCENE.RIG: no MCP tool") for b in bad), bad)
        self.assertTrue(any("scene_grid takes no scene_box" in b for b in bad), bad)

    def test_each_tool_call_reaches_its_operation(self):
        for op in PLAN028_CALLS:
            with self.subTest(op=op):
                self.assertIn(op, emitted(op))
        self.assertEqual(sorted(set(PLAN028_TOOLS) - set(PLAN028_CALLS)), ["CAD.SCENE.ENSURE"])
        self.assertIn("CAD.SCENE.ENSURE", DECLARED)  # session_execute runs it

    def test_display_scene_and_parameters_controls_are_routed(self):
        rows = [r for r in ribbon_rows() if any(r["tab"] == tab and group in (None, r["group"])
                                                for tab, group in PLAN028_RIBBON)]
        self.assertTrue({r["action"] for r in rows} >= {"FoamCAD_SceneSettings", "FoamCAD_DynamicGrid",
                                                         "FoamCAD_TurntableLive", "FoamCAD_ParametersPanel"})
        self.assertEqual([(r["action"], r["route"]) for r in rows if r["route"] not in _ROUTED], [])
        self.assertEqual([r["action"] for r in rows if r["route"] == "typed_op" and r["facade"] in plan028_ops()
                          and r["facade"] not in PLAN028_TOOLS], [])

    def test_option_inputs_of_plan028_operations_are_tool_arguments(self):
        tools, bad = _tools(), []
        for row in _read(OPTIONS_CSV):
            op = row["operation_id"]
            if op not in PLAN028_TOOLS or row["side"] != "gui_option" or row["mapping"] == "gui_only":
                continue
            tool, fills = PLAN028_TOOLS[op]
            if row["mapping"] == "untraced":
                bad.append(f"{row['command']} {row['field']}: untraced")
            for key in row["input"].split(";"):
                if key and not key.startswith(("op:", "view:")) and tool != "session_execute" \
                        and key not in tools[tool][2] and key not in fills:
                    bad.append(f"{row['command']} {row['field']} -> {op} {key}: {tool} takes no {key}")
        self.assertEqual(bad, [])

    def test_every_scene_preference_is_settable(self):
        from foamcad.agent import scene_tools
        from foamcad.scene import model as m

        rows = scene_preference_rows()
        self.assertTrue(rows)
        shown = set(m.GUI_PREFERENCES) - {"PanelGeometry"}  # PB: kept by moving the floating panel, not a page row
        self.assertEqual(sorted(rows), sorted(shown), "a Scene preference row the model does not know")
        from foamcad.agent import scene_pb_tools

        keys = set(scene_tools.preference_keys())
        self.assertEqual(sorted(set(rows) - keys - set(scene_pb_tools.PREFERENCE_TYPES)), [],
                         "Scene preference rows neither scene_preferences nor scene_pb_preferences can set")
        self.assertEqual(sorted({f.name for f in m.SCENE_FIELDS} - keys), [],
                         "default-scene fields scene_preferences cannot set")
        actions = _tools()["scene_preferences"][2]["action"]["enum"]
        self.assertTrue({"use_current", "factory", "get", "set"} <= set(actions))

    def test_showroom_routes_cover_every_parity_control(self):
        rows = _read(SHOWROOM_CSV)
        with open(SHOWROOM_CSV, newline="", encoding="utf-8") as handle:
            self.assertEqual(next(csv.reader(handle)), SHOWROOM_COLUMNS)
        parity = parity_json()
        self.assertEqual(showroom_problems(rows, parity), [])
        if parity is None:
            print("\nshowroom-parity.json not found (set FOAMCAD_PLAN_DIR): statuses not compared to the Plan")

    def test_the_showroom_check_refuses_stale_or_bad_rows(self):
        def row(pid, status, tool, arguments="", note=""):
            return {"parity_id": pid, "item": "", "status": status, "mcp_tool": tool, "arguments": arguments,
                    "note": note}

        rows = [row("A1", "Same", "pending-parity"), row("A2", "Missing", "pending-parity"),
                row("A3", "Same", "scene_set", "nope"), row("A4", "Same", "not-a-control", note=" "),
                row("A5", "Same", "scene_light", "action=fly rig"),
                row("A6", "Same", "session_execute", "operation_id=CAD.APPEARANCE.SET params.nope"),
                row("A7", "Same", "scene_preferences", "action=set values.Nope"),
                row("A9", "Missing", "scene_set", "shadows")]
        parity = {pid: {"status": "Same"} for pid in ("A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8")}
        parity["A9"] = {"status": "Missing"}
        bad = "\n".join(showroom_problems(rows, parity))
        for text in ("A1: pending-parity but", "A2: status 'Missing' here, 'Same' in the Plan",
                     "A3: scene_set takes no nope", "A4: not-a-control needs", "A5: scene_light action=fly",
                     "A6: CAD.APPEARANCE.SET takes no nope", "A7: scene_preferences has no preference Nope",
                     "A8: in showroom-parity.json", "A9: Missing rows are pending-parity"):
            self.assertIn(text, bad)


if __name__ == "__main__":
    if "--write" in sys.argv:
        _write(ROUTES_CSV, ribbon_rows())
        _write(OPTIONS_CSV, option_rows())
        print("wrote", ROUTES_CSV, "and", OPTIONS_CSV)
    elif "--table" in sys.argv:
        print(table(ribbon_rows()))
    else:
        unittest.main()
