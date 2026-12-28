# SPDX-License-Identifier: LGPL-2.1-or-later
"""SpaceClaim-aligned FoamCAD ribbon built over registered QActions (GP4).

The ribbon is a Qt shell, never an alternate command implementation.  Existing
FoamCAD actions are triggered by name; application-only controls call
small presentation helpers.  In Advanced and Developer modes the six legacy
FoamCAD toolbars stay available alongside it.
"""

from __future__ import annotations

import os
import sys
import time

import FoamApp
import FoamGui

from . import i18n
from . import icon_cache as _icon_cache
from .idle_gate import release as _gate_release
from .native_tasks import in_command as in_native_command, run_command
from . import tool_guidance
from .ribbon_spec import (DRAFT_SELECTION_NEEDS, RIBBON_SPEC, TAB_BY_LABEL, WORKBENCH_TO_TAB, compact_design_spec,
                          draft_object_kinds, draft_selection_problem)
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


RIBBON_NAME = "FoamCADRibbon"
QAT_NAME = "FoamCADQuickAccess"
_SHELL = [None]
#: The native workbench a `wb:` button opened (TI-F-004). While it stays
#: active its own toolbars and the menu bar are shown, not suppressed.
_NATIVE_WORKBENCH = [None]

#: Small buttons per column before wrapping. Three, not two: at two rows the
#: widest groups ran off the side of a 1440px window. Narrow windows retain
#: horizontal overflow as a fallback. `build_mockup.py` packs to the
#: same number so the review drawing wraps where the widget wraps.
ROWS = 3

#: Button metrics, in the units the approved mockup states them::
#:
#:     .tbtn{width:56px}  .ic{26px}                 -- a large tile
#:     .sbtn{height:32px} .sbtn .ic{16px}           -- a small row
#:
#: These carry the entire difference between a ribbon and a wall of tiles. The
#: shell used to draw *every* control as text-under-icon at 62x48, large and
#: small alike, so a group three deep stood 150px tall, a large button spanning
#: those three rows floated in the middle of them, and a label like "Compare
#: Revisions" -- unwrapped, unbounded -- stretched its button to twice the width
#: of its neighbours. The drawing everyone reviewed showed none of that.
_LARGE_WIDTH = 56
_LARGE_ICON = 26
_SMALL_HEIGHT = 32
_SMALL_ICON = 16

# These are child QActions of Std_DrawStyle, not command-manager commands.
_ACTION_ONLY_DRAW_STYLES = frozenset((
    "Std_DrawStyleAsIs", "Std_DrawStylePoints", "Std_DrawStyleWireframe",
    "Std_DrawStyleHiddenLine", "Std_DrawStyleNoShading",
    "Std_DrawStyleShaded", "Std_DrawStyleFlatLines",
))


def _qt():
    try:
        from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415
    except ImportError:  # pragma: no cover - older shim
        from PySide import QtCore, QtGui  # type: ignore[no-redef]  # noqa: PLC0415

        QtWidgets = QtGui
    return QtCore, QtGui, QtWidgets


#: BUG-4693: names the whole-window QAction sweep did not find. A button whose command never gets an action made every
#: enable-state refresh walk every QAction in the window again; that walk met a dead object and crashed (0xC0000005 at
#: `findChildren`). A name is swept for once; the command's own action is still asked for on every refresh. Cleared when
#: a found action dies with its workbench (`_iter_refresh_button_actions`).
_SWEPT_MISSING: set = set()


def _command_action(name, fallback_actions=None):  # pragma: no cover - GUI
    try:
        command = FoamGui.Command.get(name)
        actions = command.getAction() if command is not None else []
        if actions:
            return actions[0]
    except Exception:  # noqa: BLE001 - fallback to QObject lookup
        pass
    if name in _SWEPT_MISSING:
        return None
    QtCore, QtGui, _ = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    if fallback_actions is None:
        fallback_actions = {}
    if 'index' not in fallback_actions:
        index = {}
        # Named actions only: PySide parents every wrapper findChildren
        # returns to the main window for the session, so an unfiltered sweep
        # kept each transient dock's unnamed toggle action alive.
        named = QtCore.QRegularExpression('.')
        for action in window.findChildren(QtGui.QAction, named):
            index.setdefault(action.objectName(), action)
        fallback_actions['index'] = index
    found = fallback_actions['index'].get(name)
    if found is None:
        _SWEPT_MISSING.add(name)
    return found


def _icon(key):  # pragma: no cover - GUI
    """A stock icon key, or an extension's absolute SVG/PNG path (ADR-EXT-001)."""
    _, QtGui, _ = _qt()
    if not key:
        return QtGui.QIcon()
    return _icon_cache.get(key)  # PLAN-019 rule 3: one shared, pre-decoded QIcon per key


def _mode() -> str:
    policy = getattr(FoamApp, "__foamcad_policy__", None)
    return str(getattr(getattr(policy, "mode", None), "value", "standard"))


def _face_the_sketch(gui_document):  # pragma: no cover - GUI
    """Point the camera square-on at the sketch now being edited (R5 P13).

    This is what `Sketcher_ViewSketch` does, and all it does: the stock command
    reads the editing transform off the GUI document and hands its rotation to
    the view, and nothing else. P13 asks for that to happen on entering sketch
    mode rather than as a separate command the user has to know to press, so the
    behaviour is folded in here rather than reimplemented -- same transform,
    read the same way, from the same place.

    Camera state only. Nothing is written to the document and nothing is saved,
    so a failure costs the user a view angle rather than an edit; the mode
    switch reports success without it, because the edit did open.
    """
    editing = FoamGui.editDocument()
    if editing is None:
        return False
    try:
        view = gui_document.activeView()
        placement = FoamApp.Placement(editing.EditingTransform)
        view.setCameraOrientation(placement.Rotation.Q)
        _show_whole_sketch(gui_document, view)
    except Exception as exc:  # noqa: BLE001 - a view angle is not the edit
        FoamApp.Console.PrintLog(
            f"[FoamCAD] Sketch Mode: kept the current view ({exc})\n"
        )
        return False
    return True


def _show_whole_sketch(gui_document, view):  # pragma: no cover - GUI
    """BUG-5205: a sketch opened again with part of it outside the view looked deleted: fit the view then."""
    sketch = getattr(gui_document.getInEdit(), "Object", None)
    shape = getattr(sketch, "Shape", None)
    if shape is None or shape.isNull():
        return  # a new sketch: the view stays
    box, (width, height) = shape.BoundBox, view.getSize()
    for x in (box.XMin, box.XMax):
        for y in (box.YMin, box.YMax):
            for z in (box.ZMin, box.ZMax):
                px, py = view.getPointOnViewport(FoamApp.Vector(x, y, z))
                if not (0 <= px <= width and 0 <= py <= height):
                    view.fitAll()
                    return


def _leave_to_3d(gui_document):
    """3D Mode: leave the sketch in edit, then an axonometric fit-all view.

    BUG-3000: leaving the edit straight from the ribbon click ran the sketch's own "Sketch recompute" transaction,
    an undo step for no model change. As Extrude Region does (BUG-2770), the document is rebuilt first through the
    facade (DOC.RECOMPUTE records no undo step) and the edit is left once that rebuild was applied."""
    from PySide import QtCore

    left = [False]

    def show(view=None):
        view = view or gui_document.activeView()
        if not hasattr(view, "viewAxonometric"):
            # BUG-4242: a drawing page (or another 2D window) is the active view: bring the 3D view forward first
            FoamGui.activateView("Gui::View3DInventor", True)
            view = gui_document.activeView()
        view.viewAxonometric()
        view.fitAll()

    def leave(_result=None):
        if left[0]:
            return
        left[0] = True
        try:
            if gui_document.getInEdit() is not None:
                gui_document.resetEdit()
        except Exception:  # noqa: BLE001 - the edit may have ended meanwhile
            pass
        try:
            show()
        except Exception:  # noqa: BLE001 - the view closed meanwhile
            pass

    try:
        in_edit = gui_document.getInEdit() is not None
    except Exception:  # noqa: BLE001 - there may be no active edit
        in_edit = False
    if not in_edit:
        show()
        return True

    def rebuild_then_leave():
        from .native_tasks import recompute_scheduled

        if recompute_scheduled(gui_document.Document, then=leave, label="3D Mode") is None:
            leave()

    QtCore.QTimer.singleShot(0, rebuild_then_leave)
    return True


def _custom(action: str):  # pragma: no cover - GUI
    """Run presentation-only actions encoded with the ``ui:`` prefix."""
    key = action.partition(":")[2]
    window = FoamGui.getMainWindow()
    if key == "options":
        from .options_host import toggle_options

        return toggle_options()
    if key == "structure":
        from .structure import toggle_structure

        return toggle_structure()
    if key == "properties":
        return _toggle_property_view()
    if key == "reset-layout":
        from .dock_style import reset_layout

        return reset_layout(window)
    if key == "preferences":
        return FoamGui.showPreferences("FoamCAD", 0)  # D-13: our page
    if key == "mode-switch":
        return _choose_mode()
    if key == "import-report":
        # TI-E-016: created on demand (empty state), not only after an import.
        from .panel_document import toggle_import_report

        return toggle_import_report()
    if key == "report-view":
        # The report view now lives as the first tab of the Named Regions
        # panel, so its own dock is empty and toggling it would show nothing.
        return _toggle_report()
    if key in ("selection-view", "python-console"):
        # Dock windows, not commands: MainWindow.cpp hands them to
        # DockWindowManager, so they are toggled and never "run". Spelled out
        # rather than `key in DOCK_CONTROLS` so the dispatch a reader (and
        # ribbon_coverage_check) sees in this function is the dispatch that
        # happens; the names themselves still come from the one table.
        return _toggle_dock(*DOCK_CONTROLS[key])
    if key == "inspect-dock":
        from .panel_query import show_query_panel

        return show_query_panel()
    if key.startswith("analysis-"):
        from .panel_query import show_analysis_view

        return show_analysis_view(key.partition("-")[2])
    if key in (
        "color-by-region", "show-unassigned", "isolate-domain", "interface-xray"
    ):
        from .region_display import run as run_region_display

        return run_region_display(key)
    if key.startswith("validate-"):
        from .panel_publish import show_publish_panel, validate_package

        dock = show_publish_panel()
        result = validate_package(dock)
        if hasattr(dock, "_foamcad_category"):
            category = key.replace("validate-", "").replace("-", " ").title()
            # TI-F-008: the category list names this one "Units & CS".
            dock._foamcad_category.setCurrentText({"Units": "Units & CS"}.get(category, category))
        return result
    if key in ("sketch-mode", "3d-mode"):
        gui_document = FoamGui.activeDocument()
        if gui_document is None:
            FoamApp.Console.PrintWarning("[FoamCAD] no active document for mode switch\n")
            return None
        if key == "3d-mode":
            return _leave_to_3d(gui_document)

        selected = FoamGui.Selection.getSelection()
        sketches = [
            obj for obj in selected
            if str(getattr(obj, "TypeId", "")).startswith("Sketcher::")
        ]
        if len(sketches) != 1:
            # Use the same support picker for a selected face or datum plane.
            # Creation still crosses the governed CAD command boundary.
            return FoamGui.runCommand("FoamCAD_CreateSketch")
        try:
            if gui_document.getInEdit() is not None:
                gui_document.resetEdit()
        except Exception:  # noqa: BLE001
            pass
        if not gui_document.setEdit(sketches[0].Name):
            FoamApp.Console.PrintWarning(
                f"[FoamCAD] Sketch Mode: {sketches[0].Name} refused native edit mode\n"
            )
            return None
        _face_the_sketch(gui_document)
        return True
    FoamApp.Console.PrintWarning(
        f"[FoamCAD] {key.replace('-', ' ').title()} is proposed and has no certified handler in this build\n"
    )
    return None


#: Ribbon controls whose whole job is to show a dock FoamCAD owns, and every
#: spelling that dock is known to answer to. `MainWindow.cpp` registers these
#: with `DockWindowManager` under `Std_*` names, but the widget that reaches the
#: window carries a *display* objectName -- measured, the report view answers to
#: ``"Report view"`` and not to ``"Std_ReportView"`` at all. Looking for only
#: the registered name found nothing and `_toggle_dock` returned None without a
#: word, so the button had been dead for as long as it had existed.
DOCK_CONTROLS = {
    "report-view": ("Std_ReportView", "Report view", "Report View"),
    "selection-view": ("Std_SelectionView", "Selection view", "Selection View"),
    "python-console": ("Std_PythonView", "Python console", "Python Console"),
}


def _normalise(value: str) -> str:
    return str(value or "").replace(" ", "").replace("_", "").lower()


def find_dock(*candidates):  # pragma: no cover - GUI
    """Find a dock by objectName *or* window title, tolerant of spelling.

    Matching on both is deliberate: the registered name and the name the widget
    ends up carrying are not the same string, and which one a build uses is not
    something the ribbon should have to know.
    """
    _, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    wanted = {_normalise(candidate) for candidate in candidates}
    for dock in window.findChildren(QtWidgets.QDockWidget):
        if _normalise(dock.objectName()) in wanted:
            return dock
        if _normalise(dock.windowTitle()) in wanted:
            return dock
    return None


def _toggle_dock(*candidates):  # pragma: no cover - GUI
    dock = find_dock(*candidates)
    if dock is None:
        # Said out loud. A control that quietly does nothing is worse than one
        # that reports it cannot: the first looks like it worked.
        from .statusbar import user_warning

        user_warning(tr("[FoamCAD] no dock in this build answers to {candidates!r}\n").format(candidates=candidates))
        return None
    dock.setVisible(not dock.isVisible())
    dock.raise_()
    return dock


def _toggle_report():  # pragma: no cover - GUI
    """BUG-2861: Report View shows the report, and hides it when it is already showing.

    The one report widget is either still in its own dock or moved into the Named Regions panel's Report
    tab; a second press hides the dock that shows it, so the control is a toggle like every other one here."""
    _, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    view = window.findChild(QtWidgets.QTextEdit, "Report view") if window is not None else None
    if view is not None and view.isVisible():
        host = view.parent()
        while host is not None and not isinstance(host, QtWidgets.QDockWidget):
            host = host.parent()
        if host is not None:
            host.hide()
            return host
    from .panel import show_report_tab

    dock = show_report_tab()
    if view is not None and not view.isVisible():
        # the widget stayed in its own (hidden) dock: the Named Regions panel took it only when it was created
        source = find_dock(*DOCK_CONTROLS["report-view"])
        if source is not None and source.widget() is view:
            source.show()
            source.raise_()
            return source
    return dock


def _toggle_property_view():  # pragma: no cover - GUI
    """Toggle whichever dock hosts FoamCAD's property editor (TI-D-004).

    No dock name is reliable here: the editor normally sits in the native
    combo view (objectName "Model"), which the Structure dock empties of its
    tree and hides, and the standalone "Property view" dock is off by default.
    So find the editor widget itself and toggle the dock that holds it.
    """
    QtCore, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADProperties")
    if dock is None:
        editor = next(
            (w for w in window.findChildren(QtWidgets.QWidget)
             if w.metaObject().className() == "Gui::PropertyView"),
            None,
        )
        if editor is None:
            return _toggle_dock("Property view")
        # With the Structure dock installed the combo view is a hidden plain
        # widget, not a dock, so rehost the stock editor in a dock of its own.
        dock = QtWidgets.QDockWidget(tr("Properties"), window)
        dock.setObjectName("FoamCADProperties")
        dock.setWidget(editor)
        editor.show()
        from .dock_style import add_right_dock  # noqa: PLC0415

        add_right_dock(window, dock)
        dock.show()
        dock.raise_()
    else:
        from .dock_style import toggle_dock  # noqa: PLC0415

        toggle_dock(dock)
    return dock


def show_property_view():  # pragma: no cover - GUI
    """Show the property editor's dock (never hide it), in front of the docks it is tabbed with."""
    dock = FoamGui.getMainWindow().findChild(_qt()[2].QDockWidget, "FoamCADProperties")
    if dock is None or not dock.isVisible():
        return _toggle_property_view()
    dock.raise_()
    return dock


_ZOOM_MESSAGES = {"Std_ViewZoomIn": "ZoomIn", "Std_ViewZoomOut": "ZoomOut"}


def _run(action: str):  # pragma: no cover - GUI
    if action.startswith("ui:"):
        return _custom(action)
    if action.startswith("wb:"):
        _NATIVE_WORKBENCH[0] = action.partition(":")[2]
        result = FoamGui.activateWorkbench(_NATIVE_WORKBENCH[0])
        _show_native_workbench()
        return result
    if action in _ZOOM_MESSAGES:
        # Std_ViewZoomIn/Out act only while the 3D view has keyboard focus,
        # and clicking the ribbon takes it; send the view message directly.
        return FoamGui.SendMsgToActiveView(_ZOOM_MESSAGES[action])
    if action in _ACTION_ONLY_DRAW_STYLES:
        # Std_DrawStyle creates these children; only the parent is registered
        # with FoamCAD's command manager. Resolve again at click time because
        # workbench changes can replace the action objects.
        _command_action("Std_DrawStyle")
        style = _command_action(action)
        if style is None or not style.isEnabled():
            FoamApp.Console.PrintWarning(
                f"[FoamCAD] draw style {action} is unavailable in this view\n"
            )
            return None
        style.trigger()
        return True
    if action == _AXIS_CROSS and not FoamGui.Command.get(action).getAction():
        # runCommand would reach the same unguarded isActive() (BUG-103).
        view = _axis_cross_view()
        if view is None:
            FoamApp.Console.PrintWarning(f"[FoamCAD] action {action} needs an active 3D view\n")
            return None
        view.setAxisCross(not view.hasAxisCross())
        return True
    if not action_availability(action)[0]:
        _explain_unavailable(action)
        return None
    if action in ("Std_PerspectiveCamera", "Std_OrthographicCamera"):
        result = FoamGui.runCommand(action, 1)  # these only act on item 1
        after_command()  # BUG-3654: a camera change raises no signal the ribbon follows; show the mode now
        return result
    if action == "Draft_Split":
        from .commands_drafting import route_split_through_facade  # noqa: PLC0415

        route_split_through_facade()
    if action == "Sketcher_MapSketch":
        from .sketch_attach import attach_selected  # noqa: PLC0415

        if attach_selected():  # BUG-3347: the selected sketch goes onto the other selected references
            return True
    if action == "Std_DlgCustomize":
        from .shortcuts import open_stock_customize  # noqa: PLC0415

        return open_stock_customize() is not None  # BUG-3487: Esc and Close close it
    from .sketch_tools import drop_constraint_picks  # noqa: PLC0415

    drop_constraint_picks(action)  # BUG-3815: a list-picked constraint is no input for these tools
    return run_command(action)  # PLAN-019 P7-NAT: brokered families recompute in the pool


#: StdCmdAxisCross::isActive() dereferences its QAction unguarded, and FoamCAD
#: creates that only when a toolbar or menu adds the command -- the ribbon's
#: Axes button never does, so asking it raised an access violation on every
#: refresh tick (BUG-103). Python cannot create a C++ command's QAction.
_AXIS_CROSS = "Std_AxisCross"


def _axis_cross_view():  # pragma: no cover - GUI
    """The active 3D view, the one condition StdCmdAxisCross::isActive tests."""
    view = FoamGui.activeView() if FoamGui.ActiveDocument is not None else None
    return view if hasattr(view, "hasAxisCross") else None


def _registered_enabled(name):
    """A registered command need not have a toolbar QAction yet."""
    try:
        command = FoamGui.Command.get(name)
        if command is not None and name == _AXIS_CROSS and not command.getAction():
            return _axis_cross_view() is not None
        return command is not None and command.isActive()
    except Exception:
        return False


