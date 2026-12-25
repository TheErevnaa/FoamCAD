# SPDX-License-Identifier: LGPL-2.1-or-later
"""F14: one pairs panel, and F11's "Find pairs..." list (FoamMesh hand-off, 2026-12-06).

A dock beside the Named Regions panel listing every interface pair: name, kind, side A, side B, transform,
tolerance and check state (passed, failed with the reason, stale). Selecting a row draws side A and side B in two
colours in the 3D view and the transform as an axis (rotational) or an arrow (translational). Actions: change the
kind, re-check, swap the sides, delete, and Find Pairs (``SEM.INTERFACE.FIND`` dry run -> a list with check boxes ->
accept as one undo step).

No new store: rows come from ``Facade.named_regions()`` and the pair recorded on each interface region; every
change is a facade operation by name (CONTRACT.md). An operation that is not registered yet leaves its button
disabled with the reason in its tooltip. The table logic is ``foammesh_model`` (unit-tested without Qt).
"""

from __future__ import annotations

import FoamApp
import FoamGui

try:
    from . import foammesh_model as model
    from .family_async import call
    from .i18n import tr
    from .statusbar import user_error
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import foammesh_model as model  # type: ignore[no-redef]
    from family_async import call  # type: ignore[no-redef]
    from i18n import tr  # type: ignore[no-redef]
    from statusbar import user_error  # type: ignore[no-redef]

DOCK_NAME = "FoamCADPairs"
FIND_DIALOG_NAME = "FoamCADFindPairs"
REGIONS_DOCK = "FoamCADNamedRegions"


def _qt():
    from PySide import QtCore, QtGui  # noqa: PLC0415 - FoamCAD's Qt shim

    return QtCore, QtGui


def _commands():
    try:
        from . import commands  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        import commands  # type: ignore[no-redef]  # noqa: PLC0415
    return commands


def facade():
    doc = FoamApp.ActiveDocument
    return None if doc is None else _commands().session(doc)


def pair_details(fac) -> dict:
    """sem_id -> ``pair_dict`` for every interface region (the pair recorded on the region, read only)."""
    table = getattr(fac, "_regions", None)
    details = {}
    for region in (getattr(table, "regions", None) or {}).values():
        pair = getattr(region, "pair", None)
        if pair is not None:
            details[str(region.sem_id)] = model.pair_dict(pair)
    return details


def current_rows(fac=None) -> list:
    fac = fac if fac is not None else facade()
    if fac is None:
        return []
    return model.pair_rows(fac.named_regions(), pair_details(fac))


# ======================================================================
# The 3D marks: faces in a colour, lines over the model
# ======================================================================


class SceneMarks:  # pragma: no cover - requires a GUI session
    """Translucent faces in a colour and lines, unpickable; replaced as a whole by ``show``."""

    def __init__(self):
        self._root = None
        self._node = None

    def show(self, face_sets=(), lines=()):
        """``face_sets``: [(members, (r, g, b))]; ``lines``: [(points, (r, g, b), width)]."""
        self.clear()
        doc = FoamApp.ActiveDocument
        gui_doc = FoamGui.ActiveDocument
        if doc is None or gui_doc is None:
            return
        from pivy import coin  # noqa: PLC0415

        node = coin.SoSeparator()
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        node.addChild(pick)
        offset = coin.SoPolygonOffset()
        offset.factor.setValue(-2.0)
        offset.units.setValue(-2.0)
        node.addChild(offset)
        drawn = 0
        for members, rgb in face_sets:
            for member in members:
                name, sub = model.split_member(member)
                obj = doc.getObject(name) if name else None
                if obj is None or not hasattr(obj, "Shape"):
                    continue
                try:
                    face = obj.Shape.getElement(sub)
                    points, triangles = face.tessellate(max(face.BoundBox.DiagonalLength / 200.0, 0.01))
                except Exception:  # noqa: BLE001 - a face that is gone draws nothing
                    continue
                if not triangles:
                    continue
                branch = coin.SoSeparator()
                material = coin.SoMaterial()
                material.diffuseColor.setValue(*rgb)
                material.emissiveColor.setValue(*[0.5 * c for c in rgb])
                material.transparency.setValue(0.35)
                branch.addChild(material)
                coords = coin.SoCoordinate3()
                coords.point.setValues(0, len(points), [(p.x, p.y, p.z) for p in points])
                branch.addChild(coords)
                faces = coin.SoIndexedFaceSet()
                index = []
                for tri in triangles:
                    index.extend((int(tri[0]), int(tri[1]), int(tri[2]), -1))
                faces.coordIndex.setValues(0, len(index), index)
                branch.addChild(faces)
                node.addChild(branch)
                drawn += 1
        lines = [(pts, rgb, w) for pts, rgb, w in lines if pts and len(pts) >= 2]
        if lines:
            above = coin.SoSeparator()
            depth = coin.SoDepthBuffer()
            depth.test.setValue(False)
            above.addChild(depth)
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
                coords.point.setValues(0, len(points), [tuple(float(c) for c in p) for p in points])
                branch.addChild(coords)
                line = coin.SoLineSet()
                line.numVertices.setValue(len(points))
                branch.addChild(line)
                above.addChild(branch)
            node.addChild(above)
        if not drawn and not lines:
            return
        root = gui_doc.ActiveView.getSceneGraph()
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


