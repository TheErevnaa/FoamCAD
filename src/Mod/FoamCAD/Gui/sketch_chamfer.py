# SPDX-License-Identifier: LGPL-2.1-or-later
"""Sketch Chamfer with exact distances (BUG-510).

The native Sketcher has no chamfer field at all.  This dock is the SolidWorks/SpaceClaim flow, like the
Sketch Fillet dock: type the distance (and a second distance when the cut is not symmetric), pick a corner
(a sketch vertex where two lines meet) or two lines in the sketch being edited, and Enter/Done applies
CAD.SKETCH.CHAMFER once -- one undo step, a driving length on the new chamfer line.  Esc or Cancel leaves
without changing anything.
"""

from __future__ import annotations

import FoamApp
import FoamGui

from .sketch_fillet import picked_targets, refused_text, sketch_in_edit, unread_entry
from .sketch_tools import clear_ghost, show_ghost
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
    from . import tool_guidance
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
    import tool_guidance  # type: ignore[no-redef]

DOCK_NAME = "FoamCADSketchChamfer"
_PARAMS = "User parameter:BaseApp/Preferences/Mod/FoamCAD"
_ACTIVE = [None]
DISTANCE_MIN = 0.0001
DISTANCE_MAX = 1.0e6
DISTANCE_RANGE_NOTE = "Distance must be a positive length from 0.0001 to 1000000 mm."


def _qt():
    from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415

    return QtCore, QtGui, QtWidgets


def default_distance(sketch) -> float:
    """Last distance used, else a tenth of the shortest line, else 1 mm."""
    stored = FoamApp.ParamGet(_PARAMS).GetFloat("SketchChamferDistance", 0.0)
    if stored > 0:
        return stored
    lengths = []
    for index, geometry in enumerate(getattr(sketch, "Geometry", ())):
        if type(geometry).__name__ == "LineSegment" and not sketch.getConstruction(index):
            lengths.append(geometry.length())
    if lengths and min(lengths) > 0:
        return float(f"{0.1 * min(lengths):.2g}")
    return 1.0


def chamfer_lines(sketch):
    """The two line indices to chamfer from the selection, or (None, reason).

    A picked corner is the vertex where two lines meet; otherwise exactly two picked lines.
    """
    corners, edges, _points = picked_targets(sketch)
    if len(corners) == 1 and not edges:
        from foamcad.cad.sketch_edit import corner_curves  # noqa: PLC0415

        pair = corner_curves(sketch, *corners[0])  # BUG-4841: the corner Sketch Fillet takes, construction aside
        if pair is None:
            return None, tr("not exactly two lines meet at this corner; pick the two lines")
        geometry, other = pair[:2]
        if any(type(sketch.Geometry[index]).__name__ != "LineSegment" for index in (geometry, other)):
            return None, tr("the corner is not between two lines")
        return [geometry, other], tr("corner of lines {geometry} and {other} picked").format(
            geometry=geometry + 1, other=other + 1)  # BUG-4193: 1-based, as elsewhere
    if corners:
        return None, tr("{count} corners picked — pick one corner, or two lines").format(count=len(corners))
    if len(edges) == 2:
        return list(edges), tr("2 lines picked")
    if edges:
        return None, tr("{count} line(s) picked — pick exactly two lines, or one corner").format(count=len(edges))
    return None, tr("Pick a corner (sketch vertex) or two lines")


def _vectors(points):
    return [FoamApp.Vector(x, y, 0.0) for x, y in points] if points else None


def chamfer_points(sketch):
    """BUG-4676: where the two lines were picked, which says the part of crossing lines to keep; None for a corner."""
    corners, edges, points = picked_targets(sketch)
    return points if not corners and len(edges) == 2 else None


