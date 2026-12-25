# SPDX-License-Identifier: LGPL-2.1-or-later
"""The review half of the Interface Report panel (G1 wave 2, CF-6 / CR-12; Q11).

`options_host.show_options` owns the tolerance / gap fields, Done and Cancel;
this adds the result as a `header` widget: every body pair with its class
(overlapping, conformal, non-conformal, edge contact, gapped, separate), the
paired and unpaired contact faces of the selected pair, and a mark in the 3D
view where the pair overlaps or is gapped.

The panel decides nothing. It reads the `interface_report` artifact of the
read-only facade op `CFD.INTERFACE_REPORT` (dry run) and describes it with
`foamcad.cfd.interface_report`; no body is imprinted, merged or named from here.
"""

from __future__ import annotations

try:  # the shared "then=" helper (PLAN-019 P3)
    from .family_async import call
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from family_async import call  # type: ignore[no-redef]

from foamcad.cfd import interface_report as ir

try:
    from .statusbar import user_error
    from .volume_extract_panel import Overlay, artifact_payload, zoom_to
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error  # type: ignore[no-redef]
    from volume_extract_panel import Overlay, artifact_payload, zoom_to  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
try:  # F12 (FoamMesh hand-off): pairs from the report rows
    from . import foammesh_model as fm
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import foammesh_model as fm  # type: ignore[no-redef]

#: Colour per kind (r, g, b) 0..255 for the list text.
KIND_RGB = {
    "overlapping": (210, 30, 30),
    "non_conformal": (200, 120, 20),
    "gapped": (200, 120, 20),
    "unmeasured": (210, 30, 30),
    "conformal": (30, 140, 60),
    "edge_contact": (110, 110, 110),
    "separate": (110, 110, 110),
}
MARK_RGB = (0.95, 0.10, 0.10)


def _qt():
    from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415

    return QtCore, QtGui, QtWidgets


def detail_text(row: dict) -> str:
    """The selected pair, as the panel's detail block."""
    lines = [ir.describe_pair(row), row.get("action", "")]
    for p in row.get("paired") or ():
        lines.append(tr("paired %s.%s = %s.%s  %.6g mm2") % (row["a"], p["a"], row["b"], p["b"], p["area_mm2"]))
    for u in row.get("unpaired") or ():
        body = row[u["side"]]
        lines.append(tr("unpaired %s.%s  %.6g mm2, %.0f%% covered") % (
            body, u["face"], u["area_mm2"], 100.0 * u["covered_fraction"]))
    if row.get("nearest_faces"):
        lines.append(tr("nearest faces: {faces}").format(faces=", ".join(row["nearest_faces"])))
    return "\n".join(line for line in lines if line)


