# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A5-20 / A5-21: clicks on a drawing sheet place what the open drawing panel makes.

The page shows the sheet in scene units of 0.1 mm with Y pointing down. A left click that does
not pick a new edge or vertex is a placement: ``on_place((x, y))`` gets the sheet point in mm.
A click that picks an edge or vertex is left to the pick field. Events are watched, never eaten,
so the page keeps its own selection, zoom and pan.
"""

from __future__ import annotations

SCENE_PER_MM = 10.0
PAGE_VIEW_CLASS = "TechDrawGui::QGVPage"  # the Qt class of a drawing page's view
_PLACING = []  # BUG-3391: the SheetClicks sessions now watching a page (their click places and commits)


def sheet_clicks_active() -> bool:
    """Is a panel's own click-to-place session watching a drawing page? Its click commits; the options form's
    empty-canvas commit (D9 C03) then leaves the sheet to it."""
    return any(session.watched for session in _PLACING)


def scene_to_sheet(x, y, factor=SCENE_PER_MM):
    """Sheet mm of a page scene point (scene Y grows downwards)."""
    return (round(float(x) / factor, 6), round(-float(y) / factor, 6))


def dimension_offset(sheet_point, view_position):
    """A dimension's X/Y are relative to its view's centre on the sheet."""
    return (sheet_point[0] - view_position[0], sheet_point[1] - view_position[1])


def ghost_frame(box, view, scale, sheet, projection="first"):
    """PLAN-021 A5-23: (centre, (w, h)) on the sheet, in mm, of a base view about to be made: the source's bounding
    box seen along the view, at the scale ("auto": the handler's own fit), centred where Done would put it."""
    from foamcad.drawing import model as M  # noqa: PLC0415

    width, height, depth = M.projected_extent(box, *M.BASE_VIEWS[view])
    if not isinstance(scale, (int, float)):
        scale = M.fit_scale((width, height, depth), sheet)
    size = (width * scale, height * scale)
    return M.default_base_position(projection, size, depth * scale, sheet), size


def _rotated(dx, dy, degrees):
    import math  # noqa: PLC0415

    if not degrees:
        return dx, dy
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return dx * c - dy * s, dx * s + dy * c


def sheet_to_model(sheet_point, view_xy, scale, box, direction, xdirection, rotation=0.0):
    """BUG-2791 / BUG-2793: the model point (mm) under a sheet point clicked on a part view: the inverse of
    ``bom.view_local`` (the view's centre on the sheet is its sources' bounding-box centre). The depth along the view
    direction is the box centre's."""
    from foamcad.drawing import model as M  # noqa: PLC0415

    dx, dy = _rotated(sheet_point[0] - view_xy[0], sheet_point[1] - view_xy[1], -float(rotation or 0.0))
    u, v = dx / float(scale), dy / float(scale)
    x, up, _d = M.view_frame(direction, xdirection)
    centre = [(box[i] + box[i + 3]) / 2.0 for i in range(3)]
    return tuple(round(centre[i] + u * x[i] + v * up[i], 6) for i in range(3))


def model_to_sheet(point, view_xy, scale, box, direction, xdirection, rotation=0.0):
    """The sheet point (mm) a model point is drawn at on a part view (``sheet_to_model`` inverted)."""
    from foamcad.drawing import bom as BOM  # noqa: PLC0415

    u, v = BOM.view_local(box, direction, xdirection, point)
    dx, dy = _rotated(u * float(scale), v * float(scale), float(rotation or 0.0))
    return (round(view_xy[0] + dx, 6), round(view_xy[1] + dy, 6))


def inside(rect, point):
    """Is sheet *point* inside *rect* (xmin, ymin, xmax, ymax)?"""
    return rect is not None and rect[0] <= point[0] <= rect[2] and rect[1] <= point[1] <= rect[3]


def scene_rect(centre, size, factor=SCENE_PER_MM):
    """(left, top, width, height) in page scene units of a sheet rectangle (the inverse of ``scene_to_sheet``)."""
    return ((centre[0] - size[0] / 2.0) * factor, -(centre[1] + size[1] / 2.0) * factor,
            size[0] * factor, size[1] * factor)


class SheetGhost:  # pragma: no cover - requires a GUI session
    """A dashed outline on each open page where the view will land: it follows the cursor over the page and goes back
    to the centred place when the cursor leaves. A scene item only: never selectable, never in the document.
    ``frame()`` returns (centre, size) for the form's current values, or None to hide."""

    def __init__(self, frame):
        self.frame = frame
        self.items = []  # (viewport, item)
        self.filter = None
        self.cursor = None

    def start(self):
        from PySide6 import QtCore, QtGui, QtWidgets

        self.stop()
        outer = self

        class _Filter(QtCore.QObject):
            def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                try:
                    if event.type() == QtCore.QEvent.MouseMove:
                        view = watched.parentWidget()
                        scene = view.mapToScene(event.position().toPoint())
                        outer.cursor = scene_to_sheet(scene.x(), scene.y())
                        outer.update()
                    elif event.type() == QtCore.QEvent.Leave:
                        outer.cursor = None
                        outer.update()
                except RuntimeError:  # the page or the panel closed under the event
                    outer.stop()
                return False  # watched only

        self.filter = _Filter()
        pen = QtGui.QPen(QtGui.QColor(0, 120, 215))
        pen.setStyle(QtCore.Qt.DashLine)
        pen.setCosmetic(True)
        for view in page_views():
            item = QtWidgets.QGraphicsRectItem()
            item.setPen(pen)
            item.setZValue(1.0e6)
            item.setAcceptedMouseButtons(QtCore.Qt.NoButton)
            item.setFlag(QtWidgets.QGraphicsItem.ItemIsSelectable, False)
            view.scene().addItem(item)
            view.viewport().setMouseTracking(True)
            view.viewport().installEventFilter(self.filter)
            self.items.append((view, item))
        self.update()
        return bool(self.items)

    def update(self):
        try:
            frame = self.frame()
        except Exception:  # noqa: BLE001 - a half-typed form shows no ghost
            frame = None
        for _view, item in self.items:
            try:
                if frame is None:
                    item.setVisible(False)
                    continue
                centre, size = frame
                item.setRect(*scene_rect(self.cursor or centre, size))
                item.setVisible(True)
            except RuntimeError:  # the page closed
                pass

    def stop(self):
        for view, item in self.items:
            try:
                view.viewport().removeEventFilter(self.filter)
                if item.scene() is not None:
                    item.scene().removeItem(item)
            except RuntimeError:  # the page closed first
                pass
        self.items = []


class SheetMarks:  # pragma: no cover - requires a GUI session
    """BUG-2791 / BUG-2793: what the open panel will make, drawn on each open page: a detail's circle, a section's
    cutting line. ``marks()`` returns [("circle", (x, y), radius) | ("line", [(x, y), ...])] in sheet mm. Scene items
    only (never selectable, never in the document), refreshed while the panel is open."""

    def __init__(self, marks):
        self.marks = marks
        self.items = []  # (view, item)
        self.timer = None

    def start(self):
        from PySide6 import QtCore

        self.stop()
        self.timer = QtCore.QTimer()
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.update)
        self.timer.start()
        self.update()

    def _clear(self):
        for _view, item in self.items:
            try:
                if item.scene() is not None:
                    item.scene().removeItem(item)
            except RuntimeError:  # the page closed first
                pass
        self.items = []

    def update(self):
        from PySide6 import QtCore, QtGui, QtWidgets

        try:
            marks = list(self.marks() or ())
        except Exception:  # noqa: BLE001 - a half-typed form draws nothing
            marks = []
        views = page_views()
        key = (marks, [id(v) for v in views])
        if key == getattr(self, "_last", None):
            return  # nothing moved: the page is not redrawn
        self._last = key
        self._clear()
        pen = QtGui.QPen(QtGui.QColor(0, 120, 215))
        pen.setStyle(QtCore.Qt.DashLine)
        pen.setWidthF(2.0)
        pen.setCosmetic(True)
        for view in views:
            for mark in marks:
                if mark[0] == "circle":
                    (x, y), r = mark[1], float(mark[2])
                    item = QtWidgets.QGraphicsEllipseItem(*scene_rect((x, y), (2.0 * r, 2.0 * r)))
                elif len(mark[1]) >= 2:
                    path = QtGui.QPainterPath()
                    first, rest = mark[1][0], mark[1][1:]
                    path.moveTo(first[0] * SCENE_PER_MM, -first[1] * SCENE_PER_MM)
                    for x, y in rest:
                        path.lineTo(x * SCENE_PER_MM, -y * SCENE_PER_MM)
                    item = QtWidgets.QGraphicsPathItem(path)
                else:
                    continue
                item.setPen(pen)
                item.setZValue(1.0e6)
                item.setAcceptedMouseButtons(QtCore.Qt.NoButton)
                view.scene().addItem(item)
                self.items.append((view, item))

    def visible_items(self):
        return [item for _view, item in self.items if item.isVisible()]

    def stop(self):
        if self.timer is not None:
            try:
                self.timer.stop()
            except RuntimeError:
                pass
            self.timer = None
        self._last = None
        self._clear()


