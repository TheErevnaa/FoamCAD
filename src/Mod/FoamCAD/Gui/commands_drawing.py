# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-1/2/3/5: the Drawing group commands (Measure tab). Panels live in ``drawing_panels``."""

from __future__ import annotations

try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]


def _install_observer():  # the GUI installs the recompute observer when its commands load (BUG-526)
    from foamcad.drawing.observer import install  # noqa: PLC0415

    install()


_install_observer()


def _install_post_apply():
    # A pool worker's drawing result carries view properties, not edges: restart TechDraw's own HLR on the master (R2).
    try:
        from foamcad.sched.adopt import POST_APPLY
    except ImportError:  # pragma: no cover - a build without the scheduler
        return
    try:
        from .drawing_ready import after_apply, recompute_later
    except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
        from drawing_ready import after_apply, recompute_later  # type: ignore[no-redef]
    if not any(getattr(h, "__name__", "") == "after_apply" for h in POST_APPLY):
        POST_APPLY.append(after_apply)
    from foamcad.drawing import handlers  # noqa: PLC0415

    handlers.RECOMPUTE_LATER = recompute_later


_install_post_apply()


def _install_older_drawings():  # a file of an older version shows what it prints
    try:
        from FoamApp import addDocumentObserver  # noqa: PLC0415
    except ImportError:  # plain CPython
        return
    try:
        from .drawing_ready import OlderDrawings
    except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
        from drawing_ready import OlderDrawings  # type: ignore[no-redef]
    addDocumentObserver(OlderDrawings())


_install_older_drawings()


def _fit_sheets_once():  # pragma: no cover - GUI
    """BUG-5187: a page window restored with its document is centred before it has its size, so the sheet opened
    mostly off screen. The first time a sheet's tab comes to the front it is fitted, as Fit All does."""
    try:
        from PySide6 import QtCore, QtWidgets  # noqa: PLC0415

        import FoamGui  # noqa: PLC0415

        area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
    except Exception:  # noqa: BLE001 - no window: nothing to fit
        return
    if area is None:
        return

    def fit(sub):
        try:
            page = sub.widget()
            sheet = page.findChild(QtWidgets.QGraphicsView)
            if sheet is not None:
                sheet.fitInView(sheet.scene().itemsBoundingRect(), QtCore.Qt.KeepAspectRatio)
        except RuntimeError:  # the tab was closed meanwhile
            pass

    def activated(sub):
        widget = sub.widget() if sub is not None else None
        if widget is None or not widget.inherits("TechDrawGui::MDIViewPage") or widget.property("foamcadFitted"):
            return
        widget.setProperty("foamcadFitted", True)
        QtCore.QTimer.singleShot(0, lambda: fit(sub))

    area.subWindowActivated.connect(activated)


_fit_sheets_once()


def _register_edits():  # PLAN-021 A5-27 / A5-35: Edit Feature on a committed item opens its edit form
    try:
        from .drawing_panels import register_edits
    except ImportError:  # pragma: no cover - a session without the GUI side
        return
    register_edits()


_register_edits()


def _panels():  # pragma: no cover - GUI
    try:
        from . import drawing_panels
    except ImportError:
        import drawing_panels  # type: ignore[no-redef]
    return drawing_panels


class DrawingNewSheet(_FoamCADCommand):
    operation_id = "DRAWING.NEW_SHEET"
    menu_text = "New Drawing Sheet"
    tool_tip = "Add a drawing sheet with a stock template (paper size, first or third angle)"
    icon_key = "drawsheet"

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_new_sheet()


class DrawingBaseView(_FoamCADCommand):
    operation_id = "DRAWING.VIEW.BASE"
    menu_text = "Base View"
    tool_tip = "Draw the selected solids on a sheet as a front, top, side or isometric view"
    icon_key = "drawview"

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_base_view()


class DrawingProjectedView(_FoamCADCommand):
    operation_id = "DRAWING.VIEW.PROJECTED"
    menu_text = "Projected View"
    tool_tip = "Add a view projected from an existing view, placed by the sheet's first or third angle"
    icon_key = "drawprojected"

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_projected_view()


class DrawingDimension(_FoamCADCommand):
    operation_id = "DRAWING.DIMENSION"
    menu_text = "Drawing Dimension"
    tool_tip = "Dimension a model edge in a drawing view; it follows the model and is flagged if the edge goes"
    icon_key = "drawdimension"

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_dimension()


