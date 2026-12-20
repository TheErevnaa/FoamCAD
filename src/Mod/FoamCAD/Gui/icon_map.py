# SPDX-License-Identifier: LGPL-2.1-or-later
"""Authoritative stock-icon map for the FoamCAD application shell.

The keys and paths are the Python transcription of the GUI plan's Appendix A
and ``Plan/artifacts/gui-mockup/embed_icons.ps1``.  Nothing in this module
creates or copies artwork: every value resolves to an SVG already shipped by
FoamCAD (the scene tools' icons, ``SC``, are ShowRoom 1.3.0's own files, unchanged).  Keeping the paths as data also makes missing install resources a
testable packaging error instead of an icon silently disappearing at runtime.
"""

from __future__ import annotations

import os
from functools import lru_cache
from importlib import import_module
from pathlib import Path


G = "src/Gui/Icons"
PB = "src/Mod/Part/Gui/Resources/icons/booleans"
PT = "src/Mod/Part/Gui/Resources/icons/tools"
PP = "src/Mod/Part/Gui/Resources/icons/parametric"
PC = "src/Mod/Part/Gui/Resources/icons/create"
PR = "src/Mod/Part/Gui/Resources/icons"
PD = "src/Mod/PartDesign/Gui/Resources/icons"
SK = "src/Mod/Sketcher/Gui/Resources/icons"
DR = "src/Mod/Draft/Resources/icons"
SF = "src/Mod/Surface/Gui/Resources/icons"
FEM = "src/Mod/FoamCAD/Resources/fem-icons"
ME = "src/Mod/Measure/Gui/Resources/icons"
SP = "src/Mod/Spreadsheet/Gui/Resources/icons"
MS = "src/Mod/Mesh/Gui/Resources/icons"
SKC = "src/Mod/Sketcher/Gui/Resources/icons/constraints"
SKG = "src/Mod/Sketcher/Gui/Resources/icons/geometry"
AS = "src/Mod/Assembly/Gui/Resources/icons"
TD = "src/Mod/TechDraw/Gui/Resources/icons/actions"
BIM = "src/Mod/BIM/Resources/icons"
SC = "src/Mod/FoamCAD/Resources/showroom-icons"  # PLAN-028 PI: ShowRoom 1.3.0 icons, LGPL-2.1+ (owner 2026-11-27)
FM = "src/Mod/FoamCAD/Resources/foammesh-icons"  # FoamMesh hand-off F8: FoamMesh's own icon, GPL-3.0+ (owner 2026-12-06)
FC = "src/Mod/FoamCAD/Resources/foamcad-icons"  # PLAN-035 A3: variants made of stock icons (owner rule 2026-12-12)


def _p(root: str, name: str) -> str:
    return f"{root}/{name}"


