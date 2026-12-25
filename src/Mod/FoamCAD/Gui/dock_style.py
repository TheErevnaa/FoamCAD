# SPDX-License-Identifier: LGPL-2.1-or-later
"""Readable check boxes in FoamCAD docks (TD-L1-021), and the first-start dock layout (BUG-2814, BUG-2887).

The stock upstream stylesheet draws an unchecked ``QCheckBox::indicator`` with a
``#080808`` border; on the dark theme's ``#191919`` panel that is 1.14:1, so an
unchecked box is invisible. This adds one border rule, scoped by objectName to
FoamCAD's own docks, on the main window (a parent style sheet outranks the
application one). No new asset; checked boxes keep the stock check mark.

Pure at import: no FoamCAD or Qt import outside the GUI functions, so it is unit-tested in plain CPython.
"""

from __future__ import annotations
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: The objectName of every FoamCAD dock that can host a check box.
#: ``Test/test_result_display.py`` fails when a dock is added without listing it.
FOAMCAD_DOCKS = (
    "FoamCADAssemblyPlace", "FoamCADCfdData", "FoamCADChecks", "FoamCADContextDock", "FoamCADCreationPanel",
    "FoamCADDefeatureRule",
    "FoamCADFeatureBrowser", "FoamCADGroupSuggestions", "FoamCADIfcReport", "FoamCADImportReport", "FoamCADInspect",
    "FoamCADLayoutPanel",
    "FoamCADNameSuggestions", "FoamCADNamedRegions", "FoamCADOptions",
    "FoamCADOptionsRetired",  # an options form being retired (BUG-2417): styled alike until it is deleted
    "FoamCADPairs", "FoamCADParameters", "FoamCADProperties", "FoamCADQualityReportDock",
    "FoamCADRepairCheck", "FoamCADRevisionCompare",
    "FoamCADRuler", "FoamCADSectionEdit", "FoamCADSelectionRules",
    "FoamCADSketchChamfer", "FoamCADSketchConstrain", "FoamCADSketchFillet", "FoamCADStructure",
    "FoamCADSuggest", "FoamCADToolGuides", "FoamCADValidatePublish",
)

#: Mid grey: 5.1:1 on the dark #191919 panel, 3.4:1 on a white one.
UNCHECKED_BORDER = "#8a8a8a"

_MARKER = "/* foamcad-checkbox-contrast */"