def faces_anchor(members):  # pragma: no cover - requires a GUI session
    """(centre, size) of the faces in ``members``, model units; ((0, 0, 0), 10) when none resolve."""
    doc = FoamApp.ActiveDocument
    centres, sizes = [], []
    for member in members:
        name, sub = model.split_member(member)
        obj = doc.getObject(name) if (doc is not None and name) else None
        try:
            face = obj.Shape.getElement(sub)
        except Exception:  # noqa: BLE001
            continue
        box = face.BoundBox
        centres.append(((box.XMin + box.XMax) / 2.0, (box.YMin + box.YMax) / 2.0, (box.ZMin + box.ZMax) / 2.0))
        sizes.append(box.DiagonalLength)
    if not centres:
        return (0.0, 0.0, 0.0), 10.0
    centre = tuple(sum(c[i] for c in centres) / len(centres) for i in range(3))
    return centre, max(max(sizes), 1.0)


def dock_beside_regions(dock):  # pragma: no cover - requires a GUI session
    """Add ``dock`` to the main window, tabbed with the Named Regions panel when that is open (or, D-B033-5, with
    the Pairs or CFD Data panel: side by side at the bottom their minimum widths add up and widened the window to
    1776 px)."""
    QtCore, QtGui = _qt()
    window = FoamGui.getMainWindow()
    window.addDockWidget(QtCore.Qt.BottomDockWidgetArea, dock)
    partner = bottom_partner(window, dock)
    if partner is not None:
        window.tabifyDockWidget(partner, dock)
    dock.show()
    dock.raise_()


#: D-B033-5: the wide bottom panels that share one tabbed place rather than sit side by side.
BOTTOM_TABBED = (REGIONS_DOCK, "FoamCADPairs", "FoamCADCfdData")


def bottom_partner(window, dock):  # pragma: no cover - requires a GUI session
    """The first other open, docked bottom panel of ``BOTTOM_TABBED`` that ``dock`` tabs with, or None."""
    QtCore, QtGui = _qt()
    for name in BOTTOM_TABBED:
        other = window.findChild(QtGui.QDockWidget, name)
        if (other is not None and other is not dock and other.isVisible() and not other.isFloating()
                and window.dockWidgetArea(other) == QtCore.Qt.BottomDockWidgetArea):
            return other
    return None


def gate(button, fac, operation_id, needs_row=True, has_row=True):  # pragma: no cover - GUI
    """Enable ``button`` only when its operation is registered (and a row is selected); say why not."""
    reason = model.unavailable(fac, operation_id)
    if not reason and needs_row and not has_row:
        reason = "select a pair first"
    button.setEnabled(not reason)
    own = getattr(button, "_foamcad_tip", "")
    button.setToolTip(own if not reason else "%s\n%s" % (own, tr("Unavailable: {why}").format(why=tr(reason))))


# ======================================================================
# The panel
# ======================================================================


def _find_dock():  # pragma: no cover - requires a GUI session
    _QtCore, QtGui = _qt()
    window = FoamGui.getMainWindow()
    return None if window is None else window.findChild(QtGui.QDockWidget, DOCK_NAME)