ICON_MAP: dict[str, str] = {
    "save": _p(G, "document-save.svg"),
    "undo": _p(G, "edit-undo.svg"),
    "redo": _p(G, "edit-redo.svg"),
    "new": _p(G, "document-new.svg"),
    "open": _p(G, "document-open.svg"),
    "import": _p(G, "Std_Import.svg"),
    "export": _p(G, "Std_Export.svg"),
    "ifcexport": _p("src/Mod/BIM/Resources/icons", "IFC_document.svg"),
    "properties": _p(G, "document-properties.svg"),
    "revsum": _p(G, "document-properties.svg"),
    "comparerev": _p(G, "Std_MergeProjects.svg"),
    "publish": _p(MS, "Mesh_Export.svg"),
    "options": _p(G, "preferences-workbenches.svg"),
    "paste": _p(G, "edit-paste.svg"),
    "cutc": _p(G, "edit-cut.svg"),
    "copy": _p(G, "edit-copy.svg"),
    "spin": _p(G, "view-rotate-right.svg"),
    "pan": _p(DR, "Draft_Move.svg"),
    "zoom": _p(G, "zoom-in.svg"),
    "sketch": _p(SK, "general/Sketcher_NewSketch.svg"),
    "line": _p(SK, "geometry/Sketcher_CreateLine.svg"),
    "rect": _p(SK, "geometry/Sketcher_CreateRectangle.svg"),
    "circle": _p(SK, "geometry/Sketcher_CreateCircle.svg"),
    "arc": _p(SK, "geometry/Sketcher_CreateArc.svg"),
    "spline": _p(SK, "geometry/Sketcher_CreateBSpline.svg"),
    "trim": _p(SK, "geometry/Sketcher_Trimming.svg"),
    "sketchmode": _p(SK, "general/Sketcher_EditSketch.svg"),
    "sectionmode": _p(PR, "Part_SectionCut.svg"),
    "mode3d": _p(PD, "PartDesign_Body.svg"),
    "select": _p(G, "mouse_pointer.svg"),
    "pull": _p(PT, "Part_Extrude.svg"),
    "move": _p(G, "Std_TransformManip.svg"),
    "fill": _p(PB, "Part_Defeaturing.svg"),
    "combine": _p(PB, "Part_Booleans.svg"),
    "splitbody": _p(PB, "Part_SliceApart.svg"),
    "splitface": _p(PB, "Part_Slice.svg"),
    "project": _p(PT, "Part_ProjectionOnSurface.svg"),
    "replace": _p(SF, "Surface_GeomFillSurface.svg"),
    "replacenurbs": _p(SF, "Surface_BSplineSurface.svg"),
    "offset": _p(PT, "Part_Offset.svg"),
    "shell": _p(PT, "Part_Thickness.svg"),
    "box": _p(PP, "Part_Box_Parametric.svg"),
    "cylinder": _p(PP, "Part_Cylinder_Parametric.svg"),
    "sphere": _p(PP, "Part_Sphere_Parametric.svg"),
    "cone": _p(PP, "Part_Cone_Parametric.svg"),
    "torus": _p(PP, "Part_Torus_Parametric.svg"),
    "primitives": _p(PC, "Part_Primitives.svg"),
    "pad": _p(PD, "PartDesign_Pad.svg"),
    "pocket": _p(PD, "PartDesign_Pocket.svg"),
    "revolve": _p(PD, "PartDesign_Revolution.svg"),
    "sweep": _p(PT, "Part_Sweep.svg"),
    "loft": _p(PT, "Part_Loft.svg"),
    "hole": _p(PD, "PartDesign_Hole.svg"),
    "plane": _p(G, "Std_Plane.svg"),
    "surffill": _p(SF, "Surface_Filling.svg"),
    "sew": _p(SF, "Surface_Sewing.svg"),
    "fillet": _p(PT, "Part_Fillet.svg"),
    "chamfer": _p(PT, "Part_Chamfer.svg"),
    "draftangle": _p(PD, "PartDesign_Draft.svg"),
    "thickness": _p(PD, "PartDesign_Thickness.svg"),
    "part_thickness": _p(PT, "Part_Thickness.svg"),  # Surface -> Thicken (not the Solid Thickness icon)
    "mirror": _p(PT, "Part_Mirror.svg"),
    "pattern": _p(PD, "PartDesign_LinearPattern.svg"),
    "views": _p(G, "view-axonometric.svg"),
    "zoomfit": _p(G, "zoom-fit-best.svg"),
    "shaded": _p(PT, "Part_ColorFace.svg"),
    "wireframe": _p(DR, "Draft_Wire.svg"),
    "translucent": _p(G, "Std_ToggleTransparency.svg"),
    "grid": _p(DR, "Draft_Grid.svg"),
    "axes": _p(G, "Std_AxisCross.svg"),
    "clip": _p(G, "Std_ToggleClipPlane.svg"),
    "importdxf": _p(TD, "TechDraw_ExportPageDXF.svg"),  # IO-1
    "packandgo": _p(G, "document-package.svg"),  # IO-5
    "missingrefs": _p(G, "Unlink.svg"),  # IO-5
    "drawsheet": _p(TD, "TechDraw_PageDefault.svg"),  # DR-1
    "drawview": _p(TD, "TechDraw_View.svg"),  # DR-2
    "drawprojected": _p(TD, "TechDraw_Multiview.svg"),  # DR-2
    "drawdimension": _p("src/Mod/TechDraw/Gui/Resources/icons", "TechDraw_Dimension.svg"),  # DR-3
    "drawpdf": _p(FC, "FoamCAD_DrawingExportPdf.svg"),  # DR-5; M7 D-B076-1: the PDF mark, not the SVG one
    "drawsection": _p(TD, "TechDraw_SectionView.svg"),  # Q12
    "drawdetail": _p(TD, "TechDraw_DetailView.svg"),  # Q12
    "drawbom": _p(TD, "TechDraw_SpreadsheetView.svg"),  # Q12
    "drawballoon": _p("src/Mod/TechDraw/Gui/Resources/icons", "TechDraw_Balloon.svg"),  # Q12
    "drawdxf": _p(TD, "TechDraw_ExportPageDXF.svg"),  # Q12
    "drawmake": _p(TD, "TechDraw_ProjectionGroup.svg"),  # DR-1..5 (A9)
    "drawbroken": _p(TD, "TechDraw_BrokenView.svg"),  # DR-1..5 (A9)
    "drawauxiliary": _p("src/Mod/TechDraw/Gui/Resources/icons", "TechDraw_ProjFrontTopRight.svg"),  # DR-1..5 (A9)
    "drawcrop": _p(TD, "TechDraw_ClipGroup.svg"),  # DR-1..5 (A9)
    "drawrename": _p(TD, "TechDraw_PageTemplate.svg"),  # DR-1..5 (A9)
    "drawdelete": _p(TD, "TechDraw_CosmeticEraser.svg"),  # DR-1..5 (A9)
    "drawrefresh": _p(TD, "TechDraw_RedrawPage.svg"),  # DR-1..5 (A9)
    "drawresolve": _p("src/Mod/TechDraw/Gui/Resources/icons", "TechDraw_DimensionRepair.svg"),  # DR-1..5 (A9)
    "drawcallout": _p("src/Mod/TechDraw/Gui/Resources/icons", "TechDraw_ExtensionHoleCircle.svg"),  # DR-1..5 (A9)
    "drawseries": _p("src/Mod/TechDraw/Gui/Resources/icons", "TechDraw_ExtensionCreateHorizChainDimension.svg"),  # DR-1..5 (A9)
    "drawauto": _p("src/Mod/TechDraw/Gui/Resources/icons", "TechDraw_HorizontalExtentDimension.svg"),  # DR-1..5 (A9)
    "drawimport": _p("src/Mod/TechDraw/Gui/Resources/icons", "TechDraw_LinkDimension.svg"),  # DR-1..5 (A9)
    "drawnote": _p(TD, "TechDraw_RichTextAnnotation.svg"),  # DR-1..5 (A9)
    "drawfinish": _p(TD, "TechDraw_SurfaceFinishSymbols.svg"),  # DR-1..5 (A9)
    "drawweld": _p(TD, "TechDraw_WeldSymbol.svg"),  # DR-1..5 (A9)
    "drawcentremark": _p("src/Mod/TechDraw/Gui/Resources/icons", "TechDraw_ExtensionCircleCenterLines.svg"),  # DR-1..5 (A9)
    "drawcentreline": _p(TD, "TechDraw_2LineCenterline.svg"),  # DR-1..5 (A9)
    "drawthread": _p("src/Mod/TechDraw/Gui/Resources/icons", "TechDraw_ExtensionThreadHoleSide.svg"),  # DR-1..5 (A9)
    "drawrevision": _p(TD, "TechDraw_Tile.svg"),  # DR-1..5 (A9)
    "drawgdt": _p(TD, "TechDraw_HoleShaftFit.svg"),  # DR-1..5 (A9)
    "drawdatum": _p(TD, "TechDraw_Symbol.svg"),  # DR-1..5 (A9)
    "drawhatch": _p(TD, "TechDraw_GeometricHatch.svg"),  # DR-1..5 (A9)
    "drawsvg": _p(TD, "TechDraw_ExportPageSVG.svg"),  # DR-1..5 (A9); M7 D-B076-1: the SVG export mark
    "drawprint": _p(TD, "TechDraw_PrintAll.svg"),  # DR-1..5 (A9)
    "drawdwg": _p(G, "Std_SaveCopy.svg"),  # DR-1..5 (A9)
    "dfline": _p(DR, "Draft_Line.svg"),  # DR-6 (C1)
    "dfwire": _p(DR, "Draft_Wire.svg"),  # DR-6 (C1)
    "dfrect": _p(DR, "Draft_Rectangle.svg"),  # DR-6 (C1)
    "dfcircle": _p(DR, "Draft_Circle.svg"),  # DR-6 (C1)
    "dfarc": _p(DR, "Draft_Arc.svg"),  # DR-6 (C1)
    "dfarc3": _p(DR, "Draft_Arc_3Points.svg"),  # DR-6 (C1)
    "dfpolygon": _p(DR, "Draft_Polygon.svg"),  # DR-6 (C1)
    "dfellipse": _p(DR, "Draft_Ellipse.svg"),  # DR-6 (C1)
    "dfbspline": _p(DR, "Draft_BSpline.svg"),  # DR-6 (C1)
    "dfpoint": _p(DR, "Draft_Point.svg"),  # DR-6 (C1)
    "dftext": _p(DR, "Draft_Text.svg"),  # DR-6 (C1)
    "dfdim": _p(DR, "Draft_Dimension.svg"),  # DR-6 (C1)
    "dfhatch": _p(DR, "Draft_Hatch.svg"),  # DR-6 (C1)
    "dfstyle": _p(DR, "Draft_Annotation_Style.svg"),  # DR-6 (C1)
    # M7 OD-5: FoamCAD's Annotation Style panel applies a style to annotations (Draft's own "apply style" icon);
    # the stock editor under its arrow keeps Draft_Annotation_Style (two tools never share an icon)
    "dfstyleapply": _p(DR, "Draft_Apply.svg"),
    "dfmove": _p(DR, "Draft_Move.svg"),  # DR-6 (C1)
    "dfrotate": _p(DR, "Draft_Rotate.svg"),  # DR-6 (C1)
    "dfscale": _p(DR, "Draft_Scale.svg"),  # DR-6 (C1)
    "dfoffset": _p(DR, "Draft_Offset.svg"),  # DR-6 (C1)
    "dftrimex": _p(DR, "Draft_Trimex.svg"),  # DR-6 (C1)
    "dfmirror": _p(DR, "Draft_Mirror.svg"),  # DR-6 (C1)
    "dfstretch": _p(DR, "Draft_Stretch.svg"),  # DR-6 (C1)
    "dffillet": _p(DR, "Draft_Fillet.svg"),  # DR-6 (C1)
    "dfjoin": _p(DR, "Draft_Join.svg"),  # DR-6 (C1)
    "dfclone": _p(DR, "Draft_Clone.svg"),  # DR-6 (C1)
    "dfarray": _p(DR, "Draft_Array.svg"),  # DR-6 (C1)
    "dfpolararray": _p(DR, "Draft_PolarArray.svg"),  # DR-6 (C1)
    "dfupgrade": _p(DR, "Draft_Upgrade.svg"),  # DR-6 (C1)
    "dfdowngrade": _p(DR, "Draft_Downgrade.svg"),  # DR-6 (C1)
    "dfedit": _p(DR, "Draft_Edit.svg"),  # DR-6 (C1)
    "dflayer": _p(DR, "Draft_NewLayer.svg"),  # DR-6 (C1)
    "dflayermgr": _p(DR, "Draft_LayerManager.svg"),  # DR-6 (C1)
    "dftolayer": _p(DR, "Draft_AddToLayer.svg"),  # DR-6 (C1)
    "dfconstruct": _p(DR, "Draft_Construction.svg"),  # DR-6 (C1)
    "dfsnaplock": _p(DR, "Draft_Snap_Lock.svg"),  # DR-6 (C1)
    "dfsnapend": _p(DR, "Draft_Snap_Endpoint.svg"),  # DR-6 (C1)
    "dfsnapmid": _p(DR, "Draft_Snap_Midpoint.svg"),  # DR-6 (C1)
    "dfsnapcenter": _p(DR, "Draft_Snap_Center.svg"),  # DR-6 (C1)
    "dfsnapint": _p(DR, "Draft_Snap_Intersection.svg"),  # DR-6 (C1)
    "dfsnapperp": _p(DR, "Draft_Snap_Perpendicular.svg"),  # DR-6 (C1)
    "dfsnapnear": _p(DR, "Draft_Snap_Near.svg"),  # DR-6 (C1)
    "dfsnaportho": _p(DR, "Draft_Snap_Ortho.svg"),  # DR-6 (C1)
    "dfsnapangle": _p(DR, "Draft_Snap_Angle.svg"),  # DR-6 (C1)
    "dfsnapext": _p(DR, "Draft_Snap_Extension.svg"),  # DR-6 (C1)
    "dfsnappar": _p(DR, "Draft_Snap_Parallel.svg"),  # DR-6 (C1)
    "dfsnapspecial": _p(DR, "Draft_Snap_Special.svg"),  # DR-6 (C1)
    "dfsnapdim": _p(DR, "Draft_Snap_Dimensions.svg"),  # DR-6 (C1)
    "dfsnapwp": _p(DR, "Draft_Snap_WorkingPlane.svg"),  # DR-6 (C1)
    "dfsnapgrid": _p(DR, "Draft_Snap_Grid.svg"),  # DR-6 (C1)
    "dfplane": _p(DR, "Draft_SelectPlane.svg"),  # DR-6 (C1)
    "dftosketch": _p(DR, "Draft_Draft2Sketch.svg"),  # DR-6 (C1)
    "dffromsketch": _p(DR, "Draft_Draft.svg"),  # DR-6 (C1)
    "dfbezier": _p(DR, "Draft_BezCurve.svg"),  # BUG-991 (E2)
    "dfsplit": _p(DR, "Draft_Split.svg"),  # BUG-991 (E2)
    "dfpatharray": _p(DR, "Draft_PathArray.svg"),  # BUG-991 (E2)
    "dfpointarray": _p(DR, "Draft_PointArray.svg"),  # BUG-991 (E2)
    "dflabel": _p(DR, "Draft_Label.svg"),  # BUG-991 (E2)
    "dfshapestring": _p(DR, "Draft_ShapeString.svg"),  # BUG-991 (E2)
    "underlay": _p(G, "image-plane.svg"),  # SM-42
    "underlayedit": _p(G, "image-scaling.svg"),  # SM-42
    "colorby": _p(PT, "Part_ColorFace.svg"),
    "showunassigned": _p(G, "Std_ShowSelection.svg"),
    "isolate": _p(G, "Std_HideSelection.svg"),
    "xray": _p(G, "view-unselectable.svg"),
    "toggleselectable": _p(G, "view-unselectable.svg"),  # BUG-2951
    "togglevisibility": _p(G, "Std_ToggleVisibility.svg"),  # BUG-2950
    "structpanel": _p(G, "Group.svg"),
    "propspanel": _p(G, "document-properties.svg"),
    "comp": _p(G, "Geofeaturegroup.svg"),
    "place": _p(G, "Std_Placement.svg"),
    "align": _p(G, "align-to-selection.svg"),
    "center": _p(DR, "Draft_Snap_Center.svg"),
    "tangentc": _p(SK, "constraints/Constraint_Tangent.svg"),
    "orientc": _p(SK, "general/Sketcher_ReorientSketch.svg"),
    "anchor": _p(SK, "constraints/Constraint_Lock.svg"),
    "interference": _p(PB, "Part_Common.svg"),
    "measure": _p(ME, "Measurement-Distance.svg"),
    "mass": _p(ME, "Measurement-CenterOfMass.svg"),
    "checkgeo": _p(PB, "Part_CheckGeometry.svg"),
    "clearance": _p(ME, "Measurement-Position.svg"),
    "wallth": _p(PT, "Part_Thickness.svg"),
    "curvature": _p(ME, "Measurement-Radius.svg"),
    "zebra": _p(G, "Std_TextureMapping.svg"),
    "curvaturemap": _p(FEM, "FEM_PostField.svg"),
    # SM-46: the Surface tab; stock Part / Surface / Sketcher / Measure icons.
    "curvespline": _p(PP, "Part_Spline_Parametric.svg"),
    "curvepolyline": _p(PP, "Part_Polygon_Parametric.svg"),
    "curvehelix": _p(PP, "Part_Helix_Parametric.svg"),
    "curveiso": _p(PP, "Part_Line_Parametric.svg"),
    "curveintersect": _p(PB, "Part_Section.svg"),
    "curvestations": _p(PB, "Part_CrossSections.svg"),
    "curveblend": _p(SF, "Surface_BlendCurve.svg"),
    "surfnetwork": _p(SF, "Surface_Sections.svg"),
    "curveoffset": _p(PT, "Part_Offset2D.svg"),  # D5 SF-1
    "curveonsurf": _p(SF, "Surface_CurveOnMesh.svg"),  # D5 SF-1
    "sweep2": _p(PP, "Part_Tube_Parametric.svg"),  # D5 SF-6
    "fromcurves": _p(SF, "Surface_GeomFillSurface.svg"),  # D5 SF-11
    "surfblend": _p(PT, "Part_RuledSurface.svg"),
    "curveedit": _p(SK, "overlay/Sketcher_BSplinePolygon.svg"),
    "sketch3d": _p(DR, "Draft_Wire.svg"),  # SK-7 (B5)
    "stylespline": _p(SKG, "Sketcher_CreateBSpline.svg"),  # SF-1 (B5)
    "surfedit": _p(SF, "Surface_BezierSurface.svg"),
    "surfextend": _p(SF, "Surface_ExtendFace.svg"),
    "surftrim": _p(SF, "Surface_Cut.svg"),
    "surfmatch": _p(SF, "Surface_BSplineSurface.svg"),
    "surffair": _p(SF, "Surface_Surface.svg"),  # SF-9 (B4)
    "surfdeform": _p(DR, "Draft_WireToBSpline.svg"),  # SF-9 (B4)
    "surfflatten": _p(PP, "Part_Plane_Parametric.svg"),  # SF-9 (B4)
    "curveanalysis": _p(SK, "overlay/Sketcher_BSplineComb.svg"),
    "continuity": _p(ME, "Measurement-Angle.svg"),
    "deviation": _p(ME, "Measurement-Distance.svg"),
    "faults": _p(SK, "general/Sketcher_ValidateSketch.svg"),
    "inspectdock": _p(PT, "Part_ShapeInfo.svg"),
    "inventory": _p(G, "Document.svg"),
    "deps": _p(G, "LinkSelect.svg"),
    "stitch": _p(SF, "Surface_Sewing.svg"),
    "heal": _p(DR, "Draft_Heal.svg"),
    "autoprep": _p(G, "media-playback-start.svg"),
    "wrapenv": _p(MS, "Mesh_EvaluateSolid.svg"),
    "protectfaces": _p(G, "Std_ToggleFreeze.svg"),
    "missingfaces": _p(SF, "Surface_Filling.svg"),
    "smallfaces": _p(MS, "Mesh_RemoveComponents.svg"),
    "smalledges": _p(MS, "Mesh_RemoveCompByHand.svg"),
    "duplicates": _p(G, "Std_DuplicateSelection.svg"),
    "orientfix": _p(PT, "Part_Reverse_Shape.svg"),
    "extraedges": _p(SK, "tools/Sketcher_DeleteGeometry.svg"),
    "inexact": _p(DR, "Draft_Join.svg"),
    "simplify": _p(PT, "Part_Refine_Shape.svg"),
    "mergefaces": _p(PT, "Part_MakeFace.svg"),
    "freeedges": _p(G, "edge-selection.svg"),
    "report": _p(G, "TextDocument.svg"),
    "volext": _p(PT, "Part_MakeSolid.svg"),
    "enclosure": _p(MS, "Mesh_BoundingBox.svg"),
    "cap": _p(MS, "Mesh_FillInteractiveHole.svg"),
    "subtract": _p(PB, "Part_Cut.svg"),
    "rotating": _p(FEM, "FEM_ConstraintCentrif.svg"),
    "porous": _p(FEM, "FEM_MaterialFluid.svg"),
    "refinement": _p(FEM, "FEM_MeshRegion.svg"),
    "chtsplit": _p(PB, "Part_BooleanFragments.svg"),
    "sharetopo": _p(PB, "Part_JoinConnect.svg"),
    "capall": _p(FEM, "FEM_ConstraintFluidBoundary.svg"),
    "fansurface": _p(FEM, "FEM_EquationFlow.svg"),
    "porousjump": _p(FEM, "FEM_MaterialReinforced.svg"),
    "seltouch": _p(FEM, "FEM_CreateNodesSet.svg"),
    "sizehint": _p(FEM, "FEM_MeshGmshFromShape.svg"),
    "proximity": _p(FEM, "FEM_ConstraintTie.svg"),
    "solverexport": _p(FEM, "FEM_Analysis.svg"),
    "overset": _p(FEM, "fem-post-geo-box.svg"),
    "baffle": _p(FEM, "FEM_ElementGeometry2D.svg"),
    "removerounds": _p(SF, "Surface_ExtendFace.svg"),
    "removeholes": _p(MS, "Mesh_FillupHoles.svg"),
    "removefaces": _p(PB, "Part_Defeaturing.svg"),
    "defeatrules": _p(G, "MacroEditor.svg"),
    "smallfeat": _p(MS, "Mesh_RemoveComponents.svg"),
    "namesurf": _p(DR, "Draft_Label.svg"),
    "namevol": _p(DR, "Draft_AddNamedGroup.svg"),
    "namegroup": _p(G, "LinkGroup.svg"),
    "interface": _p(FEM, "FEM_ConstraintContact.svg"),
    "periodic": _p(FEM, "FEM_ConstraintPlaneRotation.svg"),
    "boundarygrp": _p(FEM, "FEM_MeshBoundaryLayer.svg"),
    "cellzone": _p(FEM, "FEM_MeshGroup.svg"),
    "facezone": _p(FEM, "FEM_ElementGeometry2D.svg"),
    "suggest": _p(DR, "Draft_Text.svg"),
    "selrules": _p(G, "edit-element-select-box.svg"),
    "bulkrename": _p(G, "accessories-text-editor.svg"),
    "autogroup": _p(DR, "Draft_AutoGroup.svg"),
    "splitregion": _p(SK, "geometry/Sketcher_Split.svg"),
    "mergeregions": _p(SK, "general/Sketcher_MergeSketch.svg"),
    "renameexport": _p(G, "edit-cleartext.svg"),
    "overlap": _p(PB, "Part_XOR.svg"),
    "findunassigned": _p(G, "Std_SelectGroupContents.svg"),
    "validate": _p(SK, "general/Sketcher_ValidateSketch.svg"),
    "remap": _p(G, "view-refresh.svg"),
    "refcheck": _p(G, "LinkReplace.svg"),  # CR-03 Check References
    "reviewq": _p(G, "breakpoint.svg"),
    "regionspanel": _p(G, "Group.svg"),
    "registerparam": _p(G, "bound-expression.svg"),
    "bindprop": _p(G, "bound-expression-unset.svg"),
    "bindsketch": _p(SK, "constraints/Constraint_Dimension.svg"),
    "bindalias": _p(SP, "SpreadsheetController.svg"),
    "binddirect": _p(SK, "constraints/Constraint_Length.svg"),
    "setparam": _p(SK, "constraints/Constraint_Dimension_Driven.svg"),
    "variant": _p(PD, "PartDesign_Clone.svg"),
    "configactivate": _p(G, "media-playback-start.svg"),
    "configadd": _p(G, "list-add.svg"),
    "configedit": _p(G, "edit-edit.svg"),
    "configdelete": _p(G, "list-remove.svg"),
    "studycontract": _p(G, "TextDocument.svg"),
    "studyrun": _p(G, "media-record.svg"),
    "paramspanel": _p(G, "VarSet.svg"),
    "genexact": _p(PR, "Part_Export.svg"),
    "gentess": _p(MS, "MeshWorkbench.svg"),
    "genmanifest": _p(G, "TextDocument.svg"),
    "publishpanel": _p(G, "document-package.svg"),
    "units": _p(ME, "Measurement-Position.svg"),
    "wbpartdesign": _p(PD, "PartDesignWorkbench.svg"),
    "wbsketcher": _p(SK, "SketcherWorkbench.svg"),
    "wbsurface": _p(SF, "Surface_Workbench.svg"),
    "wbdraft": _p(DR, "DraftWorkbench.svg"),
    "wbspreadsheet": _p(SP, "SpreadsheetWorkbench.svg"),
    "wbpart": _p(PR, "PartWorkbench.svg"),
    "python": _p(G, "applications-python.svg"),
    "journal": _p(G, "TextDocument.svg"),
    "capability": _p(G, "preferences-workbenches.svg"),
    "modeswitch": _p(G, "window-new.svg"),
    "body": _p(PD, "PartDesign_Body.svg"),
    "origin": _p(G, "Std_CoordinateSystem.svg"),
    "boxsel": _p(G, "edit-select-box.svg"),
    "lasso": _p(G, "clear-selection.svg"),  # M7 D-B069-5: Exit Focus, not a third select box
    "paint": _p(PT, "Part_ColorFace.svg"),
    "upto": _p(G, "align-to-selection.svg"),
    # --- R3: stock keys for tools FoamCAD ships that the ribbon had dropped.
    # Nothing here is new artwork; every path is an SVG already in the tree.
    "delete": _p(G, "edit-delete.svg"),
    "deletehist": _p(G, "delete.svg"),
    "refresh": _p(G, "view-refresh.svg"),
    "selectall": _p(G, "edit-select-all.svg"),
    "selinstance": _p(G, "sel-instance.svg"),
    "saveas": _p(G, "document-save-as.svg"),
    "revert": _p(G, "Std_Revert.svg"),
    "viewiso": _p(G, "view-isometric.svg"),
    "viewfront": _p(G, "view-front.svg"),
    "viewtop": _p(G, "view-top.svg"),
    "viewright": _p(G, "view-right.svg"),
    "viewrear": _p(G, "view-rear.svg"),
    "viewbottom": _p(G, "view-bottom.svg"),
    "viewleft": _p(G, "view-left.svg"),
    "viewhome": _p(G, "Std_ViewHome.svg"),
    "namedviews": _p(G, "Std_ViewIvIssueCamPos.svg"),
    "saveview": _p(G, "document-save.svg"),
    "camerapanel": _p(G, "view-fullscreen.svg"),  # CAD.CAMERA.SET: stock viewport-frame icon
    "matchphoto": _p(G, "image-scaling.svg"),  # CAD.CAMERA.SOLVE: stock image icon
    "camperspective": _p(G, "view-perspective.svg"),
    "camortho": _p(G, "view-isometric.svg"),
    "clipplanes": _p(G, "Std_UserEditModeCutting.svg"),
    "screenshotstock": _p(G, "image-open.svg"),
    "turntable": _p(G, "view-rotate-left.svg"),
    # PLAN-028 PI (owner 2026-11-27, CLAUDE.md section 3): the scene tools use ShowRoom 1.3.0's own icon files,
    # unchanged, the same file ShowRoom puts on each button (OT05-OT10, OT12-OT17, GR27, SC15)
    "scenesettings": _p(SC, "Settings.svg"),  # CAD.SCENE.SET
    "scenelight": _p(SC, "CreateCustomScene.svg"),  # CAD.SCENE.LIGHT.*: the Lights menu
    "scenerig": _p(SC, "RigThreePoint.svg"),  # CAD.SCENE.RIG Three-point
    "scenestudio": _p(SC, "RigStudio.svg"),  # CAD.SCENE.RIG Studio
    "scenesun": _p(SC, "CreateDirectionalLight.svg"),  # CAD.SCENE.LIGHT.ADD Sun
    "scenesunrig": _p(SC, "RigSun.svg"),  # CAD.SCENE.RIG Sun
    "scenespot": _p(SC, "CreateSpotLight.svg"),  # CAD.SCENE.LIGHT.ADD Spot
    "scenepoint": _p(SC, "CreatePointLight.svg"),  # CAD.SCENE.LIGHT.ADD Point
    "turntablelive": _p(SC, "Turntable.svg"),  # PLAN-028 A5: the live turntable plays in the view
    "scenegrid": _p(SC, "CreateDynamicGrid.svg"),  # CAD.SCENE.GRID.SET
    "scenefolder": _p(SC, "FolderTreeIcon.svg"),  # the Scene object's tree icon
    "print": _p(G, "document-print.svg"),
    "printpdf": _p(G, "Std_PrintPdf.svg"),
    "printpreview": _p(G, "document-print-preview.svg"),
    "fitsel": _p(G, "view-select.svg"),
    "alignview": _p(G, "align-to-selection.svg"),
    "dstyleasis": _p(G, "DrawStyleAsIs.svg"),
    "dstyleshaded": _p(G, "DrawStyleShaded.svg"),
    "dstyleflat": _p(G, "DrawStyleFlatLines.svg"),
    "dstylewire": _p(G, "DrawStyleWireFrame.svg"),
    "dstylehidden": _p(G, "DrawStyleHiddenLine.svg"),
    "dstylenoshade": _p(G, "DrawStyleNoShading.svg"),
    "dstylepoints": _p(G, "DrawStylePoints.svg"),
    "pointsize": _p(G, "Std_Point.svg"),  # M7 OD-3: Point Size, an unused stock icon
    "visibility": _p(G, "Std_ToggleObjects.svg"),  # M7 D-B070-8: Invert Visibility, not Show All's eye
    "appearance": _p(SC, "Appearance.svg"),  # PLAN-028 PI (OT16)
    "randomcolor": _p(G, "Std_RandomColor.svg"),
    # PLAN-028 A3: Display > Scene effect toggles (PLAN-028 PI: ShowRoom icons, OT12-OT14)
    "sceneshadows": _p(SC, "ToggleShadows.svg"),
    "scenecatcher": _p(SC, "ToggleShadowCatcher.svg"),
    "sceneao": _p(SC, "ToggleAmbientOcclusion.svg"),
    "bbox": _p(MS, "Mesh_BoundingBox.svg"),
    "selvisible": _p(G, "Std_SelectVisibleObjects.svg"),
    "screenshot": _p(G, "Std_ViewScreenShot.svg"),
    "reportview": _p(G, "MacroEditor.svg"),
    "selectionview": _p(G, "tree-sync-sel.svg"),
    "unitscalc": _p(ME, "umf-measurement.svg"),
    "sceneinspect": _p(G, "Std_SceneInspector.svg"),
    "depgraph": _p(G, "Std_DependencyGraph.svg"),
    "dlgparam": _p(G, "Std_DlgParameter.svg"),
    "macro": _p(G, "MacroEditor.svg"),
    "macrorec": _p(G, "Std_RecentMacros.svg"),
    "supportbundle": _p(G, "debug-marker.svg"),  # BUG-1206: Pack and Go owns document-package.svg on File
    "docrecovery": _p(G, "safe-mode-restart.svg"),  # BUG-4653: File > Settings > Document Recovery
    "recentfiles": _p(G, "Std_RecentFiles.svg"),
    "projectfiles": _p(G, "folder.svg"),
    "whatsnew": _p(G, "info.svg"),
    "samples": _p(G, "tree-doc-multi.svg"),
    "facaderec": _p(G, "media-record.svg"),
    "facadeplay": _p(G, "media-playback-start.svg"),
    "customize": _p(G, "preferences-general.svg"),
    "whatsthis": _p(G, "WhatsThis.svg"),
    # Sketcher geometry the Sketch group was missing.
    "skrect": _p(SKG, "Sketcher_CreateRectangle.svg"),
    "skpoint": _p(SKG, "Sketcher_CreatePoint.svg"),
    "skpolyline": _p(SKG, "Sketcher_CreatePolyline.svg"),  # PLAN-021 A3-02
    "skslot": _p(SKG, "Sketcher_CreateSlot.svg"),
    "skpolygon": _p(SKG, "Sketcher_CreateRegularPolygon.svg"),
    "skfillet": _p(SKG, "Sketcher_CreateFillet.svg"),
    # A1 (SK-1/SK-2): the sketch editing and rectangle tools the ribbon was missing (stock icons only).
    "skchamfer": _p(SKG, "Sketcher_CreateChamfer.svg"),
    "sktext": _p(SKG, "Sketcher_CreateText.svg"),
    "skrectcenter": _p(SKG, "Sketcher_CreateRectangle_Center.svg"),
    "skrect3": _p(SKG, "Sketcher_CreateRectangle3Points.svg"),
    "skrect3center": _p(SKG, "Sketcher_CreateRectangle3Points_Center.svg"),
    "skoblong": _p(SKG, "Sketcher_CreateOblong.svg"),
    "sktranslate": _p(SK, "tools/Sketcher_Translate.svg"),
    "skrotate": _p(SK, "tools/Sketcher_Rotate.svg"),
    "skscale": _p(SK, "tools/Sketcher_Scale.svg"),
    "skarray": _p(SK, "tools/Sketcher_RectangularArray.svg"),
    "skcircpattern": _p(DR, "Draft_PolarArray.svg"),  # PLAN-021 A3-14
    # PLAN-021 A3-06: stock Sketcher tools the ribbon did not reach.
    "sk3arc": _p(SKG, "Sketcher_Create3PointArc.svg"),
    "sk3circle": _p(SKG, "Sketcher_Create3PointCircle.svg"),
    "cdiameter": _p(SKC, "Constraint_Diameter.svg"),
    "skjoin": _p(SK, "splines/Sketcher_JoinCurves.svg"),
    "skcarbon": _p(SKG, "Sketcher_CarbonCopy.svg"),
    "sksymmetry": _p(SK, "tools/Sketcher_Symmetry.svg"),
    "sklinpattern": _p(SK, "tools/Sketcher_Copy.svg"),  # PLAN-021 A3-14
    "skautoconstraints": _p(SKC, "Constraint_Coincident.svg"),  # PLAN-021 A3-11
    "skextend": _p(SKG, "Sketcher_Extend.svg"),
    "sksplit": _p(SKG, "Sketcher_Split.svg"),
    "skconstruction": _p(SKG, "Sketcher_ToggleConstruction.svg"),
    "skleave": _p(SK, "general/Sketcher_LeaveSketch.svg"),
    # Sketch constraints.  PARAM.BIND.SKETCH binds one of these; without a way
    # to create them the parametric workflow had no entry point.
    "cdist": _p(SKC, "Constraint_Length.svg"),
    "cdistx": _p(SKC, "Constraint_HorizontalDistance.svg"),
    "cdisty": _p(SKC, "Constraint_VerticalDistance.svg"),
    "cradius": _p(SKC, "Constraint_Radius.svg"),
    "cangle": _p(SKC, "Constraint_InternalAngle.svg"),
    "ccoincident": _p(SKC, "Constraint_PointOnPoint.svg"),
    "choriz": _p(SKC, "Constraint_Horizontal.svg"),
    "cvert": _p(SKC, "Constraint_Vertical.svg"),
    "cparallel": _p(SKC, "Constraint_Parallel.svg"),
    "cperp": _p(SKC, "Constraint_Perpendicular.svg"),
    "cequal": _p(SKC, "Constraint_EqualLength.svg"),
    "csymmetric": _p(SKC, "Constraint_Symmetric.svg"),
    "frelation": _p(SKC, "Constraint_EqualLength.svg"),  # BUG-2498 feature relations: create
    "frelationlist": _p(SKC, "Sketcher_ToggleActiveConstraint.svg"),  # BUG-2498: list
    "frelationdelete": _p(SKC, "Sketcher_Toggle_Constraint_Driven.svg"),  # BUG-2498: delete
    "clock": _p(SKC, "Constraint_Lock.svg"),
    "cpointonobj": _p(SKC, "Constraint_PointOnObject.svg"),
    # Assembly joints.  The ribbon used to name Assembly_Constraint* commands,
    # which this FoamCAD does not have -- its assembly model is joint-based.
    "jfixed": _p(AS, "Assembly_CreateJointFixed.svg"),
    "jrevolute": _p(AS, "Assembly_CreateJointRevolute.svg"),
    "jcylindrical": _p(AS, "Assembly_CreateJointCylindrical.svg"),
    "jslider": _p(AS, "Assembly_CreateJointSlider.svg"),
    "jball": _p(AS, "Assembly_CreateJointBall.svg"),
    "jdistance": _p(AS, "Assembly_CreateJointDistance.svg"),
    "jangle": _p(AS, "Assembly_CreateJointAngle.svg"),
    "jparallel": _p(AS, "Assembly_CreateJointParallel.svg"),
    "jperp": _p(AS, "Assembly_CreateJointPerpendicular.svg"),
    "jsolve": _p(AS, "Assembly_SolveAssembly.svg"),
    "jplanar": _p(AS, "Assembly_CreateJointPlanar.svg"),
    "matereflist": _p(AS, "Assembly_AssemblyLink.svg"),  # CAD.ASSEMBLY.MATEREF.LIST: stock assembly-link icon
    "asmsimulation": _p(AS, "Assembly_CreateSimulation.svg"),
    # --- R4: stock keys for the retained workbenches' own tools.  Every one is
    # read-only, or the only entry point to a workflow FoamCAD already ships.
    "sheetnew": _p(SP, "Spreadsheet.svg"),
    "sheetalias": _p(SP, "SpreadsheetAlias.svg"),
    "sheetimport": _p(SP, "SpreadsheetImport.svg"),
    "sheetexport": _p(SP, "SpreadsheetExport.svg"),
    "skedit": _p(SK, "general/Sketcher_EditSketch.svg"),
    "skmap": _p(SK, "general/Sketcher_MapSketch.svg"),
    "skreorient": _p(SK, "general/Sketcher_ReorientSketch.svg"),
    "skvalidate": _p(SK, "general/Sketcher_ValidateSketch.svg"),
    "skmerge": _p(SK, "general/Sketcher_MergeSketch.svg"),
    "skmirror": _p(SK, "general/Sketcher_MirrorSketch.svg"),
    "skview": _p(SK, "general/Sketcher_ViewSketch.svg"),
    "sksection": _p(SK, "general/Sketcher_ViewSection.svg"),
    "meshevaluate": _p(MS, "Mesh_Evaluation.svg"),
    "meshsolid": _p(MS, "Mesh_EvaluateSolid.svg"),
    "importobj": _p(PT, "Part_Shape_from_Mesh.svg"),
    "fixall": _p(PT, "Part_MakeSolid.svg"),
    "repairadv": _p(G, "preferences-general.svg"),
    "meshfacet": _p(MS, "Mesh_EvaluateFacet.svg"),
    "meshcurvinfo": _p(MS, "Mesh_CurvatureInfo.svg"),
    "meshcurv": _p(MS, "Mesh_VertexCurvature.svg"),
    "meshbbox": _p(MS, "Mesh_BoundingBox.svg"),
    "asminsert": _p(AS, "Assembly_InsertLink.svg"),
    "asmactivate": _p(AS, "Assembly_ActivateAssembly.svg"),
    "asmexploded": _p(AS, "Assembly_ExplodedView.svg"),
    "asmcfgsave": _p(G, "Std_SaveAll.svg"),
    "asmcfgapply": _p(FC, "FoamCAD_AssemblyConfigApply.svg"),  # PLAN-035 A3
    "asmlightweight": _p(FC, "FoamCAD_AssemblyLightweight.svg"),  # PLAN-035 A3
    "asmsuppress": _p(FC, "FoamCAD_AssemblySuppressComponent.svg"),  # PLAN-035 A3
    "asmlargemode": _p(FC, "FoamCAD_AssemblyLargeMode.svg"),  # PLAN-035 A3
    "asmcfgdelete": _p(FC, "FoamCAD_AssemblyConfigDelete.svg"),  # PLAN-035 A3
    "showhidden": _p(G, "TreeItemInvisible.svg"),  # PLAN-035 A3: Show Hidden's own key (it used "asmcfgdelete")
    "asmexplode": _p(AS, "Assembly_ExplodedViewGroup.svg"),
    "asmbom": _p(AS, "Assembly_BillOfMaterials.svg"),
    "asmbomgroup": _p(AS, "Assembly_BillOfMaterialsGroup.svg"),
    "jscrew": _p(AS, "Assembly_CreateJointScrew.svg"),
    "jrackpinion": _p(AS, "Assembly_CreateJointRackPinion.svg"),
    "jgearbelt": _p(AS, "Assembly_CreateJointPulleys.svg"),
    "treeactions": _p(G, "tree-doc-multi.svg"),
    "macrodirect": _p(G, "MacroFolder.svg"),
    "zoomout": _p(G, "zoom-out.svg"),
    "boxzoom": _p(G, "zoom-border.svg"),
    # --- TI-F-016: distinct stock icons for different actions that shared
    # one.  Still no new artwork; every path is an SVG FoamCAD ships.
    "importiges": _p(PR, "Part_Import.svg"),
    "importbrep": _p(PR, "Part_FeatureImport.svg"),
    "importstl": _p(MS, "Mesh_Import.svg"),
    "importmesh": _p(MS, "Mesh_Tree.svg"),  # BUG-3752: PLY / 3MF
    "markrev": _p(G, "Std_SaveCopy.svg"),
    "editstack": _p(PD, "PartDesign_MoveTip.svg"),
    "suppress": _p(G, "feature_suppressed.svg"),
    "tree_error": _p(G, "overlay_error.svg"),
    "tree_blocked": _p(G, "button_invalid.svg"),
    "tree_suppressed": _p(G, "feature_suppressed.svg"),
    "tree_rolled_back": _p(G, "edit-undo.svg"),
    "tree_roll_forward": _p(G, "edit-redo.svg"),
    "cmd_rollback": _p(G, "media-playback-step-back.svg"),
    "cmd_rollforward": _p(G, "media-playback-step.svg"),
    "cmd_suppress_feature": _p(G, "Std_ToggleFreeze.svg"),
    "cmd_unsuppress_feature": _p(G, "button_valid.svg"),
    "cmd_insert_at_bar": _p(G, "list-add.svg"),
    "cmd_edit_earlier": _p(PD, "PartDesign_MoveFeature.svg"),
    "cmd_edit_later": _p(PD, "PartDesign_MoveFeatureInTree.svg"),
    "cmd_rollback_before": _p(G, "media-playback-start-back.svg"),
    "seltangent": _p(G, "edge-selection.svg"),
    "selcoplanar": _p(G, "face-selection.svg"),
    "selradius": _p(ME, "Measurement-Radius.svg"),
    "pullradius": _p(PD, "PartDesign_AdditiveCylinder.svg"),
    "pullregion": _p(PD, "PartDesign_AdditivePrism.svg"),
    "roundedge": _p(PD, "PartDesign_Fillet.svg"),
    "pullconical": _p(PD, "PartDesign_AdditiveCone.svg"),
    "pullrevolve": _p(PT, "Part_Revolve.svg"),
    "pullsweep": _p(PD, "PartDesign_AdditivePipe.svg"),
    "movebody": _p(DR, "Draft_Move.svg"),
    "movecomp": _p(G, "Std_Placement.svg"),
    "moverelations": _p(G, "Std_UserEditModeTransform.svg"),
    "fuse": _p(PB, "Part_Fuse.svg"),
    "combinesubtract": _p(PB, "Part_JoinCutout.svg"),
    "combineintersect": _p(PB, "Part_Section.svg"),
    "patterncircular": _p(PD, "PartDesign_PolarPattern.svg"),
    "patterndriven": _p(PD, "PartDesign_MultiTransform.svg"),
    # B1: solid features.
    "boundaryboss": _p(PD, "PartDesign_AdditiveLoft.svg"),
    "rib": _p(PD, "PartDesign_AdditiveWedge.svg"),
    "threadfeat": _p(PD, "PartDesign_AdditiveHelix.svg"),
    "scalebody": _p(PT, "Part_Scale.svg"),
    "splitline": _p(DR, "Draft_Split.svg"),
    "dome": _p(PD, "PartDesign_AdditiveEllipsoid.svg"),
    "wrapsketch": _p(PT, "Part_Offset2D.svg"),
    "sketchmodeui": _p(SK, "Sketcher_Sketch.svg"),
    # Builds a fully constrained rectangle; Dimension owns Constraint_Dimension.
    "skconstrain": _p(SKG, "Sketcher_CreateLineLengthWidth.svg"),
    # TI-C-013: Sketch-tab tools that had no ribbon entry.
    "skellipse": _p(SKG, "Sketcher_CreateEllipseByCenter.svg"),
    "skarcslot": _p(SKG, "Sketcher_CreateArcSlot.svg"),
    "skinterp": _p(SKG, "Sketcher_CreateBSplineByInterpolation.svg"),
    "skinterpclosed": _p(SKG, "Sketcher_CreatePeriodicBSplineByInterpolation.svg"),
    "skellipsearc": _p(SKG, "Sketcher_CreateElliptical_Arc.svg"),
    "sksplineclosed": _p(SKG, "Sketcher_Create_Periodic_BSpline.svg"),
    "skoffset": _p(SK, "tools/Sketcher_Offset.svg"),
    "skexternal": _p(SKG, "Sketcher_Projection.svg"),
    # D7: menu entries beside Offset / Trim / External / Lock (stock Sketcher icons).
    "skoffsetopts": _p(SK, "tools/Sketcher_OffsetIntersection.svg"),
    "skcornertrim": _p(SKG, "Sketcher_CreatePointFillet.svg"),
    "skconvert": _p(SKG, "Sketcher_Intersection.svg"),
    "skeditdim": _p(SKC, "Constraint_Dimension_Driven.svg"),
    "cblock": _p(SKC, "Constraint_Block.svg"),
    "sksnap": _p(DR, "Draft_Snap.svg"),
    "skdimension": _p(SKC, "Constraint_Dimension.svg"),
    "skdriving": _p(SKC, "Sketcher_ToggleConstraint.svg"),
    "optionsdock": _p(G, "preferences-system.svg"),
    "showall": _p(G, "Std_ShowObjects.svg"),
    "showsel": _p(G, "TreeItemVisible.svg"),
    "showeverything": _p(G, "dagViewVisible.svg"),
    "hideobjects": _p(G, "Std_HideObjects.svg"),
    "isolatesel": _p(G, "Invisible.svg"),
    "colors": _p(G, "colors.svg"),
    "makecomp": _p(G, "Geoassembly.svg"),
    "material": _p("src/Mod/Material/Gui/Resources/icons", "Material_Edit.svg"),  # BUG-3251: Std_SetMaterial's
    # PLAN-034 R4b: the Material tab, stock Material module icons (one per tool)
    "matlibrary": _p("src/Mod/Material/Gui/Resources/icons", "list.svg"),
    "matassign": _p("src/Mod/Material/Gui/Resources/icons", "preview-rendered.svg"),
    "matfluid": _p("src/Mod/Material/Gui/Resources/icons", "preview-vector.svg"),
    "matuser": _p("src/Mod/Material/Gui/Resources/icons", "table.svg"),
    "indepcopy": _p(FC, "FoamCAD_AssemblyIndependentCopy.svg"),  # PLAN-035 A3
    # CR-07 master layout: stock link icons only
    "layoutpublish": _p(G, "LinkImportAll.svg"),
    "layoutunpublish": _p(G, "Unlink.svg"),
    "layoutconsume": _p(G, "LinkImport.svg"),
    "layoutupdate": _p(G, "Std_MarkToRecompute.svg"),
    "layoutmode": _p(G, "preferences-import-export.svg"),
    "layoutpanel": _p(G, "Link.svg"),
    # AS-10 in-context editing: stock Gui icons only
    "ctxedit": _p(G, "Geofeaturegroup.svg"),
    "ctxref": _p(FC, "FoamCAD_ContextReference.svg"),  # PLAN-035 A3
    "ctxupdate": _p(FC, "FoamCAD_ContextUpdate.svg"),  # PLAN-035 A3
    "ctxpanel": _p(FC, "FoamCAD_ContextPanel.svg"),  # PLAN-035 A3
    "ctxexit": _p(G, "edit_Cancel.svg"),
    "layoutrepair": _p(G, "LinkReplace.svg"),
    "pastelinked": _p(G, "Link.svg"),
    "reparent": _p(G, "tree-item-drag.svg"),
    "jointedit": _p(FC, "FoamCAD_AssemblyJointEdit.svg"),  # PLAN-035 A3
    "jointrepair": _p(FC, "FoamCAD_AssemblyJointRepair.svg"),  # PLAN-035 A3
    "jointremove": _p(FC, "FoamCAD_AssemblyJointRemove.svg"),  # PLAN-035 A3
    # Item 6 (G-verify-round2): a ribbon tab must not show one image for two
    # different commands. Native icons for native commands; the governed
    # FoamCAD variants beside them take a distinct stock image.
    "selholes": _p(SKC, "Constraint_Concentric.svg"),
    # D8 (UX-2): edge loop / ring, select by size / colour; stock images only.
    "seledgeloop": _p(G, "LinkSelectFinal.svg"),
    "seledgering": _p(G, "LinkSelectAll.svg"),
    "selsize": _p(G, "edit-select-box.svg"),  # BUG-1206: Select All owns edit-select-all.svg on Design
    "selcolour": _p(G, "colors.svg"),
    "viewdimetric": _p(G, "Std_ViewDimetric.svg"),
    "viewtrimetric": _p(G, "Std_ViewTrimetric.svg"),
    "asmworkbench": _p(AS, "AssemblyWorkbench.svg"),
    "asminsertpart": _p(FC, "FoamCAD_AssemblyInsert.svg"),  # PLAN-035 A3
    "jointgroup": _p(AS, "Assembly_JointGroup.svg"),
    "asmground": _p(AS, "Assembly_ToggleGrounded.svg"),
    "jointquery": _p(FC, "FoamCAD_AssemblyJointQuery.svg"),  # PLAN-035 A3
    "fcmeasure": _p(G, "view-measurement.svg"),
    "queryvalid": _p(G, "button_valid.svg"),
    "enclsphere": _p(PP, "Part_Sphere_Parametric.svg"),
    "enclcustom": _p(PR, "Part_BoxSelection.svg"),
    "evalrule": _p(G, "media-playback-start.svg"),
    "namecomplete": _p(G, "Tree_Annotation.svg"),
    "agent": _p(G, "utilities-terminal.svg"),
    # DR-7 (C2): the BIM tab, stock BIM/Arch icons only.
    "bimlevel": _p(BIM, "Arch_Floor.svg"),
    "bimproject": _p(BIM, "BIM_Project.svg"),
    "bimsite": _p(BIM, "Arch_Site.svg"),
    "bimbuilding": _p(BIM, "Arch_Building.svg"),
    "bimviews": _p(BIM, "BIM_Views.svg"),
    "bimaxis": _p(BIM, "Arch_Axis.svg"),
    "bimaxissystem": _p(BIM, "Arch_Axis_System.svg"),
    "bimgrid": _p(BIM, "Arch_Grid.svg"),
    "bimwall": _p(BIM, "Arch_Wall.svg"),
    "bimcolumn": _p(BIM, "BIM_Column.svg"),
    "bimbeam": _p(BIM, "BIM_Beam.svg"),
    "bimslab": _p(BIM, "BIM_Slab.svg"),
    "bimroof": _p(BIM, "Arch_Roof.svg"),
    "bimstairs": _p(BIM, "Arch_Stairs.svg"),
    "bimwindow": _p(BIM, "Arch_Window.svg"),
    "bimdoor": _p(BIM, "BIM_Door.svg"),
    "bimspace": _p(BIM, "Arch_Space.svg"),
    "bimsection": _p(BIM, "Arch_SectionPlane.svg"),
    "ifcimport": _p(BIM, "IFC.svg"),
    "ifcclassify": _p(BIM, "Arch_Component.svg"),
    "bimclassification": _p(BIM, "BIM_Classification.svg"),
    "bimifcproperties": _p(BIM, "BIM_IfcProperties.svg"),
    "bimifcelements": _p(BIM, "BIM_IfcElements.svg"),
    # PLAN-028 PC (SM01-SM04): the SpaceMouse switches, stock SpaceMouse axis icons
    "spnavlockrot": _p(G, "SpNav-Spin.svg"),
    "spnavlocktrans": _p(G, "SpNav-PanLR.svg"),
    "spnavlockhorizon": _p(G, "SpNav-Roll.svg"),
    "spnavorbitsel": _p(G, "SpNav-Tilt.svg"),
    # FoamMesh hand-off (2026-12-06): F8 carries FoamMesh's own icon (the one owner exception, NOTICE.txt beside
    # it); the two panels (F14 pairs, F24 CFD data) use stock icons.
    "foammesh": _p(FM, "foammesh_icon_64.png"),
    "pairspanel": _p(G, "LinkSelect.svg"),
    "cfddata": _p(ME, "Measurement-Group.svg"),
    # PLAN-035 A3: Assembly tools that shared an icon with another tool (decision table in
    # Plan/artifacts/assembly-tab-20261215/ICON-DECISIONS.md): an unused stock icon, or a variant of stock icons
    "asmplace": _p(FC, "FoamCAD_AssemblyPlace.svg"),
    "asmdrag": _p(FC, "FoamCAD_AssemblyDrag.svg"),
    "asmpastelinked": _p(FC, "FoamCAD_AssemblyPasteLinked.svg"),
    "asmpaste": _p(FC, "FoamCAD_AssemblyPasteIndependent.svg"),
    "asmduplicate": _p(FC, "FoamCAD_AssemblyDuplicate.svg"),
    "asmpattern": _p(G, "LinkArray.svg"),
    "asmoccconfig": _p(FC, "FoamCAD_AssemblyOccurrenceConfig.svg"),
    "asmisolate": _p(FC, "FoamCAD_AssemblyIsolate.svg"),
    "asmexitisolation": _p(FC, "FoamCAD_AssemblyExitIsolation.svg"),
    "asmisolateglass": _p(FC, "FoamCAD_AssemblyIsolateTransparent.svg"),
    "asmsolve": _p(FC, "FoamCAD_AssemblySolve.svg"),
    "asminterference": _p(FC, "FoamCAD_AssemblyInterference.svg"),
    "asmmass": _p(FC, "FoamCAD_AssemblyMass.svg"),
    "asmflexible": _p(AS, "Assembly_AssemblyLinkRigid.svg"),
    "partprops": _p(FC, "FoamCAD_PartProperties.svg"),
    # BUG-4726: Register Several (it showed Paste's edit-paste): Register Parameter's picture with a paste corner
    "registerbatch": _p(FC, "FoamCAD_ParamRegisterBatch.svg"),
    # M7 D-B044-5: own icons for Edge Tolerances, Quality Report and Draft Analysis (variants of their old ones)
    "edgetolerance": _p(FC, "FoamCAD_SurfaceTolerance.svg"),
    "qualityreport": _p(FC, "FoamCAD_QualityReport.svg"),
    "draftanalysis": _p(FC, "FoamCAD_DraftAnalysis.svg"),
    "detectopenings": _p(FC, "FoamCAD_DetectOpenings.svg"),
    # M7 D-R11-1: sketch Copy / Cut / Paste (a sketch corner on the stock clipboard icons)
    "skcopy": _p(FC, "FoamCAD_SketchCopy.svg"),
    "skcut": _p(FC, "FoamCAD_SketchCut.svg"),
    "skpaste": _p(FC, "FoamCAD_SketchPaste.svg"),
    "asmexport": _p(AS, "Assembly_ExportASMT.svg"),
    "openpart": _p(FC, "FoamCAD_OpenPart.svg"),
    "asmexplodelines": _p(FC, "FoamCAD_AssemblyExplodeLines.svg"),
}


