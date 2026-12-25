# SPDX-License-Identifier: LGPL-2.1-or-later
"""Selection mini-toolbar, shown beside the viewport when selection exists.

R5 P11: the action set follows what is selected. It used to be one fixed row
of five -- Pull, Move, Fill, Name Surface, Measure -- offered identically for a
vertex and for a body, which meant three of the five were dead on most
selections and the tools that *were* right for an edge were not there at all.

`ACTIONS` below is the whole of that change: a table keyed by the same pick
vocabulary the armed-tool machinery uses (`toolmode.kind_of`), so "what the
mini-toolbar offers for a face" and "what a tool will accept as a face" cannot
drift into two different ideas of what a face is.

The pure half -- the table and the rule for choosing a row from it -- sits
above the runtime divider and imports nothing from the application, so the
choice is checkable without a GUI session.
"""

from __future__ import annotations

try:
    from . import icon_cache as _icon_cache
    from .selection_tools import DATUM_TYPE_PREFIXES, is_datum_type
    from .toolmode import kind_of, kind_of_pick
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import icon_cache as _icon_cache  # type: ignore[no-redef]
    from selection_tools import DATUM_TYPE_PREFIXES, is_datum_type  # type: ignore[no-redef]
    from toolmode import kind_of, kind_of_pick  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


TOOLBAR_NAME = "FoamCADMiniBar"

#: Mixed or unknown picks have no modeling action valid for every target.
DEFAULT_KIND = "*"

