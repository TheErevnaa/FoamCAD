# SPDX-License-Identifier: LGPL-2.1-or-later
"""CR-09: the stored quality report as a dock with click-to-locate.

One dock (``FoamCADQualityReportDock``) lists what ``CAD.ANALYZE.CONTINUITY``
stored on the document: every measured edge with its class, positional gap,
tangent angle and curvature mismatch, the edges that could not be measured and
why, and the located B-Rep faults. Selecting a row selects the edge or face in
the model, marks the worst point with a cross that stays visible through the
model, and Zoom brings the camera to it. The report is read from the document,
so it is there after save and reopen; a banner says when the model has changed
since it was made, and Refresh re-runs it over the same scope.

The row and summary text come from ``foamcad.cad.quality_report`` (pure); this
module is only the Qt and the 3D view.
"""

from __future__ import annotations

import FoamApp
import FoamGui

from foamcad.cad import quality_report as qr
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

DOCK_NAME = "FoamCADQualityReportDock"
MARK_RGB = (0.95, 0.10, 0.10)
STATE_RGB = {"below": "#c0392b", "blocking": "#b9770e", "fault": "#c0392b", "ok": "", "info": "#707070"}
COLUMNS = ("Edge / element", "Class", "Gap (mm)", "Angle (deg)", "Curvature (1/mm)", "Result")


def _qt():
    from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415

    return QtCore, QtGui, QtWidgets


class Marker:
    """A cross in the 3D view, unpickable and visible through the model."""

    def __init__(self):
        self._root = self._node = None

    def show(self, point, size):
        self.clear()
        if not point:
            return
        from pivy import coin  # noqa: PLC0415

        root = FoamGui.ActiveDocument.ActiveView.getSceneGraph()
        node = coin.SoSeparator()
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        node.addChild(pick)
        depth = coin.SoDepthBuffer()
        depth.test.setValue(False)
        node.addChild(depth)
        material = coin.SoMaterial()
        material.diffuseColor.setValue(*MARK_RGB)
        material.emissiveColor.setValue(*MARK_RGB)
        node.addChild(material)
        style = coin.SoDrawStyle()
        style.lineWidth.setValue(3.0)
        node.addChild(style)
        coords, counts = [], []
        for axis in range(3):
            a, b = list(point), list(point)
            a[axis] -= size
            b[axis] += size
            coords += [tuple(a), tuple(b)]
            counts.append(2)
        points = coin.SoCoordinate3()
        points.point.setValues(0, len(coords), coords)
        node.addChild(points)
        lines = coin.SoLineSet()
        lines.numVertices.setValues(0, len(counts), counts)
        node.addChild(lines)
        root.addChild(node)
        self._root, self._node = root, node

    def clear(self):
        root, node = self._root, self._node
        self._root = self._node = None
        if root is not None and node is not None:
            try:
                root.removeChild(node)
            except Exception:  # noqa: BLE001 - the view may have closed
                pass

    @property
    def active(self):
        return self._node is not None


def zoom_to(point, radius):
    """Bring the camera to look at *point* from where it is looking now."""
    from pivy import coin  # noqa: PLC0415

    cam = FoamGui.ActiveDocument.ActiveView.getCameraNode()
    distance = max(float(radius) * 6.0, 20.0)
    look = cam.orientation.getValue().multVec(coin.SbVec3f(0, 0, -1))
    target = coin.SbVec3f(*[float(c) for c in point])
    cam.position.setValue(target - look * distance)
    cam.focalDistance.setValue(distance)
    if cam.isOfType(coin.SoOrthographicCamera.getClassTypeId()):
        cam.height.setValue(float(radius) * 4.0)
    cam.nearDistance.setValue(max(distance * 0.01, 0.01))
    cam.farDistance.setValue(distance * 100.0)