# Specific command classes win over operation-family fallbacks.  This is how
# two commands sharing CAD.PRIMITIVE.CREATE still receive Box and Cylinder.
CLASS_ICON_KEYS: dict[str, str] = {
    "CreateBox": "box", "CreateCylinder": "cylinder", "CreateSphere": "sphere", "CreateCone": "cone",
    "CreateTorus": "torus", "CreateSketch": "sketch",
    "Pad": "pad", "Pocket": "pocket", "Revolve": "revolve", "Hole": "hole",
    "Sweep": "sweep", "Loft": "loft", "Shell": "thickness", "Fillet": "fillet",
    "Chamfer": "chamfer", "Mirror": "mirror", "PatternLinear": "pattern",
    "PatternCircular": "patterncircular", "PatternDriven": "patterndriven", "SurfaceFill": "surffill", "SurfaceSew": "sew",
    "CreateDatum": "plane", "EditDatum": "axes", "FeatureBrowser": "inspectdock", "Fuse": "fuse", "Measure": "measure",
    "Select": "select", "SelectTangent": "seltangent", "SelectCoplanar": "selcoplanar",
    "SelectSameRadius": "selradius", "SelectHoles": "selholes", "Pull": "pull",
    "PullRadius": "pullradius", "MoveFace": "move", "OffsetFace": "offset", "Fill": "fill",
    "FillHole": "removeholes", "FillRound": "removerounds", "ShowStack": "editstack",
    "PrepAnalyze": "checkgeo", "PrepHeal": "heal", "PrepSew": "stitch",
    "PrepRemoveSmall": "smallfeat", "PrepCapOpening": "cap",
    "EnclosureBox": "enclosure", "RotatingRegion": "rotating", "PorousRegion": "porous",
    "RefinementVolume": "refinement", "ChtSplit": "chtsplit", "ShareTopology": "sharetopo", "BaffleDefine": "baffle",
    "NameSurface": "namesurf", "NameVolume": "namevol", "DetectOverlap": "overlap",
    "FindUnassigned": "findunassigned", "ValidateNames": "validate",
    "ReviewQueue": "reviewq", "NamedRegionsPanel": "regionspanel",
    "PullSketchRegion": "pullregion", "PullEdgeRound": "roundedge", "MoveBody": "movebody",
    "MoveComponent": "movecomp", "FillLoopPatch": "cap", "ReplaceFace": "replace",
    "ReplaceFaceNurbs": "replacenurbs",
    "ShellBody": "shell", "CombineMerge": "combine", "CombineSubtract": "combinesubtract",
    "CombineIntersect": "combineintersect", "SplitBody": "splitbody", "SplitFace": "splitface",
    "Imprint": "project", "SelectByRule": "selrules",
    "ImportIges": "importiges", "ImportBrep": "importbrep", "ImportStl": "importstl", "ImportObj": "importobj", "ImportGltf": "gentess", "ImportMesh": "importmesh",
    "RevisionCreate": "markrev", "SuppressEdit": "suppress", "SketchConstrain": "skconstrain", "SketchFillet": "skfillet",
    "AssemblyDuplicate": "asmduplicate", "AssemblyIndependentCopy": "indepcopy",
    "AssemblyPasteLinked": "asmpastelinked", "AssemblyReparent": "reparent",
    "AssemblyJointEdit": "jointedit", "AssemblyJointRepair": "jointrepair",
    "AssemblyJointRemove": "jointremove", "AssemblyJointQuery": "jointquery",
    "AssemblyIsolate": "asmisolate", "AssemblyExitIsolation": "asmexitisolation",
    "AssemblyIsolateTransparent": "asmisolateglass",
    # PLAN-035 A3: one tool, the icon its ribbon button shows
    "AssemblyPlace": "asmplace", "AssemblyDrag": "asmdrag", "AssemblyPasteIndependent": "asmpaste",
    "AssemblyPattern": "asmpattern", "AssemblyOccurrenceConfig": "asmoccconfig", "AssemblySolve": "asmsolve",
    "AssemblyInterference": "asminterference", "AssemblyMass": "asmmass", "AssemblyFlexible": "asmflexible",
    "PartProperties": "partprops", "AssemblyExport": "asmexport", "OpenPart": "openpart",
    "AssemblyConfigDelete": "asmcfgdelete", "AssemblyExplodeLines": "asmexplodelines",
    "AssemblyInsert": "asminsertpart", "AssemblyCreate": "asmworkbench", "AssemblyJointCreate": "jointgroup",
    "QueryValidation": "queryvalid", "EnclosureCylinder": "cylinder",
    "EnclosureSphere": "enclsphere", "EnclosureCustom": "enclcustom", "EvaluateRule": "evalrule",
    "StartAgentSession": "agent",
    "SymmetryCut": "mirror", "PeriodicSector": "revolve", "Midsurface": "splitface",
}