def apply(sketch, distance_mm: float, distance2_mm: float | None, then, angle_deg: float | None = None):
    """Chamfer the picked corner or lines through the facade; `then(result, text)` once it ended (2D.2: the
    command may run in a worker; PLAN-021 3B: it read `.succeeded` off a pending Receipt). Returns what `invoke`
    returned, or None when nothing ran. PLAN-024 4-C (BUG-2844): `angle_deg` sends the dock's "distance and
    angle" as the operation's own `angle`, the parameters an MCP caller types."""
    from foamcad.facade import Quantity
    from .commands import invoke

    lines, text = chamfer_lines(sketch)
    if lines is None:
        then(None, text)
        return None
    params = {"sketch": sketch.Name, "edges": lines, "distance": Quantity(distance_mm, "mm")}
    points = chamfer_points(sketch)
    if points:
        params["points"] = [[Quantity(x, "mm"), Quantity(y, "mm")] for x, y in points]
    if angle_deg is not None:
        params["angle"] = Quantity(angle_deg, "deg")
        both = f"{distance_mm:g} mm at {angle_deg:g} deg"
    else:
        if distance2_mm is not None and abs(distance2_mm - distance_mm) > 1e-12:
            params["distance2"] = Quantity(distance2_mm, "mm")
        both = f"{distance_mm:g} x {distance2_mm:g} mm" if "distance2" in params else f"{distance_mm:g} mm"

    def done(result):
        then(result, f"chamfered {both}" if result.succeeded else refused_text(result.message))

    result = invoke("CAD.SKETCH.CHAMFER", then=done, **params)
    if result is None:
        then(None, "no active document")
    return result


def close():
    dock = _ACTIVE[0]
    if dock is not None:
        dock._foamcad_close()


