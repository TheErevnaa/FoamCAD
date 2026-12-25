# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-data transcription of the approved FoamCAD ribbon specification.

No Qt or FoamCAD imports are allowed here.  The runtime ribbon and the static
coverage/evidence checks consume the same immutable records, making tab order,
grouping, command routing, icon choice, and implementation status reviewable
without starting the application.
"""

from __future__ import annotations

from dataclasses import dataclass


STRUCTURE_TAB_ORDER = ("Structure", "Layers", "Selection", "Groups", "Views")
STRUCTURE_GROUP_ORDER = (
    "Source", "Construction", "Domains", "Direct Edit Stack",
    "Named Regions", "Parameters", "Publications",
)
TOOL_SCHEMAS: dict[str, tuple[str, ...]] = {
    "Select": ("Tangent chain", "Coplanar", "Same radius", "Holes", "Selection Rules", "Save selection"),
    "Pull": ("Distance", "Mode", "Promote to parameter"),
    "Move": ("Target", "Distance/placement", "Extend adjacent faces"),
    "Fill": ("Variant", "Preview", "Remap named regions"),
    "Combine": ("Operation", "Name walls from tool bodies"),
    "Enclosure": ("Shape", "Upstream", "Downstream", "Sides", "Subtract obstacles", "Suggest farfield names"),
    "Volume Extract": ("Cap openings", "Name caps from openings", "Classify result as fluid"),
    "Name Surface": ("Display name", "Export name", "Role", "Lock after review"),
    "Name Volume": ("Classification", "Fluid volume for meshing"),
    "Stitch": ("Working tolerance", "Maximum tolerance", "Remap named regions"),
    "Measure": ("Distance", "Angle", "Radius", "Area"),
}


@dataclass(frozen=True)
class RibbonButton:
    label: str
    action: str
    icon: str
    status: str = "wired"
    facade: str = ""
    large: bool = False
    #: Variants of the same tool, reached from a drop-down on this button.
    #: SpaceClaim hangs Pull's modes and Select's filters off the primary
    #: control rather than spending ribbon width on each; the approved mockup
    #: describes Select the same way.  A menu entry is an ordinary button
    #: record and dispatches through the identical code path.
    menu: tuple["RibbonButton", ...] = ()


@dataclass(frozen=True)
class RibbonGroup:
    label: str
    buttons: tuple[RibbonButton, ...]
    foamcad: bool = False


@dataclass(frozen=True)
class RibbonTab:
    label: str
    workbench: str
    groups: tuple[RibbonGroup, ...]


def B(label, action, icon, status="wired", facade="", large=False, menu=()):
    return RibbonButton(label, action, icon, status, facade, large, tuple(menu))


def G(label, *buttons, foamcad=False):
    return RibbonGroup(label, tuple(buttons), foamcad)


RIBBON_SPEC: tuple[RibbonTab, ...] = (
    RibbonTab("File", "FoamCADModel", (
        G("Project",
          B("New Project", "FoamCAD_DocCreate", "new", facade="DOC.CREATE", large=True),
          B("Open", "Std_Open", "open", status="native"),
          B("Save", "Std_Save", "save", status="native"),
          B("Save As", "Std_SaveAs", "saveas", status="native"),
          B("Revert", "FoamCAD_Revert", "revert", status="native"),
          # IO-6: print the 3D view, or write it to PDF.
          B("Print", "Std_Print", "print", status="native", menu=(
              B("Print to PDF", "Std_PrintPdf", "printpdf", status="native"),
              B("Print Preview", "Std_PrintPreview", "printpreview", status="native"))),  # disabled without a file (BUG-355)
          # IO-5: copy the document and its linked files into one movable folder; the menu repairs links.
          B("Pack and Go", "FoamCAD_PackAndGo", "packandgo", facade="DOC.PACK_AND_GO", menu=(
              B("Missing References...", "FoamCAD_MissingReferences", "missingrefs", facade="DOC.REFERENCES.QUERY"),))),
        # PLAN-032 F1: both open their list with one click; the second shows only while a project is known.
        G("Recent",
          B("Recent Files", "FoamCAD_RecentFiles", "recentfiles"),
          B("Recent in This Project", "FoamCAD_ProjectFiles", "projectfiles")),
        G("Import",
          B("STEP", "FoamCAD_ImportStep", "import", facade="DOC.IMPORT.STEP", menu=(
              B("Update from File...", "FoamCAD_UpdateFromFile", "drawrefresh", facade="DOC.REIMPORT.STEP"),)),
          # PLAN-027 B3 (BUG-3874): DXF has its own button beside the other formats, not inside STEP's menu.
          B("DXF", "FoamCAD_ImportDxf", "importdxf", facade="SKETCH.IMPORT.DXF"),
          B("IGES", "FoamCAD_ImportIges", "importiges", facade="DOC.IMPORT.IGES"),
          B("BREP", "FoamCAD_ImportBrep", "importbrep", facade="DOC.IMPORT.BREP"),
          B("STL", "FoamCAD_ImportStl", "importstl", facade="DOC.IMPORT.STL"),
          B("OBJ", "FoamCAD_ImportObj", "importobj", facade="DOC.IMPORT.OBJ"),
          B("glTF", "FoamCAD_ImportGltf", "gentess", facade="DOC.IMPORT.GLTF"),
          B("PLY / 3MF", "FoamCAD_ImportMesh", "importmesh", facade="DOC.IMPORT.MESH"),
          # SM-42: blueprint underlays (the plan's "Insert" is this group; FoamCAD
          # has no Insert tab). Edit holds opacity, lock and the two-point scale.
          B("Image Underlay", "FoamCAD_ReferenceImage", "underlay", facade="CAD.REFERENCE.IMAGE", menu=(
              B("Edit Underlay", "FoamCAD_EditUnderlay", "underlayedit", facade="CAD.REFERENCE.IMAGE"),)),
          # Item 7: DOC.EXPORT.* with a receipt.  FoamCAD's own Std_Export no
          # longer sits in a menu beside it (BUG-359 round: duplicate).
          B("Export", "FoamCAD_Export", "export", menu=(
            B("Export with Options…", "FoamCAD_ExportWithOptions", "optionsdock"),))),
        G("Revision",
          B("Mark Revision", "FoamCAD_RevisionCreate", "markrev", facade="DOC.REVISION.CREATE"),
          B("Compare Revisions", "FoamCAD_RevisionCompare", "comparerev", facade="DOC.REVISION.COMPARE")),
        # The package publish lives on the Publish tab (one button, not two). BUG-4619: the general Preferences,
        # labelled for what it opens. BUG-4653: and the checkpoints start-up keeps instead of asking.
        G("Settings",
          B("FoamCAD Options", "ui:preferences", "options", status="native"),
          B("Document Recovery", "FoamCAD_DocumentRecovery", "docrecovery")),
        # D-03/D-04/D-07: discovery beyond the ribbon, one split button wide.
        G("Help",
          B("Quick Start", "FoamCAD_QuickStart", "whatsthis", menu=(
              B("Find Command", "FoamCAD_CommandSearch", "inspectdock"),
              B("Keyboard Shortcuts", "FoamCAD_KeyboardShortcuts", "customize"),
              B("What's New", "FoamCAD_WhatsNew", "whatsnew"),  # PLAN-032 D: were on the start screen
              B("Samples", "FoamCAD_Samples", "samples"),
              B("Check for Updates", "FoamCAD_CheckForUpdates", "refresh"),
              B("Support Bundle", "FoamCAD_SupportBundle", "supportbundle")))),
    )),
    RibbonTab("Design", "FoamCADModel", (
        # Clipboard and FoamCAD's default Edit toolbar, as one group. Split
        # across two they cost a separator and a half-empty column that Design
        # could not spare; nothing about Paste and Undo wants them apart.
        # Undo/Redo previously reached the user only through the quick-access
        # bar, and Delete and Recompute through nothing at all.
        G("Editing",
          # PERF r7 (BUG-2597): Std_Paste after the commands still running, so a Paste right after Cut lands
          # after the Cut's delete and Undo takes them back in the order they were done.
          B("Paste", "FoamCAD_Paste", "paste", status="native"),
          B("Cut", "FoamCAD_CutToClipboard", "cutc", facade="CAD.DELETE"),  # copy + CAD.DELETE (BUG-352)
          B("Copy", "FoamCAD_Copy", "copy", status="native"),
          B("Duplicate", "Std_DuplicateSelection", "duplicates", status="native"),  # BUG-3877
          B("Undo", "Std_Undo", "undo", status="native"),
          B("Redo", "Std_Redo", "redo", status="native"),
          # CAD.DELETE; hands folders, assemblies and edit-mode picks to Std_Delete.
          B("Delete", "FoamCAD_Delete", "delete", facade="CAD.DELETE", menu=(
              B("Delete with Operands", "FoamCAD_DeleteWithHistory", "deletehist",
                facade="CAD.DELETE"),)),
          B("Recompute", "Std_Refresh", "refresh", status="native", facade="DOC.RECOMPUTE"),
          B("Select All", "FoamCAD_SelectAll", "selectall", status="native")),
        G("Mode & History",
          B("Section", "FoamCAD_SectionPanel", "sectionmode", facade="DIRECT.SECTION_EDIT"),
          B("3D Mode", "ui:3d-mode", "mode3d", facade="UI.MODE.3D"),
          B("Feature Browser", "FoamCAD_FeatureBrowser", "inspectdock", menu=(
              B("Model Workflow", "FoamCAD_WorkflowHistory", "journal"),
              B("Edit Stack", "FoamCAD_ShowStack", "editstack", facade="DIRECT.SELECT"),
              B("Suppress", "FoamCAD_SuppressEdit", "suppress", facade="DIRECT.STACK.SUPPRESS"),
              B("Roll Back to Here", "FoamCAD_RollbackTo", "cmd_rollback", facade="CAD.HISTORY.ROLLBACK"),
              B("Roll Forward", "FoamCAD_RollForward", "cmd_rollforward", facade="CAD.HISTORY.ROLLBACK"),
              B("Suppress Feature", "FoamCAD_SuppressFeature", "cmd_suppress_feature", facade="CAD.FEATURE.SUPPRESS"),
              B("Unsuppress Feature", "FoamCAD_UnsuppressFeature", "cmd_unsuppress_feature", facade="CAD.FEATURE.SUPPRESS"),
              B("Roll Back to Before Here", "FoamCAD_RollbackBefore", "cmd_rollback_before", facade="CAD.HISTORY.ROLLBACK"),
              B("Insert Feature Here...", "FoamCAD_InsertAtBar", "cmd_insert_at_bar", facade="CAD.HISTORY.INSERT"),
              B("Move Edit Earlier", "FoamCAD_MoveEditEarlier", "cmd_edit_earlier", facade="DIRECT.STACK.REORDER"),
              B("Move Edit Later", "FoamCAD_MoveEditLater", "cmd_edit_later", facade="DIRECT.STACK.REORDER"),
              B("Fix Feature", "FoamCAD_FixFeature", "tree_error", facade="CAD.FEATURE.EDIT"),
              B("Rename / Comment...", "FoamCAD_RenameObject", "properties", facade="CAD.OBJECT.RENAME")))),
        G("Edit",
          B("Select", "FoamCAD_Select", "select", facade="DIRECT.SELECT", large=True, menu=(
              B("Tangent Chain", "FoamCAD_SelectTangent", "seltangent", facade="DIRECT.SELECT"),
              B("Coplanar", "FoamCAD_SelectCoplanar", "selcoplanar", facade="DIRECT.SELECT"),
              B("Same Radius", "FoamCAD_SelectSameRadius", "selradius", facade="DIRECT.SELECT"),
              B("Holes", "FoamCAD_SelectHoles", "selholes", facade="DIRECT.SELECT"),
              B("By Rule", "FoamCAD_DirectSelectByRule", "selrules", facade="DIRECT.SELECT.RULE"),
              # D8 (UX-2): selection-only commands (no model change, so no facade op).
              B("Edge Loop", "FoamCAD_SelectEdgeLoop", "seledgeloop"),
              B("Edge Ring", "FoamCAD_SelectEdgeRing", "seledgering"),
              B("By Size", "FoamCAD_SelectBySize", "selsize"),
              B("By Colour", "FoamCAD_SelectByColour", "selcolour"))),
          B("Pull", "FoamCAD_Pull", "pull", "exact-entry", "DIRECT.PULL.PLANAR", True, menu=(
              B("Pull Radius", "FoamCAD_PullRadius", "pullradius", facade="DIRECT.PULL.CYLINDRICAL"),
              B("Pull Up To", "FoamCAD_DirectPullUpTo", "upto", facade="DIRECT.PULL.UP_TO"),
              B("Pull Sketch Region", "FoamCAD_DirectPullSketchRegion", "pullregion", facade="DIRECT.PULL.SKETCH_REGION"),
              B("Round Edge", "FoamCAD_DirectPullEdgeRound", "roundedge", facade="DIRECT.PULL.EDGE_ROUND"),
              B("Conical Pull", "FoamCAD_DirectPullConical", "pullconical", facade="DIRECT.PULL.CONICAL"),
              B("Revolve Pull", "FoamCAD_DirectPullRevolve", "pullrevolve", facade="DIRECT.PULL.REVOLVE"),
              B("Sweep Pull", "FoamCAD_DirectPullSweep", "pullsweep", facade="DIRECT.PULL.SWEEP"))),
          B("Move", "FoamCAD_MoveFace", "move", "exact-entry", "DIRECT.MOVE.FACE", True, menu=(
              B("Move with Relations", "FoamCAD_DirectEditRelations", "moverelations", facade="DIRECT.MOVE.FACE"),
              B("Move Body", "FoamCAD_DirectMoveBody", "movebody", facade="DIRECT.MOVE.BODY"),
              B("Move Component", "FoamCAD_DirectMoveComponent", "movecomp", facade="DIRECT.MOVE.COMPONENT"))),
          B("Fill", "FoamCAD_Fill", "fill", facade="DIRECT.FILL.FACE_SET", large=True, menu=(
              B("Patch Loop", "FoamCAD_DirectFillLoopPatch", "cap", facade="DIRECT.FILL.LOOP_PATCH"),
              B("Fill Holes", "FoamCAD_FillHole", "removeholes", facade="DIRECT.FILL.HOLE"),
              B("Fill Round", "FoamCAD_FillRound", "removerounds", facade="DIRECT.FILL.ROUND")))),
        G("Intersect & Adjust",
          B("Combine", "FoamCAD_DirectCombineMerge", "combine", facade="DIRECT.COMBINE.MERGE", large=True, menu=(
              B("Subtract", "FoamCAD_DirectCombineSubtract", "combinesubtract", facade="DIRECT.COMBINE.SUBTRACT"),
              B("Intersect", "FoamCAD_DirectCombineIntersect", "combineintersect", facade="DIRECT.COMBINE.INTERSECT"))),
          # The exact booleans (Fuse / Cut / Intersect) left the ribbon in round 6
          # (STALE-TOOLS row 36): the Combine panel carries their options and
          # the commands stay registered for MCP and search.
          B("Split Body", "FoamCAD_DirectSplitBody", "splitbody", facade="DIRECT.SPLIT.BODY"),
          B("Split Face", "FoamCAD_DirectSplitFace", "splitface", facade="DIRECT.SPLIT.FACE"),
          B("Imprint", "FoamCAD_DirectImprint", "project", facade="DIRECT.IMPRINT"),
          B("Replace", "FoamCAD_DirectReplaceFace", "replace", "exact-entry", "DIRECT.REPLACE_FACE.ANALYTIC", menu=(
              B("Replace NURBS", "FoamCAD_DirectReplaceFaceNurbs", "replacenurbs", "exact-entry",
                "DIRECT.REPLACE_FACE.NURBS"),)),
          # Shell Faces left the ribbon: the Dress-Up Shell tool picks DIRECT.SHELL itself when
          # faces are opened, so one entry serves both (the command stays registered).
          B("Offset Face", "FoamCAD_OffsetFace", "offset", "exact-entry", "DIRECT.OFFSET.FACE")),
        G("Create",
          B("Box", "FoamCAD_CreateBox", "box", "exact-entry", "CAD.PRIMITIVE.CREATE", menu=(
              # A2-22: the other primitives open the same form as Box and Cylinder.
              B("Sphere", "FoamCAD_CreateSphere", "sphere", "exact-entry", "CAD.PRIMITIVE.CREATE"),
              B("Cone", "FoamCAD_CreateCone", "cone", "exact-entry", "CAD.PRIMITIVE.CREATE"),
              B("Torus", "FoamCAD_CreateTorus", "torus", "exact-entry", "CAD.PRIMITIVE.CREATE"),)),
          B("Cylinder", "FoamCAD_CreateCylinder", "cylinder", "exact-entry", "CAD.PRIMITIVE.CREATE"),
          B("Exact...", "FoamCAD_CreationPanel", "primitives", facade="CAD.PRIMITIVE.CREATE"),
          B("Pad", "FoamCAD_Pad", "pad", "exact-entry", "CAD.PAD"),
          B("Pocket", "FoamCAD_Pocket", "pocket", "exact-entry", "CAD.POCKET"),
          B("Revolve", "FoamCAD_Revolve", "revolve", "exact-entry", "CAD.REVOLVE"),
          B("Sweep", "FoamCAD_Sweep", "sweep", facade="CAD.SWEEP"),
          B("Loft", "FoamCAD_Loft", "loft", facade="CAD.LOFT"),
          B("Hole", "FoamCAD_Hole", "hole", "exact-entry", "CAD.HOLE"),
          B("Datum", "FoamCAD_CreateDatum", "plane", facade="CAD.DATUM.CREATE", menu=(
              B("Move/Rotate Datum", "FoamCAD_EditDatum", "axes", facade="CAD.DATUM.EDIT"),
              B("Mean Plane", "FoamCAD_MeanPlane", "dfplane", facade="CAD.DATUM.MEAN_PLANE"),
              B("Bounding Box Datums", "FoamCAD_BBoxDatums", "clipplanes", facade="CAD.DATUM.BBOX"),)),
          B("Relation", "FoamCAD_FeatureRelation", "frelation", facade="CAD.RELATION.CREATE", menu=(
              B("List Relations", "FoamCAD_FeatureRelationList", "frelationlist", facade="CAD.RELATION.LIST"),
              B("Delete Relation", "FoamCAD_FeatureRelationDelete", "frelationdelete", facade="CAD.RELATION.DELETE"),))),
        G("Dress-Up",
          B("Fillet", "FoamCAD_Fillet", "fillet", "exact-entry", "CAD.FILLET"),
          B("Chamfer", "FoamCAD_Chamfer", "chamfer", "exact-entry", "CAD.CHAMFER"),
          B("Draft", "FoamCAD_Draft", "draftangle", "exact-entry", "CAD.DRAFT"),
          B("Shell", "FoamCAD_Shell", "thickness", "exact-entry", "CAD.SHELL"),
          B("Mirror", "FoamCAD_Mirror", "mirror", "exact-entry", "CAD.MIRROR"),
          B("Pattern", "FoamCAD_PatternLinear", "pattern", "exact-entry", "CAD.PATTERN.LINEAR", menu=(
              B("Circular Pattern", "FoamCAD_PatternCircular", "patterncircular", facade="CAD.PATTERN.CIRCULAR"),
              B("Driven Pattern", "FoamCAD_PatternDriven", "patterndriven", facade="CAD.PATTERN.DRIVEN"),
              B("Link Linear Array", "FoamCAD_LinkLinearArray", "dfarray", facade="CAD.PATTERN.LINK_LINEAR"),
              B("Link Circular Array", "FoamCAD_LinkCircularArray", "dfpolararray",
                facade="CAD.PATTERN.LINK_CIRCULAR"),
              B("Link Path Array", "FoamCAD_LinkPathArray", "dfpatharray", facade="CAD.PATTERN.LINK_PATH"),
              B("Link Point Array", "FoamCAD_LinkPointArray", "dfpointarray", facade="CAD.PATTERN.LINK_POINT"),
              B("Suppress Instances", "FoamCAD_LinkArraySuppress", "togglevisibility",
                facade="CAD.PATTERN.LINK_SUPPRESS"),
              B("Edit Link Array", "FoamCAD_LinkArrayEdit", "pastelinked", facade="CAD.PATTERN.LINK_EDIT"),))),
        G("Features",
          B("Rib", "FoamCAD_Rib", "rib", facade="CAD.RIB"),
          B("Dome", "FoamCAD_Dome", "dome", facade="CAD.DOME"),
          B("Thread", "FoamCAD_Thread", "threadfeat", facade="CAD.THREAD"),
          B("Scale", "FoamCAD_Scale", "scalebody", facade="CAD.SCALE"),
          B("Wrap", "FoamCAD_Wrap", "wrapsketch", facade="CAD.WRAP"),
          B("Split Line", "FoamCAD_SplitLine", "splitline", facade="CAD.SPLIT_LINE"),
          B("Boundary Boss", "FoamCAD_BoundaryBoss", "boundaryboss", facade="CAD.BOUNDARY.BOSS")),
    )),
    # A dedicated tab. Sketch geometry, sketch management and constraints
    # come to 31 controls; carried on Design they made that tab twice the
    # width of the window, which is a grouping failure the generated mockup
    # made visible the moment the drawing was derived from the spec rather
    # than drawn by hand. Same workbench, so switching costs nothing.
    # A dedicated tab. Sketch creation, drawing and constraints come to 37
    # controls; carried on Design they made that tab twice the width of the
    # window -- a grouping failure the generated mockup exposed the moment the
    # drawing was derived from the spec instead of drawn by hand. Same
    # workbench as Design, so switching between them costs nothing.
    RibbonTab("Sketch", "FoamCADModel", (
        G("Sketch",
          B("New Sketch", "FoamCAD_CreateSketch", "sketch", "exact-entry", "CAD.SKETCH.CREATE", True, menu=(
              # SM-43: a sketch plane at a typed offset along an axis, with the
              # body's section shown at the station while the offset is typed.
              B("Sketch at Station", "FoamCAD_SketchAtStation", "clip", "exact-entry", "CAD.SKETCH.CREATE"),
              B("Import DXF...", "FoamCAD_ImportDxf", "importdxf", facade="SKETCH.IMPORT.DXF"),
              # IO-2: write a sketch out as DXF.
              B("Export DXF...", "FoamCAD_ExportDxf", "export", facade="SKETCH.EXPORT.DXF"),)),
          # R4 F2: creating a sketch shipped; editing, attaching, validating and
          # looking at one square-on did not.
          # BUG-083: closing each section's edit rebuilt the whole model; hold the
          # rebuild across several sketch edits, then rebuild once.
          B("Edit Sketch", "Sketcher_EditSketch", "skedit", status="native", menu=(
              B("Hold Rebuild", "FoamCAD_HoldRebuild", "refresh"),)),
          # BUG-144: Reorient, Mirror Sketch and View Section sit in the menus
          # of the tools they pair with, so the Sketch tab fits a 1600px window.
          B("Attach", "Sketcher_MapSketch", "skmap", status="native", facade="CAD.SKETCH.ATTACH", menu=(
              B("Reorient", "Sketcher_ReorientSketch", "skreorient", status="native", facade="CAD.SKETCH.REORIENT"),
              # P24 W1-A: under Attach (active with one sketch selected), not Merge (needs two sketches), whose
              # disabled split button hid it while one sketch was selected (23A Sketcher_MirrorSketch cell).
              B("Mirror Sketch", "Sketcher_MirrorSketch", "skmirror", status="native", facade="CAD.SKETCH.MIRROR_SKETCH"),)),
          # TI-C-012: native Validate is inactive in edit; this one is not.
          B("Validate", "FoamCAD_SketchValidate", "skvalidate"),
          B("Merge", "Sketcher_MergeSketches", "skmerge", status="native", facade="CAD.SKETCH.MERGE"),
          B("View Sketch", "Sketcher_ViewSketch", "skview", status="native", menu=(
              B("View Section", "Sketcher_ViewSection", "sksection", status="native"),)),
          # BUG-2813: the grid's spacing, auto spacing and snap from the ribbon, not only the property view.
          B("Grid", "Sketcher_Grid", "grid", status="native", menu=(
              B("Show Grid", "FoamCAD_SketchGridShow", "bimgrid", facade="CAD.DISPLAY.SET"),
              B("Auto Spacing", "FoamCAD_SketchGridAuto", "dfscale", facade="CAD.DISPLAY.SET"),
              B("Grid Spacing...", "FoamCAD_SketchGridSpacing", "dfdim", facade="CAD.DISPLAY.SET"),
              B("Snap to Grid", "FoamCAD_SketchSnapToGrid", "dfsnapgrid"),
              B("Snap", "Sketcher_Snap", "sksnap", status="native"),)),
          B("Leave Sketch", "Sketcher_LeaveSketch", "skleave", status="native"),
          # SK-5: leave the sketch and start the Pull tool on its profile in one click.
          B("Extrude Region", "FoamCAD_SketchExtrudeRegion", "pullregion", facade="DIRECT.PULL.SKETCH_REGION")),
        G("Draw",
          # D31 (BUG-3812): Line chains segments until Esc or a double-click (the stock polyline tool); the
          # single-segment line stays in its menu.
          B("Line", "Sketcher_CreatePolyline", "skpolyline", status="native", facade="CAD.SKETCH.POLYLINE", menu=(
              B("Single Line", "Sketcher_CreateLine", "line", status="native"),)),
          # This button was labelled "Rectangle" while dispatching
          # CAD.SKETCH.CONSTRAIN.  The label now says what the action does, and
          # the real native rectangle sits beside it.
          B("Rectangle", "Sketcher_CreateRectangle", "skrect", status="native", menu=(
              # A1 (SK-2): the other rectangle methods; the 3-point ones start the native tool in that method.
              B("Center Rectangle", "Sketcher_CreateRectangle_Center", "skrectcenter", status="native"),
              B("Oblong", "Sketcher_CreateOblong", "skoblong", status="native", facade="CAD.SKETCH.RECTANGLE"),
              B("3-Point Rectangle", "FoamCAD_SketchRectangle3", "skrect3"),
              B("Center 3-Point Rectangle", "FoamCAD_SketchRectangle3Center", "skrect3center"),)),
          B("Circle", "Sketcher_CreateCircle", "circle", status="native", menu=(
              B("Ellipse", "Sketcher_CreateEllipseByCenter", "skellipse", status="native"),
              # ISSUE-31: elliptic frame segments.
              B("Arc of Ellipse", "Sketcher_CreateArcOfEllipse", "skellipsearc", status="native"),
              # PLAN-021 A3-06: the three-point circle and arc.
              B("3-Point Circle", "Sketcher_Create3PointCircle", "sk3circle", status="native", facade="CAD.SKETCH.GEOMETRY.CREATE"),)),
          B("Arc", "Sketcher_CreateArc", "arc", status="native", menu=(
              B("3-Point Arc", "Sketcher_Create3PointArc", "sk3arc", status="native", facade="CAD.SKETCH.GEOMETRY.CREATE"),)),
          B("Spline", "Sketcher_CreateBSpline", "spline", status="native", menu=(
              B("Interpolated Spline", "Sketcher_CreateBSplineByInterpolation", "skinterp", status="native"),
              B("Closed Interpolated Spline", "Sketcher_CreatePeriodicBSplineByInterpolation", "skinterpclosed",
                status="native"),
              B("Closed Spline", "Sketcher_CreatePeriodicBSpline", "sksplineclosed",
                status="native"),)),
          B("Point", "Sketcher_CreatePoint", "skpoint", status="native", facade="CAD.SKETCH.GEOMETRY.CREATE"),
          B("Slot", "Sketcher_CreateSlot", "skslot", status="native", facade="CAD.SKETCH.SLOT", menu=(
              B("Arc Slot", "Sketcher_CreateArcSlot", "skarcslot", status="native", facade="CAD.SKETCH.ARC_SLOT"),)),
          B("Polygon", "Sketcher_CreateRegularPolygon", "skpolygon", status="native", facade="CAD.SKETCH.POLYGON"),
          # TI-C-014: the native fillet guesses its radius; this one takes it.
          B("Sketch Fillet", "FoamCAD_SketchFillet", "skfillet", facade="CAD.SKETCH.FILLET", menu=(
              # BUG-510: the native fillet's chamfer mode takes no distance; this one does.
              B("Sketch Chamfer", "FoamCAD_SketchChamfer", "skchamfer", facade="CAD.SKETCH.CHAMFER"),)),
          B("Trim", "Sketcher_Trimming", "trim", status="native", menu=(
              # D7 (R1-m8): two lines meet at their corner.
              B("Corner Trim", "FoamCAD_SketchCornerTrim", "skcornertrim", facade="CAD.SKETCH.CORNER_TRIM"),)),
          B("Extend", "Sketcher_Extend", "skextend", status="native"),
          B("Split", "Sketcher_Split", "sksplit", status="native", facade="CAD.SKETCH.SPLIT", menu=(
              B("Join Curves", "Sketcher_JoinCurves", "skjoin", status="native", facade="CAD.SKETCH.JOIN"),)),  # PLAN-021 A3-06
          B("Offset", "Sketcher_Offset", "skoffset", status="native", menu=(
              # D7 (R1-m9): both sides, round caps, open chains, a draggable distance.
              B("Offset Entities", "FoamCAD_SketchOffsetEntities", "skoffsetopts", facade="CAD.SKETCH.OFFSET"),)),
          B("External", "Sketcher_Projection", "skexternal", status="native", menu=(
              # D7 (R1-m10): project, intersect or link the model's edges into the sketch.
              B("Convert Entities", "FoamCAD_SketchConvertEntities", "skconvert", facade="CAD.SKETCH.CONVERT"),
              B("Carbon Copy", "Sketcher_CarbonCopy", "skcarbon", status="native", facade="CAD.SKETCH.CARBON_COPY"),)),  # PLAN-021 A3-06
          B("Construction", "Sketcher_ToggleConstruction", "skconstruction", status="native", facade="CAD.SKETCH.CONSTRUCTION"),
          B("Sized Rectangle", "FoamCAD_SketchConstrain", "skconstrain", facade="CAD.SKETCH.CONSTRAIN")),
        # A1 (SK-1/SK-2): move, turn, scale and array sketch geometry with the native tools, and sketch text.
        G("Modify",
          B("Move", "Sketcher_Translate", "sktranslate", status="native", menu=(
              B("Rotate", "Sketcher_Rotate", "skrotate", status="native"),
              B("Scale", "Sketcher_Scale", "skscale", status="native"),
              B("Array", "Sketcher_RectangularArray", "skarray", status="native"),
              # PLAN-021 A3-14: the patterns start the live Move/Rotate tool with Copies raised.
              B("Sketch Linear Pattern", "FoamCAD_SketchLinearPattern", "sklinpattern"),
              B("Sketch Circular Pattern", "FoamCAD_SketchCircularPattern", "skcircpattern"),)),
          # PLAN-021 A3-06: mirror and the clipboard.
          B("Mirror", "Sketcher_Symmetry", "sksymmetry", status="native"),
          B("Copy", "Sketcher_CopyClipboard", "skcopy", status="native", menu=(  # M7 D-R11-1: own icons
              B("Cut", "Sketcher_Cut", "skcut", status="native"),
              B("Paste", "Sketcher_Paste", "skpaste", status="native"),)),
          B("Text", "FoamCAD_SketchText", "sktext", facade="CAD.SKETCH.TEXT"),
          # PLAN-021 A3-11: the auto-constraint switch (view state).
          B("Auto Constraints", "FoamCAD_SketchAutoConstraints", "skautoconstraints")),
        # PARAM.BIND.SKETCH binds a sketch constraint to a parameter.  Without
        # a way to create one the parametric workflow had no entry point, so
        # the five drivable dimensions ship with the nine geometric constraints
        # a sketch needs before a dimension can drive it.
        G("Constrain",
          B("Dimension", "Sketcher_Dimension", "skdimension", status="native", menu=(
              # D7 (R1-B39, R5-m8): type or drag the value of a dimension already in the sketch.
              B("Edit Dimension", "FoamCAD_SketchEditDimension", "skeditdim", facade="CAD.SKETCH.CONSTRAINT.SET"),)),
          # BUG-144: the axis distances are in Distance's menu.
          B("Distance", "Sketcher_ConstrainDistance", "cdist", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD", menu=(
              B("Horizontal Dist.", "Sketcher_ConstrainDistanceX", "cdistx", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD"),
              B("Vertical Dist.", "Sketcher_ConstrainDistanceY", "cdisty", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD"))),
          B("Radius", "Sketcher_ConstrainRadius", "cradius", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD", menu=(
              B("Diameter", "Sketcher_ConstrainDiameter", "cdiameter", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD"),)),  # PLAN-021 A3-06
          B("Angle", "Sketcher_ConstrainAngle", "cangle", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD"),
          B("Coincident", "Sketcher_ConstrainCoincident", "ccoincident", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD"),
          B("Horizontal", "Sketcher_ConstrainHorizontal", "choriz", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD"),
          B("Vertical", "Sketcher_ConstrainVertical", "cvert", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD"),
          B("Parallel", "Sketcher_ConstrainParallel", "cparallel", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD"),
          B("Perpendicular", "Sketcher_ConstrainPerpendicular", "cperp", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD"),
          B("Tangent", "Sketcher_ConstrainTangent", "tangentc", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD"),
          B("Equal", "Sketcher_ConstrainEqual", "cequal", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD"),
          # SK-1: the Sketcher's own Point on Object sat outside the ribbon.
          B("Symmetric", "Sketcher_ConstrainSymmetric", "csymmetric", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD", menu=(
              B("Point on Object", "Sketcher_ConstrainPointOnObject", "cpointonobj", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD"),)),
          # D7 (R1-m21): Fix is Lock; the Block constraint sits in its menu.
          B("Lock", "Sketcher_ConstrainLock", "clock", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD", menu=(
              B("Block", "Sketcher_ConstrainBlock", "cblock", status="native", facade="CAD.SKETCH.CONSTRAINT.ADD"),)),
          B("Driving/Reference", "Sketcher_ToggleDrivingConstraint", "skdriving", status="native", facade="CAD.SKETCH.CONSTRAINT.DRIVING")),
    )),
    # SM-46: curves, surfaces, surface edits and surface analysis in one tab.
    # Fill and Sew moved here from Design > Create. Loft and Sweep have ONE entry, on
    # Design > Create beside Pad and Revolve (UX-0.6): they are profile-to-shape tools
    # whose panel picks solid or surface, so a second button here only duplicated them.
    RibbonTab("Surface", "FoamCADModel", (
        G("Curves",
          B("Spline", "FoamCAD_CurveSpline", "curvespline", facade="CAD.CURVE.CREATE"),
          B("Polyline", "FoamCAD_CurvePolyline", "curvepolyline", facade="CAD.CURVE.CREATE"),
          B("Helix", "FoamCAD_CurveHelix", "curvehelix", facade="CAD.CURVE.CREATE"),
          B("Iso Curve", "FoamCAD_CurveIso", "curveiso", facade="CAD.CURVE.CREATE"),
          B("Project", "FoamCAD_CurveProject", "project", facade="CAD.CURVE.PROJECT"),
          B("Curve Intersect", "FoamCAD_CurveIntersect", "curveintersect", facade="CAD.CURVE.INTERSECT", menu=(
              B("Stations", "FoamCAD_CurveStations", "curvestations", facade="CAD.CURVE.INTERSECT"),)),
          B("Blend Curve", "FoamCAD_CurveBlend", "curveblend", facade="CAD.CURVE.BLEND"),
          B("Offset Curve", "FoamCAD_CurveOffset", "curveoffset", facade="CAD.CURVE.OFFSET"),
          B("Trim Curve", "FoamCAD_CurveTrim", "trim", facade="CAD.CURVE.TRIM"),
          B("Curve on Surface", "FoamCAD_CurveOnSurface", "curveonsurf", facade="CAD.CURVE.ON_SURFACE"),
          B("Mesh Section", "FoamCAD_CurveMeshSection", "sectionmode", facade="CAD.CURVE.MESH_SECTION"),
          B("Composite Curve", "FoamCAD_CompositeCurve", "skinterpclosed", facade="CAD.CURVE.COMPOSITE"),
          B("Curve from File", "FoamCAD_CurveFromFile", "importdxf", facade="CAD.CURVE.FROM_FILE"),
          B("3D Sketch", "FoamCAD_Sketch3D", "sketch3d", facade="CAD.SKETCH3D.CREATE")),
        G("Surfaces",
          B("Surface Fill", "FoamCAD_SurfaceFill", "surffill", facade="CAD.SURFACE.FILL"),
          B("Network", "FoamCAD_SurfaceNetwork", "surfnetwork", facade="CAD.SURFACE.NETWORK"),
          B("Blend Surface", "FoamCAD_SurfaceBlend", "surfblend", facade="CAD.SURFACE.BLEND"),
          B("Sew", "FoamCAD_SurfaceSew", "sew", facade="CAD.SURFACE.SEW"),
          B("Two-Rail Sweep", "FoamCAD_SurfaceSweep2", "sweep2", facade="CAD.SURFACE.SWEEP2"),
          # BUG-2852: no one facade op; the tool picks Loft, Sweep, Fill or Network from the curves itself
          B("Surface from Curves", "FoamCAD_SurfaceFromCurves", "fromcurves"),
          B("Boundary Surface", "FoamCAD_SurfaceBoundary", "loft", facade="CAD.SURFACE.BOUNDARY"),
          B("Ruled Surface", "FoamCAD_SurfaceRuled", "boundaryboss", facade="CAD.SURFACE.RULED"),
          B("Planar Surface", "FoamCAD_SurfacePlanar", "mergefaces", facade="CAD.SURFACE.PLANAR"),
          B("Surface from Profile", "FoamCAD_SurfaceProfile", "sweep", facade="CAD.SURFACE.PROFILE")),
        G("Edit",
          B("Edit Curve", "FoamCAD_EditCurve", "curveedit", facade="CAD.CURVE.EDIT"),
          B("Style Spline", "FoamCAD_StyleSpline", "stylespline", facade="CAD.CURVE.STYLE"),
          B("Edit 3D Sketch", "FoamCAD_Sketch3DEdit", "moverelations", facade="CAD.SKETCH3D.EDIT"),
          B("Edit Surface", "FoamCAD_EditSurface", "surfedit", facade="CAD.SURFACE.EDIT"),
          B("Extend Surface", "FoamCAD_SurfaceExtend", "surfextend", facade="CAD.SURFACE.EXTEND"),
          B("Trim Surface", "FoamCAD_SurfaceTrim", "surftrim", facade="CAD.SURFACE.TRIM"),
          B("Offset Surface", "FoamCAD_SurfaceOffset", "offset", facade="CAD.SURFACE.OFFSET"),
          B("Thicken", "FoamCAD_SurfaceThicken", "part_thickness", facade="CAD.SURFACE.THICKEN"),
          B("Match", "FoamCAD_SurfaceMatch", "surfmatch", facade="CAD.SURFACE.MATCH"),
          B("Symmetric", "FoamCAD_SurfaceSymmetric", "mirror", facade="CAD.SURFACE.SYMMETRIC"),
          B("Move / Rotate / Scale", "FoamCAD_SurfaceTransform", "move", facade="CAD.SURFACE.TRANSFORM"),
          B("Fair Surface", "FoamCAD_SurfaceFair", "surffair", facade="CAD.SURFACE.FAIR"),
          B("Bend / Twist / Lattice", "FoamCAD_SurfaceDeform", "surfdeform", facade="CAD.SURFACE.DEFORM"),
          B("Flatten Surface", "FoamCAD_SurfaceFlatten", "surfflatten", facade="CAD.SURFACE.FLATTEN"),
          B("Untrim", "FoamCAD_SurfaceUntrim", "removeholes", facade="CAD.SURFACE.UNTRIM"),
          B("Delete Face and Patch", "FoamCAD_SurfaceDeleteFace", "cap", facade="CAD.SURFACE.DELETE_FACE"),
          B("Rebuild Surface", "FoamCAD_SurfaceRebuild", "simplify", facade="CAD.SURFACE.REBUILD"),
          B("Convert to NURBS", "FoamCAD_SurfaceToNurbs", "skinterp", facade="CAD.SURFACE.TO_NURBS"),
          B("Flip / Unify Normals", "FoamCAD_SurfaceOrient", "orientfix", facade="CAD.SURFACE.ORIENT")),
        G("Analyse",
          B("Curve Analysis", "FoamCAD_CurveAnalysis", "curveanalysis", facade="CAD.CURVE.ANALYZE"),
          B("Curvature", "FoamCAD_Curvature", "curvature", facade="CAD.CURVATURE"),
          B("Continuity", "FoamCAD_SurfaceContinuity", "continuity", facade="CAD.SURFACE.CONTINUITY"),
          B("Quality Report", "FoamCAD_QualityReport", "qualityreport", facade="CAD.ANALYZE.CONTINUITY"),
          B("Check Self-Intersection", "FoamCAD_CheckGeometry", "overlap", facade="CAD.CHECK.GEOMETRY"),
          B("Deviation", "FoamCAD_SurfaceDeviation", "deviation", facade="CAD.SURFACE.DEVIATION"),
          B("Edge Tolerances", "FoamCAD_SurfaceTolerance", "edgetolerance", facade="CAD.SURFACE.TOLERANCE"),
          B("Zebra Stripes", "FoamCAD_Zebra", "zebra"),
          B("Curvature Map", "FoamCAD_CurvatureMap", "curvaturemap"),
          B("Draft Analysis", "FoamCAD_DraftAnalysis", "draftanalysis", facade="CAD.ANALYZE.DRAFT"),
          B("Compare Bodies", "FoamCAD_CompareBodies", "comparerev", facade="CAD.COMPARE.BODIES")),
    )),
    RibbonTab("Display", "FoamCADModel", (
        # The primary was Std_ViewAxonometric, which this FoamCAD does not
        # define; the real command is Std_ViewIsometric, and the button now
        # says so instead of carrying the generic label "Views".
        G("Orient",
          B("Isometric", "Std_ViewIsometric", "views", status="native", menu=(
              B("Dimetric", "Std_ViewDimetric", "viewdimetric", status="native"),
              B("Trimetric", "Std_ViewTrimetric", "viewtrimetric", status="native"),
              B("Front", "Std_ViewFront", "viewfront", status="native"),
              B("Top", "Std_ViewTop", "viewtop", status="native"),
              B("Right", "Std_ViewRight", "viewright", status="native"),
              B("Rear", "Std_ViewRear", "viewrear", status="native"),
              B("Bottom", "Std_ViewBottom", "viewbottom", status="native"),
              B("Left", "Std_ViewLeft", "viewleft", status="native"))),
          B("Zoom Extents", "Std_ViewFitAll", "zoomfit", status="native"),
          B("Zoom Selection", "Std_ViewFitSelection", "fitsel", status="native"),
          B("Align to Selection", "FoamCAD_AlignToSelection", "alignview"),
          B("Home", "Std_ViewHome", "viewhome", status="native"),
          # UX-3: saved camera views (kept in the document) and the camera projection.
          B("Named Views", "FoamCAD_NamedViews", "namedviews", menu=(
              B("Save View", "FoamCAD_SaveNamedView", "saveview"),)),
          # Exact camera (eye, target, fov, px/mm scale) and the photo-match solve.
          B("Camera", "FoamCAD_Camera", "camerapanel", facade="CAD.CAMERA.SET", menu=(
              B("Match Photo Camera", "FoamCAD_MatchPhotoCamera", "matchphoto", facade="CAD.CAMERA.SOLVE"),
              B("Render Camera Image", "FoamCAD_RenderCamera", "underlay", facade="CAD.CAMERA.RENDER"),
              B("Delete Camera", "FoamCAD_DeleteCamera", "delete", facade="CAD.CAMERA.DELETE"),)),
          B("Perspective", "Std_PerspectiveCamera", "camperspective", status="native", menu=(
              B("Orthographic", "Std_OrthographicCamera", "camortho", status="native"),)),
          # Absorbed from Design. Two Orient groups on two tabs split the same
          # idea in half; navigation belongs with the view presets. "Pan" is not
          # among them: Std_ViewPan is not a command any FoamCAD build defines.
          B("Spin", "Std_ViewRotateRight", "spin", status="native"),
          B("Zoom In", "Std_ViewZoomIn", "zoom", status="native"),
          B("Zoom Out", "Std_ViewZoomOut", "zoomout", status="native"),
          B("Box Zoom", "Std_ViewBoxZoom", "boxzoom", status="native"),
          # PLAN-028 PC (SM01-SM04): SpaceMouse switches (settings, no model effect)
          B("Lock SpaceMouse Rotation", "FoamCAD_SpaceMouseLockRotation", "spnavlockrot", menu=(
              B("Lock SpaceMouse Translation", "FoamCAD_SpaceMouseLockTranslation", "spnavlocktrans"),
              B("Lock SpaceMouse Horizon", "FoamCAD_SpaceMouseLockHorizon", "spnavlockhorizon"),
              B("Rotate Around Selection", "FoamCAD_SpaceMouseOrbitSelection", "spnavorbitsel")))),
        # Shaded and Wireframe both dispatched the generic Std_DrawStyle
        # dropdown, so neither button did what its label said.  FoamCAD ships a
        # command per style; each button now binds its own.
        G("Style",
          B("Shaded", "Std_DrawStyleShaded", "dstyleshaded", status="native"),
          B("Flat Lines", "Std_DrawStyleFlatLines", "dstyleflat", status="native"),
          B("Wireframe", "Std_DrawStyleWireframe", "dstylewire", status="native"),
          B("Hidden Line", "Std_DrawStyleHiddenLine", "dstylehidden", status="native"),
          B("No Shading", "Std_DrawStyleNoShading", "dstylenoshade", status="native"),
          B("Points", "Std_DrawStylePoints", "dstylepoints", status="native", menu=(
              # M7 OD-3 (D-B066-3): the size of the dots Points draws, on the shown bodies.
              B("Point Size…", "FoamCAD_PointSize", "pointsize", facade="CAD.DISPLAY.SET"),)),
          B("As Is", "Std_DrawStyleAsIs", "dstyleasis", status="native"),
          B("Translucent", "Std_ToggleTransparency", "translucent", status="native")),
        # PLAN-028: one Scene group -- effects (SR-2), scene settings and lights (SR-1), grid and live turntable (SR-3).
        G("Scene",
          # PLAN-028 A3 (SR-2): viewport effects, document settings set through CAD.SCENE.SET (one undo step).
          B("Shadows", "FoamCAD_SceneShadows", "sceneshadows", facade="CAD.SCENE.SET"),
          B("Shadow Catcher", "FoamCAD_SceneShadowCatcher", "scenecatcher", facade="CAD.SCENE.SET"),
          B("Ambient Occlusion", "FoamCAD_SceneAmbientOcclusion", "sceneao", facade="CAD.SCENE.SET"),
          # PLAN-028 SR-1: the document's scene settings and scene lights (CAD.SCENE.*).
          B("Scene Settings", "FoamCAD_SceneSettings", "scenesettings", facade="CAD.SCENE.SET"),
          B("Lights", "FoamCAD_SceneLights", "scenelight", facade="CAD.SCENE.LIGHT.SET", menu=(
              B("Sun", "FoamCAD_AddSunLight", "scenesun", facade="CAD.SCENE.LIGHT.ADD"),
              B("Spot", "FoamCAD_AddSpotLight", "scenespot", facade="CAD.SCENE.LIGHT.ADD"),
              B("Point", "FoamCAD_AddPointLight", "scenepoint", facade="CAD.SCENE.LIGHT.ADD"),
              B("Three-point rig", "FoamCAD_RigThreePoint", "scenerig", facade="CAD.SCENE.RIG"),
              B("Studio rig", "FoamCAD_RigStudio", "scenestudio", facade="CAD.SCENE.RIG"),
              B("Sun rig", "FoamCAD_RigSun", "scenesunrig", facade="CAD.SCENE.RIG"))),
          # PLAN-028 A5 (SR-3): the dynamic grid (CAD.SCENE.GRID.SET, one undo step) and the live turntable (view only).
          B("Dynamic Grid", "FoamCAD_DynamicGrid", "scenegrid", facade="CAD.SCENE.GRID.SET"),
          # PLAN-028 PC: one Turntable entry -- the button turns the view live; its menu keeps the frame export.
          B("Turntable", "FoamCAD_TurntableLive", "turntablelive", menu=(
              B("Turntable Frames…", "FoamCAD_Turntable", "turntable"),))),
        G("Show",
          B("Grid", "Draft_ToggleGrid", "grid", status="native"),
          B("Axes", "Std_AxisCross", "axes", status="native"),
          # UX-3: Section View, with FoamCAD's multi-plane clipping dialog one click away.
          B("Section View", "FoamCAD_SectionPanel", "clip", menu=(
              B("Section Planes", "Std_ToggleClipPlane", "clipplanes", status="native"),)),
          # CAD.VISIBILITY.SET: operands stay hidden, isolate hides joint markers.
          B("Show", "FoamCAD_ShowSelection", "showsel", facade="CAD.VISIBILITY.SET", menu=(
              B("Show All", "FoamCAD_ShowAll", "showeverything", facade="CAD.VISIBILITY.SET"),
              # PLAN-016 §4.3 / §5.3: pick hidden bodies to show; swap shown and hidden in one CAD.BATCH.
              B("Show Hidden…", "FoamCAD_ShowHidden", "showhidden", facade="CAD.VISIBILITY.SET"),
              B("Invert Visibility", "FoamCAD_InvertVisibility", "visibility", facade="CAD.VISIBILITY.SET"),)),
          B("Hide", "FoamCAD_HideSelection", "hideobjects", facade="CAD.VISIBILITY.SET"),
          B("Isolate", "FoamCAD_IsolateSelection", "isolatesel", facade="CAD.VISIBILITY.SET", menu=(
              B("Exit Isolation", "FoamCAD_ExitIsolation", "showall", facade="CAD.VISIBILITY.SET"),)),
          # PLAN-016 F2/F4: display-only face focus (no facade op, no undo step, never saved).
          B("Focus", "FoamCAD_FocusFaces", "boxsel", menu=(
              B("Hide Other Faces of Part", "FoamCAD_FocusOtherFaces", "selcoplanar"),
              B("Focus (Keep Outlines)", "FoamCAD_FocusFacesWireframe", "wireframe"),
              B("Focus (Ghost Others)", "FoamCAD_FocusFacesTransparent", "selrules"),
              B("Exit Focus", "FoamCAD_ExitFocus", "lasso"),)),
          B("Select Visible", "Std_SelectVisibleObjects", "selvisible", status="native"),
          B("Appearance", "FoamCAD_Appearance", "appearance", facade="CAD.APPEARANCE.SET"),
          B("Random Color", "Std_RandomColor", "randomcolor", status="native"),
          B("Bounding Box", "FoamCAD_BoundingBox", "bbox", status="native"),
          # IO-6: capture at a chosen size and background; FoamCAD's own screenshot dialog stays in the menu.
          B("Capture", "FoamCAD_CaptureImage", "screenshot", menu=(
              B("Screenshot", "Std_ViewScreenShot", "screenshotstock", status="native"),))),
        G("Region Display", B("Color by Region", "ui:color-by-region", "colorby", facade="UI.REGION.COLOR_BY_REGION"), B("Show Unassigned", "ui:show-unassigned", "showunassigned", facade="UI.REGION.SHOW_UNASSIGNED"), B("Isolate Domain", "ui:isolate-domain", "isolate", facade="UI.REGION.ISOLATE_DOMAIN"), B("Interface X-Ray", "ui:interface-xray", "xray", facade="UI.REGION.INTERFACE_XRAY"), foamcad=True),
        G("Panels",
          B("Structure", "ui:structure", "structpanel"),
          B("Options", "ui:options", "customize"),
          B("Properties", "ui:properties", "propspanel"),
          B("Report View", "ui:report-view", "reportview"),
          B("Selection View", "ui:selection-view", "selectionview"),
          # BUG-4627: back to the default window layout (ribbon on top, Structure/Options on the left)
          B("Reset Layout", "ui:reset-layout", "refresh")),
    )),
    RibbonTab("Assembly", "AssemblyWorkbench", (
        # PLAN-035 A1: the tab grouped by the job a user does in order (add parts, position, connect, check,
        # present). Rename, Delete occurrence, Copy and Activate are in the tree's "Assembly actions" menu.
        G("Components",
          B("Insert part…", "FoamCAD_AssemblyInsert", "asminsertpart", facade="CAD.ASSEMBLY.INSERT", large=True, menu=(
              B("Replace component…", "FoamCAD_AssemblyReplace", "asminsert", facade="CAD.ASSEMBLY.REPLACE"),
              B("Paste linked", "FoamCAD_AssemblyPasteLinked", "asmpastelinked"),
              B("Paste independent", "FoamCAD_AssemblyPasteIndependent", "asmpaste"))),
          B("New Assembly", "FoamCAD_AssemblyCreate", "asmworkbench", facade="CAD.ASSEMBLY.CREATE", menu=(
              B("Make Component", "FoamCAD_MakeComponent", "makecomp", facade="CAD.COMPONENT.CREATE"),)),
          B("Duplicate instance", "FoamCAD_AssemblyDuplicate", "asmduplicate", facade="CAD.ASSEMBLY.DUPLICATE", menu=(
              B("Make independent copy…", "FoamCAD_AssemblyIndependentCopy", "indepcopy", facade="CAD.ASSEMBLY.COPY.INDEPENDENT"),)),
          B("Component pattern…", "FoamCAD_AssemblyPattern", "asmpattern", facade="CAD.ASSEMBLY.PATTERN")),
        G("Position",
          # PLAN-021 A5-15: one Move (triad); Place (typed position) and Drag (mouse, re-solves) are its options
          B("Move", "FoamCAD_DirectMoveComponent", "movecomp", facade="DIRECT.MOVE.COMPONENT", menu=(
              B("Place Component", "FoamCAD_AssemblyPlace", "asmplace", facade="CAD.ASSEMBLY.PLACE"),
              B("Drag component…", "FoamCAD_AssemblyDrag", "asmdrag", facade="CAD.ASSEMBLY.DRAG"),
              B("Move to assembly…", "FoamCAD_AssemblyReparent", "reparent", facade="CAD.ASSEMBLY.REPARENT"))),
          B("Fix / Float", "FoamCAD_AssemblyGround", "asmground", facade="CAD.ASSEMBLY.GROUND"),
          B("Flexible / Rigid", "FoamCAD_AssemblyFlexible", "asmflexible", facade="CAD.ASSEMBLY.FLEXIBLE")),
        G("Connect",
          B("Mate…", "FoamCAD_AssemblyMate", "jplanar", facade="CAD.ASSEMBLY.MATE.CREATE", large=True),
          B("Create joint", "FoamCAD_AssemblyJointCreate", "jointgroup", facade="CAD.ASSEMBLY.JOINT.CREATE", menu=(
              B("Edit joint", "FoamCAD_AssemblyJointEdit", "jointedit", facade="CAD.ASSEMBLY.JOINT.EDIT"),
              B("Repair joint references…", "FoamCAD_AssemblyJointRepair", "jointrepair", facade="CAD.ASSEMBLY.JOINT.REPAIR"),
              B("Remove joint", "FoamCAD_AssemblyJointRemove", "jointremove", facade="CAD.ASSEMBLY.JOINT.REMOVE"),
              B("Joint diagnostics", "FoamCAD_AssemblyJointQuery", "jointquery", facade="CAD.ASSEMBLY.DOF"),
              B("Solve", "FoamCAD_AssemblySolve", "asmsolve", facade="CAD.ASSEMBLY.SOLVE"))),
          # BUG-1052: named connectors on parts that mate on insert / on Apply.
          B("Mate Reference…", "FoamCAD_MateReference", "jfixed", facade="CAD.ASSEMBLY.MATEREF.SET", menu=(
              B("Apply Mate References", "FoamCAD_MateReferenceApply", "jsolve", facade="CAD.ASSEMBLY.MATEREF.APPLY"),
              B("List mate references…", "FoamCAD_MateReferenceList", "matereflist", facade="CAD.ASSEMBLY.MATEREF.LIST")))),
        G("Check",
          B("Assembly interference…", "FoamCAD_AssemblyInterference", "asminterference", facade="CAD.ASSEMBLY.INTERFERENCE"),
          B("Assembly mass…", "FoamCAD_AssemblyMass", "asmmass", facade="CAD.ASSEMBLY.MASS"),
          B("Bill of Materials…", "FoamCAD_AssemblyBom", "asmbomgroup", facade="CAD.ASSEMBLY.BOM", menu=(  # A5-12: the one BOM
              B("Part properties…", "FoamCAD_PartProperties", "partprops", facade="CAD.PART.METADATA.SET"),
              B("Export STEP / BOM…", "FoamCAD_AssemblyExport", "asmexport", facade="CAD.ASSEMBLY.EXPORT")))),
        G("Present",
          B("Explode…", "FoamCAD_AssemblyExplode", "asmexplode", facade="CAD.ASSEMBLY.EXPLODE", menu=(
              B("Explode steps…", "FoamCAD_AssemblyExplodeSteps", "asmexploded", facade="CAD.ASSEMBLY.EXPLODE.STEP"),
              B("Explode lines", "FoamCAD_AssemblyExplodeLines", "asmexplodelines", facade="CAD.ASSEMBLY.EXPLODE.LINES"))),
          B("Apply configuration…", "FoamCAD_AssemblyConfigApply", "asmcfgapply", facade="CAD.ASSEMBLY.CONFIG.APPLY", menu=(
              B("Save configuration…", "FoamCAD_AssemblyConfigSave", "asmcfgsave", facade="CAD.ASSEMBLY.CONFIG.SAVE"),
              B("Delete configuration…", "FoamCAD_AssemblyConfigDelete", "asmcfgdelete", facade="CAD.ASSEMBLY.CONFIG.DELETE"),
              B("Occurrence configuration…", "FoamCAD_AssemblyOccurrenceConfig", "asmoccconfig",
                facade="CAD.ASSEMBLY.OCCURRENCE.CONFIGURE"))),
          B("Motion…", "FoamCAD_AssemblyMotion", "asmsimulation", facade="CAD.ASSEMBLY.MOTION.CREATE"),
          B("Isolate", "FoamCAD_AssemblyIsolate", "asmisolate", menu=(
              B("Isolate, others see-through", "FoamCAD_AssemblyIsolateTransparent", "asmisolateglass"),
              B("Exit isolation", "FoamCAD_AssemblyExitIsolation", "asmexitisolation"),))),
        G("In context",
          B("Edit in Context", "FoamCAD_ContextEdit", "ctxedit", large=True, menu=(
              B("Open Part", "FoamCAD_OpenPart", "openpart"),
              B("Exit context", "FoamCAD_ContextExit", "ctxexit"),)),
          B("Reference sibling face…", "FoamCAD_ContextReference", "ctxref", facade="CAD.CONTEXT.REFERENCE", menu=(
              B("Update references", "FoamCAD_ContextUpdate", "ctxupdate", facade="CAD.CONTEXT.UPDATE"),
              B("Context references", "FoamCAD_ContextPanel", "ctxpanel", facade="CAD.CONTEXT.WHERE_USED")))),
        G("Large assemblies",  # M7 D-B054-9: the three tools on the ribbon, not two hidden under an arrow
          B("Large-assembly mode…", "FoamCAD_AssemblyLargeMode", "asmlargemode", facade="CAD.ASSEMBLY.LARGE_MODE"),
          B("Lightweight…", "FoamCAD_AssemblyLightweight", "asmlightweight", facade="CAD.ASSEMBLY.LIGHTWEIGHT"),
          B("Suppress component…", "FoamCAD_AssemblySuppressComponent", "asmsuppress", facade="CAD.ASSEMBLY.SUPPRESS.COMPONENT")),
        # The native Joints group (Fixed ... Gears and Belt, Anchor, Solve) is
        # gone: every button stayed disabled in every state the ribbon audit
        # tried (STALE-TOOLS rows 27-28).  "Create joint" in Connect
        # does the job; the Assembly_* commands stay registered.
    )),
    RibbonTab("Measure", "FoamCADModel", (
        G("Inspect",
          B("Measure", "FoamCAD_Measure", "measure", facade="CAD.MEASURE", large=True),
          B("Mass Properties", "FoamCAD_QueryGeometryProperties", "mass", facade="QUERY.GEOMETRY_PROPERTIES"),
          B("Units Converter", "Std_UnitsCalculator", "unitscalc", status="native")),
        # "Faults" used to dispatch PREP.ANALYZE, exactly as "Check Geometry"
        # does, so the two buttons were indistinguishable in effect.  It is now
        # a presentation control that opens the same diagnosis filtered to
        # faults -- the precedent set by ui:validate-*.
        G("Quality",
          B("Check Geometry", "FoamCAD_PrepAnalyze", "checkgeo", facade="PREP.ANALYZE"),
          B("Faults", "ui:analysis-faults", "faults"),
          B("Interference", "FoamCAD_Interference", "interference", facade="CAD.INTERFERENCE"),
          B("Clearance", "FoamCAD_Clearance", "clearance", facade="CAD.CLEARANCE"),
          B("Wall Thickness", "FoamCAD_WallThickness", "wallth", facade="CAD.WALL_THICKNESS"),
          # UX-0.6: Curvature, Zebra Stripes and Curvature Map live on the Surface tab (Analyse group).
          # IA-A-12: curvature / draft / deviation as face colours; toggles off.
          B("Surface Quality", "FoamCAD_SurfaceQuality", "colorby", facade="PREP.ANALYZE")),
        G("Queries",
          # The label says "dock", so the action opens the dock.  It used to run
          # the inventory query, which is what the button beside it does.
          B("Inspect Dock", "ui:inspect-dock", "inspectdock", large=True),
          B("Inventory", "FoamCAD_QueryDocumentInventory", "inventory", facade="QUERY.DOCUMENT_INVENTORY"),
          B("Dependencies", "FoamCAD_QueryDependencies", "deps", facade="QUERY.DEPENDENCIES"),
          B("Current Selection", "FoamCAD_QueryCurrentSelection", "select", facade="QUERY.CURRENT_SELECTION"),
          B("Semantic Regions", "FoamCAD_QuerySemanticRegions", "regionspanel", facade="QUERY.SEMANTIC_REGIONS"),
          B("Validation", "FoamCAD_QueryValidation", "queryvalid", facade="QUERY.VALIDATION"),
          B("Publication Status", "FoamCAD_QueryPublicationStatus", "publishpanel", facade="QUERY.PUBLICATION_STATUS"),
          foamcad=True),
        # DR-1/2/3/5: drawing sheets on stock TechDraw objects. PLAN-021 A5-31: one entry here (it repeated ten
        # Drawing-tab buttons); Make Drawing brings the Drawing tab forward, where the rest of the tools are.
        G("Drawing",
          B("Make Drawing", "FoamCAD_DrawingMake", "drawmake", facade="DRAWING.MAKE", large=True)),
        # The native Mesh_* tessellation inspectors are gone: they stay disabled
        # without a Mesh object and FoamCAD is not a mesher (STALE-TOOLS row 29).
    )),
    # DR-1 (P6.5): Drawing is its own tab. Hidden in the compact preset until a sheet exists or it is pinned; it
    # comes forward after Make Drawing / New Drawing Sheet. The Measure tab keeps its Drawing group
    # for when this tab is hidden; it hides itself while this tab shows (BUG-1094, layout_context.auto_hidden_groups).
    RibbonTab("Drawing", "FoamCADModel", (
        G("Sheet",
          B("New Drawing Sheet", "FoamCAD_DrawingNewSheet", "drawsheet", facade="DRAWING.NEW_SHEET", large=True),
          B("Make Drawing", "FoamCAD_DrawingMake", "drawmake", facade="DRAWING.MAKE", large=True),
          B("Rename Sheet", "FoamCAD_DrawingRename", "drawrename", facade="DRAWING.SHEET.RENAME"),
          B("Title Block...", "FoamCAD_DrawingTitleBlock", "properties", facade="DRAWING.TITLEBLOCK.SET"),
          B("Refresh Drawing", "FoamCAD_DrawingRefresh", "drawrefresh", facade="DRAWING.REFRESH"),
          B("Delete Drawing Objects", "FoamCAD_DrawingDelete", "drawdelete", facade="DRAWING.DELETE")),
        G("Views",
          B("Base View", "FoamCAD_DrawingBaseView", "drawview", facade="DRAWING.VIEW.BASE", large=True),
          B("Projected View", "FoamCAD_DrawingProjectedView", "drawprojected", facade="DRAWING.VIEW.PROJECTED"),
          B("Section View", "FoamCAD_DrawingSection", "drawsection", facade="DRAWING.VIEW.SECTION"),
          B("Detail View", "FoamCAD_DrawingDetail", "drawdetail", facade="DRAWING.VIEW.DETAIL"),
          B("Broken View", "FoamCAD_DrawingBroken", "drawbroken", facade="DRAWING.VIEW.BROKEN"),
          B("Auxiliary View", "FoamCAD_DrawingAuxiliary", "drawauxiliary", facade="DRAWING.VIEW.AUXILIARY"),
          B("Crop View", "FoamCAD_DrawingCrop", "drawcrop", facade="DRAWING.VIEW.CROP")),
        G("Dimension",
          B("Drawing Dimension", "FoamCAD_DrawingDimension", "drawdimension", facade="DRAWING.DIMENSION", large=True),
          B("Auto Dimension", "FoamCAD_DrawingAutoDimension", "drawauto", facade="DRAWING.DIMENSION.AUTO"),
          B("Hole/Chamfer Callout", "FoamCAD_DrawingCallout", "drawcallout", facade="DRAWING.DIMENSION.CALLOUT"),
          B("Baseline / Chain / Ordinate", "FoamCAD_DrawingSeries", "drawseries", facade="DRAWING.DIMENSION.SERIES"),
          B("Import Model Dimensions", "FoamCAD_DrawingImportDimensions", "drawimport",
            facade="DRAWING.DIMENSION.IMPORT"),
          B("Resolve Dimension", "FoamCAD_DrawingResolve", "drawresolve", facade="DRAWING.DIMENSION.RESOLVE")),
        G("Annotate",
          B("Note", "FoamCAD_DrawingNote", "drawnote", facade="DRAWING.ANNOTATE", large=True),
          B("Surface Finish", "FoamCAD_DrawingSurfaceFinish", "drawfinish", facade="DRAWING.ANNOTATE"),
          B("Weld Symbol", "FoamCAD_DrawingWeld", "drawweld", facade="DRAWING.ANNOTATE"),
          B("Centre Mark", "FoamCAD_DrawingCentreMark", "drawcentremark", facade="DRAWING.ANNOTATE"),
          B("Centre Line", "FoamCAD_DrawingCentreLine", "drawcentreline", facade="DRAWING.ANNOTATE"),
          B("Cosmetic Thread", "FoamCAD_DrawingCosmeticThread", "drawthread", facade="DRAWING.ANNOTATE"),
          B("GD&T Frame", "FoamCAD_DrawingGdt", "drawgdt", facade="DRAWING.ANNOTATE"),
          B("Datum Feature", "FoamCAD_DrawingDatum", "drawdatum", facade="DRAWING.ANNOTATE"),
          B("Hatch", "FoamCAD_DrawingHatch", "drawhatch", facade="DRAWING.HATCH")),
        G("Tables",
          B("Revision Table", "FoamCAD_DrawingRevision", "drawrevision", facade="DRAWING.ANNOTATE"),
          B("Bill of Materials", "FoamCAD_DrawingBom", "drawbom", facade="DRAWING.BOM"),
          B("Balloon", "FoamCAD_DrawingBalloon", "drawballoon", facade="DRAWING.BALLOON")),
        G("Output",
          B("Export PDF", "FoamCAD_DrawingExportPdf", "drawpdf", facade="DRAWING.EXPORT.PDF", large=True),
          B("Print to Scale", "FoamCAD_DrawingPrint", "drawprint", facade="DRAWING.PRINT"),
          B("Export SVG", "FoamCAD_DrawingExportSvg", "drawsvg", facade="DRAWING.EXPORT.SVG"),
          B("Export DXF", "FoamCAD_DrawingExportDxf", "drawdxf", facade="DRAWING.EXPORT.DXF"),
          B("Export DWG", "FoamCAD_DrawingExportDwg", "drawdwg", facade="DRAWING.EXPORT.DWG")),
    )),
    # DR-6 (C1): 2D drafting on the stock Draft workbench. Interactive tools are Draft's own commands (native
    # buttons; DRAFT.* facade ops are their typed equivalents); the Sketch Bridge converters are FoamCAD commands
    # on DRAFT.SKETCH.BRIDGE. Contextual like Drawing: hidden in the compact preset until pinned, brought forward
    # after a conversion.
    RibbonTab("Drafting", "FoamCADModel", (
        G("Draw",
          B("Line", "Draft_Line", "dfline", status="native", facade="DRAFT.DRAW", large=True),
          B("Polyline", "Draft_Wire", "dfwire", status="native", facade="DRAFT.DRAW"),
          B("Rectangle", "Draft_Rectangle", "dfrect", status="native", facade="DRAFT.DRAW"),
          B("Circle", "Draft_Circle", "dfcircle", status="native", facade="DRAFT.DRAW"),
          B("Arc", "Draft_Arc", "dfarc", status="native", facade="DRAFT.DRAW", menu=(
              B("Arc by 3 Points", "Draft_Arc_3Points", "dfarc3", status="native", facade="DRAFT.DRAW"),)),
          B("Polygon", "Draft_Polygon", "dfpolygon", status="native", facade="DRAFT.DRAW"),
          B("Ellipse", "Draft_Ellipse", "dfellipse", status="native", facade="DRAFT.DRAW"),
          B("B-spline", "Draft_BSpline", "dfbspline", status="native", facade="DRAFT.DRAW", menu=(
              B("Bezier Curve", "Draft_BezCurve", "dfbezier", status="native", facade="DRAFT.DRAW"),)),  # BUG-991
          B("Point", "Draft_Point", "dfpoint", status="native", facade="DRAFT.DRAW")),
        G("Modify",
          B("Move", "Draft_Move", "dfmove", status="native", large=True),
          B("Rotate", "Draft_Rotate", "dfrotate", status="native"),
          B("Scale", "Draft_Scale", "dfscale", status="native"),
          B("Offset", "Draft_Offset", "dfoffset", status="native"),
          B("Trim / Extend", "Draft_Trimex", "dftrimex", status="native"),
          B("Mirror", "Draft_Mirror", "dfmirror", status="native"),
          B("Stretch", "Draft_Stretch", "dfstretch", status="native"),
          B("Fillet", "Draft_Fillet", "dffillet", status="native", facade="DRAFT.MODIFY"),
          B("Join", "Draft_Join", "dfjoin", status="native", menu=(
              B("Split", "Draft_Split", "dfsplit", status="native"),)),  # BUG-991
          B("Clone", "Draft_Clone", "dfclone", status="native", facade="DRAFT.MODIFY"),
          B("Array", "Draft_OrthoArray", "dfarray", status="native", facade="DRAFT.MODIFY", menu=(
              B("Polar Array", "Draft_PolarArray", "dfpolararray", status="native"),
              B("Path Array", "Draft_PathArray", "dfpatharray", status="native"),  # BUG-991
              B("Point Array", "Draft_PointArray", "dfpointarray", status="native"),)),
          B("Upgrade", "Draft_Upgrade", "dfupgrade", status="native"),
          B("Downgrade", "Draft_Downgrade", "dfdowngrade", status="native", facade="DRAFT.MODIFY"),
          B("Edit Points", "Draft_Edit", "dfedit", status="native", facade="DRAFT.EDIT")),
        G("Annotate",
          B("Dimension", "Draft_Dimension", "dfdim", status="native", large=True),
          B("Text", "Draft_Text", "dftext", status="native", menu=(
              B("Label", "Draft_Label", "dflabel", status="native"),  # BUG-991
              B("Shape from Text", "Draft_ShapeString", "dfshapestring", status="native"),)),
          B("Hatch", "Draft_Hatch", "dfhatch", status="native"),
          # M7 OD-5 (D-B080-5): FoamCAD's style panel; Draft's editor (rename, delete) stays under its arrow
          B("Annotation Style", "FoamCAD_AnnotationStyle", "dfstyleapply", facade="DRAFT.ANNOTATION_STYLE", menu=(
              B("Annotation Style Editor", "Draft_AnnotationStyleEditor", "dfstyle", status="native"),))),
        G("Layers",
          B("New Layer", "Draft_Layer", "dflayer", status="native", large=True),
          B("Layer Manager", "Draft_LayerManager", "dflayermgr", status="native"),
          B("Add to Layer", "Draft_AddToLayer", "dftolayer", status="native"),
          B("Construction Mode", "Draft_ToggleConstructionMode", "dfconstruct", status="native")),
        G("Snap",
          B("Snap Lock", "Draft_Snap_Lock", "dfsnaplock", status="native", large=True, menu=(
              B("Angle Snap", "Draft_Snap_Angle", "dfsnapangle", status="native"),
              B("Extension Snap", "Draft_Snap_Extension", "dfsnapext", status="native"),
              B("Parallel Snap", "Draft_Snap_Parallel", "dfsnappar", status="native"),
              B("Special Snap", "Draft_Snap_Special", "dfsnapspecial", status="native"),
              B("Dimension Snap", "Draft_Snap_Dimensions", "dfsnapdim", status="native"),
              B("Working Plane Snap", "Draft_Snap_WorkingPlane", "dfsnapwp", status="native"),)),
          B("Endpoint", "Draft_Snap_Endpoint", "dfsnapend", status="native"),
          B("Midpoint", "Draft_Snap_Midpoint", "dfsnapmid", status="native"),
          B("Center", "Draft_Snap_Center", "dfsnapcenter", status="native"),
          B("Intersection", "Draft_Snap_Intersection", "dfsnapint", status="native"),
          B("Perpendicular", "Draft_Snap_Perpendicular", "dfsnapperp", status="native"),
          B("Nearest", "Draft_Snap_Near", "dfsnapnear", status="native"),
          B("Ortho", "Draft_Snap_Ortho", "dfsnaportho", status="native"),
          B("Grid Snap", "Draft_Snap_Grid", "dfsnapgrid", status="native"),
          B("Show Grid", "Draft_ToggleGrid", "grid", status="native"),
          B("Working Plane", "Draft_SelectPlane", "dfplane", status="native")),
        G("Sketch Bridge",
          B("Draft to Sketch", "FoamCAD_DraftToSketch", "dftosketch", facade="DRAFT.SKETCH.BRIDGE", large=True),
          B("Sketch to Draft", "FoamCAD_SketchToDraft", "dffromsketch", facade="DRAFT.SKETCH.BRIDGE", large=True)),
    )),
    # DR-7 (C2): building modelling on the stock BIM/Arch commands (native buttons: FoamCAD registers them when
    # the tab is first opened, `bim_adapter`), plus the FoamCAD IFC commands (import, auto-classify, export).
    RibbonTab("BIM", "FoamCADModel", (
        # BUG-1001 / PLAN-021 A5-32: one button per element, the facade operation (one undo step, journaled, an
        # MCP tool each). The stock Arch/BIM twins left the ribbon; stock buttons remain only where FoamCAD has
        # no operation (Levels & Views, Axis, Axis System, the IFC property tools).
        G("Building",
          B("Level", "FoamCAD_BimLevel", "bimlevel", facade="CAD.BIM.LEVEL", large=True),
          B("Project", "FoamCAD_BimProject", "bimproject", facade="CAD.BIM.HIERARCHY"),
          B("Site", "FoamCAD_BimSite", "bimsite", facade="CAD.BIM.HIERARCHY"),
          B("Building", "FoamCAD_BimBuilding", "bimbuilding", facade="CAD.BIM.HIERARCHY"),
          B("Levels & Views", "BIM_Views", "bimviews", status="native")),
        G("Grids",
          B("Axis", "Arch_Axis", "bimaxis", status="native"),
          B("Axis System", "Arch_AxisSystem", "bimaxissystem", status="native"),
          B("Grid", "FoamCAD_BimGrid", "bimgrid", facade="CAD.BIM.GRID")),
        G("Elements",
          B("Wall", "FoamCAD_BimWall", "bimwall", facade="CAD.BIM.WALL", large=True),
          B("Column", "FoamCAD_BimColumn", "bimcolumn", facade="CAD.BIM.STRUCTURE"),
          B("Beam", "FoamCAD_BimBeam", "bimbeam", facade="CAD.BIM.STRUCTURE"),
          B("Slab", "FoamCAD_BimSlab", "bimslab", facade="CAD.BIM.STRUCTURE"),
          B("Roof", "FoamCAD_BimRoof", "bimroof", facade="CAD.BIM.ROOF"),
          B("Stairs", "FoamCAD_BimStairs", "bimstairs", facade="CAD.BIM.STAIRS"),
          B("Window", "FoamCAD_BimWindow", "bimwindow", facade="CAD.BIM.OPENING"),
          B("Door", "FoamCAD_BimDoor", "bimdoor", facade="CAD.BIM.OPENING")),
        G("Spaces",
          B("Space", "FoamCAD_BimSpace", "bimspace", facade="CAD.BIM.SPACE", large=True),
          B("Section Plane", "FoamCAD_BimSectionPlane", "bimsection", facade="CAD.BIM.SECTION_PLANE")),
        G("IFC",
          B("IFC Import...", "FoamCAD_ImportIfc", "ifcimport", facade="PUB.IFC_IMPORT", large=True),
          B("IFC Export...", "FoamCAD_PublishIfc", "ifcexport", facade="PUB.IFC_EXPORT", large=True),
          B("Auto-Classify", "FoamCAD_IfcClassify", "ifcclassify", facade="PUB.IFC_CLASSIFY"),
          B("Classification", "BIM_Classification", "bimclassification", status="native"),
          B("IFC Properties", "BIM_IfcProperties", "bimifcproperties", status="native"),
          B("IFC Elements", "BIM_IfcElements", "bimifcelements", status="native")),
    )),
    RibbonTab("Repair", "FoamCADPrepare", (
        # CF-2: Check / Fix / Advanced.  Check opens the findings dock (a Fix on each fixable finding,
        # Fix all, the "ready for export" scorecard); Fix All is PREP.FIX on the selection; Advanced
        # lists the ten single-purpose tools this tab used to show side by side.  "Small Edges" stays
        # gone (it never had an edge path); UX-0.6: Small Faces lives here only, once.
        G("Check", B("Check", "FoamCAD_RepairCheck", "checkgeo", facade="PREP.ANALYZE", large=True), B("Free Edges", "ui:analysis-free-edges", "freeedges"), B("Import Report", "ui:import-report", "report")),
        G("Fix", B("Fix All", "FoamCAD_RepairFixAll", "fixall", facade="PREP.FIX", large=True)),
        # BUG-2851: Advanced only opens its menu; each entry names its own op
        G("Advanced", B("Advanced", "FoamCAD_RepairAdvanced", "repairadv", large=True, menu=(
              B("Stitch", "FoamCAD_PrepSew", "stitch", facade="PREP.SEW"),
              B("Heal", "FoamCAD_PrepHeal", "heal", facade="PREP.HEAL"),
              B("Missing Faces", "FoamCAD_SurfaceFill", "missingfaces", facade="CAD.SURFACE.FILL"),
              B("Small Faces", "FoamCAD_PrepRemoveSmall", "smallfaces", facade="PREP.REMOVE_SMALL"),
              B("Fix Orientation", "FoamCAD_OrientFix", "orientfix", facade="PREP.ORIENT_FIX"),
              B("Duplicates", "FoamCAD_PrepRemoveDuplicates", "duplicates", facade="PREP.REMOVE_DUPLICATES"),
              B("Extra Edges", "FoamCAD_PrepRemoveExtraEdges", "extraedges", facade="PREP.REMOVE_EXTRA_EDGES"),
              B("Inexact Edges", "FoamCAD_PrepFixInexactEdges", "inexact", facade="PREP.FIX_INEXACT_EDGES"),
              B("Simplify", "FoamCAD_PrepSimplify", "simplify", facade="PREP.SIMPLIFY"),
              B("Merge Faces", "FoamCAD_PrepMergeFaces", "mergefaces", facade="PREP.MERGE_FACES"),
              B("Mesh to Solid", "FoamCAD_MeshToSolid", "meshsolid", facade="PREP.MESH_TO_SOLID"),
              B("Fill All Holes", "FoamCAD_PrepFillHoles", "removeholes", facade="PREP.FILL_HOLES"),
              B("Fix Topology", "FoamCAD_PrepFixTopology", "meshevaluate", facade="PREP.FIX_TOPOLOGY")))),
    )),
    RibbonTab("Prepare", "FoamCADPrepare", (
        G("Domain", B("Volume Extract", "FoamCAD_VolumeExtract", "volext", facade="CFD.EXTRACT_INTERNAL", large=True), B("Enclosure", "FoamCAD_EnclosureBox", "enclosure", "exact-entry", "CFD.ENCLOSURE.BOX", True, menu=(
              # PLAN-034 item 17: the box is named in the menu too; the same tool as the button (Shape = Box)
              B("Box (Rectangular) Enclosure", "FoamCAD_EnclosureBox", "enclosure", "exact-entry", "CFD.ENCLOSURE.BOX"),
              B("Cylindrical Enclosure", "FoamCAD_EnclosureCylinder", "cylinder", facade="CFD.ENCLOSURE.CYLINDER"),
              B("Spherical Enclosure", "FoamCAD_EnclosureSphere", "enclsphere", facade="CFD.ENCLOSURE.SPHERE"),
              B("Custom Enclosure", "FoamCAD_EnclosureCustom", "enclcustom", facade="CFD.ENCLOSURE.CUSTOM"))), B("Detect Openings", "FoamCAD_DetectOpenings", "detectopenings", facade="CFD.DETECT_OPENINGS"), B("Cap Openings", "FoamCAD_PrepCapOpening", "cap", facade="PREP.CAP_OPENING", large=True), B("Subtract Obstacle", "FoamCAD_SubtractObstacle", "subtract", facade="CFD.SUBTRACT_OBSTACLE", large=True)),
        G("CFD Regions", B("Rotating Region", "FoamCAD_RotatingRegion", "rotating", "exact-entry", "CFD.ROTATING_REGION"), B("Porous Region", "FoamCAD_PorousRegion", "porous", "exact-entry", "CFD.POROUS_REGION"), B("Refinement Volume", "FoamCAD_RefinementVolume", "refinement", facade="CFD.REFINEMENT_VOLUME"), B("CHT Contact", "FoamCAD_ChtSplit", "chtsplit", facade="CFD.CHT_SPLIT", menu=(B("Interface Report...", "FoamCAD_InterfaceReport", "report", facade="CFD.INTERFACE_REPORT"),)), B("Share Topology", "FoamCAD_ShareTopology", "sharetopo", facade="PREP.SHARE_TOPOLOGY"), B("Baffle/Membrane", "FoamCAD_BaffleDefine", "baffle", facade="CFD.BAFFLE_DEFINE"), B("Overset Volume", "FoamCAD_OversetRegion", "overset", "exact-entry", "CFD.OVERSET_REGION"), foamcad=True),
        G("Domain Cuts", B("Symmetry Cut", "FoamCAD_SymmetryCut", "mirror", facade="CFD.SYMMETRY_CUT"), B("Periodic Sector", "FoamCAD_PeriodicSector", "revolve", facade="CFD.PERIODIC_SECTOR"), B("Midsurface", "FoamCAD_Midsurface", "splitface", facade="CFD.MIDSURFACE"), foamcad=True),
        G("Solver Prep", B("Cap All Openings", "FoamCAD_CapAllOpenings", "capall", facade="CFD.CAP_ALL_OPENINGS", large=True), B("Fan Surface", "FoamCAD_FanSurface", "fansurface", facade="CFD.FAN_SURFACE"), B("Porous Jump", "FoamCAD_PorousJump", "porousjump", facade="CFD.POROUS_JUMP"), B("Select Touching Faces", "FoamCAD_SelectAdjacent", "seltouch", facade="SEM.SELECT_ADJACENT"), B("Size Hint", "FoamCAD_SizeHint", "sizehint", facade="CFD.SIZE_HINT"), B("Proximity Hints", "FoamCAD_ProximityHints", "proximity", facade="CFD.PROXIMITY_HINTS"), foamcad=True),
        G("Auto-Prep", B("Auto-Prep", "FoamCAD_PrepAuto", "autoprep", facade="PREP.AUTO", large=True), B("Protect Faces", "FoamCAD_PrepProtect", "protectfaces", facade="PREP.PROTECT"), B("Wrap Envelope", "FoamCAD_PrepWrap", "wrapenv", facade="PREP.WRAP.ENVELOPE")),
        # CF-3: one Defeature tool (rounds, holes, chamfers, steps, bosses, protrusions, emboss, aspect,
        # area; convex/concave) with a live "faces removed" count.  The old per-feature buttons
        # stay as its explicit-selection variants.  UX-0.6: Small Features is gone from here (it and
        # Repair > Small Faces dispatched the same PREP.REMOVE_SMALL; Repair keeps the one entry
        # and the tool's area rule covers the same job).
        G("Defeature", B("Defeature", "FoamCAD_DefeatureRule", "defeatrules", facade="PREP.DEFEATURE.RULE", large=True, menu=(
              B("Remove Selected Rounds", "FoamCAD_PrepDefeatureFillet", "removerounds", facade="PREP.DEFEATURE.FILLET"),
              B("Remove Selected Holes", "FoamCAD_PrepDefeatureHole", "removeholes", facade="PREP.DEFEATURE.HOLE"),
              B("Remove Selected Faces", "FoamCAD_Fill", "removefaces", facade="DIRECT.FILL.FACE_SET"))), B("Imprint", "FoamCAD_DirectImprint", "project", facade="DIRECT.IMPRINT")),
    )),
    RibbonTab("Regions", "FoamCADNamedRegions", (
        G("Name", B("Name Surface", "FoamCAD_NameSurface", "namesurf", "exact-entry", "SEM.SURFACE.CREATE", True), B("Name Volume", "FoamCAD_NameVolume", "namevol", "exact-entry", "SEM.VOLUME.CREATE", True), B("Save Selection", "FoamCAD_SaveSelection", "namegroup", facade="SEM.SELECTION.SAVE", large=True)),
        G("Boundaries & Zones", B("Interface Pair", "FoamCAD_CreateInterface", "interface", facade="SEM.INTERFACE.CREATE"), B("Periodic Pair", "FoamCAD_CreatePeriodicInterface", "periodic", facade="SEM.INTERFACE.CREATE"), B("Boundary Group", "FoamCAD_BoundaryGroup", "boundarygrp", facade="SEM.BOUNDARY_GROUP.CREATE"), B("Cell-Zone Intent", "FoamCAD_CellZoneIntent", "cellzone", facade="SEM.CELL_ZONE_INTENT.CREATE"), B("Face-Zone Intent", "FoamCAD_FaceZoneIntent", "facezone", facade="SEM.FACE_ZONE_INTENT.CREATE")),
        G("Automate", B("Suggest Names", "FoamCAD_SuggestNames", "suggest", facade="SEM.SUGGEST_NAMES", large=True), B("Selection Rules", "FoamCAD_DirectSelectByRule", "selrules", facade="DIRECT.SELECT.RULE", menu=(
              B("Evaluate Rule", "FoamCAD_EvaluateRule", "evalrule", facade="SEM.RULE.EVALUATE"),)), B("Bulk Rename", "FoamCAD_BulkRename", "bulkrename", facade="SEM.BULK_RENAME"), B("Suggest Groups", "FoamCAD_AutoGroup", "autogroup", facade="SEM.AUTO_GROUP"), B("Split Region", "FoamCAD_SplitRegion", "splitregion", facade="SEM.SURFACE.SPLIT"), B("Merge Regions", "FoamCAD_MergeRegions", "mergeregions", facade="SEM.SURFACE.MERGE"), B("Rename Export", "FoamCAD_RenameExport", "renameexport", facade="SEM.RENAME.EXPORT")),
        G("Check", B("Detect Overlap", "FoamCAD_DetectOverlap", "overlap", facade="SEM.DETECT_OVERLAP"), B("Find Unassigned", "FoamCAD_FindUnassigned", "findunassigned", facade="SEM.FIND_UNASSIGNED"), B("Validate Names", "FoamCAD_ValidateNames", "validate", facade="SEM.VALIDATE"), B("Review List", "FoamCAD_ReviewQueue", "reviewq", facade="SEM.REVIEW.LIST"), B("Remap Names", "FoamCAD_RemapNames", "remap", facade="SEM.REMAP"), B("Check References", "FoamCAD_CheckReferences", "refcheck", facade="SEMANTIC.REFERENCES.CHECK"),B("Regions Panel", "FoamCAD_NamedRegionsPanel", "regionspanel"),
          # FoamMesh hand-off F14/F24 (2026-12-06): the pairs and CFD data panels open beside the regions panel
          B("Pairs Panel", "FoamCAD_PairsPanel", "pairspanel"), B("CFD Data", "FoamCAD_CfdDataPanel", "cfddata")),
    )),
    RibbonTab("Parameters", "FoamCADParameters", (
        G("Define & Bind", B("Register Parameter", "FoamCAD_ParamRegister", "registerparam", facade="PARAM.REGISTER", large=True, menu=(
              B("Register Several", "FoamCAD_ParamRegisterBatch", "registerbatch", facade="PARAM.REGISTER.BATCH"), B("Rename", "FoamCAD_ParamRename", "renameexport", facade="PARAM.RENAME"),
              B("Edit Definition", "FoamCAD_ParamReplace", "properties", facade="PARAM.REPLACE"), B("Unregister", "FoamCAD_ParamUnregister", "delete", facade="PARAM.UNREGISTER"))), B("Bind Property", "FoamCAD_ParamBindProperty", "bindprop", facade="PARAM.BIND.PROPERTY"), B("Bind Constraint", "FoamCAD_ParamBindSketch", "bindsketch", facade="PARAM.BIND.SKETCH"), B("Bind Alias", "FoamCAD_ParamBindSpreadsheet", "bindalias", facade="PARAM.BIND.SPREADSHEET"), B("Bind Direct Edit", "FoamCAD_ParamBindDirectEdit", "binddirect", facade="PARAM.BIND.DIRECT_EDIT"), B("Set Value", "FoamCAD_ParamSet", "setparam", facade="PARAM.SET")),
        G("Variants & Studies", B("Generate Variant", "FoamCAD_ParamRegenerate", "variant", facade="PARAM.REGENERATE", large=True), B("Compare Variants", "FoamCAD_ParamCompare", "comparerev", facade="PARAM.COMPARE", large=True), B("Run Study", "FoamCAD_ParamStudyRun", "studyrun", facade="PARAM.STUDY.RUN", large=True), B("Study Contract", "FoamCAD_ParamStudyContract", "studycontract", facade="PARAM.STUDY_CONTRACT"), B("Parameters Panel", "FoamCAD_ParametersPanel", "paramspanel")),
        G("Configurations", B("Activate", "FoamCAD_ParamConfigActivate", "configactivate", facade="PARAM.CONFIG.ACTIVATE", large=True), B("Add", "FoamCAD_ParamConfigAdd", "configadd", facade="PARAM.CONFIG.ADD"), B("Edit", "FoamCAD_ParamConfigEdit", "configedit", facade="PARAM.CONFIG.UPDATE"), B("Delete", "FoamCAD_ParamConfigDelete", "configdelete", facade="PARAM.CONFIG.DELETE"), B("From Table", "FoamCAD_ParamConfigFromTable", "import", facade="PARAM.CONFIG.FROM_TABLE")),
        G("Master Layout",
          B("Use Master...", "FoamCAD_LayoutConsume", "layoutconsume", facade="CAD.LAYOUT.CONSUME", large=True),
          B("Publish...", "FoamCAD_LayoutPublish", "layoutpublish", facade="CAD.LAYOUT.PUBLISH", menu=(
              B("Unpublish", "FoamCAD_LayoutUnpublish", "layoutunpublish", facade="CAD.LAYOUT.UNPUBLISH"),)),
          B("Update", "FoamCAD_LayoutUpdate", "layoutupdate", facade="CAD.LAYOUT.UPDATE", menu=(
              B("Update Mode...", "FoamCAD_LayoutMode", "layoutmode", facade="CAD.LAYOUT.UPDATE_MODE"),)),
          B("Where Used", "FoamCAD_LayoutWhereUsed", "layoutpanel", facade="CAD.LAYOUT.WHERE_USED"),
          B("Repair...", "FoamCAD_LayoutRepair", "layoutrepair", facade="CAD.LAYOUT.REPAIR")),
        # R4 F1: PARAM.BIND.SPREADSHEET binds an alias to a parameter, and
        # nothing in the shell created a spreadsheet or set an alias -- the same
        # defect R3 found with sketch constraints, in a different family. The
        # binding shipped; the thing to bind did not.
        G("Spreadsheet",
          B("New Sheet", "Spreadsheet_CreateSheet", "sheetnew", status="native", facade="CAD.SPREADSHEET.CREATE"),
          B("Set Alias", "Spreadsheet_SetAlias", "sheetalias", status="native", facade="CAD.SPREADSHEET.ALIAS"),
          B("Import CSV", "Spreadsheet_Import", "sheetimport", status="native", facade="CAD.SPREADSHEET.IMPORT"),
          B("Export CSV", "Spreadsheet_Export", "sheetexport", status="native", facade="CAD.SPREADSHEET.EXPORT")),
    )),
    RibbonTab("Publish", "FoamCADValidatePublish", (
        G("Validate", B("Validate Package", "FoamCAD_ValidatePackage", "validate", facade="PUB.VALIDATE_PACKAGE", large=True)),
        G("Package", B("Revision Summary", "FoamCAD_QueryRevisionComparison", "revsum", facade="QUERY.REVISION_COMPARISON", large=True), B("Exact Geometry", "FoamCAD_GenerateExact", "genexact", facade="PUB.GENERATE_EXACT"), B("Tessellation", "FoamCAD_GenerateTessellation", "gentess", facade="PUB.GENERATE_TESSELLATION"), B("Manifest", "FoamCAD_GenerateManifest", "genmanifest", facade="PUB.GENERATE_MANIFEST")),
        # BUG-359: the button validates and opens the Publish dock on its directory
        # and Publish controls (the dock's Publish writes the package).
        G("Publish", B("Validate & Export Package...", "FoamCAD_PublishPackage", "publish", facade="PUB.PUBLISH_PACKAGE", large=True), B("Publish to FoamMesh", "FoamCAD_PublishToFoamMesh", "foammesh", facade="PUB.FOAMMESH_SECTION", large=True), B("CFD Geometry...", "FoamCAD_PublishCfdGeometry", "export", facade="PUB.CFD_GEOMETRY"), B("Export for Solver...", "FoamCAD_ExportForSolver", "solverexport", facade="PUB.EXPORT_FOR_SOLVER"), B("IFC Export...", "FoamCAD_PublishIfc", "ifcexport", facade="PUB.IFC_EXPORT"), B("Publish Panel", "FoamCAD_PublishPanel", "publishpanel")),
    )),
    # PLAN-034 R4b (D8): FoamCAD's own material library. Appearance is the Display tab's command and icon.
    RibbonTab("Material", "FoamCADModel", (
        G("Library", B("Material Library", "FoamCAD_MaterialLibrary", "matlibrary", facade="CAD.MATERIAL.LIST", large=True)),
        G("Assign", B("Assign Material", "FoamCAD_MaterialAssign", "matassign", facade="CAD.MATERIAL.SET", large=True)),
        G("Appearance", B("Appearance", "FoamCAD_Appearance", "appearance", facade="CAD.APPEARANCE.SET")),
        G("Fluid", B("Domain Fluid", "FoamCAD_MaterialFluid", "matfluid", facade="CAD.MATERIAL.FLUID.SET", large=True)),
        G("User materials", B("User Material", "FoamCAD_MaterialUser", "matuser", facade="CAD.MATERIAL.USER.SET")),
    )),
    RibbonTab("Advanced", "FoamCADModel", (
        G("FoamCAD Workbenches", B("Part Design", "wb:PartDesignWorkbench", "wbpartdesign", status="native"), B("Sketcher", "wb:SketcherWorkbench", "wbsketcher", status="native"), B("Surface", "wb:SurfaceWorkbench", "wbsurface", status="native"), B("Draft", "wb:DraftWorkbench", "wbdraft", status="native"), B("Spreadsheet", "wb:SpreadsheetWorkbench", "wbspreadsheet", status="native"), B("Part", "wb:PartWorkbench", "wbpart", status="native")),
        G("Developer",
          B("Python Console", "ui:python-console", "python"),
          B("Job Status", "FoamCAD_QueryJobStatus", "journal", facade="QUERY.JOB_STATUS"),
          B("Run Macro", "Std_DlgMacroExecute", "macro", status="native", menu=(
              B("Execute Directly", "Std_DlgMacroExecuteDirect", "macrodirect", status="native"),)),
          B("Record Macro", "Std_DlgMacroRecord", "macrorec", status="native"),
          B("Record Operations", "FoamCAD_MacroRecord", "facaderec"),
          B("Play Operations", "FoamCAD_MacroPlay", "facadeplay"),
          B("Scene Inspector", "Std_SceneInspector", "sceneinspect", status="native"),
          B("Dependency Graph", "FoamCAD_DependencyGraph", "depgraph", status="native"),
          B("Parameter Editor", "Std_DlgParameter", "dlgparam", status="native")),
        G("Governance",
          B("Capability Registry", "FoamCAD_QueryCapabilities", "capability", facade="QUERY.CAPABILITIES"),
          B("Start Agent Session", "FoamCAD_StartAgentSession", "agent"),
          B("UI Mode", "ui:mode-switch", "modeswitch"),
          B("Customize", "Std_DlgCustomize", "customize", status="native"),
          B("What's This", "Std_WhatsThis", "whatsthis", status="native")),
    )),
)


#: BUG-991: Drafting buttons that act on a selection, and the object kinds each accepts. ``wire`` is a Draft
#: line, wire, polyline, B-spline or Bezier; ``shape`` is anything with geometry (including those). Buttons not
#: listed (the draw tools, snaps, layers, annotate) need no selection and stay enabled.
DRAFT_SELECTION_NEEDS: dict[str, tuple[str, ...]] = {  # i18n-ok: kind codes; ribbon.py words them (BUG-2459)
    "Draft_Split": ("wire",),
    "Draft_Join": ("wire",),
    "Draft_Upgrade": ("shape",),
    "Draft_Downgrade": ("shape",),
    "Draft_PathArray": ("shape",),
    "Draft_PointArray": ("shape",),
    "Draft_AddToLayer": ("shape",),
    "Draft_Stretch": ("wire", "sketch"),
}
_WIRE_PROXIES = ("Wire", "Line", "BSpline", "BezCurve", "Rectangle", "Polygon")


def draft_object_kinds(proxy_type: str, type_id: str, has_shape: bool) -> frozenset[str]:
    """The kinds of one selected object, from its Draft proxy type, TypeId and whether it has geometry."""
    kinds = set()
    if proxy_type in _WIRE_PROXIES:
        kinds.add("wire")
    if type_id.startswith("Sketcher::Sketch"):
        kinds.add("sketch")
    if "Dimension" in proxy_type:
        kinds.add("dimension")
    if has_shape:
        kinds.add("shape")
    return frozenset(kinds)


def draft_selection_problem(action: str, selected_kinds):
    """None when ``action`` may run on the selection (a list of ``draft_object_kinds`` sets), else
    ``("empty" | "mismatch", needs)``. Pure data: ribbon.py words it, translated (BUG-2459)."""
    needs = DRAFT_SELECTION_NEEDS.get(action)
    if needs is None:
        return None
    if not selected_kinds:
        return "empty", needs
    if not any(kinds & set(needs) for kinds in selected_kinds):
        return "mismatch", needs
    return None


def draft_selection_reason(action: str, selected_kinds) -> str:
    """"" when ``action`` may run on the selection, else why not, in English (logs, checks)."""
    problem = draft_selection_problem(action, selected_kinds)
    if problem is None:
        return ""
    case, needs = problem
    wanted = " or ".join(needs)  # i18n-ok: English; ribbon.py shows tr()
    if case == "empty":
        return "select a {wanted} first".format(wanted=wanted)  # i18n-ok: English; ribbon.py shows tr()
    return "the selection has no {wanted}; select a {wanted}".format(wanted=wanted)  # i18n-ok: as above


TAB_ORDER = tuple(tab.label for tab in RIBBON_SPEC)
TAB_BY_LABEL = {tab.label: tab for tab in RIBBON_SPEC}
WORKBENCH_TO_TAB = {
    "AssemblyWorkbench": "Assembly",
    "FoamCADModel": "Design",
    "FoamCADDirectEdit": "Design",
    "FoamCADPrepare": "Prepare",
    "FoamCADNamedRegions": "Regions",
    "FoamCADParameters": "Parameters",
    "FoamCADValidatePublish": "Publish",
}

#: The tool a search word means first, even when another button's label contains the word
#: ("extrude" is Pull; the Sketch tab's "Extrude Region" must not outrank it). `command_search` only.
SEARCH_PRIMARY: dict[str, str] = {
    "filet": "FoamCAD_Fillet",  # one letter off "files" too (PLAN-032: Recent Files)
    "extrude": "FoamCAD_Pull",
    # PLAN-027 B (CS): the part-level tool first; the assembly one needs an assembly (BUG-3627, BUG-3635)
    "interference": "FoamCAD_Interference",
    "export": "FoamCAD_Export",
    "step": "FoamCAD_Export",
    "sketch": "FoamCAD_CreateSketch",  # BUG-3675: Return ran Pull Sketch Region
    "project": "FoamCAD_CurveProject",  # BUG-3735: opened New Project
    "boundary": "FoamCAD_SurfaceBoundary",  # BUG-3900: Boundary Boss came first
    "extend": "FoamCAD_SurfaceExtend",  # BUG-3900: the sketch Extend came first outside a sketch
}

#: Words people search for that the ribbon label does not contain (D-03).
#: Keyed by action; consumed by `command_search` only.
SEARCH_KEYWORDS: dict[str, str] = {
    # SM-46: the Surface tab.
    "FoamCAD_CurveSpline": "curve spline bspline nurbs interpolate through points vertices",
    "FoamCAD_CurvePolyline": "curve polyline polygon straight segments points",
    "FoamCAD_CurveHelix": "curve helix spiral coil thread spring",
    "FoamCAD_CurveIso": "curve iso isoparametric u v face line",
    "FoamCAD_CurveProject": "curve project wrap onto surface face",
    "FoamCAD_CurveIntersect": "intersect curve intersection section two faces",
    "FoamCAD_AssemblyCreate": "create assembly new root nested",
    "FoamCAD_SketchConstrain": "constrain constrained rectangle sized dimensions width height",
    "FoamCAD_QueryJobStatus": "operation journal job status unattended",
    "FoamCAD_ChtSplit": "split fluid solid cht contact conjugate heat",
    "FoamCAD_InterfaceReport": "interface report overlap gap conformal touching bodies pairs cht contact",
    "FoamCAD_CapAllOpenings": "cap all openings duct inlet outlet extension extend close ends",
    "FoamCAD_SelectAdjacent": "select touching adjacent neighbour faces grow ring",
    "FoamCAD_SizeHint": "size hint cell size mesh curvature region refinement intent",
    "FoamCAD_ProximityHints": "proximity gap thin gap cells across hint sizing",
    "FoamCAD_ExportForSolver": "export for solver openfoam snappy package geometry one step",
    "FoamCAD_AutoGroup": "auto group suggest groups advisory",
    "FoamCAD_ParamCompare": "compare variants revisions baseline",
    "FoamCAD_QueryRevisionComparison": "revision summary compare revisions",
    "FoamCAD_QueryGeometryProperties": "mass properties geometry properties volume area",
    "FoamCAD_AssemblyJointQuery": "joint diagnostics query relations",
    "FoamCAD_CurveStations": "curve stations sections cross sections slices along axis",
    "FoamCAD_CurveBlend": "curve blend bridge connect g1 g2 tangent",
    "FoamCAD_SurfaceTolerance": "edge tolerance report heal precision sewn gap worst edges histogram",
    "FoamCAD_CurveOffset": "offset curve parallel planar surface distance",
    "FoamCAD_CurveTrim": "trim curve cut keep start end between inside outside",
    "FoamCAD_CurveOnSurface": "curve on surface uv spline face points",
    "FoamCAD_CurveMeshSection": "mesh section curves stations slices cross sections scan",
    "FoamCAD_SurfaceSweep2": "two rail sweep profile rails guides surface",
    "FoamCAD_SurfaceFromCurves": "surface from curves auto loft sweep fill network detect",
    "FoamCAD_MeanPlane": "mean plane best fit plane datum through points least squares reference",
    "FoamCAD_BBoxDatums": "bounding box datum planes points corners centre reference extents",
    "FoamCAD_CompositeCurve": "composite curve join edges wire chain connect curves",
    "FoamCAD_CurveFromFile": "curve from file points xyz csv import spline polyline text",
    "FoamCAD_DraftAnalysis": "draft analysis undercut parting line pull direction mould angle colour",
    "FoamCAD_CompareBodies": "compare bodies parts volume difference added removed colour diff",
    "FoamCAD_SurfaceNetwork": "surface network boundary coons gordon profiles guides",
    "FoamCAD_SurfaceBlend": "surface blend bridge connect g1 g2 between faces",
    "FoamCAD_EditCurve": "curve edit poles control points knot degree spline",
    "FoamCAD_Sketch3D": "3d sketch free line polyline spline point snap vertex edge datum plane sweep path",
    "FoamCAD_Sketch3DEdit": "edit 3d sketch add element move point delete",
    "FoamCAD_StyleSpline": "style spline cv control polygon tangent curvature comb degree match g1 g2 class a",
    "FoamCAD_SurfaceExtend": "extend surface lengthen edge face",
    "FoamCAD_SurfaceTrim": "trim surface cut split keep discard",
    "FoamCAD_SurfaceOffset": "offset surface skin distance",
    "FoamCAD_SurfaceBoundary": "boundary surface patch four edges g0 g1 g2 tangent curvature",
    "FoamCAD_SurfaceRuled": "ruled surface between two curves",
    "FoamCAD_SurfacePlanar": "planar surface flat face closed boundary",
    "FoamCAD_SurfaceProfile": "surface from profile open curve extrude revolve sweep",
    "FoamCAD_SurfaceUntrim": "untrim remove trim hole loop natural surface",
    "FoamCAD_SurfaceDeleteFace": "delete face patch heal opening surface",
    "FoamCAD_SurfaceRebuild": "rebuild surface poles degree refit simplify deviation",
    "FoamCAD_SurfaceToNurbs": "convert nurbs bspline analytic face",
    "FoamCAD_SurfaceOrient": "flip unify normals orientation reverse surface",
    "FoamCAD_SurfaceThicken": "surface thicken solidify thickness shell thick surface pad surface to solid midplane both sides",
    "FoamCAD_SurfaceMatch": "surface match continuity g2 seam align edge",
    "FoamCAD_SurfaceSymmetric": "surface symmetric mirror half centreline centerline g2 plane",
    "FoamCAD_SurfaceTransform": "surface move rotate scale copy transform body translate resize",
    "FoamCAD_SurfaceFair": "surface fair smooth fairing energy curvature deviation",
    "FoamCAD_SurfaceDeform": "surface bend twist lattice deform flex warp ffd",
    "FoamCAD_SurfaceFlatten": "surface flatten unroll unfold develop developable distortion",
    "FoamCAD_CurveAnalysis": "curve analysis radius inflection continuity comb",
    "FoamCAD_SurfaceContinuity": "surface continuity g0 g1 g2 seam gap angle",
    "FoamCAD_SurfaceDeviation": "surface deviation distance compare reference mesh scan",
    "FoamCAD_AssemblyConfigSave": "display state configuration preset snapshot visibility view state",
    "FoamCAD_AssemblyConfigApply": "display state configuration preset restore visibility assembled",
    "FoamCAD_AssemblyConfigDelete": "display state configuration preset remove forget",
    "FoamCAD_AssemblyExplode": "exploded view explode presentation spread apart offset radial",
    "FoamCAD_AssemblyLightweight": "lightweight bounding box simplified representation speedpak large assembly performance",
    "FoamCAD_AssemblySuppressComponent": "suppress unsuppress component hide exclude joints large assembly",
    "FoamCAD_AssemblyLargeMode": "large assembly mode threshold lightweight notice performance many components",
    "FoamCAD_Pull": "extrude extend push drag thicken grow offset",
    "FoamCAD_PullRadius": "radius cylinder hole size",
    "FoamCAD_DirectPullEdgeRound": "fillet round blend radius",
    "FoamCAD_Fillet": "round blend radius",
    "FoamCAD_Chamfer": "bevel",
    "FoamCAD_MoveFace": "translate rotate drag position shift",
    "FoamCAD_DirectMoveBody": "translate rotate position place transform",
    "FoamCAD_DirectEditRelations": "relations intent coaxial concentric bolt circle pitch hole boss equal radius keep",
    "FoamCAD_Fill": "delete remove heal patch defeature",
    "FoamCAD_SurfaceFill": "surface fill hole boundary patch fill",
    "FoamCAD_OffsetFace": "offset face push pull distance",
    "FoamCAD_FillHole": "remove plug",
    "FoamCAD_FillRound": "remove fillet unround",
    "FoamCAD_DirectCombineMerge": "boolean union merge add join fuse unite refine partdesign body",
    "FoamCAD_DirectCombineSubtract": "boolean cut difference minus remove swap operands",
    "FoamCAD_DirectCombineIntersect": "boolean common overlap intersect",
    "FoamCAD_DirectSplitBody": "separate slice divide solids bodies",
    "FoamCAD_Shell": "hollow shell wall thickness body",
    "FoamCAD_Hole": "drill bore counterbore countersink thread tapped",
    "FoamCAD_Pad": "extrude boss",
    "FoamCAD_Pocket": "extrude cut recess",
    "FoamCAD_Revolve": "lathe rotate spin",
    "FoamCAD_PatternLinear": "array repeat copy",
    "FoamCAD_PatternCircular": "array polar repeat",
    "FoamCAD_PatternDriven": "array curve path points table fill grid hex",
    "FoamCAD_Mirror": "reflect symmetry",
    "FoamCAD_CreateBox": "cube block primitive",
    "FoamCAD_CreateCylinder": "tube rod primitive",
    "FoamCAD_CreateSphere": "ball primitive",
    "FoamCAD_CreateCone": "taper point primitive",
    "FoamCAD_CreateTorus": "ring donut primitive",
    "FoamCAD_CreateSketch": "draw 2d profile",
    "FoamCAD_ImportDxf": "dxf dwg autocad drawing outline import sketch 2d",
    "FoamCAD_DrawingNewSheet": "drawing sheet page techdraw paper a3 a4 template",
    "FoamCAD_DrawingBaseView": "drawing view front top side isometric orthographic",
    "FoamCAD_DrawingProjectedView": "drawing projected view first angle third angle",
    "FoamCAD_DrawingDimension": "drawing dimension length radius diameter annotate",
    "FoamCAD_DrawingExportPdf": "drawing export pdf print sheet",
    "FoamCAD_DrawingSection": "drawing section view cut plane",
    "FoamCAD_DrawingDetail": "drawing detail view magnify zoom circle",
    "FoamCAD_DrawingBom": "drawing bom bill of materials parts list quantity table",
    "FoamCAD_DrawingBalloon": "drawing balloon item number callout bom",
    "FoamCAD_DrawingExportDxf": "drawing export dxf sheet",
    "FoamCAD_SketchAtStation": "station offset section cut plane along axis datum line frame bulkhead",
    "FoamCAD_Export": "save stl step stp iges igs obj brep mesh 3mf ply gltf glb file",
    "FoamCAD_ExportWithOptions": "save options schema units deviation stl step iges obj gltf file",
    "FoamCAD_ImportStep": "import open load stp",  # BUG-4196: "import step" tied with a recent Export
    "FoamCAD_ImportIges": "open load igs",
    "FoamCAD_ImportStl": "open load mesh",
    "FoamCAD_ImportObj": "open load mesh wavefront",
    "FoamCAD_MeshToSolid": "mesh stl obj scan watertight solid repair holes convert",
    "FoamCAD_PrepFillHoles": "fill holes patch cap close free edges",
    "FoamCAD_PrepFixTopology": "non manifold self intersection overlap gap topology repair",
    "FoamCAD_ImportGltf": "open load mesh glb",
    "FoamCAD_ImportMesh": "open load mesh ply 3mf scan point print",
    "FoamCAD_Camera": "camera exact eye target field of view fov scale pixels per mm focal length orthographic",
    "FoamCAD_MatchPhotoCamera": "match photo camera solve fspy pose overlay opacity reference picture",
    "FoamCAD_RenderCamera": "render camera image png picture export view capture scale bar",
    "FoamCAD_DeleteCamera": "delete remove stored camera",
    "FoamCAD_ReferenceImage": "insert picture blueprint reference image underlay trace photo drawing",
    "FoamCAD_EditUnderlay": "underlay opacity lock scale calibrate blueprint picture",
    "FoamCAD_GenerateTessellation": "stl mesh triangulate facets",
    "FoamCAD_Measure": "distance dimension ruler length angle",
    "FoamCAD_SectionPanel": "cross clip plane",
    "Std_ViewFitAll": "fit extents all frame",
    "FoamCAD_Delete": "remove erase",
    "FoamCAD_DeleteWithHistory": "remove erase operands cascade history",
    "FoamCAD_Appearance": "color colour transparency",
    "FoamCAD_MaterialLibrary": "materials library browse search density steel aluminium fluid properties source",
    "FoamCAD_MaterialAssign": "set material density mass steel aluminium plastic body part",
    "FoamCAD_MaterialFluid": "domain fluid air water gas liquid foammesh foamflow hand off",
    "FoamCAD_MaterialUser": "own custom user material add edit density",
    "FoamCAD_EnclosureBox": "domain farfield tunnel fluid external flow",
    "FoamCAD_EnclosureCustom": "domain farfield walls bounds coordinates own solid",
    "FoamCAD_VolumeExtract": "internal flow fluid cavity negative openings caps seed leak",
    "FoamCAD_PrepCapOpening": "close inlet outlet opening lid",
    "FoamCAD_DetectOpenings": "find list inlet outlet opening free edge loops proposals",
    "FoamCAD_NameSurface": "patch boundary label tag inlet outlet wall",
    "FoamCAD_NameVolume": "cell zone region label",
    "FoamCAD_PrepSew": "stitch gaps heal repair",
    "FoamCAD_PrepHeal": "repair fix",
    "FoamCAD_PrepAnalyze": "check validate repair diagnose inspect",
    "FoamCAD_SurfaceQuality": "curvature draft deviation colour color quality",
    "FoamCAD_Zebra": "zebra isophote reflection stripes continuity g1 g2 class a",
    "FoamCAD_CurvatureMap": "curvature map comb gaussian mean principal radius colour fairness g2",
    "FoamCAD_PrepDefeatureFillet": "remove fillets simplify defeature",
    "FoamCAD_PrepDefeatureHole": "remove simplify defeature",
    "FoamCAD_PrepRemoveSmall": "sliver tiny simplify",
    "FoamCAD_PublishPackage": "export package step stl manifest",
    "FoamCAD_PublishToFoamMesh": "foammesh mesh hand off handover send publish",
    "FoamCAD_PairsPanel": "pairs interface periodic cyclic sliding mapped transform check foammesh",
    "FoamCAD_CfdDataPanel": "cfd data rotor axis centre flow domain measure setup foammesh",
    "ui:preferences": "settings preferences",
    "Std_DlgCustomize": "shortcuts keyboard keys hotkeys toolbar",
    "FoamCAD_KeyboardShortcuts": "keys hotkeys cheat sheet",
    "FoamCAD_NamedViews": "saved views camera bookmark restore rename delete",
    "FoamCAD_SaveNamedView": "save view camera bookmark",
    "Std_PerspectiveCamera": "perspective camera projection orthographic ortho",
    "FoamCAD_CaptureImage": "screenshot image capture png transparent resolution picture",
    "FoamCAD_Turntable": "turntable orbit rotate animation frames images",
    "FoamCAD_DynamicGrid": "grid ground floor plane shadow lowest point compass rose",
    "FoamCAD_TurntableLive": "turntable live spin rotate orbit presentation",
    # PLAN-028 PC: the SpaceMouse switches
    "FoamCAD_SpaceMouseLockRotation": "spacemouse 3d mouse 3dconnexion lock rotation pan zoom only",
    "FoamCAD_SpaceMouseLockTranslation": "spacemouse 3d mouse 3dconnexion lock translation pan rotate only",
    "FoamCAD_SpaceMouseLockHorizon": "spacemouse 3d mouse 3dconnexion lock horizon roll level",
    "FoamCAD_SpaceMouseOrbitSelection": "spacemouse 3d mouse 3dconnexion rotate orbit around selection pivot",
    "Std_Print": "print printer paper pdf",
    "FoamCAD_CheckForUpdates": "update upgrade version newer release",
    "FoamCAD_RecentFiles": "recent open last files history",
    "FoamCAD_ProjectFiles": "recent open project files design folder erevnaa",
    "FoamCAD_Samples": "samples examples demo models",
    "FoamCAD_WhatsNew": "whats new changes release",
    "FoamCAD_QuickStart": "tutorial tour help getting started learn",
    "FoamCAD_CommandSearch": "search find",
}


def compact_design_spec():
    """Stable everyday controls; the remaining Design actions stay in More."""
    design = TAB_BY_LABEL['Design']
    groups = {group.label: group for group in design.groups}
    edit = groups['Edit'].buttons
    intersect = groups['Intersect & Adjust'].buttons
    create = groups['Create'].buttons
    sketch = TAB_BY_LABEL['Sketch'].groups[0].buttons[0]
    compact = RibbonTab('Design', design.workbench, (
        G('Edit', *edit),
        G('Combine', intersect[0]),
        G('Create', create[0], create[1], sketch),
    ))
    exposed = {button.action for group in compact.groups for button in group.buttons}
    overflow = tuple((group.label, button)
                     for group in design.groups for button in group.buttons
                     if button.action not in exposed)
    return compact, overflow


#: PLAN-032 B1 (BUG-4657): the Design and Surface groups whose tools work on the model, not in an open sketch.
_MODEL_TOOL_GROUPS = {"Design": ("Edit", "Intersect & Adjust", "Create", "Dress-Up", "Features"),
                      "Surface": ("Curves", "Surfaces", "Edit")}


#: PLAN-038 F-13-2: these start a sketch of their own: chosen while one is open they finish it first too.
SKETCH_STARTERS = ("FoamCAD_CreateSketch", "FoamCAD_SketchAtStation")


def model_tool_commands():
    """The commands of those groups: chosen while a sketch is open they finish the sketch first (D2). The Select
    tools stay out, a sketch is selected in too."""
    return frozenset(button.action for tab, group, button in iter_buttons()
                     if group.label in _MODEL_TOOL_GROUPS.get(tab.label, ())
                     and button.action.startswith("FoamCAD_") and "Select" not in button.action)


def iter_buttons():
    """Every control the ribbon presents, including split-button menu entries.

    Menu entries are recursed into deliberately.  They are real, clickable
    controls, so every rule that guards a button -- its icon resolves, its
    action is registered, nothing ships as `proposed` -- has to guard them too.
    Yielding only the top level would have let a whole class of control into
    the product unchecked, which is the exact shape of the gap this revision
    exists to close.  Callers that specifically want ribbon *layout* counts
    read ``group.buttons`` directly.
    """
    def walk(tab, group, buttons):
        for button in buttons:
            yield tab, group, button
            yield from walk(tab, group, button.menu)

    for tab in RIBBON_SPEC:
        for group in tab.groups:
            yield from walk(tab, group, group.buttons)


__all__ = [
    "RIBBON_SPEC", "RibbonButton", "RibbonGroup", "RibbonTab", "TAB_ORDER",
    "TAB_BY_LABEL", "WORKBENCH_TO_TAB", "SEARCH_KEYWORDS", "STRUCTURE_GROUP_ORDER",
    "STRUCTURE_TAB_ORDER", "TOOL_SCHEMAS", "iter_buttons",
    "compact_design_spec",
]