class DrawingExportPdf(_FoamCADCommand):
    operation_id = "DRAWING.EXPORT.PDF"
    menu_text = "Export PDF"
    tool_tip = "Write a drawing sheet to a one-page PDF"
    icon_key = "drawpdf"

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_export_pdf()


class DrawingSection(_FoamCADCommand):
    operation_id = "DRAWING.VIEW.SECTION"
    menu_text = "Section View"
    tool_tip = "Cut a drawing view with a plane (axis, offset, side) and add the section beside it"
    icon_key = "drawsection"

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_section()


class DrawingDetail(_FoamCADCommand):
    operation_id = "DRAWING.VIEW.DETAIL"
    menu_text = "Detail View"
    tool_tip = "Magnify a circular region of a drawing view"
    icon_key = "drawdetail"

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_detail()


class DrawingBom(_FoamCADCommand):
    operation_id = "DRAWING.BOM"
    menu_text = "Bill of Materials"
    tool_tip = "Add a BOM table counting each part of an assembly; it follows the assembly and its configuration"
    icon_key = "drawbom"

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_bom()


class DrawingBalloon(_FoamCADCommand):
    operation_id = "DRAWING.BALLOON"
    menu_text = "Balloon"
    tool_tip = "Add a balloon showing a part's BOM item number; flagged dangling if the part leaves the BOM"
    icon_key = "drawballoon"

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_balloon()


class DrawingExportDxf(_FoamCADCommand):
    operation_id = "DRAWING.EXPORT.DXF"
    menu_text = "Export DXF"
    tool_tip = "Write a drawing sheet (lines, BOM, balloons, dimensions) to a DXF file"
    icon_key = "drawdxf"

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_export_dxf()


class DrawingMake(_FoamCADCommand):
    operation_id = 'DRAWING.MAKE'
    menu_text = 'Make Drawing'
    tool_tip = 'Make a sheet with front, top and right views plus an isometric view, scaled to fit'
    icon_key = 'drawmake'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("make")


class DrawingBroken(_FoamCADCommand):
    operation_id = 'DRAWING.VIEW.BROKEN'
    menu_text = 'Broken View'
    tool_tip = "Cut a long part's uniform middle out of a view and close the gap"
    icon_key = 'drawbroken'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("broken")


class DrawingAuxiliary(_FoamCADCommand):
    operation_id = 'DRAWING.VIEW.AUXILIARY'
    menu_text = 'Auxiliary View'
    tool_tip = 'Project a view square onto a slanted edge of another view'
    icon_key = 'drawauxiliary'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("auxiliary")


class DrawingCrop(_FoamCADCommand):
    operation_id = 'DRAWING.VIEW.CROP'
    menu_text = 'Crop View'
    tool_tip = 'Show only a rectangular window of one or more views'
    icon_key = 'drawcrop'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("crop")


class DrawingRename(_FoamCADCommand):
    operation_id = 'DRAWING.SHEET.RENAME'
    menu_text = 'Rename Sheet'
    tool_tip = "Change a sheet's label (its object name stays so references hold)"
    icon_key = 'drawrename'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("rename")


class DrawingTitleBlock(_FoamCADCommand):
    operation_id = 'DRAWING.TITLEBLOCK.SET'
    menu_text = 'Title Block...'
    tool_tip = "Type the sheet's title-block fields (drawn by, date, sheet number...); part-linked ones are shown"
    icon_key = 'properties'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_title_block()


class DrawingDelete(_FoamCADCommand):
    operation_id = 'DRAWING.DELETE'
    menu_text = 'Delete Drawing Objects'
    tool_tip = 'Delete views, dimensions, annotations or whole sheets (never model objects)'
    icon_key = 'drawdelete'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("delete")


class DrawingRefresh(_FoamCADCommand):
    operation_id = 'DRAWING.REFRESH'
    menu_text = 'Refresh Drawing'
    tool_tip = 'Re-check every dimension, callout and mark against the model and report what needs review'
    icon_key = 'drawrefresh'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("refresh")


class DrawingResolve(_FoamCADCommand):
    operation_id = 'DRAWING.DIMENSION.RESOLVE'
    menu_text = 'Resolve Dimension'
    tool_tip = 'Point a dimension under review at the edge you choose'
    icon_key = 'drawresolve'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("resolve")


