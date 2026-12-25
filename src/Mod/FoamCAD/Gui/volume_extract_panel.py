# SPDX-License-Identifier: LGPL-2.1-or-later
"""The review half of the Volume Extract panel (G1, CF-4 / CR-12).

`options_host.show_options` owns the form, preview, Done and Cancel. This adds
what it has no field for, as a `header` widget above the options:

  * **Detect openings** asks CFD.DETECT_OPENINGS (a read-only dry run) and lists
    every proposal with its own accept box. Nothing is ticked for the user, an
    opening that needs review cannot be ticked, and hovering or selecting a row
    draws that loop in the 3D view.
  * **Seed point**: from the selected opening (just inside its bore) or by
    picking a face of the fluid in the view; the X/Y/Z fields stay editable.
  * **Check for leaks** runs the extraction as a dry run; each leak is listed
    with its location and the opening it escapes through, drawn in red, and can
    be zoomed to.
  * The connected volumes the last run found, with their adjacency.

No geometry is decided here. The panel reads the facade's artifacts
(`opening_proposals`, `internal_extraction`) and passes the accepted ids back as
`caps_accepted`; `foamcad.cfd.volume_review` holds the logic and its tests.
"""

from __future__ import annotations

try:  # the shared "then=" helper (PLAN-019 P3)
    from .family_async import call
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from family_async import call  # type: ignore[no-redef]

import FoamApp
import FoamGui

try:
    from .statusbar import user_error
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error  # type: ignore[no-redef]

from foamcad.cfd import volume_review as vr
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

PROPOSED_RGB = (0.15, 0.75, 0.30)
REVIEW_RGB = (0.95, 0.60, 0.10)
HOVER_RGB = (1.0, 0.92, 0.10)
LEAK_RGB = (0.95, 0.10, 0.10)


def _qt():
    from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415

    return QtCore, QtGui, QtWidgets


def artifact_payload(result, kind):
    for item in getattr(result, "artifacts", ()) or ():
        if item.kind == kind:
            return item.payload
    return None


class Overlay:
    """Lines drawn over the 3D view, unpickable and visible through the model."""

    def __init__(self):
        self._root = None
        self._node = None

    def show(self, lines):
        """`lines`: [(points, (r, g, b), width)]. Replaces what was shown."""
        self.clear()
        lines = [(pts, rgb, w) for pts, rgb, w in lines if pts and len(pts) >= 2]
        if not lines:
            return
        from pivy import coin  # noqa: PLC0415

        view = FoamGui.ActiveDocument.ActiveView
        root = view.getSceneGraph()
        node = coin.SoSeparator()
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        node.addChild(pick)
        depth = coin.SoDepthBuffer()
        depth.test.setValue(False)
        node.addChild(depth)
        for points, rgb, width in lines:
            branch = coin.SoSeparator()
            material = coin.SoMaterial()
            material.diffuseColor.setValue(*rgb)
            material.emissiveColor.setValue(*rgb)
            branch.addChild(material)
            style = coin.SoDrawStyle()
            style.lineWidth.setValue(width)
            branch.addChild(style)
            coords = coin.SoCoordinate3()
            coords.point.setValues(0, len(points), [tuple(p) for p in points])
            branch.addChild(coords)
            line = coin.SoLineSet()
            line.numVertices.setValue(len(points))
            branch.addChild(line)
            node.addChild(branch)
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
    """Bring the camera to look at `point` from where it is looking now."""
    from pivy import coin  # noqa: PLC0415

    view = FoamGui.ActiveDocument.ActiveView
    cam = view.getCameraNode()
    distance = max(float(radius) * 6.0, 20.0)
    look = cam.orientation.getValue().multVec(coin.SbVec3f(0, 0, -1))
    target = coin.SbVec3f(*[float(c) for c in point])
    cam.position.setValue(target - look * distance)
    cam.focalDistance.setValue(distance)
    if cam.isOfType(coin.SoOrthographicCamera.getClassTypeId()):
        cam.height.setValue(float(radius) * 4.0)
    cam.nearDistance.setValue(max(distance * 0.01, 0.01))
    cam.farDistance.setValue(distance * 100.0)