OPERATION_ICON_KEYS: dict[str, str] = {
    "DOC.CREATE": "new", "DOC.REVISION.CREATE": "revsum",
    "DOC.REVISION.COMPARE": "comparerev", "CAD.ASSEMBLY.PLACE": "asmplace",
    "CAD.ASSEMBLY.CREATE": "comp", "CAD.ASSEMBLY.INSERT": "asminsert",
    "CAD.ASSEMBLY.GROUND": "asmground", "CAD.ASSEMBLY.SOLVE": "asmsolve",
    "CAD.ASSEMBLY.JOINT.CREATE": "jscrew", "CAD.ASSEMBLY.JOINT.EDIT": "jrackpinion",
    "CAD.ASSEMBLY.JOINT.REMOVE": "delete", "CAD.ASSEMBLY.JOINT.QUERY": "inspectdock",
    "CAD.SKETCH.CONSTRAIN": "rect", "CAD.DRAFT": "draftangle",
    "DIRECT.SECTION_EDIT": "sectionmode", "CFD.EXTRACT_INTERNAL": "volext",
    "CFD.ENCLOSURE.BOX": "enclosure", "CFD.ENCLOSURE.CYLINDER": "enclosure",
    "CFD.ENCLOSURE.SPHERE": "enclosure", "CFD.ENCLOSURE.CUSTOM": "enclosure", "CFD.OVERSET_REGION": "overset",
    "SEM.INTERFACE.CREATE": "interface", "SEM.SUGGEST_NAMES": "suggest",
    "SEM.SELECTION.SAVE": "namegroup", "SEM.AUTO_GROUP": "autogroup",
    "SEM.BULK_RENAME": "bulkrename", "SEM.SURFACE.SPLIT": "splitregion",
    "SEM.SURFACE.MERGE": "mergeregions", "SEM.RENAME.EXPORT": "renameexport",
    "SEM.REMAP": "remap", "PARAM.REGISTER": "registerparam",
    "PARAM.BIND.PROPERTY": "bindprop", "PARAM.BIND.SKETCH": "bindsketch",
    "PARAM.BIND.SPREADSHEET": "bindalias", "PARAM.BIND.DIRECT_EDIT": "binddirect",
    "PARAM.SET": "setparam", "PARAM.REGENERATE": "variant",
    "PARAM.COMPARE": "comparerev", "PARAM.STUDY_CONTRACT": "studycontract", "PARAM.STUDY.RUN": "studyrun",
    "PARAM.CONFIG.ACTIVATE": "configactivate", "PARAM.CONFIG.ADD": "configadd",
    "PARAM.CONFIG.UPDATE": "configedit", "PARAM.CONFIG.DELETE": "configdelete",
    "PUB.VALIDATE_PACKAGE": "validate", "PUB.GENERATE_EXACT": "genexact",
    "PUB.GENERATE_TESSELLATION": "gentess", "PUB.GENERATE_MANIFEST": "genmanifest",
    "PUB.IFC_EXPORT": "ifcexport", "PUB.PUBLISH_PACKAGE": "publish", "PUB.CFD_GEOMETRY": "export", "QUERY.DOCUMENT_INVENTORY": "inventory",
    "QUERY.GEOMETRY_PROPERTIES": "mass", "QUERY.DEPENDENCIES": "deps",
    "QUERY.PUBLICATION_STATUS": "publishpanel",
}