def _picked_elements(whole=False):  # pragma: no cover - GUI
    """Edges / vertices picked on the page; with ``whole``, also views picked as a whole."""
    import FoamGui

    rows = FoamGui.Selection.getSelectionEx("", 0)
    found = {"%s.%s" % (row.ObjectName, sub) for row in rows
             for sub in row.SubElementNames if sub.startswith(("Edge", "Vertex"))}
    if whole:  # BUG-3151: only a drawn item (a view, dimension, balloon...) is a pick; a click on empty paper selects
        # the sheet's template, which is no pick: that click was dropped as one
        found |= {row.ObjectName for row in rows if str(getattr(row.Object, "TypeId", "")).startswith("TechDraw::DrawView")}
    return found


def _selection():  # pragma: no cover - GUI
    import FoamGui

    return [(row.DocumentName, row.ObjectName, tuple(row.SubElementNames)) for row in FoamGui.Selection.getSelectionEx()]


def _reselect_target(target):  # pragma: no cover - GUI
    """BUG-2792 / BUG-2793: a click the panel takes as a place or a point also selected what lay under it (the view's
    face, the sheet's template), and the form refused the commit as aimed at that new pick ("Still targeting ...").
    The tool's own target (``target``: the selection the panel opened on) is selected again. An empty target is left
    alone: clearing the selection is an empty-canvas click, which commits a pending value (D9)."""
    import FoamGui

    if not target or _selection() == target:
        return
    FoamGui.Selection.clearSelection()
    for document, name, subs in target:
        for sub in subs or ("",):
            FoamGui.Selection.addSelection(document, name, sub)


