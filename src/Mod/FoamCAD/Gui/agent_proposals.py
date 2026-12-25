# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Agent Proposals dock (MCP plan P7, owner decision D4).

An agent may not run a human_review_required operation (DIRECT.SECTION_EDIT,
SEM.AUTO_GROUP); it proposes one with the `proposal_submit` MCP tool. The
proposal lands here. Confirm runs it once, as the user, through the session
(`LiveAgentSession.confirm_proposal`); Reject declines it. The panel renders
and forwards, it never decides: the queue in `foamcad.agent.proposals` refuses
a second run and a proposal whose model moved.

Stock Qt widgets only. Qt is imported lazily so the module imports headless.
"""
from __future__ import annotations

from typing import Any
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

_COLUMNS = ("Proposal", "Operation", "Document", "Why (agent)", "Status")
OBJECT_NAME = "FoamCADAgentProposals"

#: proposal_id -> (LiveAgentSession, Proposal)
_PROPOSALS: dict[str, tuple[Any, Any]] = {}


def _qt():
    from PySide import QtCore, QtGui  # noqa: PLC0415 - FoamCAD's Qt shim

    return QtCore, QtGui


def notify(session: Any, proposal: Any) -> None:  # pragma: no cover - GUI host
    """A proposal was submitted or decided: list it and show the dock."""
    _PROPOSALS[proposal.proposal_id] = (session, proposal)
    dock = show()
    if dock is not None:
        _refresh(dock)


def confirm(proposal_id: str) -> dict[str, Any]:  # pragma: no cover - GUI host
    session, _ = _PROPOSALS[proposal_id]
    result = session.confirm_proposal(proposal_id)
    _refresh_if_open()
    return result


def reject(proposal_id: str, reason: str = "") -> dict[str, Any]:  # pragma: no cover - GUI host
    session, _ = _PROPOSALS[proposal_id]
    result = session.service.reject_proposal(proposal_id, decided_by="gui", reason=reason)
    _refresh_if_open()
    return result


def _find_dock():  # pragma: no cover - GUI host
    import FoamGui  # noqa: PLC0415

    _, QtGui = _qt()
    window = FoamGui.getMainWindow()
    return None if window is None else window.findChild(QtGui.QDockWidget, OBJECT_NAME)


def _refresh_if_open() -> None:  # pragma: no cover - GUI host
    dock = _find_dock()
    if dock is not None:
        _refresh(dock)


def show():  # pragma: no cover - GUI host
    """Open (or raise) the dock."""
    import FoamGui  # noqa: PLC0415

    QtCore, QtGui = _qt()
    dock = _find_dock()
    if dock is not None:
        dock.show()
        dock.raise_()
        return dock
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    dock = QtGui.QDockWidget(tr("FoamCAD Agent Proposals"), window)
    dock.setObjectName(OBJECT_NAME)
    body = QtGui.QWidget(dock)
    layout = QtGui.QVBoxLayout(body)
    intro = QtGui.QLabel(tr("An agent proposed these operations. They need your review: nothing runs until you "
                         "press Confirm, and each runs at most once."), body)
    intro.setWordWrap(True)
    layout.addWidget(intro)
    table = QtGui.QTableWidget(0, len(_COLUMNS), body)
    table.setObjectName("FoamCADAgentProposalsTable")
    table.setHorizontalHeaderLabels([tr(c) for c in _COLUMNS])
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QtGui.QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QtGui.QAbstractItemView.SelectRows)
    table.setSelectionMode(QtGui.QAbstractItemView.SingleSelection)
    layout.addWidget(table)
    detail = QtGui.QLabel("", body)
    detail.setObjectName("FoamCADAgentProposalsDetail")
    detail.setWordWrap(True)
    layout.addWidget(detail)
    row = QtGui.QHBoxLayout()
    confirm_button = QtGui.QPushButton(tr("Confirm"), body)
    confirm_button.setObjectName("FoamCADAgentProposalsConfirm")
    reject_button = QtGui.QPushButton(tr("Reject"), body)
    reject_button.setObjectName("FoamCADAgentProposalsReject")
    row.addStretch(1)
    row.addWidget(confirm_button)
    row.addWidget(reject_button)
    layout.addLayout(row)
    dock.setWidget(body)

    def selected() -> str:
        rows = table.selectionModel().selectedRows()
        item = table.item(rows[0].row(), 0) if rows else None
        return item.text() if item is not None else ""

    def on_selection() -> None:
        _show_detail(dock, selected())

    def act(action) -> None:
        proposal_id = selected()
        if not proposal_id:
            return
        try:
            result = action(proposal_id)
        except Exception as exc:  # noqa: BLE001 - shown, never raised into Qt
            result = {"message": str(exc)}
            _refresh(dock)
        detail.setText(str(kernel_words(result.get("message", ""))) or str(result.get("status", "")))

    table.itemSelectionChanged.connect(on_selection)
    confirm_button.clicked.connect(lambda: act(confirm))
    reject_button.clicked.connect(lambda: act(lambda pid: reject(pid, "rejected in the Agent Proposals panel")))
    from .dock_style import add_right_dock  # noqa: PLC0415

    add_right_dock(window, dock)
    dock.show()
    dock.raise_()
    return dock


#: BUG-2459: a dry run's change kinds (preview keys) and their words
_PREVIEW_WORDS = {"created": "Created", "modified": "Modified", "deleted": "Deleted"}


def _show_detail(dock: Any, proposal_id: str) -> None:  # pragma: no cover - GUI host
    _, QtGui = _qt()
    detail = dock.findChild(QtGui.QLabel, "FoamCADAgentProposalsDetail")
    entry = _PROPOSALS.get(proposal_id)
    if detail is None or entry is None:
        return
    proposal = entry[1]
    preview = proposal.preview or {}
    lines = [tr("{operation_id} on revision {revision}").format(
                 operation_id=proposal.operation_id, revision=proposal.revision),
             tr("Dry run: {get}").format(get=preview.get('message', ''))]
    for key in _PREVIEW_WORDS:
        if preview.get(key):
            lines.append(tr("{kind}: {items}").format(kind=tr(_PREVIEW_WORDS[key]), items=", ".join(
                str(e.get("identifier", e)) for e in preview[key])))
    if proposal.reason:
        lines.append(proposal.reason)
    detail.setText("\n".join(lines))
    for name in ("FoamCADAgentProposalsConfirm", "FoamCADAgentProposalsReject"):
        button = dock.findChild(QtGui.QPushButton, name)
        if button is not None:
            button.setEnabled(proposal.status == "pending")


def _refresh(dock: Any) -> None:  # pragma: no cover - GUI host
    _, QtGui = _qt()
    table = dock.findChild(QtGui.QTableWidget, "FoamCADAgentProposalsTable")
    if table is None:
        return
    current = table.item(table.currentRow(), 0).text() if table.currentRow() >= 0 and table.item(
        table.currentRow(), 0) else ""
    table.setRowCount(len(_PROPOSALS))
    select = -1
    for row, (proposal_id, (session, proposal)) in enumerate(_PROPOSALS.items()):
        document = getattr(getattr(session, "facade", None), "document", None)
        values = (proposal_id, proposal.operation_id, getattr(document, "Label", ""), proposal.rationale,
                  proposal.status)
        for column, value in enumerate(values):
            table.setItem(row, column, QtGui.QTableWidgetItem(str(value)))
        if proposal_id == current or (not current and proposal.status == "pending"):
            select = row
    table.resizeColumnsToContents()
    if select >= 0:
        table.selectRow(select)
        _show_detail(dock, table.item(select, 0).text())
