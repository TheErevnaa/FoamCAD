# SPDX-License-Identifier: LGPL-2.1-or-later
"""Check References: the review panel for stable identities (G1 wave 2, CR-03 / Q14, BUG-651).

`options_host.show_options` owns the dock, Done (Enter) and Cancel (Esc); this adds the list as a `header`
widget: every member of every named region with its status (SAME / MOVED / SPLIT / MERGED / RESHAPED /
AMBIGUOUS / LOST), the resolver's confidence, a candidate picker, and a decision (accept / reject / keep
dangling). Selecting a row marks where the reference used to be (red box) and the candidate faces
(green outlines) in the 3D view.

The panel decides nothing. The mapping preview is the `reference_identity` artifact of the read-only facade op
`SEMANTIC.REFERENCES.CHECK`, asked as a dry run (no revision, no undo entry). Enter sends the decisions to
`SEMANTIC.REFERENCES.REPAIR`: one command, one undo step. A row left undecided is left exactly as it was.

The helpers above `IdentityPanel` are pure (no Qt, no FoamCAD) so the unit tests run under plain CPython.
"""

from __future__ import annotations

from dataclasses import dataclass, field
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

OP_CHECK = "SEMANTIC.REFERENCES.CHECK"
OP_REPAIR = "SEMANTIC.REFERENCES.REPAIR"

UNDECIDED = "undecided"
ACCEPT, REJECT, KEEP = "accept", "reject", "keep_dangling"
DECISION_LABEL = {UNDECIDED: "Undecided", ACCEPT: "Accept", REJECT: "Reject", KEEP: "Keep dangling"}
SAFE = ("same", "moved")

#: Colour per status (r, g, b) 0..255 for the status text.
STATUS_RGB = {
    "same": (30, 140, 60), "moved": (30, 140, 60), "split": (200, 120, 20), "merged": (200, 120, 20),
    "reshaped": (200, 120, 20), "ambiguous": (210, 30, 30), "lost": (210, 30, 30),
}
OLD_RGB = (0.95, 0.10, 0.10)
CANDIDATE_RGB = (0.10, 0.70, 0.20)
CHOSEN_RGB = (0.15, 0.40, 0.95)


@dataclass
class Row:
    """One region member in the review list."""

    region: str
    region_name: str
    key: str
    status: str
    confidence: float
    candidates: list = field(default_factory=list)
    old: dict = field(default_factory=dict)
    reasons: list = field(default_factory=list)
    safe: bool = False
    decision: str = UNDECIDED
    pick: int = 0  # index into `choices()`

    def choices(self) -> list:
        """[(label, [candidate keys])]: what the picker offers for this row."""
        keys = [c["key"] for c in self.candidates]
        if not keys:
            return []
        out = []
        if self.status == "split" and len(keys) > 1:
            out.append((tr("all %d fragments") % len(keys), list(keys)))
        for c in self.candidates:
            out.append((tr("%s  (%.0f%%, %.4g mm2)") % (c["key"].rpartition("#")[2], 100.0 * c["score"], c["area"]),
                        [c["key"]]))
        return out

    def picked(self) -> list:
        options = self.choices()
        return list(options[min(self.pick, len(options) - 1)][1]) if options else []

    def decisions(self) -> tuple:
        """The decisions the user may take for this row."""
        if self.safe:
            return ()
        if self.status == "lost" or not self.candidates:
            return (UNDECIDED, REJECT, KEEP)
        return (UNDECIDED, ACCEPT, REJECT, KEEP)


def flatten(payload) -> list:
    """The preview's regions as one list of rows, in region order."""
    rows = []
    for region in (payload or {}).get("regions", ()):
        for member in region.get("members", ()):
            rows.append(Row(
                region=region["sem_id"], region_name=region.get("display_name", region["sem_id"]), key=member["key"],
                status=member["status"], confidence=float(member.get("confidence", 0.0)),
                candidates=list(member.get("candidates", ())), old=dict(member.get("old") or {}),
                reasons=list(member.get("reasons", ())), safe=bool(member.get("safe_to_apply"))))
    return rows


def default_pick(row: Row) -> int:
    """SPLIT starts on 'all fragments'; an ambiguous row starts on its best-scored candidate."""
    options = row.choices()
    if not options:
        return 0
    if row.status == "split" and len(row.candidates) > 1:
        return 0
    scores = [c["score"] for c in row.candidates]
    return scores.index(max(scores))