class QualityDock:
    """The dock's state and widgets; `show_report` fills it."""

    def __init__(self, window):
        QtCore, QtGui, QtWidgets = _qt()
        self.report = None
        self.rows = []
        self.marker = Marker()
        self.dock = QtWidgets.QDockWidget(tr("Quality Report"), window)
        self.dock.setObjectName(DOCK_NAME)
        body = QtWidgets.QWidget(self.dock)
        layout = QtWidgets.QVBoxLayout(body)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(3)

        self.summary = QtWidgets.QLabel("", body)
        self.summary.setObjectName("FoamCADQualitySummary")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.stale = QtWidgets.QLabel("", body)
        self.stale.setObjectName("FoamCADQualityStale")
        self.stale.setWordWrap(True)
        self.stale.setStyleSheet("color: #b9770e;")
        layout.addWidget(self.stale)

        self.tree = QtWidgets.QTreeWidget(body)
        self.tree.setObjectName("FoamCADQualityTree")
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels([tr(c) for c in COLUMNS])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setMinimumHeight(160)
        self.tree.currentItemChanged.connect(lambda cur, _prev: self._current(cur))
        self.tree.itemClicked.connect(lambda item, _col: self._current(item))  # the current row clicked again
        self.tree.itemDoubleClicked.connect(lambda item, _col: self.zoom())
        layout.addWidget(self.tree, 1)

        self.detail = QtWidgets.QLabel("", body)
        self.detail.setObjectName("FoamCADQualityDetail")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)

        row = QtWidgets.QHBoxLayout()
        self.locate_button = QtWidgets.QPushButton(tr("Locate"), body)
        self.locate_button.setObjectName("FoamCADQualityLocate")
        self.locate_button.setToolTip(tr("Select the row's edge or face and mark its worst point in the view."))
        self.locate_button.clicked.connect(self.locate)
        row.addWidget(self.locate_button)
        self.zoom_button = QtWidgets.QPushButton(tr("Zoom"), body)
        self.zoom_button.setObjectName("FoamCADQualityZoom")
        self.zoom_button.clicked.connect(self.zoom)
        row.addWidget(self.zoom_button)
        self.refresh_button = QtWidgets.QPushButton(tr("Refresh"), body)
        self.refresh_button.setObjectName("FoamCADQualityRefresh")
        self.refresh_button.setToolTip(tr("Run the same analysis again over the same edges and bodies."))
        self.refresh_button.clicked.connect(self.refresh)
        row.addWidget(self.refresh_button)
        self.clear_button = QtWidgets.QPushButton(tr("Clear mark"), body)
        self.clear_button.setObjectName("FoamCADQualityClearMark")
        self.clear_button.clicked.connect(self.marker.clear)
        row.addWidget(self.clear_button)
        layout.addLayout(row)
        self.dock.setWidget(body)
        self.dock.visibilityChanged.connect(lambda visible: None if visible else self.marker.clear())
        window.addDockWidget(QtCore.Qt.RightDockWidgetArea, self.dock)

    # ---- content -------------------------------------------------------
    def show_report(self, report):
        _qt()
        from PySide import QtWidgets  # noqa: PLC0415

        self.report = report
        self.rows = qr.report_rows(report)
        self.summary.setText(qr.summary_text(report) + "\n" + report.get("evidence", ""))
        self.tree.clear()
        for index, row in enumerate(self.rows):
            item = QtWidgets.QTreeWidgetItem(row["cells"])
            item.setData(0, 256, index)  # Qt.UserRole
            colour = STATE_RGB.get(row["state"], "")
            if colour:
                from PySide import QtGui  # noqa: PLC0415

                for column in range(len(COLUMNS)):
                    item.setForeground(column, QtGui.QBrush(QtGui.QColor(colour)))
            item.setToolTip(0, row["detail"] or row["id"])
            self.tree.addTopLevelItem(item)
        for column in range(len(COLUMNS)):
            self.tree.resizeColumnToContents(column)
        self.update_stale()
        self.detail.setText("")
        self.marker.clear()
        self.dock.show()
        self.dock.raise_()
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))

    def update_stale(self):
        document = FoamApp.ActiveDocument
        current = {}
        for name in (self.report or {}).get("fingerprints", {}):
            obj = document.getObject(name) if document is not None else None
            try:
                current[name] = qr.fingerprint(obj.Shape) if obj is not None else None
            except Exception:  # noqa: BLE001 - an object without a shape
                current[name] = None
        stale = qr.stale_objects(self.report or {}, current)
        self.stale.setText((tr("The model changed since this report (%s). Refresh to measure it again.") %
                            ", ".join(stale)) if stale else "")
        return stale

    def current_row(self):
        item = self.tree.currentItem()
        if item is None:
            return None
        index = item.data(0, 256)
        return self.rows[index] if index is not None and 0 <= index < len(self.rows) else None

    def _current(self, item):
        row = self.current_row()
        self.detail.setText("" if row is None else (row["detail"] or ""))
        if row is not None:
            self.locate()

    # ---- locating ------------------------------------------------------
    def locate(self):
        row = self.current_row()
        if row is None:
            return None
        document = FoamApp.ActiveDocument
        name, sub = qr.split_element(row["id"])
        point = row.get("point")
        if document is not None and name and document.getObject(name) is not None:
            FoamGui.Selection.clearSelection()
            for with_point in ((True, False) if point else (False,)):
                try:
                    FoamGui.Selection.addSelection(document.Name, name, sub,
                                                      *([float(c) for c in point] if with_point else []))
                    break
                except Exception:  # noqa: BLE001 - the point is off the element or the index is stale
                    continue
        if point:
            self.marker.show(point, self._mark_size(name))
        return row

    def _mark_size(self, name):
        obj = FoamApp.ActiveDocument.getObject(name) if name and FoamApp.ActiveDocument else None
        try:
            return max(obj.Shape.BoundBox.DiagonalLength * 0.02, 0.2)
        except Exception:  # noqa: BLE001
            return 1.0

    def zoom(self):
        row = self.locate()
        if row and row.get("point"):
            zoom_to(row["point"], self._mark_size(qr.split_element(row["id"])[0]) * 2.0)

    # ---- refresh -------------------------------------------------------
    def refresh(self):
        report = self.report
        if not report:
            return None
        def done(result):  # 2D.4: the analysis may run on a worker; the report shows when it ends
            payload = artifact_payload(result)
            if payload is not None:
                self.show_report(payload)

        return run_report(report.get("scope", {}), report["thresholds"], report["overall"]["required_class"], then=done)