class DrawingCallout(_FoamCADCommand):
    operation_id = 'DRAWING.DIMENSION.CALLOUT'
    menu_text = 'Hole/Chamfer Callout'
    tool_tip = 'Hole, thread or chamfer callout with a leader; it follows the model edge'
    icon_key = 'drawcallout'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("callout")


class DrawingSeries(_FoamCADCommand):
    operation_id = 'DRAWING.DIMENSION.SERIES'
    menu_text = 'Baseline / Chain / Ordinate'
    tool_tip = 'Dimension several vertices as a baseline, chain or ordinate series'
    icon_key = 'drawseries'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("series")


class DrawingAutoDimension(_FoamCADCommand):
    operation_id = 'DRAWING.DIMENSION.AUTO'
    menu_text = 'Auto Dimension'
    tool_tip = 'Overall size and every hole diameter of a view in one step'
    icon_key = 'drawauto'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("auto")


class DrawingImportDimensions(_FoamCADCommand):
    operation_id = 'DRAWING.DIMENSION.IMPORT'
    menu_text = 'Import Model Dimensions'
    tool_tip = "Bring the sketch's driving dimensions onto the view as tracked drawing dimensions"
    icon_key = 'drawimport'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("import")


class DrawingNote(_FoamCADCommand):
    operation_id = 'DRAWING.ANNOTATE'
    menu_text = 'Note'
    tool_tip = 'Add a note, optionally with a leader to a model edge'
    icon_key = 'drawnote'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("annotate", kind="note")


class DrawingSurfaceFinish(_FoamCADCommand):
    operation_id = 'DRAWING.ANNOTATE'
    menu_text = 'Surface Finish'
    tool_tip = 'Add a surface finish symbol with its roughness value'
    icon_key = 'drawfinish'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("annotate", kind="surface_finish")


class DrawingWeld(_FoamCADCommand):
    operation_id = 'DRAWING.ANNOTATE'
    menu_text = 'Weld Symbol'
    tool_tip = 'Add a weld symbol on a leader to a model edge'
    icon_key = 'drawweld'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("annotate", kind="weld")


class DrawingCentreMark(_FoamCADCommand):
    operation_id = 'DRAWING.ANNOTATE'
    menu_text = 'Centre Mark'
    tool_tip = 'Add a centre mark to a circle; it follows the model'
    icon_key = 'drawcentremark'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("annotate", kind="centre_mark")


class DrawingCentreLine(_FoamCADCommand):
    operation_id = 'DRAWING.ANNOTATE'
    menu_text = 'Centre Line'
    tool_tip = 'Add a centre line between two parallel edges or two circles'
    icon_key = 'drawcentreline'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("annotate", kind="centre_line")


class DrawingCosmeticThread(_FoamCADCommand):
    operation_id = 'DRAWING.ANNOTATE'
    menu_text = 'Cosmetic Thread'
    tool_tip = 'Draw the thin thread circle (or lines) on a hole or bolt'
    icon_key = 'drawthread'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("annotate", kind="cosmetic_thread")


class DrawingRevision(_FoamCADCommand):
    operation_id = 'DRAWING.ANNOTATE'
    menu_text = 'Revision Table'
    tool_tip = "Add a revision row (letter, description, date, author) to the sheet's table"
    icon_key = 'drawrevision'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("annotate", kind="revision")


class DrawingGdt(_FoamCADCommand):
    operation_id = 'DRAWING.ANNOTATE'
    menu_text = 'GD&T Frame'
    tool_tip = 'Add a feature control frame with its datum references'
    icon_key = 'drawgdt'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("annotate", kind="gdt_frame")


class DrawingDatum(_FoamCADCommand):
    operation_id = 'DRAWING.ANNOTATE'
    menu_text = 'Datum Feature'
    tool_tip = 'Add a datum feature symbol'
    icon_key = 'drawdatum'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("annotate", kind="datum")


class DrawingHatch(_FoamCADCommand):
    operation_id = 'DRAWING.HATCH'
    menu_text = 'Hatch'
    tool_tip = 'Add, change or remove a hatch on a view face'
    icon_key = 'drawhatch'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("hatch")


class DrawingExportSvg(_FoamCADCommand):
    operation_id = 'DRAWING.EXPORT.SVG'
    menu_text = 'Export SVG'
    tool_tip = 'Write a drawing sheet to an SVG file'
    icon_key = 'drawsvg'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("svg")


