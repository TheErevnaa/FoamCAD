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

from .sketch_fillet import picked_targets, sketch_in_edit
from .sketch_tools import clear_ghost, show_ghost
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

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


def _line_at(sketch, geometry, position, skip):
    """Index of another line with an end point where (geometry, position) is, else None."""
    point = sketch.getPoint(geometry, position)
    for index, other in enumerate(sketch.Geometry):
        if index in (geometry, skip) or type(other).__name__ != "LineSegment":
            continue
        for end in (1, 2):
            if (sketch.getPoint(index, end) - point).Length < 1e-6:
                return index
    return None


def chamfer_lines(sketch):
    """The two line indices to chamfer from the selection, or (None, reason).

    A picked corner is the vertex where two lines meet; otherwise exactly two picked lines.
    """
    corners, edges, _points = picked_targets(sketch)
    if len(corners) == 1 and not edges:
        geometry, position = corners[0]
        if type(sketch.Geometry[geometry]).__name__ != "LineSegment":
            return None, tr("the corner is not between two lines")
        other = _line_at(sketch, geometry, position, geometry)
        if other is None:
            return None, tr("no second line meets this corner")
        return [geometry, other], tr("corner of lines {geometry} and {other} picked").format(
            geometry=geometry, other=other)
    if corners:
        return None, tr("{count} corners picked — pick one corner, or two lines").format(count=len(corners))
    if len(edges) == 2:
        return list(edges), tr("2 lines picked")
    if edges:
        return None, tr("{count} line(s) picked — pick exactly two lines, or one corner").format(count=len(edges))
    return None, tr("Pick a corner (sketch vertex) or two lines")


def corner_angle_deg(sketch, lines) -> float:
    """PLAN-021 A3-07: the angle (degrees) between two sketch lines at the end point they share."""
    import math

    for end_a in (1, 2):
        for end_b in (1, 2):
            corner = sketch.getPoint(lines[0], end_a)
            if (sketch.getPoint(lines[1], end_b) - corner).Length < 1e-6:
                a = sketch.getPoint(lines[0], 3 - end_a) - corner
                b = sketch.getPoint(lines[1], 3 - end_b) - corner
                cosine = (a.x * b.x + a.y * b.y + a.z * b.z) / (a.Length * b.Length)
                return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))
    raise ValueError(tr("the two lines do not meet at a corner"))