#: Tooltips for ribbon controls that run no registered command (`ui:` actions).
UI_TOOLTIPS = {
    "ui:analysis-free-edges": "Lists the open boundaries (edges used by one face) in the Inspect panel; "
                              "choosing a row selects its edges in the view",  # D-B048-6
    # BUG-2861: what each Display > Panels control does, not only its label
    "ui:report-view": "Shows or hides the Report (messages and warnings): the Report tab in the Named Regions panel",
    "ui:structure": "Shows or hides the Structure panel: the model tree with its Layers, Selection, Groups and "
                    "Views tabs",
    "ui:options": "Shows or hides the Options panel, where the active tool's values are typed",
    "ui:properties": "Shows or hides the Properties panel of the selected object",
    "ui:selection-view": "Shows or hides the Selection view, which lists every selected object and sub-element",
    "ui:reset-layout": "Puts the panels back where FoamCAD starts them: the ribbon on top, Structure and Options on "
                       "the left at their normal width, the stock Report view hidden. Other open panels (Properties, "
                       "Selection view, Named Regions) are docked again but stay open. The next start opens the same "
                       "way",  # M7 D-B071-4
    # PLAN-021 A5-12: what Activate adds; FoamCAD's own assembly tools do not need it
    "Assembly_ActivateAssembly": ("Puts the assembly in edit mode for the stock Assembly tools (mouse drag of parts "
                                  "with the native solver, stock joints). FoamCAD's own Assembly tools work without it; "
                                  "Move > Drag component drags with the mouse in one undo step."),
}


def _rich_tip(name, label):
    """D-12: label, shortcut, then description -- FoamCAD's own tooltip layout
    (`Action::createToolTip`) for a command whose QAction does not exist yet."""
    info = {}
    if name.startswith("wb:"):
        info = {"toolTip": f"Switch to FoamCAD's {label} workbench and its native tools"}
    elif name in UI_TOOLTIPS:
        info = {"toolTip": UI_TOOLTIPS[name]}
    elif not name.startswith("ui:"):
        try:
            command = FoamGui.Command.get(name)
            info = command.getInfo() if command is not None else {}
        except Exception:  # noqa: BLE001 - not registered: the label is all there is
            info = {}
    purpose = tool_guidance.purpose(name)
    # PLAN-034 D16 a: the tool's one purpose line where one is written, else the command's own tip
    tip = tr(purpose) if purpose else str(info.get("toolTip") or "").strip()
    shortcut = str(info.get("shortcut") or "").strip()
    if not tip or tip == label:
        return label + (f" ({shortcut})" if shortcut else "")
    return tool_guidance.ribbon_tip(label, tip, shortcut, _f1_more(name))


def _f1_more(name):
    """PLAN-034 D16 a: the last line of a ribbon tip. F1 over the button opens the command's help
    (command_help), which knows the commands of ribbon_spec, not those of an extension tab."""
    return "" if name in _EXTENSION_COMMANDS else tr("F1: more")


#: the purpose tips already built, by (command, label): `_own_tip` runs on the refresh timer, and a command's
#: getInfo is not asked again for a tip that cannot have changed. Emptied when the language changes.
_PURPOSE_TIPS = {}


def _own_tip(name, label, native_tip):
    """D16 a: an enabled control's tip. With a purpose line: name, the line, shortcut, "F1: more". Without one
    (an extension tab's command, a tool not written up yet): the native action's own tip, plus the F1 line."""
    import html

    if tool_guidance.purpose(name):
        key = (name, label)
        if key not in _PURPOSE_TIPS:
            _PURPOSE_TIPS[key] = _rich_tip(name, label)
        return _PURPOSE_TIPS[key]
    own = native_tip or label
    more = _f1_more(name)
    if more and own.lstrip().startswith("<"):
        return own + f"<p>{html.escape(more)}</p>"
    return own


#: Commands named by admitted extension tabs (ADR-EXT-001).
_EXTENSION_COMMANDS = set()


def _command_registered(name):
    try:
        return FoamGui.Command.get(name) is not None
    except Exception:  # noqa: BLE001 - an unknown name raises in some builds
        return False


_GENERIC_REASON = "not available in the current context — open a document or select what it acts on"


#: STALE-TOOLS section 6: first matching prefix wins, so the exceptions come
#: before the family they belong to.  Each reason says what enables the control;
#: the control also needs a document, which `_unavailable_reason` says first.
_REASON_BY_PREFIX = (
    ("Sketcher_LeaveSketch", "you are not editing a sketch - enter sketch edit first"),
    ("Sketcher_EditSketch", "select a sketch first"),
    ("Sketcher_MapSketch", "select a sketch first"),
    ("Sketcher_MergeSketches", "select two or more sketches first"),
    ("Sketcher_MirrorSketch", "select a sketch first"),
    ("Sketcher_ReorientSketch", "select a sketch first"),
    ("Sketcher_ViewSketch", "select a sketch first"),
    # BUG-4208: command search for "section" finds this sketch tool; say what it is and where the drawing one is.
    ("Sketcher_ViewSection", "this clips the 3D view at a sketch: select a sketch first. For a section of a "
                             "drawing view use Drawing > Section View"),
    ("Sketcher_", "enter sketch edit first (select a sketch, then Edit Sketch)"),
    ("Std_ToggleTransparency", "select a body first"),
    ("Std_RandomColor", "select a body first"),
    ("FoamCAD_Appearance", "select a body first"),
    ("FoamCAD_IsolateSelection", "select what it acts on first"),
    ("Std_DlgMacroExecuteDirect", "open a macro in the editor first"),
)
#: Spreadsheet commands that only need a document stay on the generic reason.
_SPREADSHEET_NEEDS_DOCUMENT_ONLY = ("Spreadsheet_CreateSheet", "Spreadsheet_Import")
#: BUG-4621: with a sheet view active a spreadsheet command is off for its cell selection, not for a missing sheet.
_SHEET_SELECTION_REASON = {
    "Spreadsheet_SetAlias": "select exactly one cell first",
    "Spreadsheet_MergeCells": "select two or more cells first",
    "Spreadsheet_SplitCell": "select one merged cell first",
}


def _has_active_document():
    return getattr(FoamApp, "ActiveDocument", None) is not None


#: BUG-2846: a Sketcher tool that is off while its sketch is already in edit is waiting for geometry.
_SKETCH_GEOMETRY_REASON = "select the sketch geometry it acts on first"
#: PLAN-034 item 14: a tool whose wait is clearer said by name.
_SKETCH_GEOMETRY_REASON_BY_COMMAND = {
    "Sketcher_Symmetry": "select sketch geometry to mirror; Mirror then asks for the mirror line",
}


def _sketch_in_edit():
    """Whether the active view edits a sketch (False when that cannot be read)."""
    try:
        gui_document = getattr(FoamGui, "activeDocument", lambda: None)()
        edited = getattr(gui_document.getInEdit() if gui_document is not None else None, "Object", None)
        return str(getattr(edited, "TypeId", "")).startswith("Sketcher::")
    except Exception:  # noqa: BLE001 - an unreadable edit state gates nothing
        return False


def _sheet_view_active():
    """Whether the active view is a spreadsheet's sheet view (False when that cannot be read)."""
    try:
        return hasattr(FoamGui.activeView(), "getSheet")
    except Exception:  # noqa: BLE001 - no view gates nothing
        return False


def _table_reason(name):
    """The prefix table's reason for `name`, or None when it has no entry."""
    if name.startswith("Spreadsheet_") and name not in _SPREADSHEET_NEEDS_DOCUMENT_ONLY:
        if _sheet_view_active():
            reason = tr(_SHEET_SELECTION_REASON.get(name, "select the cells it acts on first"))
        else:
            reason = tr("open a spreadsheet first (double-click one in the tree)")
    else:
        prefix_why = next(((prefix, why) for prefix, why in _REASON_BY_PREFIX if name.startswith(prefix)), None)
        reason = prefix_why[1] if prefix_why else None
        if prefix_why and prefix_why[0] == "Sketcher_" and _sketch_in_edit():
            reason = tr(_SKETCH_GEOMETRY_REASON_BY_COMMAND.get(name, _SKETCH_GEOMETRY_REASON))
    if reason is None:
        return None
    if name == "Std_DlgMacroExecuteDirect" or _has_active_document():
        return tr(reason)
    return tr("open a document first")


def _own_command(name):
    """The Python command object behind a FoamCAD wrapper that states its own state."""
    from . import commands_display, commands_param, commands_sketchgrid, commands_views  # noqa: PLC0415

    modules = [commands_display, commands_param, commands_sketchgrid, commands_views]
    # BUG-2845 / BUG-2864: Export DXF, the assembly and the drawing commands say why they are off (imported only
    # for their own names: the assembly modules install document observers as they load)
    if name == "FoamCAD_ExportDxf":
        from . import commands_dxf  # noqa: PLC0415
        modules.append(commands_dxf)
    elif name.startswith("FoamCAD_SpaceMouse"):  # D-B062-1 / D-B065-1: the SpaceMouse switches show their state
        from . import commands_spacemouse  # noqa: PLC0415
        modules.append(commands_spacemouse)
    elif name.startswith("FoamCAD_Scene"):  # PLAN-028: Display > Scene toggles
        from . import commands_scenefx  # noqa: PLC0415
        modules.append(commands_scenefx)
    elif name.startswith("FoamCAD_Material"):  # PLAN-034 R4b: the Material tab's commands say why they are off
        from . import commands_material  # noqa: PLC0415
        modules.append(commands_material)
    elif name in ("FoamCAD_DynamicGrid", "FoamCAD_TurntableLive"):  # BUG-4783: these four say why they are off too
        from . import commands_scene_display  # noqa: PLC0415
        modules.append(commands_scene_display)
    elif name in ("FoamCAD_Camera", "FoamCAD_MatchPhotoCamera"):
        from . import commands  # noqa: PLC0415
        modules.append(commands)
    elif name in ("FoamCAD_PairsPanel", "FoamCAD_CfdDataPanel"):
        from . import commands_foammesh  # noqa: PLC0415
        modules.append(commands_foammesh)
    elif name.startswith(("FoamCAD_Assembly", "FoamCAD_Drawing", "FoamCAD_Part", "FoamCAD_Mate")):
        from . import (commands_assembly, commands_assembly_config, commands_assembly_mates,  # noqa: PLC0415
                       commands_assembly_occurrence, commands_assembly_review, commands_assembly_scale,
                       commands_drawing)
        modules += [commands_assembly, commands_assembly_config, commands_assembly_mates,
                    commands_assembly_occurrence, commands_assembly_review, commands_assembly_scale, commands_drawing]
    for module in modules:
        command_type = module.COMMANDS.get(name)
        if command_type is not None:
            return command_type()
    return None


def _command_reason(name):
    """The command's own `unavailable_reason()`, or None (STALE-TOOLS rows 14, 49)."""
    command = _own_command(name) if name.startswith("FoamCAD_") else None
    reason = getattr(command, "unavailable_reason", None)
    why = reason() if reason is not None else None
    return tr(why) if why else None  # "" = the command says it can run


#: BUG-2947: the Drafting snap toggles; each is on while its name is in the snapper's active list.
_SNAP_PREFIX = "Draft_Snap_"


def _snap_reason(name):
    """BUG-2847: why a Drafting snap toggle is off, when the reason is that Snap Lock is off; else None."""
    if not name.startswith(_SNAP_PREFIX) or name == _SNAP_PREFIX + "Lock":
        return None
    active = getattr(getattr(FoamGui, "Snapper", None), "active_snaps", None)
    if active is None or "Lock" in active:
        return None
    return tr("Snap Lock is off; turn Snap Lock on first")


def _snap_checked(name):
    """Whether the Drafting snap ``name`` is on, or None when ``name`` is not a snap or no snapper exists yet."""
    if not name.startswith(_SNAP_PREFIX):
        return None
    snapper = getattr(FoamGui, "Snapper", None)
    active = getattr(snapper, "active_snaps", None)
    return None if active is None else name[len(_SNAP_PREFIX):] in active


#: BUG-3351: the stock Sketcher Snap toggle keeps its state in this parameter (CmdSketcherSnap, default on).
SKETCHER_SNAP_GROUP = "User parameter:BaseApp/Preferences/Mod/Sketcher/Snap"


def _native_toggle_checked(name):
    """Whether a stock toggle with no checkable QAction of its own is on, or None for another command: Drafting
    Construction Mode (BUG-3364, the Draft tray's mode; None before the tray exists) and Sketcher Snap (BUG-3351,
    its parameter)."""
    if name == "Draft_ToggleConstructionMode":
        mode = getattr(getattr(FoamGui, "draftToolBar", None), "isConstructionMode", None)
        return None if mode is None else bool(mode())
    if name == "Sketcher_Snap":
        return bool(FoamApp.ParamGet(SKETCHER_SNAP_GROUP).GetBool("Snap", True))
    if name == "Sketcher_ToggleConstruction":
        return sketcher_construction_checked(sys.modules.get("SketcherGui"))
    # D-B065-2 / D-B066-1 / D-B068-1: the draw style, the axes and the grid of the active view
    if name in _ACTION_ONLY_DRAW_STYLES:
        return draw_style_checked(name, _override_mode())
    if name == _AXIS_CROSS:
        view = _axis_cross_view()
        return None if view is None else bool(view.hasAxisCross())
    if name == "Draft_ToggleGrid":
        grid = getattr(getattr(FoamGui, "Snapper", None), "grid", None)
        return None if grid is None else bool(getattr(grid, "Visible", False))
    return None


#: D-B065-2 / D-B066-1: each Style button and the viewer override mode it sets (View3DInventorViewer::setOverrideMode)
DRAW_STYLE_MODES = {
    "Std_DrawStyleAsIs": "As Is", "Std_DrawStylePoints": "Point", "Std_DrawStyleWireframe": "Wireframe",
    "Std_DrawStyleHiddenLine": "Hidden Line", "Std_DrawStyleNoShading": "No Shading",
    "Std_DrawStyleShaded": "Shaded", "Std_DrawStyleFlatLines": "Flat Lines",
}


def draw_style_checked(name, mode):
    """Whether the Style button *name* is the active view's override *mode* ("" reads as As Is); None without a
    view (pure)."""
    if mode is None or name not in DRAW_STYLE_MODES:
        return None
    return DRAW_STYLE_MODES[name] == (str(mode) or "As Is")


def _override_mode():  # pragma: no cover - GUI
    """The active 3D view's override mode, or None without a 3D view."""
    try:
        view = FoamGui.activeView() if FoamGui.ActiveDocument is not None else None
        return str(view.getViewer().getOverrideMode() or "") if hasattr(view, "getViewer") else None
    except Exception:  # noqa: BLE001 - a drawing page is active
        return None


def sketcher_construction_checked(sketcher_gui):
    """BUG-3789: whether Sketcher's Construction mode is on (new geometry made as construction), from the
    SketcherGui accessor; None when SketcherGui is not loaded or is a build without the accessor."""
    mode = getattr(sketcher_gui, "isConstructionMode", None)
    return None if mode is None else bool(mode())


#: BUG-3654: stock commands whose own checkable QAction says which mode is on (the camera type).
ACTION_STATE_COMMANDS = ("Std_PerspectiveCamera", "Std_OrthographicCamera")


def _action_checked(name, action):
    """The checked state of a stock command's checkable QAction listed in ACTION_STATE_COMMANDS, else None."""
    if name not in ACTION_STATE_COMMANDS or action is None:
        return None
    try:
        return bool(action.isChecked()) if action.isCheckable() else None
    except RuntimeError:  # the action died with its workbench
        return None


def camera_checked(name, camera_type):
    """BUG-3654 (R718): whether the Perspective / Orthographic control is on for the view's *camera_type*
    ("Perspective" or "Orthographic"), else None (pure). The stock camera QActions follow the view only while a
    toolbar or menu holds them, and the ribbon holds neither, so their check never moved."""
    mode = {"Std_PerspectiveCamera": "perspective", "Std_OrthographicCamera": "orthographic"}.get(name)
    if mode is None or not camera_type:
        return None
    return str(camera_type).strip().lower() == mode


def _camera_type():
    """The active 3D view's camera type, or "" without one."""
    try:
        view = FoamGui.activeView() if FoamGui.ActiveDocument is not None else None
        return str(view.getCameraType()) if hasattr(view, "getCameraType") else ""
    except Exception:  # noqa: BLE001 - no 3D view (a drawing page is active)
        return ""


def _command_checked(name):
    """The command's `is_checked()` state for a toggle button, or None for a plain one."""
    if name in ACTION_STATE_COMMANDS:
        return camera_checked(name, _camera_type())
    snap = _snap_checked(name)
    if snap is not None:
        return snap
    native = _native_toggle_checked(name)
    if native is not None:
        return native
    command = _own_command(name) if name.startswith("FoamCAD_") else None
    state = getattr(command, "is_checked", None)
    return bool(state()) if state is not None else None


def _show_checked(control, checked):  # pragma: no cover - GUI
    """BUG-2947: a toggle button or menu entry shows whether it is on; writes only a change (runs on a timer)."""
    if not control.isCheckable():
        control.setCheckable(True)
    if control.isChecked() != checked:
        control.setChecked(checked)


#: BUG-2459: the Drafting selection kinds (ribbon_spec codes) in words, shown translated; the codes stay values.
_KIND_WORDS = {"wire": "wire", "shape": "shape", "dimension": "dimension", "sketch": "sketch"}


def _draft_selection_reason(name):
    """BUG-991: why a Drafting button that needs a selection cannot run on the current one, else ''."""
    if name not in DRAFT_SELECTION_NEEDS:
        return ""
    try:
        kinds = []
        for obj in FoamGui.Selection.getSelection():
            proxy = getattr(getattr(obj, "Proxy", None), "Type", "")
            kinds.append(draft_object_kinds(str(proxy), str(obj.TypeId), getattr(obj, "Shape", None) is not None))
    except Exception:  # noqa: BLE001 - a selection we cannot read gates nothing
        return ""
    problem = draft_selection_problem(name, kinds)
    if problem is None:
        return ""
    case, needs = problem  # BUG-2459: worded here, translated; ribbon_spec stays pure data
    wanted = tr(" or ").join(tr(_KIND_WORDS.get(need, need)) for need in needs)
    if case == "empty":
        return tr("select a {wanted} first").format(wanted=wanted)
    return tr("the selection has no {wanted}; select a {wanted}").format(wanted=wanted)


def _unavailable_reason(name):
    """Why a native command is disabled, as specifically as its IsActive allows."""
    gate = _draft_selection_reason(name)
    if gate:
        return gate
    if name in _EXTENSION_COMMANDS and not _command_registered(name):
        return tr("the add-on that provides this command has not registered it")
    snap = _snap_reason(name)
    if snap is not None:
        return snap
    own = _command_reason(name)
    if own is not None:
        return own
    table = _table_reason(name)
    if table is not None:
        return table
    if name.startswith("Assembly_") and name not in ("Assembly_CreateAssembly",
                                                     "Assembly_ActivateAssembly"):
        # Native Assembly tools are active only while an assembly is in edit
        # mode (UtilsAssembly.isAssemblyCommandActive), not merely selected.
        parts = tr(" with at least two parts") if name == "Assembly_CreateView" else ""
        # PLAN-035 A1: Activate is in the model tree's Assembly actions menu, no longer on the ribbon.
        return tr("activate an assembly{parts} first (model tree: Assembly actions > Activate assembly, or "
                  "double-click it)").format(parts=parts)
    if not _has_active_document():
        return tr("open a document first")  # no command here works without one; say the one thing that is certain
    return tr(_GENERIC_REASON)


def _disabled_tip(name, label, own=None):
    """The command's own tooltip, then the reason it is unavailable now."""
    import html

    reason = _unavailable_reason(name)
    own = own or _rich_tip(name, label)
    if own.lstrip().startswith("<"):
        return tr("{own}<p><i>Unavailable: {escape}</i></p>").format(own=own, escape=html.escape(reason))
    return f"{own}: {reason}"