def show(sketch):  # pragma: no cover - requires a GUI session
    """Open the chamfer dock for the sketch in edit."""
    QtCore, QtGui, QtWidgets = _qt()
    close()
    window = FoamGui.getMainWindow()

    dock = QtWidgets.QDockWidget(tr("Sketch Chamfer"), window)
    dock.setObjectName(DOCK_NAME)
    frame = QtWidgets.QWidget(dock)
    frame_layout = QtWidgets.QVBoxLayout(frame)
    # BUG-4683: as the Fillet dock (BUG-4660), a dock squeezed by the ones above it scrolls instead of cutting texts
    scroll = QtWidgets.QScrollArea(frame)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    body = QtWidgets.QWidget(scroll)
    layout = QtWidgets.QVBoxLayout(body)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setAlignment(QtCore.Qt.AlignTop)
    layout.addWidget(QtWidgets.QLabel(tr("<b>Sketch Chamfer</b>"), body))
    note = QtWidgets.QLabel(body)
    tool_guidance.set_note(
        note, tr("Type the distance, then pick a corner or two lines."),
        tr("Type the distance, then pick a corner or two lines: each pick is chamfered at once. "
        "Enter takes what was picked before. Done closes, Esc cancels."))
    note.setWordWrap(True)
    layout.addWidget(note)
    form = QtWidgets.QFormLayout()
    from .options_host import _expression_spin_box  # noqa: PLC0415 - PLAN-021 A3-10: "20/4", "1 in", "wall/2"

    distance = _expression_spin_box("length")(body)
    distance.setObjectName("FoamCADSketchChamferDistance")
    distance.setDecimals(4)
    distance.setRange(DISTANCE_MIN, DISTANCE_MAX)  # no suffix: the typed text is evaluated whole (A3-10)
    distance.setValue(default_distance(sketch))
    form.addRow(tr("Distance (mm)"), distance)
    equal = QtWidgets.QCheckBox(tr("Equal distances"), body)
    equal.setObjectName("FoamCADSketchChamferEqual")
    equal.setChecked(True)
    form.addRow("", equal)
    distance2 = _expression_spin_box("length")(body)
    distance2.setObjectName("FoamCADSketchChamferDistance2")
    distance2.setDecimals(4)
    distance2.setRange(DISTANCE_MIN, DISTANCE_MAX)
    distance2.setValue(distance.value())
    distance2.setEnabled(False)
    form.addRow(tr("Distance 2 (mm)"), distance2)
    # PLAN-021 A3-07: distance-angle, the cut given by its angle to the first line.
    by_angle = QtWidgets.QCheckBox(tr("Distance and angle"), body)
    by_angle.setObjectName("FoamCADSketchChamferByAngle")
    form.addRow("", by_angle)
    angle = _expression_spin_box("angle")(body)
    angle.setObjectName("FoamCADSketchChamferAngle")
    angle.setDecimals(4)
    angle.setRange(0.0001, 179.9999)
    angle.setValue(45.0)
    angle.setEnabled(False)
    form.addRow(tr("Angle (deg)"), angle)
    layout.addLayout(form)
    targets = QtWidgets.QLabel("", body)
    targets.setObjectName("FoamCADSketchChamferTargets")
    targets.setWordWrap(True)
    layout.addWidget(targets)
    status = QtWidgets.QLabel("", body)
    status.setObjectName("FoamCADSketchChamferStatus")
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
    typed_invalid = [False]
    armed = [False]   # PLAN-021 A3-07: after the first chamfer, a complete pick is chamfered at once
    busy = [False]

    def on_equal(checked):
        distance2.setEnabled(not checked)
        if checked:
            distance2.setValue(distance.value())

    def on_distance(value):
        if equal.isChecked():
            distance2.setValue(value)

    def on_by_angle(checked):
        angle.setEnabled(checked)
        equal.setEnabled(not checked)
        distance2.setEnabled(not checked and not equal.isChecked())

    equal.toggled.connect(on_equal)
    by_angle.toggled.connect(on_by_angle)
    distance.valueChanged.connect(on_distance)
    for signal in (distance.valueChanged, distance2.valueChanged, angle.valueChanged, equal.toggled,
                   by_angle.toggled):
        signal.connect(lambda *_: ghost())

    def distances():
        """(first, second) distance in mm; the angle mode turns the angle into the second (A3-07)."""
        first = float(distance.value())
        second = first if equal.isChecked() else float(distance2.value())
        if by_angle.isChecked():
            lines, text = chamfer_lines(sketch)
            if lines is None:
                raise ValueError(text)
            from foamcad.cad.sketch_edit import chamfer_distance2_for_angle  # noqa: PLC0415

            second = chamfer_distance2_for_angle(sketch, lines[0], lines[1], first, float(angle.value()),
                                                 _vectors(chamfer_points(sketch)))
        return first, second

    def ghost(*_args):
        """PLAN-021 A3-07: the chamfer line the pick and values would add, drawn as a ghost."""
        from foamcad.cad.sketch_edit import chamfer_preview_geometry  # noqa: PLC0415

        if closed[0]:
            return
        try:
            lines, _text = chamfer_lines(sketch)
            if lines is None:
                raise ValueError(_text)
            show_ghost(sketch, chamfer_preview_geometry(sketch, lines[0], lines[1], *distances(),
                                                       _vectors(chamfer_points(sketch))))
        except Exception:  # noqa: BLE001 - ValueError / GeometryError: nothing to draw; Enter reports why
            clear_ghost()

    def refresh(*_args):
        if closed[0]:
            return
        try:
            lines, text = chamfer_lines(sketch)
            targets.setText(text)
        except Exception as exc:  # noqa: BLE001 - selection may be mid-change
            targets.setText(str(exc))
            return
        if armed[0] and not busy[0] and lines is not None:
            commit()
        else:
            ghost()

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
        if (event.type() == QtCore.QEvent.KeyPress and watched in (distance, distance2, angle)
                and event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter)):
            QtCore.QTimer.singleShot(0, commit)
            return True
        return False

    escape = _event_filter(escape_filter, dock)

    def leave_filter(box, event):
        """BUG-4873: on leaving a box Qt puts the old number back; the next commit says so and does not use it."""
        reason = unread_entry(box) if event.type() == QtCore.QEvent.FocusOut else ""
        if reason:
            typed_invalid[0], unread[0] = True, tr(reason) + "." + kept(box)
            status.setText(unread[0])
        return False

    leave = _event_filter(leave_filter, dock)
    for box in (distance, distance2, angle):
        box.installEventFilter(leave)
    timer = QtCore.QTimer(dock)
    timer.setInterval(300)

    def finish():
        if closed[0]:
            return
        closed[0] = True
        clear_ghost()
        if not typed_invalid[0]:  # PLAN-021 A3-03: a typed distance is kept, not dropped
            distance.interpretText()
            FoamApp.ParamGet(_PARAMS).SetFloat("SketchChamferDistance", float(distance.value()))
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

    def kept(box):
        if box is angle:
            return tr(" Kept %g degrees; press Enter again to use it.") % box.value()
        return tr(" Kept %g mm; press Enter again to use it.") % box.value()

    unread = [""]   # BUG-4873: what to say about the text left in a box that was no value

    def note_typed(*_args):
        box = next((b for b in (distance, distance2, angle) if _has_keyboard(b)), None)
        if box is not None:
            typed_invalid[0] = not box.hasAcceptableInput()
            unread[0] = ""

    distance.textChanged.connect(note_typed)
    distance2.textChanged.connect(note_typed)
    angle.textChanged.connect(note_typed)

    def commit(close_after=False):
        if busy[0] and close_after:
            finish()   # the running chamfer still lands
        if closed[0] or busy[0]:
            return None
        reason = unread_entry(distance, distance2, angle)
        if reason:  # BUG-4873: the text stays in the box to be put right
            typed_invalid[0] = False
            status.setText(tr(reason))
            return None
        if typed_invalid[0]:
            typed_invalid[0] = False
            distance.interpretText()
            distance2.interpretText()
            said, unread[0] = unread[0], ""
            status.setText(said or tr(DISTANCE_RANGE_NOTE) + kept(distance))
            return None
        for box in (distance, distance2, angle):
            box.interpretText()
        try:
            first, second = distances()
        except (ValueError, RuntimeError) as exc:   # a GeometryError is a RuntimeError
            status.setText(str(exc))
            return None
        clear_ghost()
        busy[0] = True

        from .options_host import stays_open  # noqa: PLC0415

        def applied(result, text):   # 2D.2: once its worker ends
            busy[0] = False
            if result is not None and result.succeeded:
                FoamApp.ParamGet(_PARAMS).SetFloat("SketchChamferDistance", first)
            if closed[0]:
                return
            if result is not None or not armed[0]:  # BUG-4683: Enter with no new pick keeps "chamfered ..."
                status.setText(text)
            if result is not None and result.succeeded:
                armed[0] = True   # PLAN-021 A3-07: stay for the next corner
                FoamGui.Selection.clearSelection()
                if not stays_open():  # OD-1: a single click makes one
                    return finish()
            if close_after and (result is None or result.succeeded):
                finish()

        return apply(sketch, first, second, applied,
                     float(angle.value()) if by_angle.isChecked() else None)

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
            lines, _text = chamfer_lines(sketch)
            ready = lines is not None
        except Exception:  # noqa: BLE001 - selection mid-change: nothing to commit
            ready = False
        if ready:
            commit()

    from .options_host import _selection_stamp, restore_selection, watch_empty_clicks  # noqa: PLC0415

    watch_empty_clicks(dock, empty_click, picks)

    dock._foamcad_distance = distance
    dock._foamcad_distance2 = distance2
    dock._foamcad_equal = equal
    dock._foamcad_by_angle = by_angle
    dock._foamcad_angle = angle
    dock._foamcad_status = status
    dock._foamcad_targets = targets
    dock._foamcad_apply = commit
    dock._foamcad_close = finish
    _ACTIVE[0] = dock
    from .options_host import _structure_slot, options_min_height  # noqa: PLC0415

    structure = window.findChild(QtWidgets.QDockWidget, "FoamCADStructure")
    dock.setMinimumHeight(options_min_height(*_structure_slot(window, structure), wanted=300))
    window.addDockWidget(QtCore.Qt.LeftDockWidgetArea, dock)
    dock.show()
    dock.raise_()
    refresh()
    distance.setFocus()
    distance.selectAll()
    return dock


__all__ = ["DOCK_NAME", "apply", "chamfer_lines", "close", "chamfer_points", "default_distance", "show"]