def distance2_for_angle(distance: float, angle_deg: float, corner_deg: float) -> float:
    """PLAN-021 A3-07: the second distance of a chamfer given as a distance on the first line and the angle
    the cut makes with that line, at a corner of ``corner_deg`` (law of sines on the cut-off triangle)."""
    import math

    if not 0.0 < angle_deg < 180.0 - corner_deg:
        raise ValueError(tr("the angle must be between 0 and %g deg at this %g deg corner")
                         % (180.0 - corner_deg, corner_deg))
    return distance * math.sin(math.radians(angle_deg)) / math.sin(math.radians(corner_deg + angle_deg))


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
    if angle_deg is not None:
        params["angle"] = Quantity(angle_deg, "deg")
        both = f"{distance_mm:g} mm at {angle_deg:g} deg"
    else:
        if distance2_mm is not None and abs(distance2_mm - distance_mm) > 1e-12:
            params["distance2"] = Quantity(distance2_mm, "mm")
        both = f"{distance_mm:g} x {distance2_mm:g} mm" if "distance2" in params else f"{distance_mm:g} mm"

    def done(result):
        then(result, f"chamfered {both}" if result.succeeded else f"refused: {result.message}")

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
    body = QtWidgets.QWidget(dock)
    layout = QtWidgets.QVBoxLayout(body)
    layout.setAlignment(QtCore.Qt.AlignTop)
    layout.addWidget(QtWidgets.QLabel(tr("<b>Sketch Chamfer</b>"), body))
    note = QtWidgets.QLabel(
        tr("Type the distance, pick a corner or two lines, then press Enter. "
        "The tool stays: each further pick is chamfered at once. Done closes, Esc cancels."), body)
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
    done = QtWidgets.QPushButton(tr("Done"), body)
    cancel = QtWidgets.QPushButton(tr("Cancel"), body)
    buttons.addWidget(done)
    buttons.addWidget(cancel)
    layout.addLayout(buttons)
    dock.setWidget(body)

    closed = [False]
    typed_invalid = [False]
    rejected_key = [False]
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
            second = distance2_for_angle(first, float(angle.value()), corner_angle_deg(sketch, lines))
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
            show_ghost(sketch, chamfer_preview_geometry(sketch, lines[0], lines[1], *distances()))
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

    class Observer:
        def addSelection(self, *_):
            QtCore.QTimer.singleShot(0, refresh)

        removeSelection = setSelection = clearSelection = addSelection

    observer = Observer()

    from .options_host import _event_filter  # noqa: PLC0415
    from . import event_dispatch  # noqa: PLC0415

    def escape_filter(watched, event):
        """Esc anywhere in the main window cancels the tool, not the sketch."""
        if (event.type() == QtCore.QEvent.KeyPress
                and event.key() == QtCore.Qt.Key_Escape
                and QtWidgets.QApplication.activeModalWidget() is None):
            finish()
            return True
        if (event.type() == QtCore.QEvent.KeyPress and watched in (distance, distance2)
                and event.text() in ("-", "e", "E")):
            status.setText(tr(DISTANCE_RANGE_NOTE))
            rejected_key[0] = True
            return True
        if (event.type() == QtCore.QEvent.KeyPress and watched in (distance, distance2, angle)
                and event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter)):
            distance.interpretText()
            distance2.interpretText()
            QtCore.QTimer.singleShot(0, commit)
            return True
        return False

    escape = _event_filter(escape_filter, dock)
    timer = QtCore.QTimer(dock)
    timer.setInterval(300)

    def finish():
        if closed[0]:
            return
        closed[0] = True
        clear_ghost()
        if not (typed_invalid[0] or rejected_key[0]):  # PLAN-021 A3-03: a typed distance is kept, not dropped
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

    def note_typed(*_args):
        if distance.hasFocus() or distance2.hasFocus():
            box = distance if distance.hasFocus() else distance2
            typed_invalid[0] = rejected_key[0] or not box.hasAcceptableInput()

    distance.textChanged.connect(note_typed)
    distance2.textChanged.connect(note_typed)

    def commit(close_after=False):
        if busy[0] and close_after:
            finish()   # the running chamfer still lands
        if closed[0] or busy[0]:
            return None
        if typed_invalid[0] or rejected_key[0]:
            typed_invalid[0] = rejected_key[0] = False
            status.setText(tr(DISTANCE_RANGE_NOTE)
                           + tr(" Kept %g mm; press Enter again to use it.") % distance.value())
            return None
        if by_angle.isChecked():
            angle.interpretText()
        try:
            first, second = distances()
        except ValueError as exc:
            status.setText(str(exc))
            return None
        clear_ghost()
        busy[0] = True

        def applied(result, text):   # 2D.2: once its worker ends
            busy[0] = False
            if result is not None and result.succeeded:
                FoamApp.ParamGet(_PARAMS).SetFloat("SketchChamferDistance", first)
            if closed[0]:
                return
            status.setText(text)
            if result is not None and result.succeeded:
                armed[0] = True   # PLAN-021 A3-07: stay for the next corner
                FoamGui.Selection.clearSelection()
            if close_after and (result is None or result.succeeded):
                finish()

        return apply(sketch, first, second, applied,
                     float(angle.value()) if by_angle.isChecked() else None)

    def check_context():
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
            if not (typed_invalid[0] or rejected_key[0]):
                distance.interpretText()
            commit()

    from .options_host import _selection_stamp, restore_selection, watch_empty_clicks  # noqa: PLC0415

    watch_empty_clicks(dock, empty_click)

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
    window.addDockWidget(QtCore.Qt.LeftDockWidgetArea, dock)
    dock.show()
    dock.raise_()
    refresh()
    distance.setFocus()
    distance.selectAll()
    return dock


__all__ = ["DOCK_NAME", "apply", "chamfer_lines", "close", "corner_angle_deg", "default_distance",
           "distance2_for_angle", "show"]