#: kind -> ((label, command, icon), ...). Every command here is registered;
#: `Test/test_minibar.py` checks that against the command modules, so a row
#: cannot rot into a button that does nothing.
ACTIONS = {
    DEFAULT_KIND: (),
    "Face": (
        ("Pull", "FoamCAD_Pull", "pull"),
        ("Move", "FoamCAD_MoveFace", "move"),
        ("Offset", "FoamCAD_OffsetFace", "offset"),
        ("Fill", "FoamCAD_Fill", "fill"),
        ("Tangent", "FoamCAD_SelectTangent", "select"),
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Edge": (
        ("Round", "FoamCAD_DirectPullEdgeRound", "fillet"),
        ("Chamfer", "FoamCAD_Chamfer", "chamfer"),
        ("Tangent", "FoamCAD_SelectTangent", "select"),
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Vertex": (
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Body": (
        ("Move", "FoamCAD_DirectMoveBody", "place"),
        ("Subtract", "FoamCAD_DirectCombineSubtract", "subtract"),
        ("Split", "FoamCAD_DirectSplitBody", "splitbody"),
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Component": (
        ("Move Component", "FoamCAD_DirectMoveComponent", "place"),
    ),
    # BUG-2806/2807 (PLAN-024 2-C): a datum, a whole sketch and a sketch edge are not bodies and solid edges.
    # "Draw" (sketch on the plane / edit the sketch) is put in front at runtime for a planar datum and a sketch.
    "Datum": (
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Sketch": (
        ("Pull", "FoamCAD_DirectPullSketchRegion", "pull"),
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "SketchEdge": (
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
}

#: The refined kinds and the pick kind a tool's ``accepts`` and the selection filter know them by.
BASE_KIND = {"Datum": "Body", "Sketch": "Body", "SketchEdge": "Edge"}


def refine_kind(kind, type_id) -> str:
    """The pick *kind* (`toolmode` vocabulary) made specific for datums and sketches (BUG-2806/2807).

    A datum, whole or a sub-element of its shape, is ``Datum``; a whole sketch is ``Sketch``; an edge of a sketch
    is ``SketchEdge``. Everything else keeps its kind.
    """
    type_id = str(type_id or "")
    if kind in ("Body", "Face", "Edge", "Vertex") and is_datum_type(type_id):
        return "Datum"
    if type_id.startswith("Sketcher::"):
        if kind == "Body":
            return "Sketch"
        if kind == "Edge":
            return "SketchEdge"
    return kind

#: BUG-2900: what a pick inside a linked component is told before it is edited.
SHARED_DEFINITION = "Shared definition: a change here changes every occurrence of this component"
_LINK_TYPES = ("App::Link", "Assembly::AssemblyLink")


def link_path(subname) -> str:
    """The link path of a sub-name, mapped element names (``;g1;SKT.``) left out: ``"Lnk.Face2"`` -> ``"Lnk."``."""
    parts = str(subname or "").split(".")
    path = [part for part in parts[:-1] if part and not part.startswith(";")]
    return ".".join(path) + "." if path else ""


def _is_link(obj) -> bool:
    return getattr(obj, "TypeId", "") in _LINK_TYPES or hasattr(obj, "LinkedObject")


def linked_on_path(obj, subname) -> bool:
    """True when *subname* below *obj* passes through a link/component occurrence (BUG-2900): *obj* itself or an
    object on its path is a link. A Body's own feature path (``"Pad.Face6"`` below a PartDesign Body) or an App::Part
    child is not one (BUG-3776); an object on the path that cannot be found counts as linked."""
    if _is_link(obj):
        return True
    document = getattr(obj, "Document", None)
    for name in link_path(subname).split(".")[:-1]:
        child = document.getObject(name) if document is not None else None
        if child is None or _is_link(child):
            return True
    return False


def shared_definition(entries) -> bool:
    """True when a selected sub-element lies inside a link/component occurrence (BUG-2900)."""
    for entry in entries or ():
        names = list(getattr(entry, "SubElementNames", ()) or ())
        obj = getattr(entry, "Object", None)
        if any(name and linked_on_path(obj, name) for name in names):
            return True
    return False

#: PLAN-016 3.2 (BUG-1232): several faces / edges of ONE object. Only commands that act on every
#: selected sub-element: Pull/Offset/Fill read all faces of the first entry (`_selected_faces`),
#: Round/Chamfer read the whole edge list of one object. Move and Tangent are single-pick tools.
MULTI_FACE_ACTIONS = (
    ("Pull", "FoamCAD_Pull", "pull"),
    ("Offset", "FoamCAD_OffsetFace", "offset"),
    ("Fill", "FoamCAD_Fill", "fill"),
    ("Measure", "FoamCAD_Measure", "measure"),
)
MULTI_EDGE_ACTIONS = (
    ("Round", "FoamCAD_DirectPullEdgeRound", "fillet"),
    ("Chamfer", "FoamCAD_Chamfer", "chamfer"),
    ("Measure", "FoamCAD_Measure", "measure"),
)

#: BUG-2899: faces / edges spread over several bodies: the commands that take every selected sub-element
#: whatever its body (the viewport menu's multi-body rows, `viewport_menu._ops_rows`).
MULTI_BODY_FACE_ACTIONS = (
    ("Offset", "FoamCAD_OffsetFace", "offset"),
    ("Fill", "FoamCAD_Fill", "fill"),
    ("Measure", "FoamCAD_Measure", "measure"),
)
MULTI_BODY_EDGE_ACTIONS = (
    ("Round", "FoamCAD_Fillet", "fillet"),
    ("Chamfer", "FoamCAD_Chamfer", "chamfer"),
    ("Measure", "FoamCAD_Measure", "measure"),
)

#: D8 (R5-C3.1): the CFD-naming tools live on their own rows, shown while a
#: Prepare / Regions / Publish tab is active, so a modelling pick is not offered
#: "Name Surface" and a CFD pick is not offered Pull.
CFD_ONLY = {"FoamCAD_NameSurface", "FoamCAD_NameVolume", "FoamCAD_SaveSelection"}
CFD_ACTIONS = {
    DEFAULT_KIND: (),
    "Face": (
        ("Name Surface", "FoamCAD_NameSurface", "namesurf"),
        ("Tangent", "FoamCAD_SelectTangent", "select"),
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Edge": (
        ("Tangent", "FoamCAD_SelectTangent", "select"),
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Vertex": (
        ("Measure", "FoamCAD_Measure", "measure"),
        ("Save Selection", "FoamCAD_SaveSelection", "selectall"),
    ),
    "Body": (
        ("Name Volume", "FoamCAD_NameVolume", "namevol"),
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Component": (
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Datum": (
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Sketch": (
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "SketchEdge": (
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
}

_CFD_TABS = ("Prepare", "Regions", "Publish")

#: A4-10: the rows while the Surface tab is current. Each command opens its own options form on the pick
#: (the Surface tools are forms, not armed modes), so a row only has to name a tool whose form takes that
#: kind: a face to extend/trim/offset/thicken/edit/match, a boundary or seam edge to extend/blend/check, a
#: curve or sheet body to offset/thicken/edit/analyse.
SURFACE_ACTIONS = {
    DEFAULT_KIND: (),
    "Face": (
        ("Extend", "FoamCAD_SurfaceExtend", "surfextend"),
        ("Trim", "FoamCAD_SurfaceTrim", "surftrim"),
        ("Offset", "FoamCAD_SurfaceOffset", "offset"),
        ("Thicken", "FoamCAD_SurfaceThicken", "part_thickness"),
        ("Edit Surface", "FoamCAD_EditSurface", "surfedit"),
        ("Match", "FoamCAD_SurfaceMatch", "surfmatch"),
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Edge": (
        ("Extend", "FoamCAD_SurfaceExtend", "surfextend"),
        ("Blend", "FoamCAD_SurfaceBlend", "surfblend"),
        ("Continuity", "FoamCAD_SurfaceContinuity", "continuity"),
        ("Offset Curve", "FoamCAD_CurveOffset", "curveoffset"),
        ("Analysis", "FoamCAD_CurveAnalysis", "curveanalysis"),
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Vertex": (
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Body": (
        ("Offset", "FoamCAD_SurfaceOffset", "offset"),
        ("Thicken", "FoamCAD_SurfaceThicken", "part_thickness"),
        ("Edit Curve", "FoamCAD_EditCurve", "curveedit"),
        ("Offset Curve", "FoamCAD_CurveOffset", "curveoffset"),
        ("Analysis", "FoamCAD_CurveAnalysis", "curveanalysis"),
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Component": (
        ("Move Component", "FoamCAD_DirectMoveComponent", "place"),
    ),
    "Datum": (
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "Sketch": (
        ("Edit Curve", "FoamCAD_EditCurve", "curveedit"),
        ("Offset Curve", "FoamCAD_CurveOffset", "curveoffset"),
        ("Analysis", "FoamCAD_CurveAnalysis", "curveanalysis"),
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
    "SketchEdge": (
        ("Offset Curve", "FoamCAD_CurveOffset", "curveoffset"),
        ("Analysis", "FoamCAD_CurveAnalysis", "curveanalysis"),
        ("Measure", "FoamCAD_Measure", "measure"),
    ),
}

_TABLES = {"model": ACTIONS, "cfd": CFD_ACTIONS, "surface": SURFACE_ACTIONS}


def workflow_for_tab(tab) -> str:
    """``"cfd"`` for the CFD-preparation ribbon tabs, ``"surface"`` for Surface, ``"model"`` for the rest."""
    if tab == "Surface":
        return "surface"
    return "cfd" if tab in _CFD_TABS else "model"


def actions_for(kinds, workflow="model") -> tuple:
    """The row to show for a selection of *kinds*.

    A selection of one kind gets that kind's row. A mixed selection gets the
    default row rather than a union of the two: a union would offer Round for
    the edge and Pull for the face and run whichever the user clicked against
    the whole selection, which is not what either button says.
    """
    if workflow not in _TABLES:
        raise ValueError(tr("unknown minibar workflow {workflow!r}; expected one of {sorted}").format(
                             workflow=workflow, sorted=sorted(_TABLES)))  # i18n-ok: codes
    table = _TABLES[workflow]
    distinct = {str(kind) for kind in kinds if kind}
    if len(distinct) == 1:
        return table.get(distinct.pop(), table[DEFAULT_KIND])
    return table[DEFAULT_KIND]


def selection_kinds(entries) -> tuple:
    """The pick kinds in a `getSelectionEx()` result.

    Split out so the mapping from FoamCAD's selection shape to the pick
    vocabulary is one pure function rather than a loop inside a Qt callback.
    An entry with no sub-elements is a whole object, which `kind_of` reports as
    a Body.
    """
    kinds = []
    for entry in entries or ():
        names = list(getattr(entry, "SubElementNames", ()) or ())
        obj = getattr(entry, "Object", None)
        type_id = getattr(obj, "TypeId", "")
        if not names:
            kinds.append(refine_kind(kind_of_pick(obj), type_id))
            continue
        kinds.extend(refine_kind(kind_of(name.rsplit(".", 1)[-1]), type_id) for name in names)  # ";g1;SKT.Edge1" is an Edge
    return tuple(kinds)


def actions_for_entries(entries, workflow="model") -> tuple:
    """Only show operations whose target is the complete selection."""
    entries = tuple(entries or ())
    if not entries:
        return ()
    kinds = selection_kinds(entries)
    if len(entries) == 2 and kinds == ("Body", "Body"):
        return (("Combine", "FoamCAD_DirectCombineMerge", "combine"),)
    if len(entries) != 1:
        # BUG-2899: faces (or edges) on several bodies get what the viewport menu offers them.
        if workflow == "model" and set(kinds) == {"Face"}:
            return MULTI_BODY_FACE_ACTIONS
        if workflow == "model" and set(kinds) == {"Edge"}:
            return MULTI_BODY_EDGE_ACTIONS
        return ()
    if len(kinds) > 1:
        if workflow == "model" and set(kinds) == {"Face"}:
            return MULTI_FACE_ACTIONS
        if workflow == "model" and set(kinds) == {"Edge"}:
            return MULTI_EDGE_ACTIONS
        return ()
    return actions_for(kinds, workflow)


# ---------------------------------------------------------------- runtime


def hides_for_tool(armed, active_tool, summary=False, card=False) -> bool:
    """BUG-4630: the minibar stays away while a tool owns the canvas. A tool is armed only when its command
    started on an empty selection; one started on a pick (Pull on the face the minibar was shown for) opens
    its options form unarmed, so the open form counts too. The idle context summary (*summary*) is no tool.
    M7 D-B053-2: an open card (Mate, Create joint, Insert part: a window of its own) is a tool too; the minibar
    was drawn over it and covered its buttons."""
    return bool(armed) or bool(card) or (bool(active_tool) and not summary)


def _card_open():  # pragma: no cover - GUI
    """Whether a card (a non-modal dialog window of the main window) is on screen."""
    import FoamGui  # noqa: PLC0415

    QtWidgets = _qt()[2]
    window = FoamGui.getMainWindow()
    return any(dialog.isVisible() and dialog.isWindow() and dialog.parent() is window
               for dialog in window.findChildren(QtWidgets.QDialog)) if window is not None else False


def _tool_open():  # pragma: no cover - GUI
    try:
        from .options_host import _find, active_tool
        from .toolmode import armed
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import _find, active_tool  # type: ignore[no-redef]
        from toolmode import armed  # type: ignore[no-redef]
    summary = getattr(_find(), '_foamcad_context_summary', False)
    return hides_for_tool(armed() is not None, active_tool(), summary, _card_open())


def _run_command(name):
    """Start a toolbar command through the native-command broker (PLAN-019 P7-NAT, NF-052), for one use (BUG-4782)."""
    try:
        from .native_tasks import run_command
        from .options_host import run_once
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from native_tasks import run_command  # type: ignore[no-redef]
        from options_host import run_once  # type: ignore[no-redef]
    return run_once(name, run_command)


def _qt():  # pragma: no cover - GUI
    try:
        from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from PySide import QtCore, QtGui  # type: ignore[no-redef]  # noqa: PLC0415

        QtWidgets = QtGui
    return QtCore, QtGui, QtWidgets


_OBSERVER = [None]


def _active_workflow():  # pragma: no cover - GUI
    """``"cfd"`` while a Prepare / Regions / Publish ribbon tab is current."""
    try:
        from .layout_context import tab_key
        from .ribbon import _SHELL
        tabs = getattr(_SHELL[0], "_foamcad_tabs", None)
        return workflow_for_tab(tab_key(tabs, tabs.currentIndex())) if tabs is not None else "model"
    except Exception:  # noqa: BLE001 - no shell yet: the modelling rows
        return "model"


def install_minibar():  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415

    QtCore, QtGui, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    toolbar = window.findChild(QtWidgets.QToolBar, TOOLBAR_NAME)
    if toolbar is None:
        toolbar = QtWidgets.QToolBar("Selection Tools", window)
        toolbar.setObjectName(TOOLBAR_NAME)
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setWindowFlags(QtCore.Qt.ToolTip | QtCore.Qt.FramelessWindowHint)
        toolbar.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        toolbar._foamcad_actions = ()

    def populate(actions):
        """Rebuild the row, but only when it actually changed.

        The guard is not an optimisation: this runs on every `addSelection`,
        and clearing a QToolBar the user is mid-click on would delete the
        QAction under the cursor.
        """
        if actions == getattr(toolbar, "_foamcad_actions", ()):
            return actions
        toolbar.clear()
        for label, command, icon in actions[:3]:
            action = QtGui.QAction(_icon_cache.get(icon), tr(label), toolbar)
            action.triggered.connect(
                lambda _checked=False, name=command: _run_command(name)
            )
            toolbar.addAction(action)
        if len(actions) > 3:
            more = QtWidgets.QToolButton(toolbar)
            more.setText(tr("More"))
            more.setAccessibleName("More selection actions")
            menu = QtWidgets.QMenu(more)
            for label, command, icon in actions[3:]:
                action = menu.addAction(_icon_cache.get(icon), tr(label))
                action.triggered.connect(
                    lambda _checked=False, name=command: _run_command(name)
                )
            more.setMenu(menu)
            more.setPopupMode(QtWidgets.QToolButton.InstantPopup)
            toolbar.addWidget(more)
        toolbar._foamcad_actions = actions
        toolbar.adjustSize()
        return actions

    def show_at_cursor():
        from .input_context import is_model_viewport, native_edit_active, pointer_at

        at, canvas = pointer_at()  # BUG-3415: the input tools' pointer too, not only the real cursor
        if not is_model_viewport(canvas) or native_edit_active() or _tool_open():
            toolbar.hide()
            return
        entries = FoamGui.Selection.getSelectionEx()
        if not entries:
            toolbar.hide()
            return
        actions = actions_for_entries(entries, _active_workflow())
        from .commands import planar_face_pick
        selected_sketch = (len(entries) == 1 and
                           str(getattr(entries[0].Object, 'TypeId', '')).startswith('Sketcher::'))
        if ((len(entries) == 1 and len(selection_kinds(entries)) == 1
             and planar_face_pick(entries) is not None) or selected_sketch):
            actions = (("Draw", "FoamCAD_CreateSketch", "sketch"),) + actions
        if not actions:
            toolbar.hide()
            return
        populate(actions)
        warning = tr(SHARED_DEFINITION) if shared_definition(entries) else ""
        for action in toolbar.actions() if warning else ():  # BUG-2900: say so before a shared definition is edited
            action.setToolTip((action.toolTip() or action.text()) + "\n" + warning)
        point = at + QtCore.QPoint(18, 18)
        screen = QtWidgets.QApplication.screenAt(point)
        if screen is not None:
            canvas_rect = QtCore.QRect(canvas.mapToGlobal(QtCore.QPoint(0, 0)), canvas.size())
            available = screen.availableGeometry().intersected(canvas_rect)
            hint = toolbar.sizeHint()
            point.setX(min(point.x(), available.right() - hint.width()))
            point.setY(min(point.y(), available.bottom() - hint.height()))
            point.setX(max(point.x(), available.left()))
            point.setY(max(point.y(), available.top()))
        toolbar.move(point)
        toolbar.show()
        toolbar.raise_()
        if hasattr(toolbar, '_foamcad_context_timer'):
            toolbar._foamcad_context_timer.start()

    show_timer = getattr(toolbar, '_foamcad_show_timer', None)
    if show_timer is None:
        show_timer = QtCore.QTimer(toolbar)
        show_timer.setSingleShot(True)
        toolbar._foamcad_show_timer = show_timer
    else:
        try:
            show_timer.timeout.disconnect()
        except (RuntimeError, TypeError):
            pass
    show_timer.timeout.connect(show_at_cursor)

    def schedule_show():
        if show_timer.isActive():
            return  # BUG-3163: a native burst (2172 adds) restarted the timer per add; one pending show is enough
        toolbar.hide()
        show_timer.start(160)

    class Observer:
        def addSelection(self, *_args):
            schedule_show()

        def removeSelection(self, *_args):
            schedule_show()

        def clearSelection(self, *_args):
            show_timer.stop()
            toolbar.hide()

        def setSelection(self, *_args):
            schedule_show()

    if _OBSERVER[0] is None:
        _OBSERVER[0] = Observer()
        FoamGui.Selection.addObserver(_OBSERVER[0])
    show_at_cursor()
    toolbar._foamcad_show_at_cursor = show_at_cursor
    toolbar._foamcad_populate = populate
    if not hasattr(toolbar, '_foamcad_context_timer'):
        def hide_outside_context():
            from .input_context import is_model_viewport, native_edit_active, pointer_at
            if not toolbar.isVisible():  # D-08: no polling while hidden
                toolbar._foamcad_context_timer.stop()
                return
            hovered = pointer_at()[1]
            on_toolbar = hovered is toolbar or (hovered is not None and toolbar.isAncestorOf(hovered))
            if toolbar.isVisible() and (native_edit_active() or _tool_open() or
                                      (not on_toolbar and not is_model_viewport(hovered))):
                toolbar.hide()
        timer = QtCore.QTimer(toolbar)
        timer.timeout.connect(hide_outside_context)
        timer.setInterval(100)
        timer.start()
        toolbar._foamcad_context_timer = timer
    return toolbar


__all__ = [
    "BASE_KIND", "DATUM_TYPE_PREFIXES", "MULTI_BODY_EDGE_ACTIONS", "MULTI_BODY_FACE_ACTIONS", "is_datum_type",
    "refine_kind", "SHARED_DEFINITION", "link_path", "linked_on_path", "shared_definition", "ACTIONS", "MULTI_EDGE_ACTIONS", "MULTI_FACE_ACTIONS", "CFD_ACTIONS", "CFD_ONLY", "DEFAULT_KIND", "workflow_for_tab", "TOOLBAR_NAME", "actions_for", "actions_for_entries", "hides_for_tool", "install_minibar",
    "selection_kinds",
]