def refresh_needed(row: Row) -> bool:
    """A safe row whose face key changed (renumbered or moved) and is refreshed by the repair."""
    if not row.safe:
        return False
    return row.status == "moved" or (bool(row.candidates) and row.candidates[0]["key"] != row.key)


def problems(rows) -> list:
    """Reasons the current decisions cannot be applied (empty when they can)."""
    out = []
    for row in rows:
        if row.safe or row.decision == UNDECIDED:
            continue
        if row.decision not in row.decisions():
            out.append(tr("%s is %s: %s is not available") % (
                row.key, row.status, tr(DECISION_LABEL[row.decision]).lower()))
        elif row.decision == ACCEPT and not row.picked():
            out.append(tr("%s: choose the candidate to accept") % row.key)
    return out


def dispositions(rows) -> dict:
    """The `dispositions` parameter of SEMANTIC.REFERENCES.REPAIR for the rows the user decided."""
    out: dict = {}
    for row in rows:
        if row.safe or row.decision == UNDECIDED:
            continue
        entry = {"decision": row.decision}
        if row.decision == ACCEPT:
            entry["candidates"] = row.picked()
        out.setdefault(row.region, {"members": {}})["members"][row.key] = entry
    return out


def has_work(rows, auto_safe: bool) -> bool:
    """True when Enter would change something (a decision, or a safe refresh)."""
    if any((not r.safe) and r.decision != UNDECIDED for r in rows):
        return True
    return bool(auto_safe) and any(refresh_needed(r) for r in rows)


def summary_text(rows) -> str:
    if not rows:
        return tr("No named region holds a face reference to check.")
    counts: dict = {}
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1
    parts = ", ".join("%d %s" % (n, s.upper()) for s, n in sorted(counts.items()))
    stale = [r for r in rows if not r.safe]
    undecided = [r for r in stale if r.decision == UNDECIDED]
    tail = (tr("All references are intact.") if not stale else
            tr("%d need a decision (%d undecided); undecided rows stay exactly as they are.") % (
                len(stale), len(undecided)))
    return tr("%d reference(s): %s. %s") % (len(rows), parts, tail)


def detail_text(row: Row) -> str:
    lines = [tr("%s -> %s (%.0f%% confident)") % (row.key, row.status.upper(), 100.0 * row.confidence)]
    lines += list(row.reasons)
    old = row.old
    if old.get("area") is not None:
        lines.append(tr("was %.6g mm2 at (%s)") % (old["area"], ", ".join("%.4g" % c for c in old.get("centroid", ()))))
    for c in row.candidates:
        lines.append(tr("candidate %s: %.0f%%, %.6g mm2, %s") % (
            c["key"].rpartition("#")[2], 100.0 * c["score"], c["area"], c["reason"]))
    return "\n".join(lines)


def box_lines(bbox, rgb=OLD_RGB, width=3.0) -> list:
    """The 12 edges of (xmin, ymin, zmin, xmax, ymax, zmax) as overlay polylines."""
    x0, y0, z0, x1, y1, z1 = bbox
    c = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    pairs = [(a, b) for a in range(8) for b in range(a + 1, 8) if sum(c[a][i] != c[b][i] for i in range(3)) == 1]
    return [([c[a], c[b]], rgb, width) for a, b in pairs]


def cross_lines(centre, size, rgb=OLD_RGB, width=5.0) -> list:
    """Three axis-aligned strokes through `centre`, for a face with no recorded box."""
    lines = []
    for axis in range(3):
        a, b = list(centre), list(centre)
        a[axis] -= size
        b[axis] += size
        lines.append(([tuple(a), tuple(b)], rgb, width))
    return lines


def old_location_lines(row: Row) -> list:
    old = row.old
    if old.get("bbox"):
        return box_lines(old["bbox"])
    if old.get("centroid"):
        area = float(old.get("area") or 1.0)
        return cross_lines(old["centroid"], max(area ** 0.5 / 2.0, 1.0))
    return []


def zoom_target(row: Row):
    """(point, radius) to look at for a row, or None."""
    old = row.old
    if old.get("bbox"):
        b = old["bbox"]
        centre = [(b[i] + b[i + 3]) / 2.0 for i in range(3)]
        return centre, max(max(b[i + 3] - b[i] for i in range(3)) / 2.0, 1.0)
    if old.get("centroid"):
        return old["centroid"], max(float(old.get("area") or 1.0) ** 0.5 / 2.0, 1.0)
    for c in row.candidates:
        if c.get("centroid"):
            return c["centroid"], max(float(c.get("area") or 1.0) ** 0.5 / 2.0, 1.0)
    return None