def action_availability(name):
    """``(enabled, reason)`` for a ribbon route, the answer every entry point shares.

    The ribbon disables a button, Find Command lists the command anyway, and the tree menu hands it
    to FoamCAD; all of them ask here, so the same command is available or not, for the same
    stated reason, wherever it was started from (N9-09, PLAN-015 section 8.1).
    """
    if name.startswith(("ui:", "wb:")):
        return True, ""
    native = _command_action(name)
    try:
        enabled = native is not None and native.isEnabled()
    except RuntimeError:  # the action died with its workbench
        enabled = False
    gate = _draft_selection_reason(name)
    if gate:
        return False, gate
    if enabled or _registered_enabled(name):
        return True, ""
    return False, _unavailable_reason(name)


def _action_label(name):
    """The ribbon's own label for a route, else the command's menu text, else its id."""
    try:
        from .ribbon_spec import iter_buttons
        for _tab, _group, button in iter_buttons():
            if button.action == name:
                return i18n.tr_label(button)
    except Exception:  # noqa: BLE001 - a label is a courtesy, never a reason to fail
        pass
    try:
        text = str(FoamGui.Command.get(name).getInfo().get("menuText") or "")
    except Exception:  # noqa: BLE001 - not registered
        text = ""
    return text.replace("&", "").rstrip(".… ") or name


def _explain_unavailable(name):
    """Say, in the status bar and the console, why a route that was asked to run cannot.

    Find Command lists commands the ribbon has greyed out; choosing one used to print a line in the
    Report view and nothing else, so the search looked broken (BUG-1540).
    """
    from . import statusbar  # noqa: PLC0415

    statusbar.user_warning(tr("[FoamCAD] {action_label} is unavailable: {unavailable_reason}\n").format(
                               action_label=_action_label(name), unavailable_reason=_unavailable_reason(name)))


#: Find Command's key, and the stock command that also owns it. Std_SendToPythonConsole is active
#: whenever exactly one object is selected, and two enabled actions on one sequence make Qt treat the
#: key as ambiguous and fire neither: Ctrl+Shift+P did nothing while a single body was selected
#: (BUG-1541). Find Command is the advertised one, so the stock accelerator is released in the session.
FIND_COMMAND_KEY = "Ctrl+Shift+P"
_STOCK_KEY_CLASHES = ("Std_SendToPythonConsole",)


def release_find_command_key():
    """Clear Find Command's key from stock commands that share it; returns the commands changed.

    Session only: the stock command stays in its menu and keeps working, it just loses the accelerator.
    """
    released = []
    for name in _STOCK_KEY_CLASHES:
        try:
            command = FoamGui.Command.get(name)
            for action in (command.getAction() if command is not None else []):
                if action.shortcut().toString().replace(" ", "").lower() == FIND_COMMAND_KEY.lower():
                    action.setShortcut("")
                    released.append(name)
        except Exception:  # noqa: BLE001 - a stock command that is missing or being rebuilt has nothing to release
            continue
    return released


#: BUG-3694: the stock Assembly commands stay registered with bare one-letter accelerators. Typed with the focus
#: outside the 3D view and outside a text field (the ribbon, after a view click), a search word ran them: "drag
#: component" created two Bill of Materials objects (O, twice). The ribbon and Find Command reach these commands.
_STOCK_LETTER_KEYS = {
    "Assembly_CreateAssembly": "A", "Assembly_CreateBom": "O", "Assembly_CreateJointFixed": "F",
    "Assembly_CreateJointRevolute": "R", "Assembly_CreateJointCylindrical": "C", "Assembly_CreateJointSlider": "S",
    "Assembly_CreateJointBall": "B", "Assembly_CreateJointDistance": "D", "Assembly_CreateJointParallel": "N",
    "Assembly_CreateJointPerpendicular": "M", "Assembly_CreateJointAngle": "X", "Assembly_CreateJointRackPinion": "Q",
    "Assembly_CreateJointScrew": "W", "Assembly_CreateJointGears": "T", "Assembly_CreateJointBelt": "L",
    "Assembly_ToggleGrounded": "G", "Assembly_CreateSimulation": "V", "Assembly_CreateView": "E",
    "Assembly_InsertLink": "I", "Assembly_InsertNewPart": "P", "Assembly_SolveAssembly": "Z",
}


def release_stock_letter_keys():
    """Clear the stock one-letter accelerators of `_STOCK_LETTER_KEYS`; returns the commands changed.

    Session only, and only a key that is still the stock letter: a key the user assigned is kept.
    """
    released = []
    for name, letter in _STOCK_LETTER_KEYS.items():
        try:
            command = FoamGui.Command.get(name)
            for action in (command.getAction() if command is not None else []):
                if action.shortcut().toString().strip().upper() == letter:
                    action.setShortcut("")
                    released.append(name)
        except Exception:  # noqa: BLE001 - a stock command that is missing or being rebuilt has nothing to release
            continue
    return released


def _ensure_grid_command():  # pragma: no cover - GUI
    """Initialize Draft's grid and Snapper without visiting its workbench.

    D-09: DraftTools loads ~200 Draft modules, and the grid is inactive
    without a 3D view, so the import waits for the first document; the
    ribbon's refresh timer then enables the Grid button.
    """
    if _registered_enabled("Draft_ToggleGrid") and hasattr(FoamGui, "Snapper"):
        return True
    if FoamApp.ActiveDocument is None:
        _qt()[0].QTimer.singleShot(1000, _ensure_grid_command)
        return False
    try:
        # DraftTools installs Gui.Snapper and registers Draft_ToggleGrid.
        # Importing only gui_grid would leave Activated() with no Snapper.
        import DraftTools  # noqa: F401, PLC0415
        from .commands_drafting import install_draft_helpers; install_draft_helpers()  # noqa: E702, PLC0415 - BUG-990, PLAN-021 A3-19
    except Exception as exc:  # noqa: BLE001 - keep the rest of the ribbon live
        FoamApp.Console.PrintWarning(f"[FoamCAD] Grid unavailable: {exc}\n")
        return False
    return _registered_enabled("Draft_ToggleGrid") and hasattr(FoamGui, "Snapper")


def _agent_session_tip():
    """Show the document prerequisite and current local session state."""
    document = getattr(FoamApp, "ActiveDocument", None)
    if document is None:
        return tr("Start Agent Session: open a document first")
    from .agent_session import _LIVE  # current GUI session registry

    live = _LIVE.get(document.Name)
    if live is not None and live.started:
        return tr("Local agent session active for {Label} ({session_id})").format(
                   Label=document.Label, session_id=live.session_id)
    return tr("Start a local agent session for {Label}").format(Label=document.Label)


def _draw_style_tip(name, enabled, fallback):
    if name in _ACTION_ONLY_DRAW_STYLES and not enabled:
        return tr("Open a document with a 3D view to change draw style")
    return fallback


def _trigger_current_action(name: str):  # pragma: no cover - GUI
    """Resolve the current command or QAction at click time.

    FoamCAD may recreate workbench toolbar QActions when a workbench is
    activated.  A stale QAction can remain enabled in the ribbon while its
    ``trigger()`` becomes a no-op, which made commands such as Box appear live
    after AssemblyWorkbench activation but open no Options panel.  The command
    manager resolves registered commands; _run handles its QAction-only draw
    style children separately.
    """
    return _run(name)


def variant_live(menu) -> bool:
    """Whether any entry of a menu button's drop-down is enabled (BUG-3071)."""
    if menu is None:
        return False
    try:
        return any(a.isEnabled() for a in menu.actions() if not a.isSeparator())
    except RuntimeError:  # the menu died with its page
        return False


def set_button_enabled(button, primary) -> bool:
    """Enable `button` when its own command is (`primary`) or, for a menu button, when a variant in its drop-down is.

    BUG-3071: disabling a menu button with its primary command made a variant that is valid on its own (Exit
    Isolation under Isolate) unreachable. The primary state is kept on the button: a click on its face while the
    primary is off opens the drop-down instead of running it. Returns the state shown.
    """
    primary = bool(primary)
    button._foamcad_primary_on = primary
    shown = primary or variant_live(getattr(button, "_foamcad_menu", None))
    if button.isEnabled() != shown:
        button.setEnabled(shown)
    return shown


def _click_button(button, name):  # pragma: no cover - GUI
    """The face of a ribbon button: its command, or its drop-down while only a variant is live (BUG-3071)."""
    if getattr(button, "_foamcad_menu", None) is not None:
        primary = _primary_now(button, name)
        if not set_button_enabled(button, primary):
            return None
        if not primary:
            return button.showMenu()
    if name == "Std_ViewFitSelection" and not FoamGui.Selection.getSelection():
        from .statusbar import user_message  # noqa: PLC0415

        user_message(tr("[FoamCAD] Select something to zoom to.\n"))  # M7 D-B063-12: the stock command is silent
        return None
    if name in _ASKS_FIRST:
        return _ask_after_click(name)
    return _launch(name, False)


#: Stock tools that open a modal question at the click (Polygon: how many sides), over a double click's second click.
_ASKS_FIRST = ("Sketcher_CreateRegularPolygon",)
_ASK_TIMER = [None]


def _ask_after_click(name):  # pragma: no cover - GUI
    """Start *name* when the double-click time has passed, so a double click can still be told from a click (OD-1)."""
    QtCore, _QtGui, QtWidgets = _qt()
    timer = _ASK_TIMER[0] = QtCore.QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(lambda: _launch(name, False))
    timer.start(QtWidgets.QApplication.doubleClickInterval())


def _launch(name, stays_open):  # pragma: no cover - GUI
    """OD-1 (owner 2026-12-19): a click starts the tool to close after Done; the second click of a double click
    (which does not start it again) keeps it open after each Done. A stock Draft tool's Continue box is the same."""
    from .options_host import OPENER, launched, run_once  # noqa: PLC0415
    from .sketch_tool_settings import repeat_tool  # noqa: PLC0415

    if _ASK_TIMER[0] is not None:  # another tool, or the second click, before the question came up
        _ASK_TIMER[0].stop()
        _ASK_TIMER[0] = None
    again = repeat_tool(name, stays_open)  # a sketch tool reads its mode when it starts, so it starts again
    drafting = getattr(FoamApp, "activeDraftCommand", None)
    result = None
    OPENER[0] = name
    try:
        if stays_open:
            launched(True)
            if again or name in _ASKS_FIRST:
                result = _trigger_current_action(name)
        else:
            result = run_once(name, _trigger_current_action)
    finally:
        OPENER[0] = ""
    if name.startswith("Draft_") or getattr(FoamApp, "activeDraftCommand", None) is not drafting:
        _draft_continues(stays_open)
    return result


def _draft_continues(stays_open):  # pragma: no cover - GUI
    """OD-1 for a stock Draft tool: its Continue box, and the stored value a panel built later (after its first pick)
    starts from. The box of a panel already closed is a dead widget."""
    command = getattr(FoamApp, "activeDraftCommand", None)
    if command is None:
        return
    feature = getattr(command, "featureName", None)
    if feature:
        from draftutils import params  # noqa: PLC0415 - loaded with the running Draft tool

        if feature in params.PARAM_DICT["Mod/Draft/ContinueMode"]:  # Trimex, Scale, ... have none
            params.set_param(feature, bool(stays_open), "Mod/Draft/ContinueMode")
    bar = getattr(FoamGui, "draftToolBar", None)
    if bar is None:
        return
    bar.continueMode = bool(stays_open)
    try:
        if bar.continueCmd.isEnabled():
            bar.continueCmd.setChecked(bool(stays_open))
    except (AttributeError, RuntimeError):
        pass


def _double_click_filter():  # pragma: no cover - GUI
    """One shared filter: a double click on a tool button keeps that tool open (OD-1)."""
    if _DOUBLE_CLICK[0] is None:
        QtCore, _QtGui, _QtWidgets = _qt()

        class _DoubleClick(QtCore.QObject):
            def eventFilter(self, watched, event):
                if (event.type() == QtCore.QEvent.MouseButtonDblClick
                        and event.button() == QtCore.Qt.LeftButton and watched.isEnabled()):
                    name = getattr(watched, "_foamcad_action_name", "")
                    if name in _ASKS_FIRST:
                        QtCore.QTimer.singleShot(0, lambda: _launch(name, True))  # its question is modal
                        return True
                    if name:
                        _launch(name, True)
                        return True  # the tool is already started by the first click
                return False

        _DOUBLE_CLICK[0] = _DoubleClick()
    return _DOUBLE_CLICK[0]


_DOUBLE_CLICK = [None]


def _primary_now(button, name) -> bool:
    """Is the button's own command available at click time? The stored state waits for the next refresh tick, so a
    click right after a selection would open the drop-down instead of running the command."""
    try:
        if FoamGui.Command.get(name) is not None:
            return bool(_registered_enabled(name) and not _draft_selection_reason(name))
    except Exception:
        pass
    return getattr(button, "_foamcad_primary_on", True)


def _refresh_button_actions(root=None):  # pragma: no cover - GUI
    """Run the whole refresh in one go (see `_iter_refresh_button_actions`)."""
    for _ in _iter_refresh_button_actions(root):
        pass


#: BUG-4495: what `_iter_refresh_button_actions` yields once the buttons on show are done
VISIBLE_DONE = object()


def _iter_refresh_button_actions(root=None):  # pragma: no cover - GUI
    """Re-read every ribbon button's command: is it there, and is it enabled?

    Every page, not just the visible one. Scoping this to `currentWidget()`
    looked like a free saving and was not: a tab the user has not opened yet
    keeps whatever state it was built with, so the first thing they see on
    switching to it is stale. Measured that way, 29 of 35 sketch controls
    disagreed with their own commands.

    Defaults to sweeping the ribbon dock rather than the main window, so the
    tree walk covers 272 buttons and not every widget in the application.

    The cached QAction is reused while it is alive, and state is written only
    when it actually changed -- this runs on a 350ms timer. Re-resolving every
    button every tick would be slow for a real reason: the controls that are
    not registered commands, the seven ``Std_DrawStyle*`` styles among them,
    resolve through a `findChildren(QAction)` sweep of the whole main window.
    A workbench change can delete the C++ action underneath us, which surfaces
    as RuntimeError on first touch; that is the signal to resolve again.
    Missing actions share one fallback QObject index for this sweep. The index
    is discarded afterward so lazy commands/workbench replacements stay live.
    """
    _, _, QtWidgets = _qt()
    if root is None:
        root = _SHELL[0] or FoamGui.getMainWindow()
    if root is None:
        return
    fallback_actions = {}
    buttons = root.findChildren(QtWidgets.QToolButton)
    # BUG-4495: the buttons on show first, then VISIBLE_DONE, so the refresh after an open can stop there
    shown = [b for b in buttons if b.isVisible()]
    for button in shown + [VISIBLE_DONE] + [b for b in buttons if not b.isVisible()]:
        if button is VISIBLE_DONE:
            yield VISIBLE_DONE
            continue
        yield  # BUG-2224: a slice boundary per control, so RefreshTrigger can hand the event loop back
        name = getattr(button, "_foamcad_action_name", "")
        if not name or name.startswith(("ui:", "wb:")):
            continue
        action = getattr(button, "_foamcad_action", None)
        try:
            enabled = None if action is None else action.isEnabled()
        except RuntimeError:  # the action died with its workbench
            action, enabled = None, None
            _SWEPT_MISSING.clear()  # BUG-4693: the new workbench may hold the names the last sweep missed
        if action is None:
            action = _command_action(name, fallback_actions)
            button._foamcad_action = action
            enabled = None if action is None else action.isEnabled()
        _watch_native_action(action)
        label = i18n.tr(getattr(button, "_foamcad_label", "")) or button.text()
        if name == "FoamCAD_StartAgentSession":
            button.setToolTip(_agent_session_tip())
        if action is None:
            # BUG-991: a registered Drafting command without a QAction yet still waits for a selection of its kind
            if _registered_enabled(name) and not _draft_selection_reason(name):
                set_button_enabled(button, True)
                checked = _command_checked(name)  # a toggle shows whether it is on
                if checked is not None:
                    button.setCheckable(True)
                    button.setChecked(checked)
                if name == "FoamCAD_StartAgentSession":
                    button.setToolTip(_agent_session_tip())
                else:
                    if not getattr(button, "_foamcad_rich_tip", None):  # once: this runs on a timer
                        button._foamcad_rich_tip = _rich_tip(name, label)
                    if button.toolTip() != button._foamcad_rich_tip:
                        button.setToolTip(button._foamcad_rich_tip)
                continue
            reason = _unavailable_reason(name)
            if (getattr(button, "_foamcad_primary_on", True) or not getattr(button, "_foamcad_disabled_tip", False)
                    or getattr(button, "_foamcad_reason", reason) != reason):
                button._foamcad_disabled_tip = True  # once: this runs on a timer
                button._foamcad_reason = reason
                button.setToolTip(
                    _agent_session_tip() if name == "FoamCAD_StartAgentSession"
                    else _draw_style_tip(name, False, _disabled_tip(name, label))
                )
            set_button_enabled(button, False)  # a variant's state can change while the primary stays off
            continue
        button._foamcad_disabled_tip = False
        if enabled and _draft_selection_reason(name):
            enabled = False  # BUG-991: a Drafting tool that acts on a selection waits for one of its kind
        # The reason can change while the control stays disabled (a document
        # opens, a sketch closes), so the tip follows it and not only the state.
        reason = None if enabled else _unavailable_reason(name)
        if (getattr(button, "_foamcad_primary_on", None) != enabled
                or getattr(button, "_foamcad_tip_state", None) != enabled
                or getattr(button, "_foamcad_reason", None) != reason):
            button._foamcad_tip_state = enabled
            button._foamcad_reason = reason
            if name != "FoamCAD_StartAgentSession":
                own = _own_tip(name, label, action.toolTip() or action.statusTip())
                button.setToolTip(_draw_style_tip(name, enabled,
                                  own if enabled else _disabled_tip(name, label, own)))
        checked = _command_checked(name)  # BUG-2947: a toggle with a native action shows whether it is on too
        if checked is None:
            checked = _action_checked(name, action)
        if checked is not None:
            _show_checked(button, checked)
        set_button_enabled(button, enabled)  # BUG-3071: writes only a change; a live variant keeps it on
    for menu in root.findChildren(QtWidgets.QMenu):
        for item in menu.actions():
            yield
            _sync_menu_action(item, fallback_actions)


def _menu_entry_tip(name, entry, native, enabled):
    """A dropdown entry's tooltip: its own text, plus why it is off (BUG-360)."""
    own = ""
    if native is not None:
        try:
            own = native.toolTip() or native.statusTip()
        except RuntimeError:  # the action died with its workbench
            own = ""
    own = _own_tip(name, entry.label, own)
    return own if enabled else _disabled_tip(name, entry.label, own)


def _show_menu_tooltips(menu):
    """QMenu hides action tooltips unless asked; the hints are the point."""
    menu.setToolTipsVisible(True)


UNDO_REDO = ("Std_Undo", "Std_Redo")


def sync_undo_redo(commands=None):
    """BUG-2874: set Undo and Redo enabled from the document's undo stack right after an undo or redo.

    The native actions follow the stack on the main window's activity timer, which is put off again while events
    keep coming (150 ms per tick), so after Ctrl+Z the Redo button stayed disabled with a redo step waiting: a
    click on it in that window did nothing (live: 3 of 8 presses, W6/E/live/diag-int/diag2874). Returns the
    commands set."""
    if commands is None:
        registry = getattr(FoamGui, "Command", None)  # absent before the GUI is up
        if registry is None:
            return []
        commands = [(name, registry.get(name)) for name in UNDO_REDO]
    done = []
    for name, command in commands:
        if command is None:
            continue
        try:
            active = bool(command.isActive())
            for action in command.getAction() or ():
                action.setEnabled(active)
        except Exception:  # noqa: BLE001 - a command without an action: the native timer sets it
            continue
        done.append(name)
    return done