FAMILY_ICON_KEYS = {
    "DOC": "new", "CAD": "primitives", "DIRECT": "pull", "PREP": "heal",
    "CFD": "refinement", "SEM": "regionspanel", "PARAM": "paramspanel",
    "PUB": "publish", "QUERY": "inspectdock",
}


def icon_key_for(command) -> str:
    """Return the plan icon key for a command object."""
    explicit = getattr(command, "icon_key", "")
    if explicit in ICON_MAP:
        return explicit
    named = CLASS_ICON_KEYS.get(type(command).__name__)
    if named:
        return named
    operation = str(getattr(command, "operation_id", "") or "")
    if operation in OPERATION_ICON_KEYS:
        return OPERATION_ICON_KEYS[operation]
    return FAMILY_ICON_KEYS.get(operation.partition(".")[0], "inspectdock")


@lru_cache(maxsize=None)
def _here() -> Path:
    """This module's resolved path (BUG-4084: resolved once, not twice per icon key)."""
    return Path(__file__).resolve()


@lru_cache(maxsize=None)
def _source_root() -> Path | None:
    """Find a checkout from either its source or staged build-tree module."""
    here = _here()
    for parent in here.parents:
        if (parent / "src" / "Gui" / "Icons" / "document-new.svg").is_file():
            return parent
    return None