# ------------------------------------------------------------------ the panel (GUI)


def _qt():
    from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415

    return QtCore, QtGui, QtWidgets


def face_polylines(key: str, rgb, width) -> list:  # pragma: no cover - GUI
    """Outline of the face a key names, as overlay polylines ([] if it cannot be read)."""
    import FoamApp  # noqa: PLC0415

    doc_name, _, rest = key.partition("#")
    obj_name, _, sub = rest.rpartition(".")
    try:
        document = FoamApp.getDocument(doc_name)
    except Exception:  # noqa: BLE001
        document = FoamApp.ActiveDocument
    try:
        face = document.getObject(obj_name).Shape.getElement(sub)
        out = []
        for edge in face.Edges:
            out.append(([(p.x, p.y, p.z) for p in edge.discretize(Number=16)], rgb, width))
        return out
    except Exception:  # noqa: BLE001 - a face that no longer exists has no outline
        return []


class IdentityPanel:
    """State and widgets of the review list; `header(body)` is show_options' hook."""

    def __init__(self, invoke, *, auto_safe):
        self._invoke = invoke
        self._auto_safe = auto_safe  # callable -> bool
        self.rows: list = []
        self.dock = None
        from .volume_extract_panel import Overlay  # noqa: PLC0415

        self.overlay = Overlay()

    def header(self, body):
        QtCore, QtGui, QtWidgets = _qt()
        box = QtWidgets.QGroupBox(tr("References"), body)
        box.setObjectName("FoamCADIdentityReview")
        layout = QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(2)
        row = QtWidgets.QHBoxLayout()
        self.recheck_button = QtWidgets.QPushButton(tr("Recheck"), box)
        self.recheck_button.setObjectName("FoamCADIdentityRecheck")
        self.recheck_button.setToolTip(tr("Compare every named-region face reference with the faces the model "
                                          "has now. "
                                       "Read-only: nothing is changed and no undo step is added."))
        self.recheck_button.clicked.connect(self.run)
        row.addWidget(self.recheck_button)
        self.zoom_button = QtWidgets.QPushButton(tr("Zoom to old location"), box)
        self.zoom_button.setObjectName("FoamCADIdentityZoom")
        self.zoom_button.clicked.connect(self.zoom)
        row.addWidget(self.zoom_button)
        layout.addLayout(row)
        self.tree = QtWidgets.QTreeWidget(box)
        self.tree.setObjectName("FoamCADIdentityList")
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setHeaderLabels([tr("Region"), tr("Reference"), tr("Status"), tr("Conf."), tr("Candidate"),
                                   tr("Decision")])
        self.tree.setMinimumHeight(130)
        self.tree.currentItemChanged.connect(lambda cur, _prev: self._select(cur))
        self.tree.itemDoubleClicked.connect(lambda _item, _col: self.zoom())
        layout.addWidget(self.tree)
        self.detail = QtWidgets.QLabel("", box)
        self.detail.setObjectName("FoamCADIdentityDetail")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.summary = QtWidgets.QLabel("", box)
        self.summary.setObjectName("FoamCADIdentitySummary")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self._keys_filter = self._keys(self.tree)
        self.tree.installEventFilter(self._keys_filter)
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

    def bind(self, dock):
        QtCore, _g, _w = _qt()
        from .options_host import _event_filter  # noqa: PLC0415

        self.dock = dock

        def lifetime(_watched, event):
            if event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide, QtCore.QEvent.DeferredDelete):
                self.overlay.clear()
            return False

        dock._foamcad_identity_lifetime = _event_filter(lifetime, dock)
        dock.installEventFilter(dock._foamcad_identity_lifetime)
        dock.destroyed.connect(lambda *_: self.overlay.clear())
        dock._foamcad_identity_panel = self

    def _say(self, text):
        if self.dock is not None:
            self.dock._foamcad_status.setText(text)

    # ---- data

    def run(self):
        """Ask for the mapping preview (a read: no revision, no undo step) and fill the list.

        BUG-2628: executed, so it runs in a worker; as a dry run it ran inline and read all 2172 pavilion face
        signatures on the GUI thread (3.4-3.9 s). `dispatch.READ_ONLY_OPERATIONS` keeps it from adding a revision.
        """
        from .family_async import call  # noqa: PLC0415
        from .statusbar import user_error  # noqa: PLC0415

        arrived = [False]

        def done(result):
            arrived[0] = True
            payload = None
            for item in getattr(result, "artifacts", ()) or ():
                if item.kind == "reference_identity":
                    payload = item.payload
            if payload is None:
                self._say(tr("The check returned nothing: %s") % (
                    kernel_words(getattr(result, "message", "")) or tr("no result")))
                return
            self.show(payload)

        try:
            return call(self._invoke, OP_CHECK, done)
        except Exception as exc:  # noqa: BLE001
            if arrived[0]:
                raise  # a failure in showing the result is not a refusal of the check
            self._say(tr("refused: %s") % kernel_words(exc))
            user_error(tr("[FoamCAD] Check References: %s\n") % kernel_words(exc))
            return None

    def show(self, payload):
        self.rows = flatten(payload)
        for row in self.rows:
            row.pick = default_pick(row)
        self._fill()
        self._say(tr("%d reference(s) compared; nothing was changed.") % len(self.rows))

    def _fill(self):
        QtCore, QtGui, QtWidgets = _qt()
        self.tree.blockSignals(True)
        self.tree.clear()
        for index, row in enumerate(self.rows):
            item = QtWidgets.QTreeWidgetItem([row.region_name, row.key.rpartition("#")[2], row.status.upper(),
                                              "%.0f%%" % (100.0 * row.confidence), "", ""])
            item.setData(0, QtCore.Qt.UserRole, index)
            item.setForeground(2, QtGui.QBrush(QtGui.QColor(*STATUS_RGB.get(row.status, (0, 0, 0)))))
            item.setToolTip(2, "; ".join(row.reasons))
            self.tree.addTopLevelItem(item)
            if row.safe:
                item.setText(4, "refreshed automatically" if refresh_needed(row) else "unchanged")
                continue
            picker = QtWidgets.QComboBox(self.tree)
            picker.setObjectName("FoamCADIdentityCandidate%d" % index)
            for label, _keys in row.choices():
                picker.addItem(label)
            picker.setCurrentIndex(min(row.pick, max(picker.count() - 1, 0)))
            picker.setEnabled(picker.count() > 0)
            picker.currentIndexChanged.connect(lambda i, r=row: self._picked(r, i))
            self.tree.setItemWidget(item, 4, picker)
            chooser = QtWidgets.QComboBox(self.tree)
            chooser.setObjectName("FoamCADIdentityDecision%d" % index)
            for decision in row.decisions():
                chooser.addItem(tr(DECISION_LABEL[decision]), decision)
            chooser.currentIndexChanged.connect(lambda i, r=row, c=chooser: self._decided(r, c.itemData(i)))
            self.tree.setItemWidget(item, 5, chooser)
        for column in range(6):
            self.tree.resizeColumnToContents(column)
        self.tree.blockSignals(False)
        self.summary.setText(summary_text(self.rows))
        if self.rows:
            first = next((i for i, r in enumerate(self.rows) if not r.safe), 0)
            self.tree.setCurrentItem(self.tree.topLevelItem(first))
        else:
            self.detail.setText("")
            self.overlay.show([])

    def _decided(self, row, decision):
        row.decision = decision or UNDECIDED
        self.summary.setText(summary_text(self.rows))
        self._mark(row)

    def _picked(self, row, index):
        row.pick = max(index, 0)
        self._mark(row)

    # ---- 3D feedback

    def current_row(self):
        item = self.tree.currentItem()
        if item is None:
            return None
        return self.rows[item.data(0, _qt()[0].Qt.UserRole)]

    def _select(self, item):
        row = None if item is None else self.rows[item.data(0, _qt()[0].Qt.UserRole)]
        if row is None:
            self.overlay.show([])
            self.detail.setText("")
            return
        self.detail.setText(detail_text(row))
        self._mark(row)

    def _mark(self, row):
        """Old location in red, every candidate outlined in green, the chosen one(s) in blue."""
        lines = list(old_location_lines(row))
        chosen = set(row.picked()) if not row.safe else set()
        for c in row.candidates:
            if c["key"] in chosen:
                lines += face_polylines(c["key"], CHOSEN_RGB, 6.0)
            else:
                lines += face_polylines(c["key"], CANDIDATE_RGB, 3.0)
        self.overlay.show(lines)

    def zoom(self):
        from .volume_extract_panel import zoom_to  # noqa: PLC0415

        row = self.current_row()
        target = None if row is None else zoom_target(row)
        if target is None:
            self._say(tr("Select a reference to zoom to."))
            return
        zoom_to(target[0], target[1])