def _command_or_none(name):  # pragma: no cover - GUI
    try:
        return FoamGui.Command.get(name)
    except Exception:  # noqa: BLE001 - not a registered command (a ui:/wb: control or a lazy one)
        return None


def sync_ribbon_actions(root=None, visible_only=False):  # pragma: no cover - GUI
    """BUG-2683: set every ribbon command's native action enabled from its command now, as `sync_undo_redo` does
    for Undo/Redo (BUG-2874).

    A document load calls the native ``updateActions(true)``, which makes the 150 ms activity timer skip a tick (and
    again while events keep coming), so the ribbon, which mirrors the native actions, showed buttons disabled for
    ~180 ms after a load had finished and a click there did nothing. *visible_only*: the buttons on show (BUG-3456,
    after each selection). Returns the command names set."""
    _, _, QtWidgets = _qt()
    if root is None:
        root = _SHELL[0] or FoamGui.getMainWindow()
    if root is None:
        return []
    names = sorted({getattr(b, "_foamcad_action_name", "") for b in root.findChildren(QtWidgets.QToolButton)
                    if not visible_only or b.isVisible()} - {""})
    return sync_undo_redo([(n, _command_or_none(n)) for n in names if not n.startswith(("ui:", "wb:"))])


def iter_sync_ribbon_actions(root=None, visible_only=False):  # pragma: no cover - GUI
    """`sync_ribbon_actions` one command per step (BUG-1673: RefreshTrigger slices it after a selection change)."""
    _, _, QtWidgets = _qt()
    if root is None:
        root = _SHELL[0] or FoamGui.getMainWindow()
    if root is None:
        return
    names = sorted({getattr(b, "_foamcad_action_name", "") for b in root.findChildren(QtWidgets.QToolButton)
                    if not visible_only or b.isVisible()} - {""})
    for name in names:
        if not name.startswith(("ui:", "wb:")):
            yield
            sync_undo_redo([(name, _command_or_none(name))])


class RefreshTrigger:
    """Refresh the ribbon's enabled state when the document or selection changes.

    BUG-361: the 350 ms timer only noticed a new document on a later tick, and
    FoamCAD updates its own command actions after the signal, so New Sketch
    read disabled for about a second after New. Document and selection signals
    now run a pass at once and a few settle passes after it, since the native
    actions catch up on their own timer. A burst of signals is one pass, and a
    newer signal supersedes the settle passes of an older one.
    """

    SETTLE_MS = (150, 400, 900)
    #: A selection change waits this long before the first pass, so the click that made it paints the
    #: highlight first and a burst of picks is one pass (BUG-1673); documents refresh at once (BUG-361).
    SELECTION_MS = 40
    #: History, recompute and native-action signals wait this long and run ONE pass without settle passes
    #: (BUG-2224/2226): undo of a big Cut emits dozens of them, and each full pass cost 60-85 ms of IsActive.
    HISTORY_MS = 120
    #: A refresh that returns an iterator is stepped in slices of at most this long (seconds), with the event
    #: loop running in between, so the heartbeat and paints are never starved by a pass.
    SLICE_S = 0.008
    #: BUG-1673: the next slice waits this long (ms). At 1 ms it came due while the click's highlight frame painted
    #: (40-56 ms at 2,000 bodies) and ran in the same event-loop turn, so the whole pass followed the click before
    #: the loop was idle again; 16 ms lets the loop go idle between slices.
    SLICE_GAP_MS = 16
    #: BUG-2683: for this long after a document finished loading, each first pass first sets the native actions
    #: from their commands (`sync`): the native timer keeps putting its update off while the load's events come.
    LOAD_SYNC_S = 2.0
    #: A created document is looked at again this often while it is still being read (Python observers never get
    #: slotFinishRestoreDocument, NEW-1), and given up on after LOAD_TRIES looks (one minute).
    LOAD_RETRY_MS = 10
    LOAD_TRIES = 6000

    def __init__(self, refresh, schedule, clock=time.perf_counter, sync=None, update=None):
        self._refresh = refresh
        self._schedule = schedule  # schedule(delay_ms, callable)
        self._clock = clock
        self._sync = sync
        self._update = update  # BUG-3456: re-tests the commands' IsActive before a selection pass
        self._update_wanted = False
        self._loaded_at = None
        self._created = []  # documents created since the last first pass (BUG-2683)
        self._pending = False
        self._generation = 0
        self._settle_wanted = False
        self._run_token = 0  # a newer pass replaces a half-finished sliced one

    def request(self, delay=0, settle=True, update=False):
        self._generation += 1
        self._settle_wanted = self._settle_wanted or settle
        self._update_wanted = self._update_wanted or update
        if self._pending:
            return
        self._pending = True
        self._schedule(delay, self._first_pass)

    def request_history(self):
        """A history/recompute burst: one deferred, sliced pass (a newer signal joins the pending one)."""
        self.request(self.HISTORY_MS, settle=False)

    def _first_pass(self):
        self._pending = False
        generation = self._generation
        settle, self._settle_wanted = self._settle_wanted, False
        update, self._update_wanted = self._update_wanted, False
        first = None
        if update and self._update is not None:
            # BUG-3456: the native actions follow a selection on their own timer, up to ~1 s later, and a button
            # mirrors its action: a tool picked right after the selection (Mirror after selecting the edges) was
            # still greyed and the click did nothing. The buttons on show are set from their commands first (the
            # native update only starts its 150 ms timer), as after a load (BUG-2683).
            try:
                first = self._update()
            except Exception as exc:  # noqa: BLE001 - the settle passes still follow the native timer
                FoamApp.Console.PrintLog(f"[FoamCAD] ribbon command update: {exc}\n")
            # BUG-1673: an update that returns an iterator is stepped in the pass's slices, ahead of the buttons.
            # Run in one go it re-tested every command on show (40-60 ms at 2,000 occurrences) in one event turn
            # after each selection change, and the view's next frame (the clear's, or the click's highlight)
            # waited behind it and fell into the next click.
            if not hasattr(first, "__next__"):
                first = None
        created, self._created = self._created, []
        for document in created:  # BUG-2683: a document read meanwhile has finished (a synchronous open) or not yet
            try:
                if self._loading(document):
                    self._schedule(self.LOAD_RETRY_MS, lambda d=document: self._watch_load(d, 1))
                else:
                    self._loaded_at = self._clock()
            except Exception:  # noqa: BLE001 - the document was closed meanwhile
                pass
        if (self._sync is not None and self._loaded_at is not None
                and self._clock() - self._loaded_at < self.LOAD_SYNC_S):
            try:
                self._sync()  # BUG-2683
            except Exception as exc:  # noqa: BLE001 - the pass below still mirrors what the native timer set
                FoamApp.Console.PrintLog(f"[FoamCAD] ribbon action sync: {exc}\n")
        self._run(first)
        if settle:
            for delay in self.SETTLE_MS:
                self._schedule(delay, lambda g=generation: self._settle(g))

    def _settle(self, generation):
        if generation == self._generation:
            self._run()

    def _run(self, first=None):
        self._run_token += 1
        self._step(self._run_token, None if first is None else self._after(first))

    def _after(self, first):
        """*first*'s steps, then the refresh's."""
        yield from first
        steps = self._refresh()
        if hasattr(steps, "__next__"):
            yield from steps

    def _step(self, token, steps):
        if token != self._run_token:
            return  # replaced by a newer pass
        try:
            if steps is None:
                steps = self._refresh()
                if not hasattr(steps, "__next__"):
                    return  # a plain refresh ran to completion
            deadline = self._clock() + self.SLICE_S
            for _ in steps:
                if self._clock() >= deadline:
                    self._schedule(self.SLICE_GAP_MS, lambda: self._step(token, steps))
                    return
        except Exception as exc:  # noqa: BLE001 - one bad widget must not end the passes
            FoamApp.Console.PrintLog(f"[FoamCAD] ribbon refresh: {exc}\n")

    def load_finished(self, *_args):
        """BUG-2683: a stepped open has just ended (``open_session.AFTER_OPEN``): set the native actions from their
        commands and mirror them on the buttons in this same event, so the first click after the load (held in
        the queue while the open's last slice and the new view ran) finds the buttons enabled. BUG-4495: only the
        buttons on show (`update`, then the pass up to VISIBLE_DONE): every button took 150-200 ms here; the
        others follow in the sliced pass `request` starts."""
        self._loaded_at = self._clock()
        try:
            sync = self._update if self._update is not None else self._sync
            if sync is not None:
                for _ in sync() or ():  # BUG-1673: a stepped update runs to the end here, in this event
                    pass
            steps = self._refresh()
            for step in steps if hasattr(steps, "__next__") else ():
                if step is VISIBLE_DONE:
                    break  # not sliced up to here: the event loop would run the held click between slices
        except Exception as exc:  # noqa: BLE001 - the passes below still follow the native timer
            FoamApp.Console.PrintLog(f"[FoamCAD] ribbon load sync: {exc}\n")
        self.request()

    load_finished.at_once = True  # BUG-5034: in the open's last event, before the new view is drawn

    @staticmethod
    def _loading(document) -> bool:
        """Whether *document* is being read; a stepped open (Gui/open_session.py) is only Restoring inside each
        slice, so the session is asked too."""
        stepped = getattr(document, "isRestoringStepped", None)
        return bool(getattr(document, "Restoring", False)) or bool(stepped is not None and stepped())

    def _watch_load(self, document, tries=0):
        """BUG-2683: once *document* is no longer being read, sync the native actions and run a pass at once."""
        try:
            restoring = self._loading(document)
        except Exception:  # noqa: BLE001 - the document was closed while it was read
            return
        if restoring and tries < self.LOAD_TRIES:
            self._schedule(self.LOAD_RETRY_MS, lambda: self._watch_load(document, tries + 1))
            return
        self._loaded_at = self._clock()
        self.request()

    # Gui document observer (a Gui document) and App document observer (an App document) alike
    def slotCreatedDocument(self, document):  # noqa: N802 - FoamCAD API
        self.request()
        self._created.append(getattr(document, "Document", document))  # a Gui document carries its App one

    def slotActivateDocument(self, _document):  # noqa: N802
        self.request()

    def slotDeletedDocument(self, _document):  # noqa: N802
        self.request()

    # App document observer (BUG-1722): changes that raise no selection signal and leave the activity stamp alone
    def slotRecomputedDocument(self, _document):  # noqa: N802
        self.request_history()

    def slotCreatedObject(self, _obj):  # noqa: N802
        self.request_history()

    def slotDeletedObject(self, _obj):  # noqa: N802
        self.request_history()

    def slotUndoDocument(self, _document):  # noqa: N802
        self.request_history()
        self._schedule(0, sync_undo_redo)  # BUG-2874

    def slotRedoDocument(self, _document):  # noqa: N802
        self.request_history()
        self._schedule(0, sync_undo_redo)  # BUG-2874

    def slotCommitTransaction(self, *_args):  # noqa: N802
        self.request_history()

    def slotAbortTransaction(self, *_args):  # noqa: N802
        self.request_history()

    def slotFinishSaveDocument(self, *args):  # noqa: N802
        from foamcad.replica.sliced_snapshot import is_replica_copy  # noqa: PLC0415
        if len(args) > 1 and is_replica_copy(args[1]):  # BUG-2663: a worker's replica copy is not a save
            return
        self.request()

    def slotInEdit(self, *_args):  # noqa: N802 - Gui observer: a sketch or feature is opened for editing
        self.request()

    def slotResetEdit(self, *_args):  # noqa: N802
        self.request()

    # Selection observer
    def _selection_changed(self):
        # BUG-1673: a selection change stops the sliced pass still running for the previous one (the pass this
        # schedules re-tests every control anyway). Its slices came due while the click that made the change
        # painted its highlight, and ran in that click (50-120 ms of IsActive at 2,000 occurrences).
        self._run_token += 1
        self.request(self.SELECTION_MS, update=True)

    def addSelection(self, *_args):  # noqa: N802
        self._selection_changed()

    def removeSelection(self, *_args):  # noqa: N802
        self._selection_changed()

    def setSelection(self, *_args):  # noqa: N802
        self._selection_changed()

    def clearSelection(self, *_args):  # noqa: N802
        self._selection_changed()


_REFRESH_TRIGGER = [None]


def _on_native_action_changed():
    """A command's native QAction changed (enabled, checked, text): FoamCAD re-tested its commands (BUG-1722)."""
    trigger = _REFRESH_TRIGGER[0]
    if trigger is not None:
        trigger.request_history()


def _watch_native_action(action):  # pragma: no cover - GUI
    """Refresh the ribbon when this native QAction changes, once per action; the poll it replaces saw the same thing late."""
    if action is None or getattr(action, "_foamcad_watched", False):
        return
    try:
        action.changed.connect(_on_native_action_changed)
        action._foamcad_watched = True
    except (RuntimeError, AttributeError):  # the action died with its workbench
        pass


def after_command():
    """Refresh the ribbon after a facade command, which raises no selection signal.

    BUG-383: Register Parameter runs from a dialog, so Generate Variant read
    disabled until the next selection change. FoamCAD re-tests IsActive only
    when asked; the trigger's settle passes then pick up the new state.
    """
    try:
        FoamGui.Command.update()
    except Exception as exc:  # noqa: BLE001 - no main window yet
        FoamApp.Console.PrintLog(f"[FoamCAD] ribbon refresh: {exc}\n")
    trigger = _REFRESH_TRIGGER[0]
    if trigger is not None:
        trigger.request()


def _install_refresh_signals():  # pragma: no cover - GUI
    """Hook the trigger to document and selection signals, once per session."""
    if _REFRESH_TRIGGER[0] is not None:
        return _REFRESH_TRIGGER[0]
    QtCore, _, _ = _qt()
    trigger = RefreshTrigger(
        lambda: _iter_refresh_button_actions(),
        lambda delay, fn: QtCore.QTimer.singleShot(delay, lambda: fn()),  # BUG-2533: a bound method left a weakref
        sync=lambda: sync_ribbon_actions(),  # BUG-2683
        update=lambda: iter_sync_ribbon_actions(visible_only=True),  # BUG-3456, stepped (BUG-1673)
    )
    FoamGui.addDocumentObserver(trigger)
    FoamGui.Selection.addObserver(trigger)
    FoamApp.addDocumentObserver(trigger)  # recompute, object create/delete, transactions, save (BUG-1722)
    # PLAN-024 4-D: a Copy changes only the clipboard, which raises none of the signals above, so Paste stayed
    # disabled on the ribbon after Copy until the next selection or document change.
    clipboard = _qt()[2].QApplication.clipboard()
    clipboard.dataChanged.connect(lambda: QtCore.QTimer.singleShot(0, after_command))
    try:  # BUG-2683: the stepped open (Std_Open, File > Open, a drop) says when its document is ready
        from . import open_session  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        import open_session  # type: ignore[no-redef]  # noqa: PLC0415
    open_session.AFTER_OPEN.append(trigger.load_finished)
    _REFRESH_TRIGGER[0] = trigger
    return trigger


def _sync_menu_action(action, fallback_actions=None):  # pragma: no cover - GUI
    """Keep a dropdown entry's enabled state current while its menu is closed.

    `_refresh_menu_actions` only ran on aboutToShow, so an entry built while
    its command was inactive stayed disabled and a scripted ``trigger()`` did
    nothing until the menu had been opened once (BUG-069). This runs on the
    button timer: it reuses the cached native QAction while it is alive, as
    the buttons do, and writes only a change. The tooltip is kept in step too (BUG-360): the reason
    an entry is disabled must not wait for the menu to be opened.
    """
    entry = getattr(action, "_foamcad_spec", None)
    name = getattr(action, "_foamcad_action_name", "")
    if entry is None or not name or entry.status == "proposed" or name.startswith(("ui:", "wb:")):
        return
    native = getattr(action, "_foamcad_action", None)
    try:
        enabled = None if native is None else native.isEnabled()
    except RuntimeError:  # the action died with its workbench
        native, enabled = None, None
    if native is None:
        native = _command_action(name, fallback_actions)
        try:
            enabled = None if native is None else native.isEnabled()
        except RuntimeError:
            native, enabled = None, None
        action._foamcad_action = native
    _watch_native_action(native)
    if native is None:
        enabled = _registered_enabled(name)
    if enabled and _draft_selection_reason(name):
        enabled = False  # BUG-991: a Drafting menu entry (Split, Path Array) waits for a selection of its kind
    if action.isEnabled() != bool(enabled):
        action.setEnabled(bool(enabled))
    # BUG-360: a disabled entry carries what enables it, not only on aboutToShow.
    tip = _menu_entry_tip(name, entry, native, bool(enabled))
    if action.toolTip() != tip:
        action.setToolTip(tip)
    checked = _command_checked(name)  # BUG-2947: a toggle entry carries a check mark while it is on
    if checked is not None:
        _show_checked(action, checked)


def _shrink(widget, delta=-1.0):  # pragma: no cover - GUI
    """Take a widget down to ribbon type size.

    Relative to whatever font FoamCAD is running, never absolute: the mockup's
    10.5px is 10.5px against its own 12px body text, and hard-coding the pixels
    would ignore a user's font scaling.
    """
    font = widget.font()
    if font.pointSizeF() > 0:
        font.setPointSizeF(max(7.0, font.pointSizeF() + delta))
    else:
        # A stylesheet that sets `font-size` in pixels leaves pointSizeF() at
        # -1, and adding to that would hand every label a 7pt font. FoamCAD's
        # themes are stylesheets, so this branch is reachable.
        font.setPixelSize(max(9, font.pixelSize() + int(round(delta * 4 / 3))))
    widget.setFont(font)
    return widget


def arrow_room(button):
    """BUG-5237: a text button that opens its menu with one click keeps room for the arrow; the style paints the arrow
    over the end of the text ("Assembly actions", "More tools")."""
    button.setStyleSheet("QToolButton { padding-right: 16px; }")


def _face_text(spec):
    """The label as it is painted on the button face.

    A large tile breaks at the first space, exactly as `build_mockup`'s
    `_button_html` does with `<br>`. Qt will not wrap a QToolButton label on its
    own, so at 56px "Compare Revisions" would either elide to "Compare Rev..."
    or force the button to three times its width. The unbroken label stays on
    `_foamcad_label` for tooltips and evidence.
    """
    # "&" is Qt's mnemonic marker: "Rack & Pinion" painted as "Rack _Pinion".
    label = i18n.tr_label(spec).replace("&", "&&")
    return label.replace(" ", "\n", 1) if spec.large else label


def _size_large(button):  # pragma: no cover - GUI
    """Pin a large tile to the mockup's width, widening only if a word demands it.

    Measured rather than assumed: a single word that genuinely does not fit at
    56px gets the room it needs instead of being silently elided, and a button
    carrying a menu gets the style's own indicator width on top -- otherwise
    ``MenuButtonPopup`` takes that strip out of the label's space and clips it.

    Height is left at the tile's own size hint, and `_group_widget` centres it.
    Stretching it to the full group height looks like the mockup's
    ``align-items:stretch`` but is not: the drawing packs a tile's contents at
    the top of a full-height button, while Qt splits a tall rect between icon
    and label and centres each in its half. On an 88px group that put the glyph
    at the top, the caret in the middle and the label at the bottom, with a
    visible gap through the centre of every large tile.
    """
    _, QtGui, QtWidgets = _qt()
    metrics = QtGui.QFontMetricsF(button.font())
    longest = max(metrics.horizontalAdvance(line) for line in button.text().split("\n"))
    indicator = 0
    if button.menu() is not None:
        metric = getattr(
            QtWidgets.QStyle, "PM_MenuButtonIndicator",
            getattr(QtWidgets.QStyle, "PixelMetric", None),
        )
        metric = getattr(metric, "PM_MenuButtonIndicator", metric)
        indicator = button.style().pixelMetric(metric, None, button)
    button.setFixedWidth(int(max(_LARGE_WIDTH, longest + 8)) + indicator)
    button.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
    return button