def ensure_stock_resources() -> tuple[str, ...]:
    """Load native Qt resource bundles used when no source checkout exists."""
    failed = []
    for module in (
        "PartGui", "PartDesignGui", "SketcherGui", "SurfaceGui", "MeshGui",
        "MeasureGui", "SpreadsheetGui", "Draft_rc", "Arch_rc",
    ):
        try:
            import_module(module)
        except Exception:  # noqa: BLE001 - an absent optional WB has a fallback icon
            failed.append(module)
    return tuple(failed)


def _resource_candidates(relative: str) -> list[Path]:
    parts = Path(relative).parts
    candidates: list[Path] = []

    here = _here()
    source = _source_root()
    if source is not None:
        candidates.append(source / Path(relative))

    # Installed FoamCAD sits under <resource>/Mod/FoamCAD.  Resolve sibling
    # modules without assuming that the source checkout is still present.
    if parts[:3] == ("src", "Mod", "FoamCAD"):
        candidates.append(here.parents[1] / Path(*parts[3:]))
    if parts[:2] == ("src", "Mod"):
        candidates.append(here.parents[2] / Path(*parts[2:]))
    if parts[:3] == ("src", "Mod", "TechDraw"):
        # BUG-3529: TechDrawGui's Qt resource is not loaded at start-up; its SVGs ship as plain files.
        candidates.append(here.parents[1] / "Resources" / "techdraw-icons" / parts[-1])

    resource = _resource_dir()
    if resource is not None:
        candidates.append(resource / Path(*parts[1:]) if parts[:1] == ("src",) else resource / relative)
    return candidates