def wall_shapes(names):
    """The walls' shapes in the active document, as the extraction reads them."""
    from foamcad.cfd.handlers import _wall_shape  # noqa: PLC0415

    doc = FoamApp.ActiveDocument
    shapes = []
    for name in names:
        obj = doc.getObject(name) if doc is not None else None
        shape = _wall_shape(obj) if obj is not None else None
        if shape is not None and not shape.isNull():
            shapes.append(shape)
    return shapes


class SeedPicker:
    """Takes the next face click in the view as the seed (the fluid side of it)."""

    def __init__(self, on_seed, on_state, walls=lambda: ()):
        self._on_seed = on_seed
        self._on_state = on_state
        self._walls = walls
        self._armed = False

    def arm(self):
        if not self._armed:
            FoamGui.Selection.addObserver(self)
            self._armed = True
        self._on_state("Click a face that bounds the fluid (a bore wall) in the 3D view.")

    def disarm(self):
        if self._armed:
            try:
                FoamGui.Selection.removeObserver(self)
            except Exception:  # noqa: BLE001
                pass
            self._armed = False

    # Selection observer API
    def addSelection(self, doc, obj, sub, pnt):  # noqa: N802 - FoamCAD API
        if not self._armed or not sub.startswith("Face"):
            return
        try:
            document = FoamApp.getDocument(doc)
            from foamcad.cad.partdesign import world_shape  # noqa: PLC0415 - the click and the walls are in the world

            shape = world_shape(document.getObject(obj))
            face = shape.getElement(sub)
            p = FoamApp.Vector(*pnt)
            u, v = face.Surface.parameter(p)
            n = face.normalAt(u, v)
            box = face.BoundBox
            sizes = [s for s in (box.XLength, box.YLength, box.ZLength) if s > 1e-9]
            # BUG-463: depth is a fraction of the picked face's size and shrinks until the
            # segment from the pick clears every wall; the other side is tried second.
            found = vr.seed_near(self._walls() or [shape], (p.x, p.y, p.z), (n.x, n.y, n.z),
                                 min(sizes) if sizes else box.DiagonalLength, sides=(1, -1))
        except Exception as exc:  # noqa: BLE001
            self._on_state(f"Could not read that pick as a seed: {exc}")
            return
        if found is None:
            self._on_state("No point beside that face is clear of the walls (thin wall?); "
                           "type the seed coordinates instead.")
            return
        self.disarm()
        FoamGui.Selection.clearSelection()  # the panel's target is the captured walls
        self._on_seed(tuple(found[0]))