def _button(spec, parent):  # pragma: no cover - GUI
    QtCore, QtGui, QtWidgets = _qt()
    button = QtWidgets.QToolButton(parent)
    button.setObjectName("FoamCADRibbon_" + spec.action.replace(":", "_"))
    button.setText(_face_text(spec))
    label = i18n.tr_label(spec)  # UX-6: tips and names read in the current language
    # The spec itself, not just its name: nine commands are deliberately
    # surfaced twice (Fill is Design > Edit and Prepare > Remove > Faces), and
    # one of those pairs differs in size -- so a check that keys a widget by its
    # action name attributes the wrong record to both halves of the pair.
    button._foamcad_spec = spec
    button._foamcad_label = spec.label
    # Flat until hovered -- the mockup's `border:1px solid transparent` with a
    # visible border only on `:hover`, and the mode every FoamCAD toolbar button
    # already uses. Without it Qt paints a raised panel around all 272 controls
    # and the ribbon reads as a wall of boxes rather than a set of groups.
    button.setAutoRaise(True)
    # Tab reaches every command, while mouse clicks leave native dimension
    # editors and the current face pick in charge until activation.
    button.setFocusPolicy(QtCore.Qt.TabFocus)
    _shrink(button)
    if spec.large:
        button.setToolButtonStyle(QtCore.Qt.ToolButtonTextUnderIcon)
        button.setIconSize(QtCore.QSize(_LARGE_ICON, _LARGE_ICON))
    else:
        # Icon beside the label in a 32px row, which is what makes a ribbon
        # group three tools deep instead of one tool tall.
        button.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        button.setIconSize(QtCore.QSize(_SMALL_ICON, _SMALL_ICON))
        button.setFixedHeight(_SMALL_HEIGHT)
        button.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
    button.setIcon(_icon(spec.icon))
    native = _command_action(spec.action) if not (spec.action.startswith("ui:") or spec.action.startswith("wb:")) else None
    if spec.status == "proposed":
        button.setEnabled(False)
        button.setToolTip(tr("{label}: proposed; no certified handler is registered").format(label=label))
    elif native is not None:
        set_button_enabled(button, native.isEnabled())
        own = _own_tip(spec.action, label, native.toolTip() or native.statusTip())
        button.setToolTip(_agent_session_tip() if spec.action == "FoamCAD_StartAgentSession"
                          else _draw_style_tip(spec.action, native.isEnabled(),
                                               own if native.isEnabled()
                                               else _disabled_tip(spec.action, label, own)))
        slot = lambda b=button, a=native, n=spec.action: set_button_enabled(  # noqa: E731
            b, a.isEnabled() and not _draft_selection_reason(n))
        native.changed.connect(slot)
        button._foamcad_native_slot = (native, slot)  # released with an extension page
    elif spec.status == "native" and not spec.action.startswith(("ui:", "wb:")):
        button.setEnabled(False)
        button.setToolTip(_draw_style_tip(spec.action, False, _disabled_tip(spec.action, label)))
    else:
        button.setToolTip(_rich_tip(spec.action, label))  # D-12: facade id in the status bar
        button.setStatusTip(spec.facade or "")
    button.setAccessibleName(label)
    button.setAccessibleDescription(button.toolTip() or label)
    button._foamcad_action_name = spec.action
    button._foamcad_action = native
    if not spec.action.startswith(("ui:", "wb:")):
        # Resolve at click time because FoamCAD can recreate this QAction when
        # a different workbench is initialized.  `_foamcad_action` is refreshed
        # alongside it for evidence and shared enablement.
        button.clicked.connect(
            lambda _checked=False, b=button, name=spec.action: _click_button(b, name)
        )
        button.installEventFilter(_double_click_filter())  # OD-1
    else:
        button.clicked.connect(lambda _checked=False, name=spec.action: _run(name))
    if spec.action in ("FoamCAD_RecentFiles", "FoamCAD_ProjectFiles"):  # PLAN-032 F1
        from .file_tab import attach

        attach(button, spec.action)
    if spec.menu:
        _attach_menu(button, spec)
        # BUG-3071: the button follows its variants too, at once rather than at the next refresh tick.
        for item in button._foamcad_menu.actions():
            item.changed.connect(lambda b=button: set_button_enabled(b, getattr(b, "_foamcad_primary_on",
                                                                                   b.isEnabled())))
        set_button_enabled(button, getattr(button, "_foamcad_primary_on", button.isEnabled()))
    if spec.large:
        # After the menu, so the indicator strip is accounted for.
        _size_large(button)
    return button


def _trigger_menu_action(name: str):  # pragma: no cover - GUI
    """Dispatch a variant without changing custom/workbench routing."""
    if name.startswith(("ui:", "wb:")):
        return _run(name)
    result = _launch(name, False)
    _MENU_DOUBLE[0] = _MenuDoubleClick(name)
    return result


class _MenuDoubleClick:  # pragma: no cover - GUI
    """OD-1 for a tool that is only in a drop-down (Line): its menu closes on the first click, so the second click of
    a double click would fall on whatever is under the menu. For the double-click time a press at the same place is
    taken here and keeps the tool open."""

    def __init__(self, name):
        QtCore, QtGui, QtWidgets = _qt()
        from . import event_dispatch  # noqa: PLC0415

        self.name, self.at, self.taken = name, QtGui.QCursor.pos(), False
        self.app = QtWidgets.QApplication.instance()
        self.end = time.monotonic() + self.app.doubleClickInterval() / 1000.0
        self.reach = 2 * self.app.startDragDistance()
        self.kinds = (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick,
                      QtCore.QEvent.MouseButtonRelease)
        event_dispatch.install(self.app, self, self.kinds)

    def eventFilter(self, _watched, event):  # noqa: N802 - Qt API
        from . import event_dispatch  # noqa: PLC0415

        press, _double, release = self.kinds
        if self.taken:
            if event.type() == release:
                event_dispatch.remove(self.app, self)
            return True
        near = (event.globalPosition().toPoint() - self.at).manhattanLength() <= self.reach
        if event.type() == release or time.monotonic() > self.end or not near:
            if event.type() == press:  # another click: this one was single
                event_dispatch.remove(self.app, self)
            return False
        self.taken = True
        _launch(self.name, True)
        return True


_MENU_DOUBLE = [None]


def _refresh_menu_actions(menu):  # pragma: no cover - GUI
    """Resolve every native variant again immediately before a menu opens.

    Workbench activation can delete and recreate FoamCAD's QActions. Menu
    entries therefore keep only the command name as identity; their cached
    native action is evidence, not an authority for current enablement.
    """
    for action in menu.actions():
        entry = getattr(action, "_foamcad_spec", None)
        name = getattr(action, "_foamcad_action_name", "")
        if entry is None or not name:
            continue
        fallback_tip = i18n.tr_label(entry)  # D-12: facade id moves to statusTip
        action.setStatusTip(entry.facade or "")
        if entry.status == "proposed":
            action._foamcad_action = None
            action.setEnabled(False)
            action.setToolTip(
                tr("{tr}: proposed; no certified handler is registered").format(tr=i18n.tr_label(entry))
            )
            continue
        if name.startswith(("ui:", "wb:")):
            action._foamcad_action = None
            action.setEnabled(True)
            action.setToolTip(_own_tip(name, fallback_tip, ""))  # D16 a: the purpose line where one is written
            continue

        native = _command_action(name)
        try:
            enabled = None if native is None else native.isEnabled()
        except RuntimeError:
            # The command's old C++ QAction was deleted between resolution and
            # inspection. Resolve once more so a recreated action wins.
            native = _command_action(name)
            try:
                enabled = None if native is None else native.isEnabled()
            except RuntimeError:
                native, enabled = None, None
        action._foamcad_action = native
        if native is None:
            enabled = _registered_enabled(name)
        if enabled and _draft_selection_reason(name):
            enabled = False  # BUG-991: as _sync_menu_action
        action.setEnabled(bool(enabled))
        action.setToolTip(_menu_entry_tip(name, entry, native, bool(enabled)))


def _attach_menu(button, spec):  # pragma: no cover - GUI
    """Hang a tool's variants off its primary button.

    ``MenuButtonPopup`` rather than ``InstantPopup``: clicking the face of the
    button must still run the primary action.  Pull is the default pull, and
    only the arrow offers Conical, Revolve, Sweep and the rest -- which is both
    the SpaceClaim behaviour and what the approved mockup describes.

    Entries dispatch through the same resolve-at-click-time path as top-level
    buttons, so a QAction FoamCAD recreates on workbench activation is picked
    up here too.
    """
    QtCore, QtGui, QtWidgets = _qt()
    menu = QtWidgets.QMenu(button)
    menu.setObjectName(button.objectName() + "_Menu")
    for entry in spec.menu:
        action = QtGui.QAction(_icon(entry.icon), i18n.tr_label(entry), menu)
        action.setObjectName("FoamCADRibbonMenu_" + entry.action.replace(":", "_"))
        action.triggered.connect(
            lambda _c=False, name=entry.action: _trigger_menu_action(name)
        )
        action._foamcad_spec = entry
        action._foamcad_action_name = entry.action
        action._foamcad_action = None
        menu.addAction(action)
    _show_menu_tooltips(menu)
    menu.aboutToShow.connect(lambda m=menu: _refresh_menu_actions(m))
    # M7 D-B028-10: a list opened from an entry (Quick Start > Samples) takes the menu's place (file_tab.anchor)
    menu.aboutToHide.connect(lambda m=menu: setattr(m, "_foamcad_hidden_at", time.monotonic()))
    _refresh_menu_actions(menu)
    button.setMenu(menu)
    button.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
    if not spec.large:
        button.setProperty("foamcadMenuRoom", True)  # BUG-5237: `_chrome_qss`
    button._foamcad_menu = menu
    return menu


def _chrome_qss(window):  # pragma: no cover - GUI
    """The mockup's shading, expressed as a relationship rather than a colour.

    The drawing layers three surfaces -- the tab strip on ``--chrome``, the
    ribbon body one shade lighter on ``--panel2``, and a ``--line`` rule closing
    the whole thing off -- with the selected tab painted in the body colour so
    it reads as part of its own page instead of floating above it. The shell
    painted all three identically, which is why the ribbon came out flat.

    Two things force a stylesheet rather than widget properties:

    * FoamCAD's active theme is a ~70,000-character *application* stylesheet
      that draws a raised panel around every QToolButton. `setAutoRaise` is set
      on all 272 ribbon buttons and the theme overrides it, so the flat-until-
      hover treatment has to be asked for by a nearer, more specific rule.
    * QTabBar's own padding is what spaces the tab labels, and it is wider than
      the ``padding:5px 12px 6px; gap:2px`` the drawing states.

    The colours are translucent overlays, not palette lookups, because the
    palette cannot answer this question. Measured in a live session: the main
    window reports ``Window`` and ``Base`` as *the same* ``#f0f0f0``, so there is
    no "one shade lighter" to read off it; and a docked child reports ``Base``
    ``#2d2d2d`` against an application that is painted ``#f0f0f0`` throughout, so
    reading a role off the wrong widget produces a dark ribbon inside a light
    app. An overlay needs to know only which way to go, and ``WindowText`` on
    the main window answers that reliably -- black text means a light theme.
    """
    _, QtGui, _ = _qt()
    palette = window.palette()
    dark = palette.color(QtGui.QPalette.WindowText).lightness() > 127
    body = "rgba(255,255,255,0.10)" if dark else "rgba(255,255,255,0.62)"
    rule = "rgba(255,255,255,0.14)" if dark else "rgba(0,0,0,0.15)"
    edge = "rgba(255,255,255,0.28)" if dark else "rgba(0,0,0,0.24)"
    accent = palette.color(QtGui.QPalette.Highlight)
    rgb = f"{accent.red()},{accent.green()},{accent.blue()}"
    page = 'QWidget[foamcadRibbonPage="true"]'
    return (
        "#FoamCADRibbonTabs::pane { border: 0; background: transparent; }\n"
        "#FoamCADRibbonTabs > QTabBar { background: transparent; }\n"
        "#FoamCADRibbonTabs > QTabBar::tab { background: transparent;"
        " border: 1px solid transparent; border-bottom: 0;"
        " border-top-left-radius: 4px; border-top-right-radius: 4px;"
        " padding: 4px 12px 5px; margin-right: 2px; }\n"
        f"#FoamCADRibbonTabs > QTabBar::tab:hover {{ background: rgba({rgb},0.45); }}\n"
        f"#FoamCADRibbonTabs > QTabBar::tab:selected {{ background: {body};"
        f" border-color: {rule}; font-weight: 600; }}\n"
        # The body colour and the closing rule go on the page, not on
        # `::pane`: measured, a background set on the pane sub-control never
        # reached the pixels -- strip and body both sampled #f0f0f0 -- because
        # the page widget covers it. The page is the surface the user sees.
        f"{page} {{ background: {body}; border-bottom: 1px solid {rule}; }}\n"
        'QWidget[foamcadRibbonGroup="true"] { background: transparent; border: 0; }\n'
        # The rule *between* groups. A QFrame VLine paints nothing once a
        # stylesheet ancestor exists (measured: 0 of 6 visible), so the line is
        # asked for directly rather than inferred from a frame shape.
        f"QFrame#FoamCADRibbonSeparator {{ background: {rule}; border: 0; }}\n"
        f"{page} QToolButton {{ background: transparent;"
        " border: 1px solid transparent; border-radius: 3px; padding: 1px 3px; }\n"
        # BUG-5237: the widest label of a column ("Relation", "Pattern") ran up to its menu arrow
        f'{page} QToolButton[foamcadMenuRoom="true"] {{ padding-right: 9px; }}\n'
        f"{page} QToolButton:hover {{ background: rgba({rgb},0.45);"
        f" border-color: {edge}; }}\n"
        f"{page} QToolButton:pressed {{ background: rgba({rgb},0.75);"
        f" border-color: {edge}; }}\n"
        # BUG-3654: a toggle that is on (the camera mode, a snap) shows it; with only the rules above a checked
        # button painted exactly like an unchecked one.
        f"{page} QToolButton:checked {{ background: rgba({rgb},0.30);"
        f" border-color: {edge}; }}\n"
    )


def _separator(parent):  # pragma: no cover - GUI
    """The 1px rule the design puts *between* groups.

    A line, not a frame.  The approved mockup styles this as
    ``.rgroup + .rgroup { border-left: 1px solid var(--line-soft) }`` -- so it
    appears between neighbours and never around anything.

    Genuinely one pixel wide, and coloured by `_chrome_qss`. It used to be a
    3px ``VLine`` tinted through its palette, which sampled invisible in every
    one of its six positions on the Design page: under a stylesheet ancestor Qt
    stops honouring the frame-shape drawing, so the widget occupied space and
    painted nothing.
    """
    _, _, QtWidgets = _qt()
    line = QtWidgets.QFrame(parent)
    line.setObjectName("FoamCADRibbonSeparator")
    line.setFrameShape(QtWidgets.QFrame.NoFrame)
    line.setFixedWidth(1)
    return line


def _group_widget(tab, group, parent):  # pragma: no cover - GUI
    """One ribbon group: large tiles, then columns of small rows, caption under.

    The layout is the mockup's, element for element -- `.rtools` is this row,
    `.scol` is each stack, `.rcap` is the caption -- because the drawing is the
    specification and a shell that packs differently is a shell nobody reviewed.

    Deliberately *not* a QGroupBox.  Qt renders that as a titled rectangle with
    its own frame and background, which is a shade off the tab page under every
    theme -- the box that review called rudimentary, and which the approved
    mockup does not have. A plain widget inherits the tab body exactly, so
    there is no second surface to mismatch, and the caption goes where the
    design puts it: centred underneath.

    The object name is unchanged so existing evidence keeps finding the group.
    """
    QtCore, QtGui, QtWidgets = _qt()
    box = QtWidgets.QWidget(parent)
    box.setObjectName("FoamCADRibbonGroup_" + tab.label + "_" + group.label.replace(" ", ""))
    # Read by the scoped stylesheet, and by evidence that needs to tell a ribbon
    # group apart from every other QWidget on the page.
    box.setProperty("foamcadRibbonGroup", True)
    box.setAttribute(QtCore.Qt.WA_StyledBackground, False)
    box.setAccessibleName(f"{tab.label} {group.label} Group")
    box.setAccessibleDescription(f"Ribbon group {group.label} in {tab.label} tab")

    outer = QtWidgets.QVBoxLayout(box)
    outer.setContentsMargins(7, 2, 7, 0)  # .rgroup{padding:2px 7px 0}
    outer.setSpacing(1)

    tools = QtWidgets.QWidget(box)
    row = QtWidgets.QHBoxLayout(tools)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(2)  # .rtools{gap:2px}
    # Large tiles first, then the small rows packed ROWS to a column -- the
    # order `build_mockup._group_html` draws. A QGridLayout could not express
    # this: spanning a large button across ROWS grid rows ties its height to
    # three small cells, so it drew centred in a column half again its size
    # while its neighbours sat at the top. That was the ragged alignment.
    box._foamcad_large = []
    for spec in group.buttons:
        if spec.large:
            # Centred at its own size, for the reason `_size_large` records.
            box._foamcad_large.append(_button(spec, tools))
            row.addWidget(box._foamcad_large[-1], 0, QtCore.Qt.AlignVCenter)
    small = [spec for spec in group.buttons if not spec.large]
    box._foamcad_columns = []  # small buttons per column, for `_fit_page`
    for index in range(0, len(small), ROWS):
        stack = QtWidgets.QWidget(tools)
        column = QtWidgets.QVBoxLayout(stack)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(1)  # .scol{gap:1px}
        column.addStretch(1)  # .scol{justify-content:center}
        buttons = []
        for entry in small[index:index + ROWS]:
            buttons.append(_button(entry, stack))
            column.addWidget(buttons[-1])
        column.addStretch(1)
        row.addWidget(stack)
        box._foamcad_columns.append(buttons)
    # Any width beyond what the buttons need goes here, not into the columns.
    # No group is caption-limited today (the widest caption is "Intersect &
    # Adjust" at 78px against an 82px minimum tools row), but a caption that did
    # outgrow its tools would otherwise stretch the columns apart and open a gap
    # in the middle of that one group.
    row.addStretch(1)
    # A full column's worth of height whatever this group holds, so the ribbon
    # keeps one height across all twelve tabs instead of growing and shrinking
    # under the pointer as the user moves between them.
    tools.setMinimumHeight(ROWS * _SMALL_HEIGHT + (ROWS - 1))
    outer.addWidget(tools, 1)

    caption = QtWidgets.QLabel(i18n.tr(group.label), box)
    caption._foamcad_source = group.label
    caption.setObjectName("FoamCADRibbonCaption_" + tab.label + "_" + group.label.replace(" ", ""))
    caption.setAlignment(QtCore.Qt.AlignHCenter | QtCore.Qt.AlignVCenter)
    _shrink(caption)  # BUG-2897: one ribbon type size, the buttons' (was -1.5: a third size)
    # Taken from the palette, never hard-coded, so the ribbon stays legible
    # under whatever stylesheet FoamCAD is running -- dark themes included.
    palette = caption.palette()
    palette.setColor(
        QtGui.QPalette.WindowText,
        palette.color(QtGui.QPalette.Disabled, QtGui.QPalette.WindowText),
    )
    caption.setPalette(palette)
    outer.addWidget(caption, 0)
    box._foamcad_caption = caption
    return box


