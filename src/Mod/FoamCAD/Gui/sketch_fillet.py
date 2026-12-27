# SPDX-License-Identifier: LGPL-2.1-or-later
"""Sketch Fillet with an exact radius (TI-C-014).

The native Sketcher fillet guesses a radius from the pick and offers no field
for it.  This dock is the SolidWorks/SpaceClaim flow instead: type the radius,
pick corners (sketch vertices) or two lines in the sketch being edited, and
Enter/Done applies CAD.SKETCH.FILLET once -- one undo step, a Radius
constraint on every new arc.  Esc or Cancel leaves without changing anything.
"""

from __future__ import annotations

import FoamApp
import FoamGui
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
    from . import tool_guidance
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
    import tool_guidance  # type: ignore[no-redef]

DOCK_NAME = "FoamCADSketchFillet"
_PARAMS = "User parameter:BaseApp/Preferences/Mod/FoamCAD"
_ACTIVE = [None]
RADIUS_MIN = 0.001  # BUG-5206: 0.0001 made a 100 nm arc (the facade: MIN_FILLET_RADIUS)
RADIUS_MAX = 1.0e6
RADIUS_RANGE_NOTE = "Radius must be a positive length from 0.001 to 1000000 mm."


def _qt():
    from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415

    return QtCore, QtGui, QtWidgets


def anything_in_edit() -> bool:
    """Whether the active document has an object in edit (``allow_edit`` of a panel that works beside it, F-13-2)."""
    gui = FoamGui.activeDocument()
    return gui is not None and gui.getInEdit() is not None


def sketch_in_edit():
    gui = FoamGui.activeDocument()
    obj = getattr(gui.getInEdit() if gui is not None else None, "Object", None)
    if obj is not None and str(getattr(obj, "TypeId", "")).startswith("Sketcher::"):
        return obj
    return None


def default_radius(sketch) -> float:
    """Last radius used, else a tenth of the shortest line, else 1 mm."""
    stored = FoamApp.ParamGet(_PARAMS).GetFloat("SketchFilletRadius", 0.0)
    if stored >= RADIUS_MIN:
        return stored
    lengths = []
    for index, geometry in enumerate(getattr(sketch, "Geometry", ())):
        if type(geometry).__name__ == "LineSegment" and not sketch.getConstruction(index):
            lengths.append(geometry.length())
    if lengths and min(lengths) > 0:
        return float(f"{0.1 * min(lengths):.2g}")
    return 1.0


def picked_targets(sketch):
    """(corners, edges, points) from the selection inside the sketch in edit.

    VertexN maps to (geometry, start/end) through the sketch's own vertex
    table; EdgeN is geometry N-1.  Pick points are taken back into sketch
    coordinates and used only when they lie on the picked line; otherwise the
    line's midpoint is the reference.
    """
    corners, edges, points = [], [], []
    inverse = sketch.getGlobalPlacement().inverse()
    # resolve=1: real viewport picks otherwise arrive as mapped names
    # (";g1v2.vertex2"); resolved, they are the sketch's own VertexN/EdgeN.
    for entry in FoamGui.Selection.getSelectionEx("", 1):
        names = list(entry.SubElementNames)
        picked = list(getattr(entry, "PickedPoints", ()) or ())
        for number, name in enumerate(names):
            path = name.split(".")
            if entry.Object is not sketch and sketch.Name not in path[:-1]:
                continue
            element = path[-1]
            if element.startswith("Vertex"):
                geometry, position = sketch.getGeoVertexIndex(int(element[6:]) - 1)
                if geometry >= 0 and int(position) in (1, 2):
                    corners.append([int(geometry), int(position)])
            elif element.startswith("Edge"):
                geometry = int(element[4:]) - 1
                curve = sketch.Geometry[geometry]
                point = None
                if number < len(picked):
                    local = inverse.multVec(picked[number])
                    local.z = 0.0  # edit mode draws the sketch slightly off its plane
                    try:
                        if curve.toShape().distToShape(
                                __import__("Part").Vertex(local))[0] < 1e-6 * max(1.0, curve.length()):
                            point = local
                    except Exception:  # noqa: BLE001 - fall back to the midpoint
                        point = None
                if point is None:
                    first, last = curve.FirstParameter, curve.LastParameter
                    point = curve.value((first + last) / 2.0)
                edges.append(geometry)
                points.append((point.x, point.y))
    return corners, edges, points