@lru_cache(maxsize=None)
def _resource_dir() -> Path | None:
    try:
        import FoamApp  # noqa: PLC0415 - optional during static checks

        return Path(FoamApp.getResourceDir())
    except Exception:  # noqa: BLE001 - source resolution still works headlessly
        return None


@lru_cache(maxsize=None)
def _files_in(directory: Path) -> frozenset:
    """The plain files of *directory*, listed once (BUG-4084).

    Startup resolved 619 keys with up to four ``is_file`` stats and two ``resolve`` calls each on the GUI thread
    (2.1 s, hang triage pid 41620). The icons share a few dozen folders; one listing per folder answers every
    key in it, and ``DirEntry.is_file`` needs no further stat on Windows."""
    try:
        with os.scandir(directory) as entries:
            return frozenset(os.path.normcase(entry.name) for entry in entries if entry.is_file())
    except OSError:
        return frozenset()


def _exists(candidate: Path) -> bool:
    return os.path.normcase(candidate.name) in _files_in(candidate.parent)  # as is_file: case-blind on Windows


def _qrc_path(relative: str) -> str:
    """Translate a stock source path to the alias used by its Qt resource."""
    parts = Path(relative).parts
    if "Resources" in parts:
        index = parts.index("Resources")
        return ":/" + "/".join(parts[index + 1:])
    if parts[:3] == ("src", "Gui", "Icons"):
        return ":/icons/" + "/".join(parts[3:])
    return ":/icons/" + Path(relative).name


@lru_cache(maxsize=None)
def icon_path(key: str) -> str:
    """Resolve *key* to an existing stock SVG path.

    A deterministic qrc fallback keeps a command visible in unusual portable
    layouts; release checks separately assert that source and installed files
    resolve, so the fallback never turns a packaging omission into a pass.
    """
    if key not in ICON_MAP:
        raise KeyError(f"unknown FoamCAD icon key: {key}")
    relative = ICON_MAP[key]
    for candidate in _resource_candidates(relative):
        if _exists(candidate):
            return str(candidate)
    return _qrc_path(relative)


def command_icon_path(command) -> str:
    return icon_path(icon_key_for(command))


def missing_source_icons() -> dict[str, str]:
    """Keys whose authoritative SVG cannot be found in this source tree."""
    root = _source_root()
    if root is None:
        return dict(ICON_MAP)
    return {key: rel for key, rel in ICON_MAP.items() if not (root / rel).is_file()}


__all__ = [
    "ICON_MAP", "CLASS_ICON_KEYS", "OPERATION_ICON_KEYS", "command_icon_path",
    "ensure_stock_resources", "icon_key_for", "icon_path", "missing_source_icons",
]