class DrawingPrint(_FoamCADCommand):
    operation_id = 'DRAWING.PRINT'
    menu_text = 'Print to Scale'
    tool_tip = 'Write a print-ready PDF at a paper size and print scale'
    icon_key = 'drawprint'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("print")


class DrawingExportDwg(_FoamCADCommand):
    operation_id = 'DRAWING.EXPORT.DWG'
    menu_text = 'Export DWG'
    tool_tip = 'DWG through an installed converter; without one you are told how to get it'
    icon_key = 'drawdwg'

    def Activated(self):  # pragma: no cover - GUI
        _panels().open_panel("dwg")


COMMANDS = {
    "FoamCAD_DrawingNewSheet": DrawingNewSheet,
    "FoamCAD_DrawingBaseView": DrawingBaseView,
    "FoamCAD_DrawingProjectedView": DrawingProjectedView,
    "FoamCAD_DrawingDimension": DrawingDimension,
    "FoamCAD_DrawingExportPdf": DrawingExportPdf,
    "FoamCAD_DrawingSection": DrawingSection,
    "FoamCAD_DrawingDetail": DrawingDetail,
    "FoamCAD_DrawingBom": DrawingBom,
    "FoamCAD_DrawingBalloon": DrawingBalloon,
    "FoamCAD_DrawingExportDxf": DrawingExportDxf,
    "FoamCAD_DrawingMake": DrawingMake,
    "FoamCAD_DrawingBroken": DrawingBroken,
    "FoamCAD_DrawingAuxiliary": DrawingAuxiliary,
    "FoamCAD_DrawingCrop": DrawingCrop,
    "FoamCAD_DrawingRename": DrawingRename,
    "FoamCAD_DrawingTitleBlock": DrawingTitleBlock,
    "FoamCAD_DrawingDelete": DrawingDelete,
    "FoamCAD_DrawingRefresh": DrawingRefresh,
    "FoamCAD_DrawingResolve": DrawingResolve,
    "FoamCAD_DrawingCallout": DrawingCallout,
    "FoamCAD_DrawingSeries": DrawingSeries,
    "FoamCAD_DrawingAutoDimension": DrawingAutoDimension,
    "FoamCAD_DrawingImportDimensions": DrawingImportDimensions,
    "FoamCAD_DrawingNote": DrawingNote,
    "FoamCAD_DrawingSurfaceFinish": DrawingSurfaceFinish,
    "FoamCAD_DrawingWeld": DrawingWeld,
    "FoamCAD_DrawingCentreMark": DrawingCentreMark,
    "FoamCAD_DrawingCentreLine": DrawingCentreLine,
    "FoamCAD_DrawingCosmeticThread": DrawingCosmeticThread,
    "FoamCAD_DrawingRevision": DrawingRevision,
    "FoamCAD_DrawingGdt": DrawingGdt,
    "FoamCAD_DrawingDatum": DrawingDatum,
    "FoamCAD_DrawingHatch": DrawingHatch,
    "FoamCAD_DrawingExportSvg": DrawingExportSvg,
    "FoamCAD_DrawingPrint": DrawingPrint,
    "FoamCAD_DrawingExportDwg": DrawingExportDwg,
}

#: BUG-2864: the drawing commands that make a sheet; every other one acts on a sheet and is off without one.
_SHEET_FREE = ("FoamCAD_DrawingNewSheet", "FoamCAD_DrawingMake")


def _sheet_reason(_command):
    """Why a drawing command cannot run in the active document, or ""."""
    import FoamApp  # noqa: PLC0415

    try:
        from .commands_assembly import document_has  # noqa: PLC0415
        from .i18n import tr  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from commands_assembly import document_has  # type: ignore[no-redef]
        from i18n import tr  # type: ignore[no-redef]
    document = FoamApp.ActiveDocument
    if document is None or document_has(document, "TechDraw::DrawPage"):
        return ""
    return tr("add a drawing sheet first (New Drawing Sheet or Make Drawing)")


def _sheet_active(command):
    return _FoamCADCommand.IsActive(command) and not command.unavailable_reason()


for _name, _command in COMMANDS.items():
    if _name not in _SHEET_FREE:
        _command.unavailable_reason, _command.IsActive = _sheet_reason, _sheet_active