def page_views(page_label=None):  # pragma: no cover - GUI
    """The QGraphicsView of each open drawing page (of *page_label* when given)."""
    import FoamGui
    from PySide6 import QtWidgets

    found = []
    for view in FoamGui.getMainWindow().findChildren(QtWidgets.QGraphicsView):
        # BUG-3123..3125: the 3D view is a QGraphicsView too; a click or pointer move there was taken as a sheet point
        # (and the base view ghost drawn into its scene). Only a drawing page's own view is a sheet.
        if view.metaObject().className() != PAGE_VIEW_CLASS:
            continue
        window = view.parentWidget()
        while window is not None and not isinstance(window, QtWidgets.QMdiSubWindow):
            window = window.parentWidget()
        if window is None or not view.isVisible():
            continue
        if page_label is None or window.windowTitle().split(" : ")[0].strip(" *[]").endswith(page_label) \
                or page_label in window.windowTitle():
            found.append(view)
    return found


def picked_face():  # pragma: no cover - GUI
    """(view, "FaceN") of the face of a view picked on the page, or None."""
    import FoamGui

    return next(((row.ObjectName, sub) for row in FoamGui.Selection.getSelectionEx("", 0)
                 if str(getattr(row.Object, "TypeId", "")).startswith("TechDraw::")
                 for sub in row.SubElementNames if sub.startswith("Face")), None)


class SheetClicks:  # pragma: no cover - requires a GUI session
    """Watch the open drawing pages; a non-pick left click calls ``on_place((x_mm, y_mm))``."""

    def __init__(self, on_place, page_label=None, whole=False, picks=False):
        self.on_place = on_place
        self.whole = whole  # a click that selects a view is a pick too (Base View places on empty sheet only)
        self.picks = picks  # BUG-2791 / BUG-2793: every left click is handed over, picks too (the panel decides)
        self.page_label = page_label
        self.watched = []
        self.filter = None
        self.target = []
        self.face = None  # the face the last click picked, read before the target is selected again

    def start(self):
        from PySide6 import QtCore

        self.stop()
        outer = self
        self.target = _selection()  # what the panel opened on (started right after the panel)

        class _Filter(QtCore.QObject):
            def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                try:
                    outer._event(watched, event)
                except RuntimeError:  # the panel or the page closed under the event
                    outer.stop()
                return False  # watched only: the page keeps its own behaviour

        self.filter = _Filter()
        for view in page_views(self.page_label):
            view.viewport().installEventFilter(self.filter)
            self.watched.append(view)
        if self.watched:
            _PLACING.append(self)
        return bool(self.watched)

    def stop(self):
        for view in self.watched:
            try:
                view.viewport().removeEventFilter(self.filter)
            except RuntimeError:  # the page closed first
                pass
        self.watched = []
        if self in _PLACING:
            _PLACING.remove(self)

    def _event(self, viewport, event):
        from PySide6 import QtCore

        if event.type() == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
            self._before = _picked_elements(self.whole)
            return
        if event.type() != QtCore.QEvent.MouseButtonRelease or event.button() != QtCore.Qt.LeftButton:
            return
        view = viewport.parentWidget()
        scene = view.mapToScene(event.position().toPoint())
        point = scene_to_sheet(scene.x(), scene.y())
        before = getattr(self, "_before", set())

        def decide():  # after the page has handled the click: a new edge / vertex means it was a pick
            if not self.picks and _picked_elements(self.whole) - before:
                return
            self.face = picked_face()
            _reselect_target(self.target)
            self.on_place(point)

        QtCore.QTimer.singleShot(0, decide)