def _describe(corners, edges) -> str:
    if corners:
        return tr("{count} corner(s) picked").format(count=len(corners))
    if len(edges) == 2:
        return tr("2 lines picked")
    if edges:
        return tr("{count} line(s) picked — pick exactly two lines, or corners").format(count=len(edges))
    return tr("Pick corners (sketch vertices) or two lines")


def refused_text(message) -> str:
    """BUG-3604: the panel's refusal line in user words ("refused: Sketch Fillet: the two lines ..."), not the
    facade's "CAD.SKETCH.FILLET: ..." the Report view keeps."""
    try:
        from .result_text import plain_message  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from result_text import plain_message  # type: ignore[no-redef]  # noqa: PLC0415
    return "refused: " + plain_message(message)


def unread_entry(*boxes):
    """BUG-4873: why the text of the first of *boxes* in use that holds no value is none ("" when all do). Qt puts
    the old number back for such text without a signal, on Enter and on leaving the box."""
    return next(filter(None, (box._foamcad_problem() for box in boxes if box.isEnabled())), "")


def apply(sketch, radius_mm: float, then):
    """Fillet the picked targets through the facade; `then(result, text)` once it ended (2D.2: the command may
    run in a worker). Returns what `invoke` returned, or None when nothing ran."""
    from foamcad.facade import Quantity
    from .commands import invoke

    corners, edges, points = picked_targets(sketch)
    params = {"sketch": sketch.Name, "radius": Quantity(radius_mm, "mm")}
    if corners:
        params["corners"] = corners
    elif len(edges) == 2:
        params["edges"] = edges
        params["points"] = [[Quantity(x, "mm"), Quantity(y, "mm")] for x, y in points]
    else:
        then(None, _describe(corners, edges))
        return None

    def done(result):
        then(result, f"filleted with R {radius_mm:g} mm" if result.succeeded else refused_text(result.message))

    result = invoke("CAD.SKETCH.FILLET", then=done, **params)
    if result is None:
        then(None, "no active document")
    return result


def close():
    dock = _ACTIVE[0]
    if dock is not None:
        dock._foamcad_close()