def _compact_width(button):  # pragma: no cover - GUI
    """The width of a small button shown as an icon only.

    BUG-3126: a split button's icon-only size hint left its face 10 px of 27, the drop-down strip taking the
    rest, so a click on the middle of the button opened its menu instead of running the command. A split
    button keeps a face as wide as its icon plus the button's padding, beside its drop-down strip."""
    QtCore, _, QtWidgets = _qt()
    hint = button.sizeHint().width()
    if button.menu() is None:
        return hint
    option = QtWidgets.QStyleOptionToolButton()
    button.initStyleOption(option)
    option.rect = QtCore.QRect(0, 0, hint, button.sizeHint().height())
    strip = button.style().subControlRect(QtWidgets.QStyle.CC_ToolButton, option,
                                          QtWidgets.QStyle.SC_ToolButtonMenu, button).width()
    return max(hint, button.iconSize().width() + 10 + strip)


def _set_group_compact(box, compact):  # pragma: no cover - GUI
    """Show a group's small rows as icons only, or with their labels."""
    QtCore, _, _ = _qt()
    style = QtCore.Qt.ToolButtonIconOnly if compact else QtCore.Qt.ToolButtonTextBesideIcon
    for column in box._foamcad_columns:
        for button in column:
            button.setToolButtonStyle(style)
            if button.menu() is not None:  # BUG-3126: the face stays clickable
                button.setMinimumWidth(_compact_width(button) if compact else 0)
    box._foamcad_compact = compact


def _settle(widget):  # pragma: no cover - GUI
    """M7 D-B041-1: lay *widget* out now, innermost first. A button's new style reaches the page layout's cached
    sizes only through posted layout requests, so a page measured right after it was compact read the compact
    widths, fitted nothing, and the labels and icons swapped at every visit of the tab."""
    for child in widget.children():
        if child.isWidgetType():
            _settle(child)
    layout = widget.layout()
    if layout is not None:
        layout.invalidate()
        layout.activate()
    widget.updateGeometry()


def _fit_page(scroll, measure=False):  # pragma: no cover - GUI
    """Collapse small-row labels, rightmost group first, until the page fits.

    TI-F-017: at 1366px the Design, Sketch, Display and Assembly pages ran
    120px past the window and their last tools were only reachable through
    the scroll chevrons. As in the SpaceClaim/Office ribbon, groups give up
    their small-row labels from the right until the page fits; the label
    stays on the tooltip and accessible name. Large tiles keep their labels.
    Widening the window restores the labels. The chevrons remain only for a
    window too narrow even for icons.

    Widths are measured after the page is shown and polished (``measure``),
    so a font or theme change is picked up the next time the tab is shown;
    a resize alone reuses the last measurement.
    """
    QtCore, _, _ = _qt()
    page = scroll.widget()
    groups = getattr(scroll, "_foamcad_groups", ())
    if page is None or not groups or not scroll.isVisible():
        return
    if measure:
        # Measured once, fully labelled: the page width, and for each group
        # the width its columns give back when shown as icons.
        for box in groups:
            _set_group_compact(box, False)
            _settle(box)
        # D-B031-1/D-B032-4: the layouts kept the sizes of the state the tab was last left in, so the labelled page
        # was measured with icons after a compact show (fits: labels, overflow) and the other way round: the groups
        # swapped between labels and icons on every show. Drop every cached size before measuring.
        _, _, QtWidgets = _qt()
        for layout in page.findChildren(QtWidgets.QLayout) + [page.layout()]:
            layout.invalidate()
        for widget in page.findChildren(QtWidgets.QWidget):
            widget.updateGeometry()
        # D-B067-1 / D-B069-6 / D-B070-1: a group lays out its labelled buttons only when its own LayoutRequest is
        # handled; without that the page measured the compact widths it had before, found it fit, and showed the
        # labelled page past the window; the next showing measured the labelled page and compacted it again.
        for _pass in range(3):  # the groups' column layouts, then the groups, then the page
            QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.LayoutRequest)
        page.layout().activate()
        scroll._foamcad_full_width = page.layout().minimumSize().width()
        for box in groups:
            # A group is as wide as its tools or its caption, whichever
            # is wider, so icons alone may give back less than the labels.
            labelled = icons = 0
            for column in box._foamcad_columns:
                labelled += max(b.sizeHint().width() for b in column)
                for b in column:
                    b.setToolButtonStyle(QtCore.Qt.ToolButtonIconOnly)
                icons += max(_compact_width(b) for b in column)
                for b in column:
                    b.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
            fixed = sum(b.minimumWidth() for b in box._foamcad_large)
            caption = box._foamcad_caption.sizeHint().width()
            box._foamcad_saving = max(fixed + labelled, caption) - max(fixed + icons, caption)
    if getattr(scroll, "_foamcad_full_width", None) is None:
        return
    total, available = scroll._foamcad_full_width, scroll.viewport().width()
    for box in reversed(groups):
        compact = total > available and box._foamcad_saving > 0
        if compact:
            total -= box._foamcad_saving
        if getattr(box, "_foamcad_compact", False) != compact:
            _set_group_compact(box, compact)


def _keep_on_top(window, dock):  # pragma: no cover - GUI
    """BUG-4627: the ribbon stays in the top dock area.

    The stock window-state restore runs after the ribbon is added (at start-up, and whenever the saved state is
    set again) and puts every dock where the saved state says, whatever its allowed areas: a state saved with the
    ribbon on the left brought it back on the left at every start. So the dock is moved back after any move."""
    QtCore, _, _ = _qt()

    def restore(*_args):
        if dock.isFloating():
            dock.setFloating(False)
        if window.dockWidgetArea(dock) != QtCore.Qt.TopDockWidgetArea:
            hidden = dock.isHidden()
            window.addDockWidget(QtCore.Qt.TopDockWidgetArea, dock)
            dock.setHidden(hidden)

    dock.setAllowedAreas(QtCore.Qt.TopDockWidgetArea)
    dock.dockLocationChanged.connect(lambda _area: QtCore.QTimer.singleShot(0, restore))
    dock.topLevelChanged.connect(lambda _floating: QtCore.QTimer.singleShot(0, restore))
    from .agent_session import _after_delayed_startup

    _after_delayed_startup(restore)  # after the start-up restore, should it not report a move
    dock._foamcad_keep_on_top = restore
    return restore


def _pin_ribbon_height(dock, tabs):  # pragma: no cover - GUI
    """Size the ribbon dock to its content and hold it there.

    A QDockWidget in a toolbar area comes back at whatever height
    `restoreState` saved for it, and a user's saved main-window state predates
    this layout. On an upgraded session the dock returned at the old ribbon's
    ~170px while the page needs 119, and `_group_widget` gives its tool row the
    stretch -- so the surplus landed *between* the buttons and their caption,
    as a void down the middle of every group with the separators drawn through
    it. Nothing in the widget tree is wrong in that state, which is why an
    offscreen render (no saved geometry to restore) shows it correctly.

    Pinning to the size hint makes the restored value irrelevant. The floor
    guards the first call, which can land before the pages have been laid out
    and would otherwise clip the ribbon to the tab bar.
    """
    QtCore, _, QtWidgets = _qt()

    def apply():
        pages = tabs.findChildren(QtWidgets.QScrollArea)
        if getattr(dock, "_foamcad_minimized", False):
            height = tabs.tabBar().sizeHint().height() + 2
            if dock.height() != height:
                dock.setFixedHeight(height)
            return
        # D-11: no reserved scrollbar strip; the chevrons and the wheel scroll.
        content = max((page.widget().minimumSizeHint().height()  # BUG-4459: a deferred page has no widget yet
                       for page in pages if isinstance(page, QtWidgets.QScrollArea) and page.widget() is not None),
                      default=94)
        floor = tabs.tabBar().sizeHint().height() + content + 8
        height = max(tabs.sizeHint().height(), floor)
        if dock.height() != height:
            dock.setFixedHeight(height)

    class MetricsWatcher(QtCore.QObject):
        def eventFilter(self, watched, event):
            if event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.FontChange,
                                QtCore.QEvent.StyleChange):
                QtCore.QTimer.singleShot(0, apply)
            return False

    watcher = MetricsWatcher(dock)
    tabs.installEventFilter(watcher)
    dock._foamcad_metrics_watcher = watcher
    dock._foamcad_pin = apply

    apply()
    QtCore.QTimer.singleShot(0, apply)


LAYOUT_PREFS = "User parameter:BaseApp/Preferences/Mod/FoamCAD/Layout"


#: A6-28: the ribbon collapse toggle, announced on the tab bar.
MINIMIZE_SHORTCUT = "Ctrl+F1"  # i18n-ok: key sequence
MINIMIZE_TIP = ("Double-click a tab (or press %s) to minimise or restore the ribbon"  # i18n-ok: shown via tr
                % MINIMIZE_SHORTCUT)


def set_ribbon_minimized(dock, tabs, minimized, persist=True):  # pragma: no cover - GUI
    """D-11: collapse the ribbon to its tab row (Office's double-click-a-tab)."""
    _, _, QtWidgets = _qt()
    dock._foamcad_minimized = bool(minimized)
    stack = tabs.findChild(QtWidgets.QStackedWidget, "qt_tabwidget_stackedwidget")
    if stack is not None:
        stack.setVisible(not minimized)
    if persist:
        FoamApp.ParamGet(LAYOUT_PREFS).SetBool("RibbonMinimized", bool(minimized))
    pin = getattr(dock, "_foamcad_pin", None)
    if pin is not None:
        pin()


def _install_minimize(dock, tabs):  # pragma: no cover - GUI
    """Double-click a tab toggles; picking another tab while minimised expands."""
    import time
    QtCore, _, _ = _qt()
    expanded_at = [0.0]
    shown, clicked = [tabs.currentIndex()], [-1]

    def on_click(index):  # sent before the tab changes
        clicked[0] = index

    def on_double_click(_index):
        if time.monotonic() - expanded_at[0] < 0.6:
            return  # the first click of this double-click already expanded it
        set_ribbon_minimized(dock, tabs, not getattr(dock, "_foamcad_minimized", False))

    def on_change(index):
        before, shown[0] = shown[0], index
        by_user = clicked[0] == index or tabs.tabBar().hasFocus()
        clicked[0] = -1
        if not getattr(dock, "_foamcad_minimized", False):
            return
        if not by_user and 0 <= before < tabs.count() and not tabs.isTabVisible(before):
            return  # F-19-9: the layout hid that tab, nobody asked for the tools of the next one
        expanded_at[0] = time.monotonic()
        set_ribbon_minimized(dock, tabs, False, persist=by_user)  # the stored choice is the user's only

    tabs.tabBarClicked.connect(on_click)
    tabs.tabBarDoubleClicked.connect(on_double_click)
    tabs.currentChanged.connect(on_change)
    tabs.tabBar().setToolTip(tr("Double-click a tab (or press %s) to minimise or restore the ribbon")
                             % MINIMIZE_SHORTCUT)
    # A6-28: Ctrl+F1 toggles too (Office); a window shortcut, so it works wherever focus is in the main window.
    _, QtGui, _ = _qt()
    toggle = QtGui.QShortcut(QtGui.QKeySequence(MINIMIZE_SHORTCUT), dock.parentWidget() or dock)
    toggle.setContext(QtCore.Qt.WindowShortcut)
    toggle.activated.connect(
        lambda: set_ribbon_minimized(dock, tabs, not getattr(dock, "_foamcad_minimized", False)))
    dock._foamcad_minimize_shortcut = toggle
    if FoamApp.ParamGet(LAYOUT_PREFS).GetBool("RibbonMinimized", False):
        set_ribbon_minimized(dock, tabs, True, persist=False)