class VolumePanel:
    """State and widgets of the review header; `header(body)` is show_options' hook."""

    def __init__(self, walls, invoke, *, base_params, leak_params):
        self.walls = list(walls)
        self._invoke = invoke
        self._base = base_params  # callable -> dict of the non-review params
        self._leak_params = leak_params
        self.state = vr.ReviewState([])
        self.leaks = []
        self.overlay = Overlay()
        self.dock = None
        self.picker = SeedPicker(self.set_seed, self._say, walls=lambda: wall_shapes(self.walls))
        self.body = None

    # ---- widgets -------------------------------------------------------
    def header(self, body):
        QtCore, QtGui, QtWidgets = _qt()
        self.body = box = QtWidgets.QGroupBox(tr("Openings, seed and leaks"), body)
        box.setObjectName("FoamCADVolumeReview")
        layout = QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(2)

        row = QtWidgets.QGridLayout()  # BUG-4639: three in one row were wider than the Options panel
        self.detect_button = QtWidgets.QPushButton(tr("Detect openings"), box)
        self.detect_button.setObjectName("FoamCADVolumeDetect")
        self.detect_button.setToolTip(
            tr("Find every opening of the selected walls and propose a cap for each. "
            "Nothing is capped until you tick it; roles (inlet/outlet) are not inferred."))
        self.detect_button.clicked.connect(self.detect)
        row.addWidget(self.detect_button, 0, 0)
        self.close_gaps_button = QtWidgets.QPushButton(tr("Close gaps"), box)
        self.close_gaps_button.setObjectName("FoamCADVolumeCloseGaps")
        self.close_gaps_button.setEnabled(False)
        self.close_gaps_button.setToolTip(
            tr("An opening whose loop is not closed has a hairline gap. This sets the Sew tolerance to the "
            "smallest value that joins every such gap, then detects again."))
        self.close_gaps_button.clicked.connect(self.close_gaps)
        row.addWidget(self.close_gaps_button, 0, 1)
        self.leak_button = QtWidgets.QPushButton(tr("Check for leaks"), box)
        self.leak_button.setObjectName("FoamCADVolumeCheckLeaks")
        self.leak_button.setToolTip(tr("Dry run: extract with the ticked caps and list any leaks."))
        self.leak_button.clicked.connect(self.check_leaks)
        row.addWidget(self.leak_button, 1, 0)
        layout.addLayout(row)

        self.openings = QtWidgets.QListWidget(box)
        self.openings.setObjectName("FoamCADVolumeOpenings")
        self.openings.setAccessibleName(tr("Caps accepted"))
        self.openings.setMouseTracking(True)
        self.openings.setMinimumHeight(90)
        self.openings.setToolTip(tr("Tick the openings to cap. Hover or select a row to see it in the view."))
        self.openings.itemChanged.connect(self._ticked)
        self.openings.itemEntered.connect(lambda item: self._hover(item))
        self.openings.currentItemChanged.connect(lambda cur, _prev: self._hover(cur))
        layout.addWidget(QtWidgets.QLabel(tr("Proposed caps (accept each one):"), box))
        layout.addWidget(self.openings)
        # A6-22: tick or untick every clean opening at once (needs-review rows stay unticked).
        tick_row = QtWidgets.QHBoxLayout()
        tick_all = QtWidgets.QPushButton(tr("Accept all"), box)
        tick_all.setObjectName("FoamCADVolumeAcceptAll")
        tick_all.clicked.connect(lambda *_: self.set_all(True))
        tick_none = QtWidgets.QPushButton(tr("Accept none"), box)
        tick_none.setObjectName("FoamCADVolumeAcceptNone")
        tick_none.clicked.connect(lambda *_: self.set_all(False))
        tick_row.addWidget(tick_all)
        tick_row.addWidget(tick_none)
        layout.addLayout(tick_row)
        name_row = QtWidgets.QHBoxLayout()
        name_row.addWidget(QtWidgets.QLabel(tr("Port name:"), box))
        self.port_name = QtWidgets.QLineEdit(box)
        self.port_name.setObjectName("FoamCADVolumePortName")
        self.port_name.setAccessibleName(tr("Port names"))
        self.port_name.setPlaceholderText(tr("name kept on the fluid face of the selected opening"))
        self.port_name.setToolTip(tr("Optional. The name is kept as a surface region on the extracted "
                                  "fluid's face in this opening; it is not classified as inlet or outlet."))
        self.port_name.editingFinished.connect(self._port_named)
        name_row.addWidget(self.port_name)
        # PLAN-024 3-G: the named port's surface role (port_roles); blank leaves it unclassified.
        self.port_role = QtWidgets.QComboBox(box)
        self.port_role.setObjectName("FoamCADVolumePortRole")
        self.port_role.setAccessibleName(tr("Port roles"))
        self.port_role.addItem(tr("unclassified"), "")
        for role in vr.port_role_choices():
            self.port_role.addItem(role, role)
        self.port_role.setToolTip(tr("Role of the named port (inlet, outlet, wall...). A role needs a port "
                                     "name; unclassified leaves the region's role to Name Region."))
        self.port_role.activated.connect(lambda *_: self._port_role_set())
        name_row.addWidget(self.port_role)
        layout.addLayout(name_row)

        seed_row = QtWidgets.QHBoxLayout()
        self.seed_from_opening = QtWidgets.QPushButton(tr("Seed at selected opening"), box)
        self.seed_from_opening.setObjectName("FoamCADVolumeSeedOpening")
        self.seed_from_opening.setToolTip(tr("Put the seed just inside the selected opening's bore."))
        self.seed_from_opening.clicked.connect(self.seed_at_opening)
        seed_row.addWidget(self.seed_from_opening)
        self.seed_pick = QtWidgets.QPushButton(tr("Pick seed in view"), box)
        self.seed_pick.setObjectName("FoamCADVolumeSeedPick")
        self.seed_pick.setToolTip(tr("Click a face that bounds the fluid; the seed goes just inside it."))
        self.seed_pick.clicked.connect(self.picker.arm)
        seed_row.addWidget(self.seed_pick)
        layout.addLayout(seed_row)

        layout.addWidget(QtWidgets.QLabel(tr("Leaks:"), box))
        self.leak_list = QtWidgets.QListWidget(box)
        self.leak_list.setObjectName("FoamCADVolumeLeaks")
        self.leak_list.setMinimumHeight(60)
        self.leak_list.currentItemChanged.connect(lambda cur, _prev: self._show_leak(cur))
        self.leak_list.itemDoubleClicked.connect(lambda _item: self.zoom_leak())
        layout.addWidget(self.leak_list)
        self.zoom_button = QtWidgets.QPushButton(tr("Zoom to leak"), box)
        self.zoom_button.setObjectName("FoamCADVolumeZoom")
        self.zoom_button.clicked.connect(self.zoom_leak)
        layout.addWidget(self.zoom_button)

        self.summary = QtWidgets.QLabel("", box)
        self.summary.setObjectName("FoamCADVolumeSummary")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        for widget in (self.openings, self.leak_list):
            widget.installEventFilter(self._keys(widget))
            widget.viewport().installEventFilter(self._leave(widget))
        # D-B029-2: the openings, caps and result lines are the panel's work, so it opens at its top (as a pick-first
        # tool, BUG-3607) rather than scrolled down to Sew tolerance, which keeps the focus for typing
        box._foamcad_picking = lambda: True
        return box

    def _keys(self, owner):
        from .options_host import _event_filter  # noqa: PLC0415

        QtCore, _g, _w = _qt()

        def handler(_watched, event):
            if event.type() == QtCore.QEvent.KeyPress:
                if event.key() == QtCore.Qt.Key_Escape and self.dock is not None:
                    self.dock.request_cancel()
                    return True
                if event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and self.dock is not None:
                    QtCore.QTimer.singleShot(0, self.dock.request_commit)
                    return True
            return False

        owner._foamcad_keys = _event_filter(handler, owner)
        return owner._foamcad_keys

    def _leave(self, owner):
        from .options_host import _event_filter  # noqa: PLC0415

        QtCore, _g, _w = _qt()

        def handler(_watched, event):
            if event.type() == QtCore.QEvent.Leave and owner is self.openings:
                self._hover(self.openings.currentItem())
            return False

        owner._foamcad_leave = _event_filter(handler, owner)
        return owner._foamcad_leave

    def bind(self, dock):
        """Called with the dock `show_options` returned."""
        QtCore, _g, _w = _qt()
        self.dock = dock

        def lifetime(_watched, event):
            if event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide, QtCore.QEvent.DeferredDelete):
                self.dispose()
            return False

        dock._foamcad_volume_lifetime = _event_filter_for(dock, lifetime)
        dock.installEventFilter(dock._foamcad_volume_lifetime)
        dock.destroyed.connect(lambda *_: self.dispose())
        dock._foamcad_volume_panel = self
        # A6-22: the openings are detected when the panel opens (a read-only dry run), not on a second click.
        QtCore.QTimer.singleShot(0, self.detect)

    def dispose(self):
        self.picker.disarm()
        self.overlay.clear()

    # ---- state ---------------------------------------------------------
    def _say(self, text):
        if self.dock is not None:
            self.dock._foamcad_status.setText(text)

    def review_params(self):
        """Non-field parameters the review contributes to the operation."""
        params = self.state.params()
        params.pop("seed", None)  # the seed is the X/Y/Z fields' (use_seed)
        return params

    def _changed(self):
        if self.dock is not None:
            self.dock.request_preview()

    def set_seed(self, xyz):
        if self.dock is None:
            return
        from .options_host import OptionField, _set_raw  # noqa: PLC0415

        fields = self.dock._foamcad_fields
        for name, value in zip(("seed_x", "seed_y", "seed_z"), xyz):
            _set_raw(OptionField(name, name, "length"), fields[name], (float(value), "mm"))
        fields["use_seed"][0].setChecked(True)
        self.state.seed = tuple(xyz)
        self._say(tr("Seed set to (%.3f, %.3f, %.3f).") % tuple(xyz))

    def seed_at_opening(self):
        item = self.openings.currentItem()
        proposal = self._proposal(item)
        if proposal is None or proposal.get("normal") is None:
            self._say(tr("Select a proposed opening first."))
            return
        # BUG-463: half a bore deep is tried first, then shallower until the segment from the
        # opening's centre crosses no wall, so a thin wall is not stepped through.
        found = vr.seed_near(wall_shapes(self.walls), proposal["centre"],
                             [-c for c in proposal["normal"]],
                             max(proposal.get("equivalent_diameter_mm", 2.0), 1.0))
        if found is None:
            self._say(tr("No point just inside that opening is clear of the walls; "
                      "type the seed coordinates instead."))
            return
        self.set_seed(list(found[0]))

    # ---- detection -----------------------------------------------------
    def close_gaps(self):
        """BUG-460: sew the walls at the tolerance the unclosed loops asked for, then detect again."""
        tol = vr.recommended_sew_tolerance(self.state.proposals)
        if tol is None:
            self._say(tr("No opening has a measurable gap to close."))
            return None
        from .options_host import OptionField, _set_raw  # noqa: PLC0415

        _set_raw(OptionField("tolerance", "Sew tolerance", "length"),
                 self.dock._foamcad_fields["tolerance"], (float(tol), "mm"))
        self._say(tr("Sew tolerance set to %.3g mm; detecting again.") % tol)
        return self.detect()

    def _detect_params(self):
        params = {"walls": self.walls}
        base = self._base() if self.dock is not None else {}
        for key in ("tolerance", "policy", "max_deviation"):  # PLAN-024 3-G: detection reads alike
            if base.get(key) is not None:
                params[key] = base[key]
        return params

    def detect(self):
        from foamcad.facade import ExecutionMode  # noqa: PLC0415

        outcome = []

        def done(result):
            outcome.append(result)
            payload = artifact_payload(result, "opening_proposals")
            if payload is None:
                self._say(tr("Opening detection returned no proposals: {message}").format(
                              message=str(getattr(result, "message", "") or tr("no result"))))
                return
            self.load_proposals(payload["proposals"])
            self.close_gaps_button.setEnabled(vr.recommended_sew_tolerance(payload["proposals"]) is not None)
            n = len(payload["proposals"])
            self._say(tr("%d opening(s) proposed; none is capped until you tick it.") % n if n else
                      tr("No opening found: an enclosed cavity needs no cap."))

        try:
            call(self._invoke, "CFD.DETECT_OPENINGS", done, mode=ExecutionMode.DRY_RUN, **self._detect_params())
        except Exception as exc:  # noqa: BLE001
            self._say(tr("refused: {exc}").format(exc=kernel_words(exc)))
            user_error(tr("[FoamCAD] Detect openings: {exc}\n").format(exc=kernel_words(exc)))
            return None
        # Routed: the list fills when the detection arrives; the result is returned only when it ran inline.
        return outcome[0] if outcome else None

    def load_proposals(self, proposals):
        QtCore, QtGui, _w = _qt()
        kept = set(self.state.accepted)
        names = dict(self.state.port_names)
        roles = dict(self.state.port_roles)
        self.state = vr.ReviewState(list(proposals), seed=self.state.seed)
        for pid, name in names.items():
            if any(p["id"] == pid for p in proposals):
                self.state.set_port_name(pid, name)
                if pid in roles:
                    self.state.set_port_role(pid, roles[pid])
        self.openings.blockSignals(True)
        self.openings.clear()
        for p in proposals:
            item = _item(self.openings, vr.describe_proposal(p))
            item.setData(QtCore.Qt.UserRole, p["id"])
            if p["status"] == "proposed":
                item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
                on = p["id"] in kept
                item.setCheckState(QtCore.Qt.Checked if on else QtCore.Qt.Unchecked)
                if on:
                    self.state.accepted.add(p["id"])
            else:
                item.setFlags(item.flags() & ~QtCore.Qt.ItemIsUserCheckable)
                item.setForeground(QtGui.QBrush(QtGui.QColor(200, 120, 20)))
                item.setToolTip(tr("Needs review before it can be capped:\n{items}").format(
                                    items="\n".join(p["reasons"])))
            self.openings.addItem(item)
        self.openings.blockSignals(False)
        self._draw_proposals(None)

    def set_all(self, on):
        """A6-22: accept (or drop) every proposed cap in one go; one status line, one preview request."""
        QtCore, _g, _w = _qt()
        ids = acceptable_ids(self.state.proposals) if on else list(self.state.accepted)
        self.openings.blockSignals(True)
        try:
            for index in range(self.openings.count()):
                item = self.openings.item(index)
                if item.data(QtCore.Qt.UserRole) in ids and item.flags() & QtCore.Qt.ItemIsUserCheckable:
                    item.setCheckState(QtCore.Qt.Checked if on else QtCore.Qt.Unchecked)
        finally:
            self.openings.blockSignals(False)
        for pid in ids:
            try:
                self.state.set_accepted(pid, on)
            except vr.OpeningReviewError:
                continue
        self._say(tr("%d cap(s) accepted.") % len(self.state.accepted))
        self._draw_proposals(self._proposal(self.openings.currentItem()))
        self._changed()

    def _proposal(self, item):
        if item is None:
            return None
        pid = item.data(_qt()[0].Qt.UserRole)
        return next((p for p in self.state.proposals if p["id"] == pid), None)

    def _ticked(self, item):
        QtCore, _g, _w = _qt()
        pid = item.data(QtCore.Qt.UserRole)
        on = item.checkState() == QtCore.Qt.Checked
        try:
            self.state.set_accepted(pid, on)
        except vr.OpeningReviewError as exc:
            self.openings.blockSignals(True)
            item.setCheckState(QtCore.Qt.Unchecked)
            self.openings.blockSignals(False)
            self._say(str(exc))
            return
        self._say(tr("%d cap(s) accepted.") % len(self.state.accepted))
        self._draw_proposals(self._proposal(self.openings.currentItem()))
        self._changed()

    def _draw_proposals(self, hover):
        lines = []
        for p in self.state.proposals:
            rgb = PROPOSED_RGB if p["status"] == "proposed" else REVIEW_RGB
            width = 4.0 if p["id"] in self.state.accepted else 2.0
            lines.append((p.get("outline", []), rgb, width))
        if hover is not None:
            lines.append((hover.get("outline", []), HOVER_RGB, 6.0))
        self.overlay.show(lines)

    def _hover(self, item):
        self._draw_proposals(self._proposal(item))
        proposal = self._proposal(item)
        if proposal is not None:
            self.port_name.setText(self.state.port_names.get(proposal["id"], ""))
            index = self.port_role.findData(self.state.port_roles.get(proposal["id"], ""))
            self.port_role.setCurrentIndex(max(index, 0))

    def _port_role_set(self):
        proposal = self._proposal(self.openings.currentItem())
        if proposal is None:
            self._say(tr("Select a proposed opening to give its port a role."))
            return
        role = self.port_role.currentData() or ""
        if role and not self.state.port_names.get(proposal["id"]):
            # The facade refuses a role on an unnamed port; say so here rather than on Done.
            self.port_role.setCurrentIndex(0)
            self._say(tr("Name the %s port first; a role needs a port name.") % proposal["id"])
            return
        try:
            self.state.set_port_role(proposal["id"], role)
        except vr.OpeningReviewError as exc:
            self._say(str(exc))
            return
        self._say(tr("%s port role: %s.") % (proposal["id"], role or tr("unclassified")))
        if proposal["id"] in self.state.accepted:
            self._changed()

    def _port_named(self):
        proposal = self._proposal(self.openings.currentItem())
        if proposal is None:
            self._say(tr("Select a proposed opening to name its port."))
            return
        try:
            self.state.set_port_name(proposal["id"], self.port_name.text())
        except vr.OpeningReviewError as exc:
            self._say(str(exc))
            return
        self._say(tr("%s port named %r.") % (proposal["id"], self.port_name.text().strip()))
        if proposal["id"] in self.state.accepted:
            self._changed()

    # ---- leaks ---------------------------------------------------------
    def check_leaks(self):
        from foamcad.facade import ExecutionMode  # noqa: PLC0415

        params = dict(self._base())
        params.update(self.review_params())
        outcome = []

        def done(result):
            outcome.append(result)
            self.show_result(result)

        try:
            call(self._invoke, "CFD.EXTRACT_PREPARED", done, mode=ExecutionMode.DRY_RUN,
                         walls=self.walls, **params)
        except Exception as exc:  # noqa: BLE001
            self._say(tr("refused: {exc}").format(exc=kernel_words(exc)))
            return None
        return outcome[0] if outcome else None

    def show_result(self, result):
        """List the leaks and volumes of an extraction result."""
        payload = artifact_payload(result, "internal_extraction") or {}
        self.leaks = list(payload.get("leaks") or [])
        self.leak_list.clear()
        for i, leak in enumerate(self.leaks, start=1):
            item = _item(self.leak_list, vr.describe_leak(i, leak))
            item.setForeground(_qt()[1].QBrush(_qt()[1].QColor(210, 30, 30)))
            self.leak_list.addItem(item)
        if self.leaks:
            self.leak_list.setCurrentRow(0)
            self._say(tr("%d leak(s): the assembly is not closed. Select one to see it.") % len(self.leaks))
        else:
            self.overlay.show([])
        lines = []
        for c in payload.get("components") or []:
            lines.append((tr("%s %.6g mm3 (seed)") if c.get("contains_seed") else "%s %.6g mm3")  # i18n-ok: unit
                         % (c["id"], c["volume_mm3"]))
        text = ""
        if lines:
            text = tr("%d connected volume(s): %s") % (len(lines), "; ".join(lines))
            for a in payload.get("adjacency") or []:
                text += "\n%s-%s: %s %.4g mm" % (  # i18n-ok: ids, a kind code and a number
                    a["a"], a["b"], a["kind"].replace("_", " "), a["gap_mm"])
        ports = payload.get("ports") or []
        if ports:
            text += ("\n" if text else "") + tr("ports: {ports}").format(ports=", ".join(
                p["id"] if p["retained"] else tr("%s (not on this volume)") % p["id"] for p in ports))
        self.summary.setText(text)
        return self.leaks

    def _show_leak(self, item):
        if item is None:
            return
        row = self.leak_list.row(item)
        if not 0 <= row < len(self.leaks):
            return
        leak = self.leaks[row]
        lines = [(leak.get("path") or [], LEAK_RGB, 3.0)]
        for o in leak.get("openings") or []:
            lines.append((o.get("outline", []), LEAK_RGB, 6.0))
        loc = leak.get("location")
        if loc:
            d = 2.0
            for axis in range(3):
                a, b = list(loc), list(loc)
                a[axis] -= d
                b[axis] += d
                lines.append(([a, b], LEAK_RGB, 5.0))
        self.overlay.show(lines)

    def zoom_leak(self):
        item = self.leak_list.currentItem()
        if item is None:
            self._say(tr("Select a leak to zoom to."))
            return
        leak = self.leaks[self.leak_list.row(item)]
        point = leak.get("location")
        radius = 5.0
        openings = leak.get("openings") or []
        if openings:
            point = openings[0]["centre"]
            radius = max((openings[0]["area_mm2"] / 3.14159) ** 0.5, 2.0)
        if not point:
            self._say(tr("This leak has no location to zoom to."))
            return
        zoom_to(point, radius)


def acceptable_ids(proposals) -> list:
    """A6-22: the proposals "Accept all" ticks: every clean ("proposed") one, never one that needs review."""
    return [p["id"] for p in proposals if p.get("status") == "proposed"]


def _item(widget, text):
    _qt()  # ensure Qt is importable
    from PySide import QtWidgets  # noqa: PLC0415

    return QtWidgets.QListWidgetItem(text)


def _event_filter_for(dock, handler):
    from .options_host import _event_filter  # noqa: PLC0415

    return _event_filter(handler, dock)