def _luminance(hex_colour) -> float:
    value = hex_colour.lstrip("#")
    channels = [int(value[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(first, second) -> float:
    """WCAG contrast ratio of two ``#rrggbb`` colours."""
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def checkbox_qss(docks=FOAMCAD_DOCKS, border=UNCHECKED_BORDER) -> str:
    """The style-sheet block that outlines unchecked boxes in *docks*."""
    selectors = ",\n".join("QDockWidget#%s QCheckBox::indicator:unchecked" % name for name in docks)
    return "%s\n%s {\n  border: 1px solid %s;\n}\n" % (_MARKER, selectors, border)


def merged_qss(existing) -> str:
    """*existing* plus the check-box block, added once."""
    existing = existing or ""
    if _MARKER in existing:
        return existing
    return (existing + "\n" if existing else "") + checkbox_qss()


def install_checkbox_contrast():  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415

    window = FoamGui.getMainWindow()
    if window is None:
        raise RuntimeError(tr("main window is unavailable"))
    sheet = window.styleSheet()
    merged = merged_qss(sheet)
    if merged != sheet:
        window.setStyleSheet(merged)
    return window


#: FoamCAD's window-layout preferences (the ribbon keeps its own keys in the same group).
LAYOUT_PREFS = "User parameter:BaseApp/Preferences/Mod/FoamCAD/Layout"
TREE_PREFS = "User parameter:BaseApp/Preferences/TreeView"
#: BUG-2814: set once the stock Report dock has been hidden on the first start; from then on the window's own
#: saved dock state decides (Display > Panels > Report View shows it, and a second press hides it).
REPORT_DEFAULT_KEY = "ReportHiddenByDefault"
#: BUG-2887: set once the theme pack's tree font size has been handed back to the interface font.
TREE_FONT_KEY = "TreeFontFollowsInterface"
#: The tree font size (pt) the stock dark theme pack writes; the interface itself is 9 pt.
THEME_TREE_FONT = 11


def tree_font_reset(font_size, done) -> bool:
    """BUG-2887: whether the tree's font size preference is the theme pack's, to be handed back to the interface
    font (0 = follow it). Once only, and never a size the pack did not write (a size the user chose stays)."""
    return not done and int(font_size or 0) == THEME_TREE_FONT


def apply_default_layout(window=None):  # pragma: no cover - GUI
    """The first-start layout: the 3D view keeps the height (BUG-2814) and the tree reads in the interface font
    size (BUG-2887). Each is done once; what the user changes afterwards is kept by the window's saved state."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415
    from PySide import QtWidgets  # noqa: PLC0415

    window = window or FoamGui.getMainWindow()
    prefs = FoamApp.ParamGet(LAYOUT_PREFS)
    done = []
    if not prefs.GetBool(REPORT_DEFAULT_KEY, False):
        # The Report dock took 210 px of a 768 px screen (canvas 46% of the height). Its messages are also in the
        # status bar, and Display > Panels > Report View shows the report (the Named Regions panel's Report tab).
        from .ribbon import DOCK_CONTROLS, find_dock  # noqa: PLC0415

        report = find_dock(*DOCK_CONTROLS["report-view"])
        if report is not None:
            report.hide()
            prefs.SetBool(REPORT_DEFAULT_KEY, True)
            done.append("report")
    tree_params = FoamApp.ParamGet(TREE_PREFS)
    if tree_font_reset(tree_params.GetInt("FontSize", 0), prefs.GetBool(TREE_FONT_KEY, False)):
        tree_params.SetInt("FontSize", 0)  # 0: the tree follows the interface font from now on
        size = QtWidgets.QApplication.font().pointSizeF()
        for tree in window.findChildren(QtWidgets.QTreeWidget):
            if tree.metaObject().className() == "Gui::TreeWidget" and size > 0:
                font = tree.font()
                font.setPointSizeF(size)
                tree.setFont(font)
        done.append("tree font")
    prefs.SetBool(TREE_FONT_KEY, True)
    return done


#: BUG-4627: the dock area Display > Panels > Reset Layout puts each dock it knows in, by objectName or title. A dock
#: not listed keeps its area and is only docked again if it floats.
DEFAULT_DOCK_AREAS = {
    "FoamCADRibbon": "top",
    "FoamCADStructure": "left", "FoamCADOptions": "left", "Tasks": "left",  # BUG-4636: Tasks tabbed with Structure
    "FoamCADNamedRegions": "bottom", "FoamCADPairs": "bottom", "FoamCADRuler": "bottom",
    "Report view": "bottom", "Python console": "bottom",
}
#: The width (px) of the left and right dock areas after a reset; the Structure dock's own minimum is 275.
RESET_DOCK_WIDTH = 300
#: The stock group that keeps the saved window state (``MainWindowState``).
MAIN_WINDOW_PREFS = "User parameter:BaseApp/Preferences/MainWindow"


def default_dock_area(name, title=""):
    """The area ('top', 'left', 'bottom') a reset puts the dock *name* (or *title*) in; None to leave it."""
    return DEFAULT_DOCK_AREAS.get(str(name or "")) or DEFAULT_DOCK_AREAS.get(str(title or ""))


def right_panels(window):  # pragma: no cover - GUI
    """The panels in the right dock area: FoamCAD's docks with no area of their own; Tool Guides stands beside them."""
    from PySide import QtCore, QtWidgets  # noqa: PLC0415

    return [dock for dock in window.findChildren(QtWidgets.QDockWidget)
            if dock.objectName().startswith("FoamCAD") and dock.objectName() != "FoamCADToolGuides"
            and dock.objectName() not in DEFAULT_DOCK_AREAS and not dock.isFloating()
            and window.dockWidgetArea(dock) == QtCore.Qt.RightDockWidgetArea]


def add_right_dock(window, dock, front=True):  # pragma: no cover - GUI
    """PLAN-038 F-13-1: put a new panel in the right area as a tab with the panels that are there. One under the other
    their minimum heights added up and pushed the window past the screen. ``front``: show it before the others."""
    from PySide import QtCore  # noqa: PLC0415

    others = [other for other in right_panels(window) if other is not dock]
    window.addDockWidget(QtCore.Qt.RightDockWidgetArea, dock)
    if others:
        window.tabifyDockWidget(next((o for o in others if not o.isHidden()), others[0]), dock)
        if front:
            dock.show()
            dock.raise_()


def on_closed(dock, clear):  # pragma: no cover - GUI
    """Call ``clear()`` when *dock* is closed; not when another tab covers it (``visibilityChanged`` says both)."""
    dock.visibilityChanged.connect(lambda visible: clear() if not visible and dock.isHidden() else None)


def toggle_dock(dock):  # pragma: no cover - GUI
    """Show or hide *dock*; one that another tab covers comes to the front instead of being hidden."""
    covered = dock.isVisible() and dock.visibleRegion().isEmpty()
    dock.setVisible(covered or not dock.isVisible())
    dock.raise_()


def reset_layout(window=None):  # pragma: no cover - GUI
    """BUG-4627: the default window layout, live, and no saved state to bring the old one back at the next start.

    Floating docks are docked again, the docks FoamCAD places go back to their areas (the ribbon on top, Structure
    with Options below it on the left), the Report is hidden as on the first start, and the left and right areas
    get their normal width so the 3D view has the rest. Not a model change: no undo step."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415
    from PySide import QtCore, QtWidgets  # noqa: PLC0415

    from .ribbon import DOCK_CONTROLS, find_dock  # noqa: PLC0415
    from .statusbar import user_message  # noqa: PLC0415

    window = window or FoamGui.getMainWindow()
    areas = {"top": QtCore.Qt.TopDockWidgetArea, "left": QtCore.Qt.LeftDockWidgetArea,
             "bottom": QtCore.Qt.BottomDockWidgetArea}
    docks = [dock for dock in window.findChildren(QtWidgets.QDockWidget) if dock.parentWidget() == window]
    for dock in docks:
        hidden = dock.isHidden()
        if dock.isFloating():
            dock.setFloating(False)
        wanted = default_dock_area(dock.objectName(), dock.windowTitle())
        if wanted and window.dockWidgetArea(dock) != areas[wanted]:
            window.addDockWidget(areas[wanted], dock)
        dock.setHidden(hidden)
    panels = right_panels(window)
    shown = [dock for dock in panels if not dock.isHidden()]
    for dock in panels[1:]:  # F-13-1: a stacked right area becomes one group of tabs
        window.tabifyDockWidget(panels[0], dock)
    for dock in panels:
        dock.setHidden(dock not in shown)
    if shown:
        shown[0].raise_()
    structure = window.findChild(QtWidgets.QDockWidget, "FoamCADStructure")
    options = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    if structure is not None:
        structure.show()
        structure.raise_()
        if options is not None:
            hidden = options.isHidden()
            window.splitDockWidget(structure, options, QtCore.Qt.Vertical)
            options.setHidden(hidden)
        tasks = window.findChild(QtWidgets.QDockWidget, "Tasks")
        if tasks is not None:  # BUG-4636
            from .layout_context import place_tasks_beside_structure  # noqa: PLC0415
            place_tasks_beside_structure(window, tasks)
    report = find_dock(*DOCK_CONTROLS["report-view"])
    if report is not None:
        report.hide()
    sized = {}

    def widths():
        # the left area takes Structure's width; the right one the first shown dock's
        for area, side in ((QtCore.Qt.LeftDockWidgetArea, "left"), (QtCore.Qt.RightDockWidgetArea, "right")):
            shown = [dock for dock in docks if dock.isVisible() and not dock.isFloating()
                     and window.dockWidgetArea(dock) == area]
            if structure is not None and structure in shown:
                shown.remove(structure)
                shown.insert(0, structure)
            if shown:
                window.resizeDocks(shown[:1], [RESET_DOCK_WIDTH], QtCore.Qt.Horizontal)
                sized[side] = shown[0].objectName()

    def fit():
        widths()  # again once the moves above are laid out
        screen = window.screen().availableGeometry()
        if window.height() > screen.height() or window.width() > screen.width():  # F-13-1: stacked panels pushed it
            maximized = window.isMaximized()
            window.showNormal()
            window.setGeometry(screen.adjusted(40, 60, -40, -40))
            if maximized:
                window.showMaximized()

    widths()
    QtCore.QTimer.singleShot(0, fit)
    FoamApp.ParamGet(MAIN_WINDOW_PREFS).RemString("MainWindowState")
    user_message(tr("Window layout reset to the default\n"))
    return {"docks": len(docks), "sized": sized}


__all__ = ["DEFAULT_DOCK_AREAS", "FOAMCAD_DOCKS", "LAYOUT_PREFS", "MAIN_WINDOW_PREFS", "RESET_DOCK_WIDTH",
           "UNCHECKED_BORDER", "add_right_dock", "apply_default_layout", "checkbox_qss", "contrast_ratio", "default_dock_area",
           "install_checkbox_contrast", "merged_qss", "on_closed", "reset_layout", "right_panels",
           "toggle_dock", "tree_font_reset"]