class InterfacePanel:
    """State and widgets of the report header; `header(body)` is show_options' hook."""

    def __init__(self, bodies, invoke, *, params):
        self.bodies = list(bodies)
        self._invoke = invoke
        self._params = params  # callable -> {tolerance, max_gap}
        self.rows = []
        self.overlay = Overlay()
        self.dock = None

    def header(self, body):
        QtCore, QtGui, QtWidgets = _qt()
        box = QtWidgets.QGroupBox(tr("Body pairs"), body)
        box.setObjectName("FoamCADInterfaceReview")
        layout = QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(2)
        row = QtWidgets.QHBoxLayout()
        self.run_button = QtWidgets.QPushButton(tr("Report"), box)
        self.run_button.setObjectName("FoamCADInterfaceRun")
        self.run_button.setToolTip(tr("Classify how every pair of the selected bodies meets. "
                                   "Read-only: nothing is imprinted, merged or named."))
        self.run_button.clicked.connect(self.run)
        row.addWidget(self.run_button)
        self.zoom_button = QtWidgets.QPushButton(tr("Zoom to pair"), box)
        self.zoom_button.setObjectName("FoamCADInterfaceZoom")
        self.zoom_button.clicked.connect(self.zoom)
        row.addWidget(self.zoom_button)
        layout.addLayout(row)
        # F12: a conformal / non-conformal row becomes an interface pair (SEM.INTERFACE.FROM_REPORT).
        make = QtWidgets.QHBoxLayout()
        self.create_button = QtWidgets.QPushButton(tr("Create Pair"), box)
        self.create_button.setObjectName("FoamCADInterfaceCreatePair")
        self.create_button._foamcad_tip = tr("Make an interface pair from the selected conformal or "
                                             "non-conformal row")
        self.create_button.clicked.connect(lambda: self.create_pairs(self.pairs.currentRow()))
        make.addWidget(self.create_button)
        self.create_all_button = QtWidgets.QPushButton(tr("Create All Pairs"), box)
        self.create_all_button.setObjectName("FoamCADInterfaceCreateAll")
        self.create_all_button._foamcad_tip = tr("Make an interface pair from every conformal or "
                                                 "non-conformal row")
        self.create_all_button.clicked.connect(lambda: self.create_pairs(None))
        make.addWidget(self.create_all_button)
        layout.addLayout(make)
        self.pairs = QtWidgets.QListWidget(box)
        self.pairs.setObjectName("FoamCADInterfacePairs")
        self.pairs.setMinimumHeight(90)
        self.pairs.currentItemChanged.connect(lambda cur, _prev: self._select(cur))
        self.pairs.itemDoubleClicked.connect(lambda _item: self.zoom())
        layout.addWidget(self.pairs)
        self.detail = QtWidgets.QLabel("", box)
        self.detail.setObjectName("FoamCADInterfaceDetail")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.summary = QtWidgets.QLabel("", box)
        self.summary.setObjectName("FoamCADInterfaceSummary")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.pairs.installEventFilter(self._keys(self.pairs))
        self._gate_create()
        return box

    def _gate_create(self):
        """F12: enable Create Pair / Create All Pairs only when FROM_REPORT is registered and a row qualifies."""
        if not hasattr(self, "create_button"):
            return
        try:
            from .panel_pairs import facade  # noqa: PLC0415
        except ImportError:  # pragma: no cover
            from panel_pairs import facade  # type: ignore[no-redef]  # noqa: PLC0415
        try:
            missing = fm.unavailable(facade(), fm.FROM_REPORT)
        except Exception:  # noqa: BLE001 - no session: nothing to pair
            missing = "open a document first"
        index = self.pairs.currentRow()
        row = self.rows[index] if 0 <= index < len(self.rows) else None
        one = missing or ("select a row first" if row is None else fm.pairable_reason(row))
        every = missing or ("" if fm.report_rows_for(self.rows) else "no conformal or non-conformal row")
        for button, why in ((self.create_button, one), (self.create_all_button, every)):
            button.setEnabled(not why)
            tip = button._foamcad_tip
            button.setToolTip(tip if not why else "%s\n%s" % (tip, tr("Unavailable: {why}").format(why=tr(why))))

    def create_pairs(self, index=None):
        """F12: preview the pairs FROM_REPORT would make for one row (or all), confirm, make them (one undo step)."""
        from foamcad.facade import ExecutionMode  # noqa: PLC0415

        rows = fm.report_rows_for(self.rows, index)
        if not rows:
            row = self.rows[index] if index is not None and 0 <= index < len(self.rows) else None
            self._say(tr(fm.pairable_reason(row)) if row else tr("No conformal or non-conformal row to pair."))
            return None

        def made(result, count=0):
            # D-B030-2: the re-run report keeps this line; it used to replace it with "nothing was changed"
            self.run(note=tr("{n} interface pair(s) made ({message}); one undo step.").format(
                n=count, message=fm.result_message(result)))
            try:
                from .panel_pairs import _find_dock, refresh  # noqa: PLC0415
            except ImportError:  # pragma: no cover
                from panel_pairs import _find_dock, refresh  # type: ignore[no-redef]  # noqa: PLC0415
            dock = _find_dock()
            if dock is not None:
                refresh(dock)

        def previewed(result):
            payload = fm.find_payload(result, "proposals", "pairs", "proposed", "refused", "skipped")
            proposals, refusals = fm.proposals_of(payload), fm.refusals_of(payload)
            if not proposals:
                self._say(tr("No pair can be made: {why}").format(
                    why="; ".join(fm.refusal_text(r) for r in refusals) or fm.result_message(result)))
                return
            accept = fm.passing_ids(proposals)  # without ``accept`` the operation creates nothing
            lines = [fm.proposal_text(p) for p in proposals]
            lines += [tr("not made: {why}").format(why=fm.refusal_text(r)) for r in refusals]
            if not accept:
                self._say(tr("No pair can be made: no proposal passed its match check.") + "\n" + "\n".join(lines))
                return
            if not confirm_pairs(tr("Create {n} interface pair(s)?").format(n=len(accept)), "\n".join(lines)):
                self._say(tr("Cancelled; nothing was changed."))
                return
            call(self._invoke, fm.FROM_REPORT, lambda result: made(result, len(accept)), rows=rows, dry_run=False,
                 accept=accept)

        try:
            call(self._invoke, fm.FROM_REPORT, previewed, mode=ExecutionMode.DRY_RUN, rows=rows, dry_run=True)
        except Exception as exc:  # noqa: BLE001
            self._say(tr("refused: {exc}").format(exc=kernel_words(exc)))
        return None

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

        dock._foamcad_interface_lifetime = _event_filter(lifetime, dock)
        dock.installEventFilter(dock._foamcad_interface_lifetime)
        dock.destroyed.connect(lambda *_: self.overlay.clear())
        dock._foamcad_interface_panel = self

    def _say(self, text):
        if self.dock is not None:
            self.dock._foamcad_status.setText(text)

    def run(self, note=""):
        from foamcad.facade import ExecutionMode  # noqa: PLC0415

        outcome = []

        def done(result):
            outcome.append(result)
            payload = artifact_payload(result, "interface_report")
            if payload is None:
                self._say(tr("The report returned nothing: {message}").format(
                              message=str(getattr(result, "message", "") or tr("no result"))))
                return
            self.show(payload, note)

        try:
            call(self._invoke, "CFD.INTERFACE_REPORT", done, mode=ExecutionMode.DRY_RUN,
                         bodies=self.bodies, **self._params())
        except Exception as exc:  # noqa: BLE001
            self._say(tr("refused: {exc}").format(exc=kernel_words(exc)))
            user_error(tr("[FoamCAD] Interface Report: {exc}\n").format(exc=kernel_words(exc)))
            return None
        # The report is routed: the panel fills when it arrives. The result is returned only when it ran inline.
        return outcome[0] if outcome else None

    def show(self, payload, note=""):
        QtCore, QtGui, _w = _qt()
        self.rows = list(payload["pairs"])
        self.pairs.clear()
        for row in self.rows:
            item = _item(ir.describe_pair(row))
            rgb = KIND_RGB.get(row["kind"], (0, 0, 0))
            item.setForeground(QtGui.QBrush(QtGui.QColor(*rgb)))
            self.pairs.addItem(item)
        s = payload["summary"]
        counts = ", ".join("%d %s" % (n, k.replace("_", "-")) for k, n in s["counts"].items() if n)
        self.summary.setText(tr("%d pair(s): %s. %d unpaired contact face(s). %s") % (
            len(self.rows), counts or tr("none"), s["unpaired_faces"],
            tr("No overlaps or gaps.") if s["clean"] else tr("Review the highlighted pairs before sharing topology.")))
        if self.rows:
            self.pairs.setCurrentRow(0)
        self._gate_create()
        self._say(note or tr("%d pair(s) classified; the report changed nothing.") % len(self.rows))

    def _select(self, item):
        self._gate_create()
        if item is None:
            self.overlay.show([])
            return
        row = self.rows[self.pairs.row(item)]
        self.detail.setText(detail_text(row))
        loc = row.get("location")
        if loc:
            d = 2.0
            lines = []
            for axis in range(3):
                a, b = list(loc), list(loc)
                a[axis] -= d
                b[axis] += d
                lines.append(([a, b], MARK_RGB, 5.0))
            self.overlay.show(lines)
        else:
            self.overlay.show([])

    def zoom(self):
        item = self.pairs.currentItem()
        row = None if item is None else self.rows[self.pairs.row(item)]
        if not row or not row.get("location"):
            self._say(tr("Select an overlapping or gapped pair to zoom to."))
            return
        zoom_to(row["location"], 5.0)


def confirm_pairs(text, detail):  # pragma: no cover - GUI; the live check replaces it
    """Ask once before FROM_REPORT changes the model; True to go ahead."""
    _QtCore, _QtGui, QtWidgets = _qt()
    box = QtWidgets.QMessageBox()
    box.setWindowTitle(tr("Create Pairs"))
    box.setIcon(QtWidgets.QMessageBox.Question)
    box.setText(text)
    box.setInformativeText(detail if len(detail) < 600 else detail[:600] + " ...")
    box.setDetailedText(detail)
    box.setStandardButtons(QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel)
    box.setDefaultButton(QtWidgets.QMessageBox.Ok)
    import FoamApp  # noqa: PLC0415

    from .options_host import document_left  # noqa: PLC0415

    before = FoamApp.ActiveDocument  # BUG-5047
    return box.exec_() == QtWidgets.QMessageBox.Ok and not document_left(before)


def _item(text):
    _qt()
    from PySide import QtWidgets  # noqa: PLC0415

    return QtWidgets.QListWidgetItem(text)