def show_pairs_panel():  # pragma: no cover - requires a GUI session
    """Open (or focus) the pairs dock."""
    QtCore, QtGui = _qt()
    existing = _find_dock()
    if existing is not None:
        existing.show()
        existing.raise_()
        refresh(existing)
        return existing

    window = FoamGui.getMainWindow()
    dock = QtGui.QDockWidget(tr("FoamCAD Pairs"), window)
    dock.setObjectName(DOCK_NAME)
    body = QtGui.QWidget(dock)
    layout = QtGui.QVBoxLayout(body)
    layout.setContentsMargins(4, 4, 4, 4)
    layout.setSpacing(2)

    attention = QtGui.QLabel("", body)
    attention.setObjectName("FoamCADPairsAttention")
    attention.setWordWrap(True)
    layout.addWidget(attention)

    table = QtGui.QTableWidget(0, len(model.COLUMNS), body)
    table.setObjectName("FoamCADPairsTable")
    table.setHorizontalHeaderLabels([tr(c) for c in model.COLUMNS])
    table.setSelectionBehavior(QtGui.QAbstractItemView.SelectRows)
    table.setSelectionMode(QtGui.QAbstractItemView.SingleSelection)
    table.setEditTriggers(QtGui.QAbstractItemView.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setStretchLastSection(True)
    layout.addWidget(table, 1)

    status = QtGui.QLabel("", body)
    status.setObjectName("FoamCADPairsStatus")
    status.setWordWrap(True)
    layout.addWidget(status)

    buttons = QtGui.QHBoxLayout()
    dock._foamcad_buttons = {}

    def add(key, label, tip, slot):
        button = QtGui.QPushButton(tr(label), body)
        button.setObjectName("FoamCADPairs" + key)
        button._foamcad_tip = tr(tip)
        button.setToolTip(button._foamcad_tip)
        if slot is not None:
            button.clicked.connect(slot)
        buttons.addWidget(button)
        dock._foamcad_buttons[key] = button
        return button

    add("Refresh", "Refresh", "Read the pairs again", lambda: refresh(dock))
    kind_button = add("Kind", "Change Kind", "Set the selected pair's kind", None)
    kind_menu = QtGui.QMenu(kind_button)
    for kind in model.PAIR_KINDS:
        kind_menu.addAction(tr(kind), lambda k=kind: _row_op(dock, model.SET_KIND, kind=k))
    kind_button.setMenu(kind_menu)
    add("Check", "Re-check", "Run the match check on the selected pair and store the result",
        lambda: _row_op(dock, model.CHECK))
    add("CheckAll", "Check All", "Run the match check on every pair", lambda: _op(dock, model.CHECK))
    add("Swap", "Swap Sides", "Exchange side A and side B of the selected pair", lambda: _row_op(dock, model.SWAP))
    add("Delete", "Delete", "Delete the selected pair (one undo step)", lambda: _row_op(dock, model.DELETE))
    add("Find", "Find Pairs...", "Search the model for pairs FoamCAD can prove; accept the ones you want",
        lambda: show_find_pairs(dock))
    layout.addLayout(buttons)

    delete_key = QtGui.QShortcut(QtGui.QKeySequence(QtGui.QKeySequence.Delete), table)
    delete_key.setContext(QtCore.Qt.WidgetShortcut)
    delete_key.activated.connect(lambda: _row_op(dock, model.DELETE))

    dock.setWidget(body)
    dock._foamcad_table = table
    dock._foamcad_status = status
    dock._foamcad_attention = attention
    dock._foamcad_rows = []
    dock._foamcad_marks = SceneMarks()
    table.itemSelectionChanged.connect(lambda: _selected(dock))
    dock.visibilityChanged.connect(lambda shown: None if shown else dock._foamcad_marks.clear())
    dock.destroyed.connect(lambda *_: dock._foamcad_marks.clear())
    dock_beside_regions(dock)
    refresh(dock)
    try:
        from .panel import follow_document  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from panel import follow_document  # type: ignore[no-redef]  # noqa: PLC0415
    follow_document(DOCK_NAME, refresh)
    return dock


def refresh(dock):  # pragma: no cover - requires a GUI session
    QtCore, QtGui = _qt()
    fac = facade()
    keep = _current_sem_id(dock)
    rows = current_rows(fac)
    dock._foamcad_rows = rows
    table = dock._foamcad_table
    table.blockSignals(True)
    table.setRowCount(len(rows))
    reselect = -1
    for index, row in enumerate(rows):
        for column, text in enumerate(model.table_cells(row)):
            item = QtGui.QTableWidgetItem(text)
            if column == len(model.COLUMNS) - 1:
                colour = {"passed": (30, 140, 60), "failed": (210, 30, 30), "stale": (200, 120, 20)}.get(row["state"])
                if colour:
                    item.setForeground(QtGui.QBrush(QtGui.QColor(*colour)))
            item.setToolTip(text)
            table.setItem(index, column, item)
        if row["sem_id"] == keep:
            reselect = index
    table.blockSignals(False)
    table.resizeColumnsToContents()
    dock._foamcad_attention.setText(tr(model.attention_text(rows)))
    bad = model.attention_rows(rows)
    dock._foamcad_attention.setStyleSheet("color: rgb(210,30,30);" if bad else "")
    if reselect >= 0:
        table.selectRow(reselect)
    else:
        dock._foamcad_marks.clear()
        dock._foamcad_status.setText("")  # D-B035-3: no row chosen, no pair line
    _gate_buttons(dock, fac)


def _gate_buttons(dock, fac):  # pragma: no cover - requires a GUI session
    has_row = _current_row(dock) is not None
    b = dock._foamcad_buttons
    gate(b["Kind"], fac, model.SET_KIND, has_row=has_row)
    gate(b["Check"], fac, model.CHECK, has_row=has_row)
    gate(b["CheckAll"], fac, model.CHECK, needs_row=False)
    gate(b["Swap"], fac, model.SWAP, has_row=has_row)
    gate(b["Delete"], fac, model.DELETE, has_row=has_row)
    gate(b["Find"], fac, model.FIND, needs_row=False)


def _current_row(dock):  # pragma: no cover - requires a GUI session
    table = dock._foamcad_table
    selected = table.selectionModel().selectedRows() if table.selectionModel() else []
    if not selected:
        return None
    index = selected[0].row()
    rows = dock._foamcad_rows
    return rows[index] if 0 <= index < len(rows) else None


def _current_sem_id(dock):  # pragma: no cover - requires a GUI session
    row = _current_row(dock)
    return None if row is None else row["sem_id"]


def show_row(dock, row):  # pragma: no cover - requires a GUI session
    """Side A and side B in two colours, and the transform."""
    if row is None:
        dock._foamcad_marks.clear()
        dock._foamcad_status.setText("")
        return
    anchor, size = faces_anchor(row["faces_a"])
    dock._foamcad_marks.show(
        face_sets=[(row["faces_a"], model.SIDE_A_RGB), (row["faces_b"], model.SIDE_B_RGB)],
        lines=model.transform_lines(row["transform"], anchor, size))
    dock._foamcad_status.setText(tr("{name}: side A (blue) {a}; side B (orange) {b}; {check}").format(
        name=row["name"], a=row["side_a_text"], b=row["side_b_text"], check=row["state_text"]))


def _selected(dock):  # pragma: no cover - requires a GUI session
    show_row(dock, _current_row(dock))
    _gate_buttons(dock, facade())


def _op(dock, operation_id, **params):  # pragma: no cover - requires a GUI session
    reason = model.unavailable(facade(), operation_id)
    if reason:
        dock._foamcad_status.setText(tr(reason))
        return None
    return call(_commands().invoke, operation_id, lambda _result: refresh(dock), **params)


def _row_op(dock, operation_id, **params):  # pragma: no cover - requires a GUI session
    row = _current_row(dock)
    if row is None:
        dock._foamcad_status.setText(tr("Select a pair first."))
        return None
    return _op(dock, operation_id, pair=row["sem_id"], **params)


# ======================================================================
# F11: Find pairs... (dry run -> list -> accept as one undo step)
# ======================================================================


def show_find_pairs(dock=None):  # pragma: no cover - requires a GUI session
    """Search (``SEM.INTERFACE.FIND`` dry run) and list the proposals with check boxes; Accept creates them."""
    from foamcad.facade import ExecutionMode  # noqa: PLC0415

    QtCore, QtGui = _qt()
    reason = model.unavailable(facade(), model.FIND)
    if reason:
        user_error("[FoamCAD] %s\n" % tr(reason))
        return None
    bodies = sorted({obj.Name for obj in FoamGui.Selection.getSelection() if hasattr(obj, "Shape")})
    params = {"bodies": bodies} if bodies else {}

    dialog = QtGui.QDialog(FoamGui.getMainWindow())
    dialog.setObjectName(FIND_DIALOG_NAME)
    dialog.setWindowTitle(tr("Find Pairs"))
    layout = QtGui.QVBoxLayout(dialog)
    scope = QtGui.QLabel(tr("Searching the selected bodies: {bodies}").format(bodies=", ".join(bodies)) if bodies
                         else tr("Searching the whole document (select bodies first to search only those)."), dialog)
    scope.setWordWrap(True)
    layout.addWidget(scope)
    table = QtGui.QTableWidget(0, 4, dialog)
    table.setObjectName("FoamCADFindPairsTable")
    table.setHorizontalHeaderLabels([tr("Accept"), tr("Kind"), tr("Pair"), tr("Transform")])
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setStretchLastSection(True)
    layout.addWidget(table, 1)
    note = QtGui.QLabel(tr("Searching..."), dialog)
    note.setObjectName("FoamCADFindPairsNote")
    note.setWordWrap(True)
    layout.addWidget(note)
    box = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel, dialog)
    accept = box.button(QtGui.QDialogButtonBox.Ok)
    accept.setText(tr("Accept"))
    accept.setObjectName("FoamCADFindPairsAccept")
    accept.setEnabled(False)
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)
    state = {"proposals": [], "boxes": []}

    def checked():
        return [b.isChecked() for b in state["boxes"]]

    def sync():
        accept.setEnabled(any(checked()))

    def fill(result):
        if not _alive(dialog):
            return
        payload = model.find_payload(result, "proposals", "pairs", "proposed")
        proposals = model.proposals_of(payload)
        state["proposals"] = proposals
        table.setRowCount(len(proposals))
        state["boxes"] = []
        names = {r["sem_id"]: r.get("display_name") for r in (facade().named_regions() if facade() else [])}
        for index, proposal in enumerate(proposals):
            tick = QtGui.QCheckBox(table)  # unticked: pairing is the person's decision (F11)
            tick.toggled.connect(lambda _on: sync())
            table.setCellWidget(index, 0, tick)
            # The kind the search proved; read-only here (SEM.INTERFACE.FIND takes no kind), changed afterwards
            # with the Pairs panel's Kind menu. Drawn translated, carried by its data (the kind itself).
            word = str(proposal.get("kind") or "?")
            kind = QtGui.QTableWidgetItem(tr(word))
            kind.setData(QtCore.Qt.UserRole, word)
            kind.setFlags(kind.flags() & ~QtCore.Qt.ItemIsEditable)
            table.setItem(index, 1, kind)
            table.setItem(index, 2, QtGui.QTableWidgetItem(model.proposal_text(proposal, names)))
            table.setItem(index, 3, QtGui.QTableWidgetItem(model.transform_text(proposal.get("transform"))))
            state["boxes"].append(tick)
        table.resizeColumnsToContents()
        refused = [model.refusal_text(r) for r in model.refusals_of(payload)]
        if payload is None:
            note.setText(tr("The search returned nothing: {message}").format(message=model.result_message(result)))
        else:
            note.setText(tr("{n} pair(s) proposed, each proved by its match check. Tick the ones to create; "
                            "Accept creates them as one undo step. Change a kind afterwards in the Pairs panel.").format(n=len(proposals))
                         + ("\n" + "\n".join(refused) if refused else ""))

    from .doc_scoped import belong  # noqa: PLC0415

    left = belong(dialog, dialog.reject)  # F-12-16

    def do_accept():
        if left():
            return
        sent = dict(params, dry_run=False, **model.accept_params(state["proposals"], checked()))
        accept.setEnabled(False)

        def done(_result):
            if dock is not None:
                refresh(dock)
            if _alive(dialog):
                dialog.accept()

        call(_commands().invoke, model.FIND, done, **sent)

    accept.clicked.connect(do_accept)
    dialog.resize(720, 360)
    dialog.show()
    call(_commands().invoke, model.FIND, fill, mode=ExecutionMode.DRY_RUN, dry_run=True, **params)
    return dialog


def _alive(widget) -> bool:  # pragma: no cover - GUI
    try:
        widget.objectName()
        return True
    except RuntimeError:
        return False