def artifact_payload(result):
    for item in getattr(result, "artifacts", ()) or ():
        if item.kind == "quality_continuity_report":
            return item.payload
    return None


def run_report(scope, thresholds, required, then=None, **extra):
    """Run CAD.ANALYZE.CONTINUITY over *scope* ({"target": [...], "edges": [...]}) with stored thresholds."""
    from foamcad.facade import Quantity  # noqa: PLC0415

    try:
        from .commands import invoke  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from commands import invoke  # type: ignore[no-redef]  # noqa: PLC0415

    params = {
        "g0_tolerance": Quantity(thresholds["g0_mm"], "mm"),
        "g1_tolerance": Quantity(thresholds["g1_deg"], "deg"),
        "g2_absolute_per_mm": float(thresholds["g2_absolute_per_mm"]),
        "g2_relative": float(thresholds["g2_relative"]),
        "search_tolerance": Quantity(thresholds["search_mm"], "mm"),
        "stations": int(thresholds["stations"]),
        "refine_levels": int(thresholds["refine_levels"]),
        "min_class": required,
        **extra,
    }
    if scope.get("target"):
        params["target"] = list(scope["target"])
    if scope.get("edges"):
        params["edge_refs"] = list(scope["edges"])
    return invoke("CAD.ANALYZE.CONTINUITY", then=then, **params)


_DOCK = [None]


def dock():
    """The one quality dock, created on first use."""
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    _qt()
    from PySide import QtWidgets  # noqa: PLC0415

    existing = window.findChild(QtWidgets.QDockWidget, DOCK_NAME)
    if existing is not None and _DOCK[0] is not None and _DOCK[0].dock is existing:
        return _DOCK[0]
    _DOCK[0] = QualityDock(window)
    return _DOCK[0]


def show_report(report):
    panel = dock()
    if panel is not None:
        panel.show_report(report)
    return panel