def show(sketch):  # pragma: no cover - requires a GUI session
    """Open the fillet dock for the sketch in edit."""
    QtCore, QtGui, QtWidgets = _qt()
    close()
    window = FoamGui.getMainWindow()

    dock = QtWidgets.QDockWidget(tr("Sketch Fillet"), window)
    dock.setObjectName(DOCK_NAME)
    frame = QtWidgets.QWidget(dock)
    frame_layout = QtWidgets.QVBoxLayout(frame)
    # BUG-4660: a dock squeezed by the ones above it cut the wrapped texts in half; they scroll instead
    scroll = QtWidgets.QScrollArea(frame)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    body = QtWidgets.QWidget(scroll)
    layout = QtWidgets.QVBoxLayout(body)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setAlignment(QtCore.Qt.AlignTop)
    layout.addWidget(QtWidgets.QLabel(tr("<b>Sketch Fillet</b>"), body))
    note = QtWidgets.QLabel(body)
    tool_guidance.set_note(
        note, tr("Type the radius, then pick corners or two lines."),
        tr("Type the radius, then pick corners or two lines: each pick is filleted at once. "
        "Enter takes what was picked before. Done closes, Esc cancels."))
    note.setWordWrap(True)
    layout.addWidget(note)
    form = QtWidgets.QFormLayout()
    from .options_host import _expression_spin_box  # noqa: PLC0415 - PLAN-021 A3-10: "20/4", "1 in", "wall/2"

    radius = _expression_spin_box("length")(body)
    radius.setObjectName("FoamCADSketchFilletRadius")
    radius.setDecimals(4)
    radius.setRange(RADIUS_MIN, RADIUS_MAX)  # no suffix: the typed text is evaluated whole (A3-10)
    radius.setValue(default_radius(sketch))
    form.addRow(tr("Radius (mm)"), radius)
    layout.addLayout(form)
    targets = QtWidgets.QLabel("", body)
    targets.setObjectName("FoamCADSketchFilletTargets")
    targets.setWordWrap(True)
    layout.addWidget(targets)
    status = QtWidgets.QLabel("", body)
    status.setObjectName("FoamCADSketchFilletStatus")
    status.setWordWrap(True)
    layout.addWidget(status)
    buttons = QtWidgets.QHBoxLayout()
    done = QtWidgets.QPushButton(tr("Done"), frame)
    cancel = QtWidgets.QPushButton(tr("Cancel"), frame)
    buttons.addWidget(done)
    buttons.addWidget(cancel)
    scroll.setWidget(body)
    frame_layout.addWidget(scroll)
    frame_layout.addLayout(buttons)
    dock.setWidget(frame)

    closed = [False]
    armed = [False]   # PLAN-021 A3-07: after the first fillet, a complete pick is filleted at once
    busy = [False]
    from .sketch_tools import clear_ghost, show_ghost  # noqa: PLC0415 - sketch_tools imports this module

    def ghost(*_args):
        """PLAN-021 A3-07: the arc each picked line corner would get at the typed radius (nothing committed)."""
        from foamcad.cad.sketch_edit import corner_curves, fillet_preview_geometry  # noqa: PLC0415

        curves = []
        if not closed[0] and not busy[0]:
            try:
                corners, edges, points = picked_targets(sketch)
                pairs = ([(edges[0], edges[1], points)] if len(edges) == 2 and not corners else
                         [(pair[0], pair[1], [(ref.x, ref.y) for ref in pair[2:]]) for pair in
                          (corner_curves(sketch, g, p) for g, p in corners) if pair])
                curves = [c for a, b, picks in pairs
                          for c in fillet_preview_geometry(sketch, a, b, float(radius.value()), picks)]
            except Exception:  # noqa: BLE001 - selection mid-change or an unfit corner: no ghost
                curves = []
        if curves:
            show_ghost(sketch, curves)
        else:
            clear_ghost()

    def refresh(*_args):
        if closed[0]:
            return
        try:
            corners, edges, _ = picked_targets(sketch)
            targets.setText(_describe(corners, edges))
        except Exception as exc:  # noqa: BLE001 - selection may be mid-change
            targets.setText(str(exc))
            return
        ghost()
        if armed[0] and not busy[0] and (corners or len(edges) == 2):
            commit()

    picks = [0]   # picks and un-picks so far, for watch_empty_clicks

    class Observer:
        def addSelection(self, *_):
            picks[0] += 1
            QtCore.QTimer.singleShot(0, refresh)

        removeSelection = addSelection

        def clearSelection(self, *_):
            QtCore.QTimer.singleShot(0, refresh)

        setSelection = clearSelection

    observer = Observer()

    from .options_host import _event_filter, _has_keyboard  # noqa: PLC0415
    from . import event_dispatch  # noqa: PLC0415
    from .native_tasks import in_command  # noqa: PLC0415

    def escape_filter(watched, event):
        """Esc anywhere in the main window cancels the tool, not the sketch."""
        if (event.type() == QtCore.QEvent.KeyPress
                and event.key() == QtCore.Qt.Key_Escape
                and QtWidgets.QApplication.activeModalWidget() is None):
            finish()
            return True
        if (event.type() == QtCore.QEvent.KeyPress and watched is radius
                and event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter)):
            QtCore.QTimer.singleShot(0, commit)
            return True
        return False

    escape = _event_filter(escape_filter, dock)  # BUG-215

    def leave_filter(_watched, event):
        """BUG-4873: on leaving the box Qt puts the old number back; the next commit says so and does not use it."""
        reason = unread_entry(radius) if event.type() == QtCore.QEvent.FocusOut else ""
        if reason:
            typed_invalid[0], unread[0] = True, reason
            status.setText(tr(reason) + "." + tr(" Kept %g mm; press Enter again to use it.") % radius.value())
        return False

    radius.installEventFilter(_event_filter(leave_filter, dock))
    timer = QtCore.QTimer(dock)
    timer.setInterval(300)

    def finish():
        if closed[0]:
            return
        closed[0] = True
        clear_ghost()  # A3-07: Esc, Cancel, Done or leaving the sketch drops the preview
        if not typed_invalid[0]:  # PLAN-021 A3-03: a typed radius is kept, not dropped
            radius.interpretText()
            FoamApp.ParamGet(_PARAMS).SetFloat("SketchFilletRadius", float(radius.value()))
        timer.stop()
        event_dispatch.remove(QtWidgets.QApplication.instance(), escape)
        try:
            FoamGui.Selection.removeObserver(observer)
        except Exception:  # noqa: BLE001
            pass
        _ACTIVE[0] = None
        dock.close()
        dock.setParent(None)
        dock.deleteLater()

    typed_invalid = [False]
    unread = [""]   # BUG-4873: why the text left in the box was no value

    def note_typed(*_args):
        if _has_keyboard(radius):
            typed_invalid[0] = not radius.hasAcceptableInput()
            unread[0] = ""

    # Connecting to the spin box's internal QLineEdit keeps a dead Python
    # wrapper alive after every session (PySide 6.8); use the box's own signal.
    radius.textChanged.connect(note_typed)
    radius.valueChanged.connect(ghost)  # A3-07: the preview follows the radius as it is typed or stepped

    def commit(close_after=False):
        if busy[0] and close_after:
            finish()   # the running fillet still lands
        if closed[0] or busy[0]:
            return None
        reason = unread_entry(radius)
        if reason:  # BUG-4873: the text stays in the box to be put right
            typed_invalid[0] = False
            status.setText(tr(reason))
            return None
        if typed_invalid[0]:
            # Qt reverts an out-of-range entry to the last value; never apply
            # what is left as if it were typed.
            radius.interpretText()
            reason, unread[0] = unread[0], ""
            typed_invalid[0] = False
            status.setText((tr(reason) + "." if reason else tr(RADIUS_RANGE_NOTE))
                           + tr(" Kept %g mm; press Enter again to use it.") % radius.value())
            return None
        radius.interpretText()
        value = float(radius.value())
        busy[0] = True
        clear_ghost()  # A3-07: the real arc replaces the preview

        from .options_host import stays_open  # noqa: PLC0415

        def applied(result, text):   # 2D.2: once its worker ends
            busy[0] = False
            if result is not None and result.succeeded:
                FoamApp.ParamGet(_PARAMS).SetFloat("SketchFilletRadius", value)
            if closed[0]:
                return
            if result is not None or not armed[0]:  # BUG-4660: Enter with no new pick keeps "filleted with ..."
                status.setText(text)
            if result is not None and result.succeeded:
                armed[0] = True   # PLAN-021 A3-07: stay for the next corner
                FoamGui.Selection.clearSelection()
                if not stays_open():  # OD-1: a single click makes one
                    return finish()
            if close_after and (result is None or result.succeeded):
                finish()

        return apply(sketch, value, applied)

    def check_context():
        if in_command():  # BUG-4927: an agent's view call has another document in front for the moment
            return
        try:
            alive = sketch_in_edit() is sketch
        except Exception:  # noqa: BLE001 - the document may be closing
            alive = False
        if not alive:
            finish()

    done.clicked.connect(lambda *_: commit(close_after=True))   # nothing picked: Done just closes
    cancel.clicked.connect(finish)
    timer.timeout.connect(check_context)
    event_dispatch.install(QtWidgets.QApplication.instance(), escape, (QtCore.QEvent.KeyPress,))  # BUG-2662
    FoamGui.Selection.addObserver(observer)
    timer.start()

    def empty_click(stamp):
        """BUG-3343 (W7-X3): a click on empty canvas commits the typed value on the picked corner (D9); the click
        cleared the Sketcher's selection, so the picks come back first. The tool stays for the next corner."""
        if closed[0] or busy[0]:
            return
        if stamp and not _selection_stamp():
            restore_selection(stamp)
        try:
            corners, edges, _ = picked_targets(sketch)
            ready = bool(corners or len(edges) == 2)
        except Exception:  # noqa: BLE001 - selection mid-change: nothing to commit
            ready = False
        if ready:
            commit()

    from .options_host import _selection_stamp, restore_selection, watch_empty_clicks  # noqa: PLC0415

    watch_empty_clicks(dock, empty_click, picks)

    dock._foamcad_radius = radius
    dock._foamcad_status = status
    dock._foamcad_targets = targets
    dock._foamcad_apply = commit
    dock._foamcad_close = finish
    _ACTIVE[0] = dock
    from .options_host import _structure_slot, options_min_height  # noqa: PLC0415

    structure = window.findChild(QtWidgets.QDockWidget, "FoamCADStructure")
    dock.setMinimumHeight(options_min_height(*_structure_slot(window, structure), wanted=230))
    window.addDockWidget(QtCore.Qt.LeftDockWidgetArea, dock)
    dock.show()
    dock.raise_()
    refresh()
    radius.setFocus()
    radius.selectAll()
    return dock


__all__ = ["DOCK_NAME", "apply", "close", "default_radius", "picked_targets", "show",
           "sketch_in_edit"]