def _page(tab, parent, lazy=False):  # pragma: no cover - GUI
    """A ribbon page for `tab`. ``lazy`` (BUG-4459): the groups are built when the page is first shown (or by
    `build_page` / `ensure_pages` / the idle pass `install_ribbon` starts), not on the start-up turn."""
    QtCore, QtGui, QtWidgets = _qt()

    class RibbonScroll(QtWidgets.QScrollArea):
        def __init__(self, parent=None):
            super().__init__(parent)
            self._left_btn = QtWidgets.QToolButton(self)
            self._left_btn.setText("◀")
            self._left_btn.setAutoRaise(True)
            self._left_btn.setAccessibleName("Scroll Ribbon Left")
            self._left_btn.setAccessibleDescription("Scroll ribbon groups left to reveal hidden tools")
            self._left_btn.setFocusPolicy(QtCore.Qt.StrongFocus)

            self._right_btn = QtWidgets.QToolButton(self)
            self._right_btn.setText("▶")
            self._right_btn.setAutoRaise(True)
            self._right_btn.setAccessibleName("Scroll Ribbon Right")
            self._right_btn.setAccessibleDescription("Scroll ribbon groups right to reveal hidden tools")
            self._right_btn.setFocusPolicy(QtCore.Qt.StrongFocus)

            # D-14: from the application palette, so light and dark themes
            # both get a readable chevron.
            window = FoamGui.getMainWindow()
            pal = (window or self).palette()
            high = pal.color(QtGui.QPalette.Highlight)
            base = pal.color(QtGui.QPalette.Window)
            rgb = f"{high.red()},{high.green()},{high.blue()}"
            btn_style = f"""
                QToolButton {{
                    background-color: rgba({base.red()},{base.green()},{base.blue()},220);
                    border: 1px solid rgba({rgb},180);
                    border-radius: 3px;
                    color: {pal.color(QtGui.QPalette.WindowText).name()};
                    font-size: 11px;
                    font-weight: bold;
                }}
                QToolButton:hover {{
                    background-color: rgba({rgb},220);
                    color: {pal.color(QtGui.QPalette.HighlightedText).name()};
                }}
            """
            self._left_btn.setStyleSheet(btn_style)
            self._right_btn.setStyleSheet(btn_style)

            self._left_btn.clicked.connect(
                lambda: self.horizontalScrollBar().setValue(
                    max(0, self.horizontalScrollBar().value() - 240)
                )
            )
            self._right_btn.clicked.connect(
                lambda: self.horizontalScrollBar().setValue(
                    min(self.horizontalScrollBar().maximum(), self.horizontalScrollBar().value() + 240)
                )
            )

            self.horizontalScrollBar().rangeChanged.connect(self._update_chevrons)
            self.horizontalScrollBar().valueChanged.connect(self._update_chevrons)
            self._update_chevrons()

        def _update_chevrons(self, *_):
            bar = self.horizontalScrollBar()
            has_overflow = bar.maximum() > 0
            self._left_btn.setVisible(has_overflow and bar.value() > 0)
            self._right_btn.setVisible(has_overflow and bar.value() < bar.maximum())
            if has_overflow:
                h = self.height()
                self._left_btn.setGeometry(2, max(0, (h - 40) // 2), 32, 40)
                self._right_btn.setGeometry(max(0, self.width() - 34), max(0, (h - 40) // 2), 32, 40)
                self._left_btn.raise_()
                self._right_btn.raise_()

        def resizeEvent(self, event):
            super().resizeEvent(event)
            _fit_page(self)
            self._update_chevrons()

        def showEvent(self, event):
            build_page(self)  # BUG-4459: a deferred page is complete before its first paint
            super().showEvent(event)
            QtCore.QTimer.singleShot(0, lambda: _fit_page(self, measure=True))

        def wheelEvent(self, event):
            try:
                delta = event.angleDelta().y() if hasattr(event, "angleDelta") else event.delta()
                if delta:
                    bar = self.horizontalScrollBar()
                    bar.setValue(bar.value() - delta)
                    event.accept()
                    return
            except Exception:
                pass
            super().wheelEvent(event)

        def sizeHint(self):
            child = self.widget()
            if child is None:  # BUG-4459: a page not built yet does not size the ribbon
                pending = getattr(self, "_foamcad_pending", None) is not None
                return QtCore.QSize(0, 0) if pending else super().sizeHint()
            hint = child.sizeHint()
            return QtCore.QSize(hint.width(), hint.height())

    scroll = RibbonScroll(parent)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    if lazy:
        scroll._foamcad_pending = tab
        return scroll
    _fill_page(scroll, tab)
    return scroll


def _fill_page(scroll, tab):  # pragma: no cover - GUI
    """The page's groups, as `_page` always built them."""
    QtCore, QtGui, QtWidgets = _qt()
    page = QtWidgets.QWidget(scroll)
    page.setObjectName("FoamCADRibbonPage_" + tab.label)
    page.setProperty("foamcadRibbonPage", True)
    layout = QtWidgets.QHBoxLayout(page)
    layout.setContentsMargins(8, 4, 8, 0)  # .rtab{padding:4px 8px 0}
    layout.setSpacing(0)
    scroll._foamcad_groups = []
    for index, group in enumerate(tab.groups):
        if index:
            layout.addWidget(_separator(page))
        scroll._foamcad_groups.append(_group_widget(tab, group, page))
        layout.addWidget(scroll._foamcad_groups[-1])
    layout.addStretch(1)
    layout.setSizeConstraint(QtWidgets.QLayout.SetMinimumSize)
    scroll.setWidget(page)


def build_page(scroll) -> bool:  # pragma: no cover - GUI
    """BUG-4459: build a deferred page now; False when it was built already. Hidden groups and the ribbon height
    are applied to it as they were to the pages built at start-up."""
    tab = getattr(scroll, "_foamcad_pending", None)
    if tab is None:
        return False
    scroll._foamcad_pending = None
    if tab.label == "BIM":  # BUG-4908: its stock commands load after start-up; the page's buttons need them now
        from . import bim_adapter
        bim_adapter.ensure_bim_commands()
    _fill_page(scroll, tab)
    tabs = getattr(scroll, "_foamcad_tab_widget", None)
    if tabs is not None:
        try:
            from . import ribbon_customize
            ribbon_customize.apply(tabs)
        except Exception as exc:  # noqa: BLE001 - the page still shows every group
            FoamApp.Console.PrintWarning(f"[FoamCAD] ribbon groups: {exc}\n")
        pin = getattr(_SHELL[0], "_foamcad_pin", None)
        if pin is not None:
            pin()
    return True


def pending_pages(tabs) -> list:  # pragma: no cover - GUI
    """The ribbon pages of `tabs` not built yet, in tab order."""
    pages = (tabs.widget(index) for index in range(tabs.count()))
    return [page for page in pages if getattr(page, "_foamcad_pending", None) is not None]


def ensure_pages(tabs=None) -> int:  # pragma: no cover - GUI
    """BUG-4459: build every page still deferred (a check or tool that looks up any ribbon button); returns how
    many were built."""
    tabs = tabs if tabs is not None else getattr(_SHELL[0], "_foamcad_tabs", None)
    return sum(build_page(page) for page in pending_pages(tabs)) if tabs is not None else 0


def _build_pages_later(tabs):  # pragma: no cover - GUI
    """BUG-4459: after start-up, the deferred pages are built one per event turn, so a page is usually ready
    before it is first shown and no turn builds more than one. BUG-4509: they start once the start-up widget pass
    has ended; a page turn between every two turns of the pass stretched it from ~0.4 s of work to 3-3.5 s.
    BUG-4908: and once the window can be used; the ~1.8 s of pages ran before and right after its first paint."""
    from .startup_turns import when_usable

    def step():
        try:
            pages = pending_pages(tabs)
        except RuntimeError:  # the ribbon is gone (shutdown)
            return
        if pages:
            build_page(pages[0])
        if len(pages) > 1:
            when_usable(step)

    when_usable(step)


def overflow_entries(button) -> list:
    """A button and its drop-down variants as flat menu entries, each command once (pure). A drop-down whose first
    entry is the button's own command (Enclosure: Box (Rectangular) Enclosure) listed that tool twice; the
    variant's entry stays, since its label says which one it is."""
    entries, seen = [], set()
    for entry in (*button.menu, button):
        if entry.action not in seen:
            seen.add(entry.action)
            entries.append(entry)
    return entries[-1:] + entries[:-1] if entries[-1] is button else entries


def _compact_design_page(parent):  # pragma: no cover - GUI
    """Keep primary tools fixed and expose every other Design tool by name."""
    QtCore, QtGui, QtWidgets = _qt()
    compact, overflow = compact_design_spec()
    scroll = _page(compact, parent)
    page = scroll.widget()
    page.setObjectName('FoamCADRibbonPage_DesignCompact')
    menu_button = QtWidgets.QToolButton(page)
    menu_button.setObjectName('FoamCADMoreDesignTools')
    menu_button.setText(i18n.tr('More design tools'))
    menu_button.setAccessibleName(i18n.tr('More design tools'))
    menu_button.setAccessibleDescription('Browse the remaining Design commands')
    menu_button.setFocusPolicy(QtCore.Qt.StrongFocus)
    menu_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
    arrow_room(menu_button)
    _shrink(menu_button)  # BUG-2897: the ribbon's one button size
    menu = QtWidgets.QMenu(menu_button)
    by_group = {}
    for group_name, button in overflow:
        submenu = by_group.get(group_name)
        if submenu is None:
            submenu = menu.addMenu(i18n.tr(group_name))
            submenu._foamcad_source = group_name
            by_group[group_name] = submenu
            submenu.aboutToShow.connect(lambda m=submenu: _refresh_menu_actions(m))
        for entry in overflow_entries(button):
            action = QtGui.QAction(_icon(entry.icon), i18n.tr_label(entry), submenu)
            action.setObjectName('FoamCADRibbonMenu_' + entry.action.replace(':', '_'))
            action._foamcad_spec = entry
            action._foamcad_action_name = entry.action
            action._foamcad_action = None
            action.triggered.connect(
                lambda _checked=False, name=entry.action: _trigger_menu_action(name))
            submenu.addAction(action)
    menu_button.setMenu(menu)
    page.layout().insertWidget(page.layout().count() - 1, menu_button)
    return scroll


def _finish_assembly_edit_before_design():  # pragma: no cover - GUI
    """Release native Assembly edit ownership before entering Design."""
    gui_document = FoamGui.activeDocument()
    if gui_document is None:
        return False
    control = getattr(FoamGui, "Control", None)
    if control is not None and control.activeDialog():
        return False
    editing = gui_document.getInEdit() if gui_document is not None else None
    owner = getattr(editing, "Object", None) if editing is not None else None
    if owner is None and editing is not None:
        # Assembly's specialised Python view provider does not expose Object
        # in every build. Follow Assembly/UtilsAssembly.activeAssembly(): the
        # native 3D view owns the active assembly and its edit-mode flag.
        view = gui_document.activeView()
        candidate = view.getActiveObject("assembly") if view is not None else None
        if (candidate is not None
                and candidate.isDerivedFrom("Assembly::AssemblyObject")
                and candidate.ViewObject.isInEditMode()):
            owner = candidate
    if getattr(owner, "TypeId", "") != "Assembly::AssemblyObject":
        return False
    gui_document.resetEdit()
    return True


def _on_tab_changed(widget, index):  # pragma: no cover - GUI
    _NATIVE_WORKBENCH[0] = None  # choosing a ribbon tab leaves the native workbench
    label = i18n.tab_key(widget, index)
    tab = _tab_spec(widget, index)
    if tab is None:
        return
    if label == "Design":
        try:
            _finish_assembly_edit_before_design()
        except Exception as exc:  # noqa: BLE001 - native edit may already be closed
            FoamApp.Console.PrintWarning(f"[FoamCAD] could not leave Assembly edit mode: {exc}\n")
    if label == "BIM":  # DR-7: FoamCAD registers its BIM/Arch commands the first time the tab opens
        try:
            from . import bim_adapter  # noqa: PLC0415

            bim_adapter.ensure_bim_commands()
        except Exception as exc:  # noqa: BLE001 - the tab's FoamCAD buttons still work
            FoamApp.Console.PrintWarning(f"[FoamCAD] BIM commands could not load: {exc}\n")
    current = FoamGui.activeWorkbench()
    current_name = current.name() if current is not None and hasattr(current, "name") else ""
    if tab.workbench and current_name != tab.workbench:
        try:
            FoamGui.activateWorkbench(tab.workbench)
            current_name = tab.workbench
        except Exception as exc:  # noqa: BLE001
            FoamApp.Console.PrintWarning(f"[FoamCAD] could not activate {tab.workbench}: {exc}\n")
    # Several ribbon tabs deliberately share one workbench.  Remembering the
    # workbench observed for the user's chosen tab prevents the reverse-sync
    # timer from collapsing File/Display/Assembly/Measure/Advanced back to
    # Design (or Repair back to Prepare) merely because their owner is equal.
    widget._foamcad_last_workbench = current_name
    QtCore, _, _ = _qt()
    def refresh_shell():
        _legacy_toolbars(_mode() != "standard")
        _refresh_button_actions()

    QtCore.QTimer.singleShot(0, refresh_shell)
    # Browsing a ribbon tab is not a request to open its management dock.


def _retain_menu_shortcuts(window):  # pragma: no cover - GUI
    """Keep native shortcuts reachable when their menu bar is hidden."""
    attached = set(window.actions())
    owned = getattr(window, '_foamcad_menu_shortcuts', set())
    wanted = set()
    pending = list(window.menuBar().actions())
    seen = set()
    while pending:
        action = pending.pop()
        if action in seen:
            continue
        seen.add(action)
        menu = action.menu()
        if menu is not None:
            pending.extend(menu.actions())
        if action.shortcuts():
            wanted.add(action)
            if action not in attached:
                window.addAction(action)
                owned.add(action)
    for action in owned - wanted:
        try:
            window.removeAction(action)
        except RuntimeError:  # workbench has already destroyed this QAction
            pass
    window._foamcad_menu_shortcuts = owned & wanted


#: Idle ticks (350 ms) between two unconditional full refreshes of an unchanged ribbon; 0 = none (BUG-1722).
#: The ribbon follows events instead: the document/selection signals, RefreshTrigger's App-document slots and the
#: native QAction `changed` signal (FoamCAD re-tests its commands on its own timer and emits it per change).
_IDLE_REFRESH_TICKS = 0


def _sync_active_tab(widget):  # pragma: no cover - GUI
    # Native startup restores dock visibility after workbench initialization.
    # Recover the essential ribbon once, then respect later user choices.
    window = FoamGui.getMainWindow()
    # FoamCAD uses the ribbon as its navigation surface. Native workbench
    # activation can restore the legacy menu row, duplicating File above it.
    if (window is not None and not window.menuBar().isHidden()
            and not _native_workbench_active()):
        window.menuBar().hide()
    if window is not None:
        _retain_menu_shortcuts(window)
    qat = getattr(widget, "_foamcad_qat", None)
    if qat is not None and _populate_qat(qat):
        widget._foamcad_qat = None
    if (window is not None and window.isVisible()
            and not getattr(widget, '_foamcad_initial_visibility_checked', False)):
        widget._foamcad_initial_visibility_checked = True
        if _mode() == 'standard':
            widget.parentWidget().show()
    # Enablement first, on every tick, before any of the workbench reasoning
    # below can return early.
    #
    # FoamCAD enables a Sketcher command the moment a sketch opens for edit, and
    # that is not a workbench change this function recognises: the application
    # switches to SketcherWorkbench, which owns no ribbon tab, so
    # `WORKBENCH_TO_TAB` misses and every remaining branch returned before the
    # buttons were re-read. `_foamcad_last_workbench` had already been updated
    # by then, so no later tick tried again either -- the ribbon drew Line,
    # Arc, Trim and the dimension constraints grey for the whole editing
    # session while the commands behind them were enabled. Measured: 7 of 7
    # watched controls disagreed with their own QAction, and a single call to
    # `_refresh_button_actions` reconciled all 7.
    # BUG-1673: the same pass, sliced by the RefreshTrigger once it exists: run in one go it cost 60-70 ms at
    # 2,000 bodies on every tick after a selection change, inside whichever click came next.
    trigger = _REFRESH_TRIGGER[0]
    if trigger is not None:
        trigger.request()
    else:
        _refresh_button_actions()
    release_find_command_key()
    release_stock_letter_keys()
    # TI-C-010: name and select conflicting constraints of the sketch in edit.
    try:
        from .draw_session import poll_solver_feedback
        poll_solver_feedback()
    except Exception as exc:  # noqa: BLE001 - feedback must not stop the tick
        FoamApp.Console.PrintLog(f"[FoamCAD] solver feedback: {exc}\n")

    try:
        active = FoamGui.activeWorkbench()
        name = active.name() if active is not None and hasattr(active, "name") else ""
    except Exception:  # noqa: BLE001
        return
    previous = getattr(widget, "_foamcad_last_workbench", None)
    if name == previous:
        # Workbenches create their toolbars lazily on first activation.  Keep
        # Standard mode honest even when that toolbar did not exist during
        # install_ribbon(); Advanced/Developer still respect a user's later
        # manual hide choice.
        if _mode() == "standard":
            _legacy_toolbars(False)
        return
    if name == "SketcherWorkbench" and not _sketch_in_edit():
        # D-B088-6: the Sketcher button of the Advanced tab switches the workbench with no sketch open; the ribbon
        # stays where it is, as for the other workbench buttons. Not recorded, so the Sketch tab still comes up
        # on the tick a sketch opens for edit.
        if _mode() == "standard":
            _legacy_toolbars(False)
        return
    widget._foamcad_last_workbench = name

    # If the visible tab already belongs to the newly active workbench, it is
    # the most precise mapping available.  This is load-bearing for the six
    # FoamCADModel tabs and the two FoamCADPrepare tabs.
    current = _tab_spec(widget, widget.currentIndex())
    if current is not None and current.workbench == name:
        _legacy_toolbars(_mode() != "standard")
        _refresh_button_actions()
        return

    label = "Sketch" if name == "SketcherWorkbench" else WORKBENCH_TO_TAB.get(name)
    target = None
    for index in range(widget.count()):
        if label and i18n.tab_key(widget, index) == label:
            target = index
            break
        spec = getattr(widget.widget(index), "_foamcad_ext_tab", None)
        if not label and spec is not None and spec.workbench == name:
            target = index  # an extension's own workbench: reverse sync
            break
    if target is None:
        return
    if widget.currentIndex() != target:
        widget.blockSignals(True)
        widget.setTabVisible(target, True)
        widget.setCurrentIndex(target)
        widget.blockSignals(False)
        if hasattr(widget, '_foamcad_layout_apply'):
            widget._foamcad_layout_apply()
    _legacy_toolbars(_mode() != "standard")
    _refresh_button_actions()


QAT_COMMANDS = ("Std_Open", "Std_Save", "Std_Undo", "Std_Redo", "FoamCAD_CommandSearch")
_HISTORY_MENUS = {"Std_Undo": "::UndoDialog", "Std_Redo": "::RedoDialog"}


def _history_action(window, command):  # pragma: no cover - GUI
    """D-15: FoamCAD's own Undo/Redo tool action, the one carrying the history
    drop-down (Gui::UndoAction adds it to the stock Edit toolbar)."""
    _, QtGui, QtWidgets = _qt()
    wanted = _HISTORY_MENUS[command]
    for toolbar in window.findChildren(QtWidgets.QToolBar):
        if toolbar.objectName() == QAT_NAME:
            continue
        for action in toolbar.actions():
            menu = action.menu()
            if menu is not None and menu.metaObject().className().endswith(wanted):
                return action
    return None


def _python_command_action(command, parent):  # pragma: no cover - GUI
    """A QAction for a command no toolbar or menu has materialised yet."""
    _, QtGui, _ = _qt()
    try:
        info = FoamGui.Command.get(command).getInfo()
    except Exception:  # noqa: BLE001 - command not registered (yet)
        return None
    action = QtGui.QAction(_icon_cache.get_file(info.get("pixmap", "")), info.get("menuText", command), parent)
    action.setToolTip(info.get("toolTip", ""))
    from .commands_ux import COMMANDS  # BUG-2550: getInfo is the registration-time language; keep the English
    source = COMMANDS.get(command)
    if source is not None:
        i18n.keep_source(action, source.menu_text, source.tool_tip)
        action.setText(tr(source.menu_text))  # F-19-13
        action.setToolTip(tr(source.tool_tip))
    action.triggered.connect(lambda _checked=False, name=command: run_command(name))
    return action


def _populate_qat(toolbar):  # pragma: no cover - GUI
    """Fill the quick-access bar from stock actions; True once complete.

    FoamCAD creates a command's QAction only when a toolbar or menu first adds
    it, so at install time Save/Undo/Redo often have none. The sync tick calls
    this again until every slot is filled.
    """
    filled = getattr(toolbar, "_foamcad_filled", {})
    toolbar._foamcad_filled = filled
    window = FoamGui.getMainWindow()
    changed = False
    for command in QAT_COMMANDS:
        if command in filled:
            continue
        action = None
        if command in _HISTORY_MENUS:
            action = _history_action(window, command)
        elif command.startswith("Std_"):
            action = _command_action(command)
        else:
            action = _python_command_action(command, toolbar)
        if action is not None:
            filled[command] = action
            changed = True
    if changed:
        toolbar.clear()
        for command in QAT_COMMANDS:
            if command in filled:
                toolbar.addAction(filled[command])
    return len(filled) == len(QAT_COMMANDS)


def _install_qat(window, tabs=None):  # pragma: no cover - GUI
    """The quick-access bar sits in the ribbon tab row's left corner (D-11:
    it used to take a whole, often empty, toolbar row of its own)."""
    QtCore, _, QtWidgets = _qt()
    existing = window.findChild(QtWidgets.QToolBar, QAT_NAME)
    if existing is not None:
        return existing
    toolbar = QtWidgets.QToolBar("FoamCAD Quick Access", tabs or window)
    toolbar.setObjectName(QAT_NAME)
    toolbar.setMovable(False)
    toolbar.setIconSize(QtCore.QSize(16, 16))
    if tabs is not None:
        tabs.setCornerWidget(toolbar, QtCore.Qt.TopLeftCorner)
        toolbar.show()
    else:
        window.addToolBar(QtCore.Qt.TopToolBarArea, toolbar)
    _populate_qat(toolbar)
    return toolbar


def _install_file_menu(window):  # pragma: no cover - GUI
    _, QtGui, QtWidgets = _qt()
    menu = window.menuBar().findChild(QtWidgets.QMenu, "FoamCADFileMenu")
    if menu is not None:
        return menu
    menu = window.menuBar().addMenu(tr("FoamCAD File"))
    menu.setObjectName("FoamCADFileMenu")
    entries = (
        ("New Project", "FoamCAD_DocCreate"), ("Open", "Std_Open"), ("Save", "Std_Save"),
        ("Import STEP", "FoamCAD_ImportStep"), ("Import IGES", "FoamCAD_ImportIges"),
        ("Import BREP", "FoamCAD_ImportBrep"), ("Import STL", "FoamCAD_ImportStl"),
        ("Import OBJ", "FoamCAD_ImportObj"), ("Import glTF", "FoamCAD_ImportGltf"),
        ("Import PLY / 3MF", "FoamCAD_ImportMesh"),
        ("Export", "FoamCAD_Export"), ("Mark Revision", "FoamCAD_RevisionCreate"),
        ("Compare Revisions", "FoamCAD_RevisionCompare"),
        ("Validate && Export Package...", "FoamCAD_PublishPackage"),
        ("FoamCAD Options", "ui:preferences"),
    )
    for label, command in entries:
        action = QtGui.QAction(tr(label), menu)
        action.triggered.connect(lambda _checked=False, name=command: _run(name))
        menu.addAction(action)
    return menu


def _native_workbench_active():  # pragma: no cover - GUI
    """True while the workbench a `wb:` button opened is still the active one."""
    if not _NATIVE_WORKBENCH[0]:
        return False
    try:
        active = FoamGui.activeWorkbench()
        return active is not None and active.name() == _NATIVE_WORKBENCH[0]
    except Exception:  # noqa: BLE001
        return False


def _show_native_workbench():  # pragma: no cover - GUI
    """Show the active native workbench's own toolbars and the menu bar.

    The Advanced `wb:` buttons exist to hand the user FoamCAD's native tools;
    Standard mode's toolbar suppression hid exactly those (TI-F-004).
    """
    _, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return
    try:
        names = set(FoamGui.activeWorkbench().listToolbars())
    except Exception:  # noqa: BLE001
        names = set()
    for toolbar in window.findChildren(QtWidgets.QToolBar):
        if toolbar.objectName() in names:
            toolbar.setVisible(True)
    window.menuBar().show()


_LEGACY_TITLES = {
    "FoamCADModel": "FoamCAD Model",
    "FoamCADDirectEdit": "FoamCAD Direct Edit",
    "FoamCADPrepare": "FoamCAD Prepare",
    "FoamCADNamedRegions": "FoamCAD Named Regions",
    "FoamCADParameters": "FoamCAD Parameters",
    "FoamCADValidatePublish": "FoamCAD Validate and Publish",
}


#: toolbars Standard mode never hides: the ribbon's quick-access row, and the Edit in Context bar, shown while a
#: context is open (M7 D-B056-3: a tab or workspace switch hid it, so it came and went between runs).
KEPT_TOOLBARS = (QAT_NAME, "FoamCADContextBar")


def _legacy_toolbars(visible: bool):  # pragma: no cover - GUI
    """Suppress the workspace toolbars in Standard mode, or hand them back.

    Standard mode presents the ribbon *instead of* toolbars, so it hides all of
    them -- not just FoamCAD's six. It used to hide only those six, which left
    FoamCAD's own rows in place, and they are not neutral: `ribbon_coverage_
    check.STD_DEFAULT_TOOLBARS` records that `Std_New`, `Std_Part`, `Std_Group`,
    `Std_LinkActions` and `Std_VarSet` are kept off the ribbon *on purpose*,
    because they create documents and containers outside `DOC.*` that the
    publish gate does not understand. Leaving them on a visible toolbar
    published exactly the capability the ribbon had deliberately withheld. The
    active workbench's own row appeared on top of that, so switching to the
    Sketch or Assembly tab grew a second row of chrome the design never had.

    What is hidden is the window's toolbar *areas*, which is the chrome the
    ribbon replaces. Two things are deliberately outside that: the quick-access
    toolbar, which is the ribbon's own, and anything floating -- the selection
    minibar is a QToolBar but it is cursor-side furniture in `NoToolBarArea`,
    not a row along the top, and blanket-hiding every QToolBar took it out.

    Showing is *not* symmetric. FoamCAD's ToolBarManager shows the active
    workbench's toolbars and hides every other workbench's on each activation.
    Force-showing the whole set fought that on every switch and produced exactly
    the flapping it sounds like -- a toolbar visible or hidden depending on
    which of the two ran last. So Advanced and Developer restore only the active
    workspace's toolbar and leave the rest to the manager that owns them. The
    user's guarantee is unchanged: activate a workspace and its toolbar is there.
    """
    QtCore, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return
    if _native_workbench_active():
        _show_native_workbench()
        return
    if not visible:
        for toolbar in window.findChildren(QtWidgets.QToolBar):
            if toolbar.objectName() in KEPT_TOOLBARS:
                continue
            if window.toolBarArea(toolbar) == QtCore.Qt.NoToolBarArea:
                continue  # floating furniture, not a row the ribbon replaces
            toolbar.setVisible(False)
        return

    try:
        active = FoamGui.activeWorkbench()
        name = active.name() if active is not None and hasattr(active, "name") else ""
    except Exception:  # noqa: BLE001
        name = ""
    wanted = _LEGACY_TITLES.get(name)
    if wanted is None:
        return
    for toolbar in window.findChildren(QtWidgets.QToolBar):
        if toolbar.windowTitle() == wanted:
            toolbar.setVisible(True)


def _tab_spec(widget, index):  # pragma: no cover - GUI
    """The ribbon record behind a tab: extension pages carry their own."""
    spec = getattr(widget.widget(index), "_foamcad_ext_tab", None)
    return spec if spec is not None else TAB_BY_LABEL.get(i18n.tab_key(widget, index))


def _release_page(page):  # pragma: no cover - GUI
    """Disconnect a removed extension page from long-lived QActions."""
    _, _, QtWidgets = _qt()
    for button in page.findChildren(QtWidgets.QToolButton):
        native, slot = getattr(button, "_foamcad_native_slot", (None, None))
        if native is not None:
            try:
                native.changed.disconnect(slot)
            except (RuntimeError, TypeError):  # the action already died
                pass
    page.deleteLater()


def _reconcile_extension_tabs(tabs):  # pragma: no cover - GUI
    """Render the admitted `foamcad.ribbon` contributions after the built-ins.

    Runs on the GUI thread from the sync timer, so a registration before or
    after the ribbon exists is handled the same way (ADR-EXT-001). Only pages
    whose admitted tab changed are rebuilt (ISSUE-27, `plan_pages`); the rest
    are kept and moved into registration order. Identity is the page's
    `ext:<extension>/<tab>` key, never its label. A page that fails to build
    is logged and skipped so the built-in ribbon stays usable.
    """
    from foamcad import ribbon as public
    from .ribbon_extensions import admitted_tabs, current_policy, disabled_extensions, plan_pages

    policy = current_policy()
    disabled = disabled_extensions()
    stamp = (public.revision(), id(policy), getattr(getattr(policy, "mode", None), "value", None), disabled)
    if getattr(tabs, "_foamcad_ext_stamp", None) == stamp:
        return False
    tabs._foamcad_ext_stamp = stamp
    wanted, refusals = admitted_tabs(policy, disabled)
    for extension_id, reason in refusals:
        FoamApp.Console.PrintWarning(f"[FoamCAD] ribbon extension {extension_id} not shown: {reason}\n")
    _EXTENSION_COMMANDS.clear()
    for admitted in wanted:
        for group in admitted.tab.groups:
            for button in group.buttons:
                _EXTENSION_COMMANDS.add(button.action)
                _EXTENSION_COMMANDS.update(item.action for item in button.menu)
    current = tabs.widget(tabs.currentIndex())
    current_key = getattr(current, "_foamcad_ext_key", None)
    shown = [tabs.widget(index) for index in range(tabs.count())
             if getattr(tabs.widget(index), "_foamcad_ext_key", None) is not None]
    remove, build = plan_pages([(page._foamcad_ext_key, getattr(page, "_foamcad_ext_admitted", None))
                                for page in shown], wanted)
    order = [admitted.key for admitted in wanted]
    if not remove and not build and [page._foamcad_ext_key for page in shown] == order:
        return False  # e.g. a refused extension changed: the shown pages are already right
    tabs.blockSignals(True)
    try:
        pages = {}
        for page in shown:
            if page._foamcad_ext_key in remove:
                tabs.removeTab(tabs.indexOf(page))
                _release_page(page)
            else:
                pages[page._foamcad_ext_key] = page
        for admitted in build:
            try:
                page = _page(admitted.tab, tabs)
            except Exception as exc:  # noqa: BLE001 - isolate one contribution
                FoamApp.Console.PrintError(
                    f"[FoamCAD] ribbon extension tab {admitted.key} failed: {exc}\n")
                continue
            page._foamcad_ext_key = admitted.key
            page._foamcad_ext_tab = admitted.tab
            page._foamcad_ext_admitted = admitted
            index = tabs.addTab(page, admitted.tab.label)
            tabs.setTabToolTip(index, f"{admitted.extension_id} {admitted.version}"
                               + ("" if admitted.approved else tr(" -- not approved by this installation")))
            pages[admitted.key] = page
        present = [pages[key] for key in order if key in pages]
        base = tabs.count() - len(present)  # extension pages follow the built-ins
        for position, page in enumerate(present, start=base):
            if tabs.indexOf(page) != position:
                tabs.tabBar().moveTab(tabs.indexOf(page), position)
        restored = tabs.indexOf(pages[current_key]) if current_key in pages else None
        fallback = current_key is not None and restored is None
        if restored is not None:
            tabs.setCurrentIndex(restored)
        elif fallback:
            for index in range(tabs.count()):
                if i18n.tab_key(tabs, index) == "Design":
                    tabs.setCurrentIndex(index)
                    break
    finally:
        tabs.blockSignals(False)
    if fallback:
        _on_tab_changed(tabs, tabs.currentIndex())
    if hasattr(tabs, "_foamcad_layout_apply"):
        tabs._foamcad_layout_apply()
    _refresh_button_actions()
    return True


def stop_sync():
    """BUG-4439: stop the ribbon's sync tick. Called once the window is closing (its close accepted, or
    app_quit's close of every document), when the documents and views the tick reads are being deleted."""
    timer = getattr(_SHELL[0], "_foamcad_sync", None)
    try:
        if timer is not None:
            _gate_release(timer)  # BUG-2525: activity must not start it again
            timer.stop()
    except RuntimeError:  # the ribbon dock is gone already
        pass


def install_ribbon():  # pragma: no cover - requires a GUI session
    """Install the singleton ribbon, File menu, and quick-access toolbar."""
    QtCore, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    window.menuBar().hide()
    _retain_menu_shortcuts(window)
    existing = window.findChild(QtWidgets.QDockWidget, RIBBON_NAME)
    if existing is not None:
        existing.show()
        return existing

    _ensure_grid_command()

    try:  # UX-6: the language is in force before the first label is painted
        i18n.apply_preference()
    except Exception as exc:  # noqa: BLE001 - an unreadable catalogue leaves the ribbon in English
        FoamApp.Console.PrintWarning(f"[FoamCAD] language: {exc}\n")
    dock = QtWidgets.QDockWidget(tr("FoamCAD Ribbon"), window)
    dock.setObjectName(RIBBON_NAME)
    dock.setFeatures(QtWidgets.QDockWidget.NoDockWidgetFeatures)
    dock.setTitleBarWidget(QtWidgets.QWidget(dock))
    tabs = QtWidgets.QTabWidget(dock)
    tabs.setObjectName("FoamCADRibbonTabs")
    tabs.setDocumentMode(True)
    # The main window, not the dock: a docked child's palette reports colours
    # the application is not painted in (measured: Base #2d2d2d inside a
    # #f0f0f0 app), and reading the theme off it produced a dark ribbon.
    dock.setStyleSheet(_chrome_qss(window))
    for tab in RIBBON_SPEC:
        if tab.label == 'Design':
            design_pages = QtWidgets.QStackedWidget(tabs)
            design_pages.addWidget(_page(tab, design_pages))
            design_pages.addWidget(_compact_design_page(design_pages))
            tabs._foamcad_design_compact = design_pages
            tabs.tabBar().setTabData(tabs.addTab(design_pages, i18n.tr(tab.label)), tab.label)
        else:  # BUG-4459: only the landing tab is built on the start-up turn
            page = _page(tab, tabs, lazy=True)
            page._foamcad_tab_widget = tabs
            tabs.tabBar().setTabData(tabs.addTab(page, i18n.tr(tab.label)), tab.label)
    # PLAN-032 D9: FoamCAD opens with no model, so File is in front; `file_tab` moves to Design with the first one.
    for index in range(tabs.count()):
        if i18n.tab_key(tabs, index) == "File":
            tabs.setCurrentIndex(index)
            break
    tabs.currentChanged.connect(lambda index: _on_tab_changed(tabs, index))
    dock.setWidget(tabs)
    window.addDockWidget(QtCore.Qt.TopDockWidgetArea, dock)
    _keep_on_top(window, dock)
    _pin_ribbon_height(dock, tabs)
    tabs._foamcad_qat = _install_qat(window, tabs)
    try:
        from .preferences_page import install as install_preferences
        install_preferences()
    except Exception as exc:  # noqa: BLE001 - the ribbon must still come up
        FoamApp.Console.PrintWarning(f"[FoamCAD] preference page: {exc}\n")
    try:
        from .assembly_ui import install_joint_view_repair
        install_joint_view_repair()
        from .open_part import install as install_open_part  # PLAN-027 D17
        install_open_part()
    except Exception as exc:  # noqa: BLE001 - the ribbon must still come up
        FoamApp.Console.PrintWarning(f"[FoamCAD] joint view repair: {exc}\n")
    try:  # ISSUE-33: stock Assembly tools collapse an exploded state first
        from .commands_assembly_config import install_explode_edit_guard
        install_explode_edit_guard()
    except Exception as exc:  # noqa: BLE001 - the ribbon must still come up
        FoamApp.Console.PrintWarning(f"[FoamCAD] exploded-state edit guard: {exc}\n")
    try:  # PLAN-021 A3-13: the stock Sketcher tool settings show in the Options dock
        from .sketch_tool_settings import install as install_sketch_tool_settings
        install_sketch_tool_settings()
    except Exception as exc:  # noqa: BLE001 - the ribbon must still come up
        FoamApp.Console.PrintWarning(f"[FoamCAD] sketch tool settings: {exc}\n")
    try:
        from .commands_display import install_tree_menu
        install_tree_menu()
        from .commands_history import install_history_menu
        install_history_menu()
    except Exception as exc:  # noqa: BLE001 - the ribbon must still come up
        FoamApp.Console.PrintWarning(f"[FoamCAD] tree context menu: {exc}\n")
    _install_minimize(dock, tabs)
    _install_file_menu(window)
    from .layout_context import install as install_layout_context, install_layout_menu
    install_layout_context(window)
    install_layout_menu(tabs, window)
    try:  # A10: F1 command help, hidden ribbon groups, accessibility preset, safe save-picture renderer
        from . import accessibility, command_help, ribbon_customize
        from .commands_views import ensure_safe_save_picture
        command_help.install(window)
        ribbon_customize.apply(tabs)
        accessibility.apply(window=window)
        ensure_safe_save_picture()
    except Exception as exc:  # noqa: BLE001 - the ribbon must still come up
        FoamApp.Console.PrintWarning(f"[FoamCAD] shell options: {exc}\n")
    try:
        _reconcile_extension_tabs(tabs)
    except Exception as exc:  # noqa: BLE001 - the built-in ribbon must still come up
        FoamApp.Console.PrintError(f"[FoamCAD] ribbon extensions: {exc}\n")
    _legacy_toolbars(_mode() != "standard")

    timer = QtCore.QTimer(dock)
    timer.setObjectName("FoamCADRibbonWorkbenchSync")
    timer.setInterval(350)
    # D-08: sync on a change of document/selection/workbench, and at least
    # every 8th tick for enablement that none of them capture.
    from .statusbar import activity_stamp
    last = [None, 0]

    def tick():
        if in_native_command():  # BUG-3282: inside a native command's own event processing; the next tick syncs
            return
        try:
            _reconcile_extension_tabs(tabs)
        except Exception as exc:  # noqa: BLE001 - never stop the sync timer
            FoamApp.Console.PrintError(f"[FoamCAD] ribbon extensions: {exc}\n")
        stamp = (activity_stamp(), window.isVisible())
        last[1] += 1
        # BUG-1722: document, selection and workbench changes refresh at once through the stamp and the
        # RefreshTrigger signals, native command changes through the QAction `changed` signal; no idle poll.
        if stamp[0] is None or stamp != last[0] or (_IDLE_REFRESH_TICKS and last[1] % _IDLE_REFRESH_TICKS == 0):
            last[0] = stamp
            _sync_active_tab(tabs)
    timer.timeout.connect(tick)
    timer.start()
    from .idle_gate import manage  # BUG-2525: asleep while idle and out of edit; the first tick after waking syncs

    def wake():
        last[0] = None
    manage(timer, quiet=lambda: not in_native_command() and last[0] is not None and last[0][0] is not None,
           wake=wake)
    try:  # BUG-4439: no sync once the window has accepted its close; its documents and views are going away
        QtCore.QObject.connect(window, QtCore.SIGNAL("mainWindowClosed()"), stop_sync)
        QtWidgets.QApplication.instance().aboutToQuit.connect(stop_sync)
    except Exception as exc:  # noqa: BLE001 - active_view still guards a closed document
        FoamApp.Console.PrintWarning(f"[FoamCAD] ribbon sync stop at close: {exc}\n")
    try:  # BUG-361: do not wait for the next tick after a document or selection change
        _install_refresh_signals()
    except Exception as exc:  # noqa: BLE001 - the timer still keeps the ribbon current
        FoamApp.Console.PrintWarning(f"[FoamCAD] ribbon refresh signals: {exc}\n")
    dock._foamcad_tabs = tabs
    dock._foamcad_sync = timer
    tabs._foamcad_last_workbench = None
    _SHELL[0] = dock
    _sync_active_tab(tabs)
    _build_pages_later(tabs)
    from .file_tab import install as install_file_tab
    install_file_tab(tabs)
    return dock


def retranslate(dock=None):  # pragma: no cover - GUI
    """UX-6: re-label the whole ribbon in the language ``i18n`` now holds.

    Object names, ``_foamcad_label`` and tab identity (``i18n.tab_key``) stay
    English; only what is painted or read aloud changes.
    """
    _, QtGui, QtWidgets = _qt()
    dock = dock or _SHELL[0]
    tabs = getattr(dock, "_foamcad_tabs", None)
    if tabs is None:
        return
    dock.setWindowTitle(i18n.tr("FoamCAD Ribbon"))  # BUG-2550; the objectName stays RIBBON_NAME
    for item in dock.findChildren(QtWidgets.QToolButton) + dock.findChildren(QtGui.QAction):
        source, tip = item.property(i18n.SOURCE_PROPERTY), item.property(i18n.TIP_SOURCE_PROPERTY)
        if source:  # BUG-2550: 'More tools' and its menu, the quick-access Find Command
            item.setText(i18n.tr(source))
        if tip:
            item.setToolTip(i18n.tr(tip))
    for index in range(tabs.count()):
        if getattr(tabs.widget(index), "_foamcad_ext_tab", None) is None:
            tabs.setTabText(index, i18n.tr(i18n.tab_key(tabs, index)))
    for caption in dock.findChildren(QtWidgets.QLabel):
        source = getattr(caption, "_foamcad_source", None)
        if source:
            caption.setText(i18n.tr(source))
    for menu in dock.findChildren(QtWidgets.QMenu):
        source = getattr(menu, "_foamcad_source", None)
        if source:
            menu.setTitle(i18n.tr(source))
    _PURPOSE_TIPS.clear()
    for button in dock.findChildren(QtWidgets.QToolButton):
        spec = getattr(button, "_foamcad_spec", None)
        if spec is not None:
            button.setText(_face_text(spec))
            if spec.large:
                _size_large(button)  # a longer word needs more room than the English one did
            button.setAccessibleName(i18n.tr_label(spec))
            button._foamcad_rich_tip = None  # tips are rebuilt by the refresh below
            button._foamcad_disabled_tip = False
            button._foamcad_tip_state = None
            if spec.action.startswith(("ui:", "wb:")):  # the refresh below skips these
                button.setToolTip(_rich_tip(spec.action, i18n.tr_label(spec)))
        elif button.objectName() == "FoamCADMoreDesignTools":
            button.setText(i18n.tr("More design tools"))
            button.setAccessibleName(i18n.tr("More design tools"))
    for action in dock.findChildren(QtGui.QAction):
        entry = getattr(action, "_foamcad_spec", None)
        if entry is not None:
            action.setText(i18n.tr_label(entry))
    for menu in dock.findChildren(QtWidgets.QMenu):
        _refresh_menu_actions(menu)
    _refresh_button_actions(dock)
    pin = getattr(dock, "_foamcad_pin", None)
    if pin is not None:
        pin()


def set_ui_mode(mode: str):  # pragma: no cover - GUI
    """Apply the existing capability mode policy and persist the selection."""
    from foamcad.capability.modes import BuildProfile, OperatingMode, resolve

    chosen = OperatingMode(str(mode).lower())
    current = getattr(FoamApp, "__foamcad_policy__", None)
    profile = getattr(current, "profile", BuildProfile.STANDARD)
    policy = resolve(profile, chosen)
    if current is not None:
        # One provenance list across modes (ADR-EXT-001): facades built under
        # the previous policy keep seeing extensions recorded after the change.
        policy.extensions = current.extensions
    FoamApp.__foamcad_policy__ = policy
    FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD").SetString("OperatingMode", chosen.value)
    apply_workbench_visibility(policy)
    _legacy_toolbars(policy.native_workbenches)
    tabs = getattr(_SHELL[0], "_foamcad_tabs", None)  # D8: the Advanced tab follows the mode
    if tabs is not None and hasattr(tabs, "_foamcad_layout_apply"):
        tabs._foamcad_layout_apply()
    return policy


def _choose_mode():  # pragma: no cover - GUI
    _, _, QtWidgets = _qt()
    from foamcad.capability.modes import BuildProfile, offered_modes  # noqa: PLC0415

    # D-B093-3: only the modes this build's profile can run (Standard has no Developer mode)
    profile = getattr(getattr(FoamApp, "__foamcad_policy__", None), "profile", BuildProfile.STANDARD)
    choices = tuple(mode.value.title() for mode in offered_modes(profile))
    current = _mode().title()
    selected, accepted = QtWidgets.QInputDialog.getItem(
        FoamGui.getMainWindow(), tr("FoamCAD UI Mode"), tr("Mode:"), choices,
        choices.index(current) if current in choices else 0, False,
    )
    if accepted:
        try:
            return set_ui_mode(str(selected))
        except (TypeError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(
                FoamGui.getMainWindow(), tr("FoamCAD UI Mode"), i18n.kernel_words(exc)
            )
    return None


def apply_workbench_visibility(policy=None):
    """Persist Standard-mode curation through FoamCAD's supported parameter."""
    from foamcad.capability import (
        DEFAULT_WORKSPACES, HIDDEN_WORKBENCHES, RETAINED_WORKBENCHES,
    )

    policy = policy or getattr(FoamApp, "__foamcad_policy__", None)
    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Workbenches")
    managed = (
        set(DEFAULT_WORKSPACES)
        | set(RETAINED_WORKBENCHES)
        | set(HIDDEN_WORKBENCHES)
        | set(FoamGui.listWorkbenches())
    )
    existing = {item for item in params.GetString("Disabled", "").split(",") if item}
    visible = set(getattr(policy, "visible_workbenches", DEFAULT_WORKSPACES))
    disabled = (existing | (managed - visible)) - visible
    params.SetString("Disabled", ",".join(sorted(disabled)))
    _refresh_workbench_selector()
    return tuple(sorted(disabled))


def _refresh_workbench_selector():  # pragma: no cover - GUI
    """Emit FoamCAD's public workbench-list refresh without private APIs."""
    class FoamCADWorkbenchRefresh(FoamGui.Workbench):
        def Initialize(self):
            pass

        def GetClassName(self):
            return "Gui::PythonWorkbench"

    name = FoamCADWorkbenchRefresh.__name__
    try:
        if name in FoamGui.listWorkbenches():
            FoamGui.removeWorkbench(name)
        FoamGui.addWorkbench(FoamCADWorkbenchRefresh())
        FoamGui.removeWorkbench(name)
    except Exception as exc:  # noqa: BLE001 - the preference remains authoritative
        FoamApp.Console.PrintLog(
            f"[FoamCAD] workbench selector will refresh on next startup: {exc}\n"
        )


__all__ = [
    "RIBBON_NAME", "apply_workbench_visibility", "install_ribbon", "set_ui_mode",
]
