# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2C.3: one issue list for every check (repair, quality, import, publish...).

A check hands over rows; each row names what is wrong, where (references such as
``Box.Face3``), and optionally one fix. The list selects and frames a row's
references when the row is chosen, steps through rows with Next / Previous, and
runs the row's fix. A fix is the caller's callback: it must go through the
facade like any other edit. The pure half (`Issue`, `IssueList`) has no FoamCAD
and no Qt (`Test/test_issue_list.py`); below the runtime divider `IssueListWidget`
draws it with stock Qt widgets and stock message-box icons.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr, trn
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr, trn  # type: ignore[no-redef]

#: Row levels, most severe first; anything else sorts as "info".
LEVELS = ("error", "warning", "info")
_LEVEL_COUNT = {"error": ("%d error", "%d errors"), "warning": ("%d warning", "%d warnings"),
                "info": ("%d info", "%d infos")}  # BUG-2459: counted whole, never an English "s"
#: The state of a row whose fix is still running in a worker.
FIXING = "fixing"


def _receipt_outcome(receipt):
    """A finished Receipt's result, or a failed stand-in naming why there is none (as ``receipt_result``)."""
    result = getattr(receipt, "result", None)
    if result is not None:
        return result
    why = getattr(receipt, "detail", "") or getattr(receipt, "outcome", "") or "no result"

    class _Failed:
        succeeded = False
        message = "the fix did not finish in its worker: %s" % why

    return _Failed()


@dataclass(frozen=True)
class Issue:
    """One row: what is wrong (``text``), where (``refs``), and optionally one fix."""

    text: str
    level: str = "warning"
    refs: tuple[str, ...] = ()
    #: Button text of the fix ("Remove sliver face"); empty: the row has no fix.
    fix_label: str = ""
    #: ``fix(issue) -> str | None``: the fix's own outcome text, or None. Raising refuses the fix.
    fix: Callable[["Issue"], Any] | None = field(default=None, compare=False)
    key: str = ""
    #: "", "fixed" or the refusal of the last fix attempt.
    state: str = ""


class IssueList:
    """Rows, the current row, and next / previous over them."""

    def __init__(self, issues=()):
        self.issues = [issue if isinstance(issue, Issue) else Issue(**issue) for issue in issues]
        self.current = 0 if self.issues else -1
        #: ``settled(index, text)``: a fix that was still running in a worker has ended (receipt audit).
        self.settled = None

    def __len__(self):
        return len(self.issues)

    def select(self, index) -> Issue | None:
        if not self.issues:
            self.current = -1
            return None
        self.current = max(0, min(len(self.issues) - 1, int(index)))
        return self.issues[self.current]

    def step(self, delta, *, open_only=True) -> Issue | None:
        """The next (+1) or previous (-1) row, wrapping; ``open_only`` skips fixed rows."""
        count = len(self.issues)
        if not count:
            return None
        start = self.current if self.current >= 0 else (-1 if delta > 0 else 0)
        for offset in range(1, count + 1):
            index = (start + delta * offset) % count
            if not open_only or self.issues[index].state != "fixed":
                return self.select(index)
        return None

    def run_fix(self, index=None) -> str:
        """Run a row's fix; the text to show. A fixed row stays listed, marked fixed."""
        index = self.current if index is None else index
        if not 0 <= index < len(self.issues):
            return tr("No issue is selected.")
        issue = self.issues[index]
        if issue.fix is None:
            return tr("This issue has no automatic fix.")
        if issue.state in ("fixed", FIXING):
            return tr("Already fixed.") if issue.state == "fixed" else tr("The fix is still running.")
        try:
            outcome = issue.fix(issue)
        except Exception as exc:  # noqa: BLE001 - a refused fix is shown on its row, never raised into Qt
            self.issues[index] = replace(issue, state=f"not fixed: {exc}")
            return self.issues[index].state
        if hasattr(outcome, "add_done_callback"):
            # Receipt audit: a fix routed to a worker returns a Receipt; the row is fixed only when it is done
            # and its result succeeded, never on the return alone.
            if not getattr(outcome, "done", True):
                self.issues[index] = replace(issue, state=FIXING)
                outcome.add_done_callback(lambda receipt, i=index: self._settle(i, _receipt_outcome(receipt)))
                return tr("Fixing: {text}").format(text=issue.text)
            outcome = _receipt_outcome(outcome)
        return self._settle(index, outcome, notify=False)

    def _settle(self, index, outcome, notify=True) -> str:
        issue = self.issues[index]
        if hasattr(outcome, "succeeded") and not outcome.succeeded:
            why = (kernel_words(getattr(outcome, "message", "")) or getattr(outcome, "status", "")
                   or "the fix did not apply")
            self.issues[index] = replace(issue, state=f"not fixed: {why}")
            text = self.issues[index].state
        else:
            self.issues[index] = replace(issue, state="fixed")
            shown = getattr(outcome, "message", outcome) if hasattr(outcome, "succeeded") else outcome
            text = str(shown) if shown else tr("Fixed: {text}").format(text=issue.text)
        if notify and self.settled is not None:
            self.settled(index, text)
        return text

    def counts(self) -> dict:
        found = {level: 0 for level in LEVELS}
        for issue in self.issues:
            if issue.state != "fixed":
                level = issue.level if issue.level in found else "info"
                found[level] += 1
        return found

    def summary(self) -> str:
        """``"2 errors, 1 warning"``; ``"No issues"``; fixed rows are not counted."""
        counts = self.counts()
        parts = [trn(*_LEVEL_COUNT[level], n) % n for level, n in counts.items() if n]
        return ", ".join(parts) if parts else tr("No issues")

    def position(self) -> str:
        """``"3 of 7"`` for the current row."""
        return tr("%d of %d") % (self.current + 1, len(self.issues)) if self.current >= 0 else tr("0 of 0")


def row_text(issue: Issue) -> str:
    where = ", ".join(issue.refs[:4]) + (" …" if len(issue.refs) > 4 else "")
    text = issue.text + (f"  ({where})" if where else "")
    return text + (f"  [{issue.state}]" if issue.state else "")


# runtime ---------------------------------------------------------------------


def _qt():  # pragma: no cover - GUI
    from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415

    return QtCore, QtGui, QtWidgets


def show_refs(refs, *, frame=True):  # pragma: no cover - GUI
    """Select ``Object.Sub`` references in the active document and frame them."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    document = FoamApp.ActiveDocument
    if document is None:
        return 0
    try:
        from .toolmode import selection_quiet  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from toolmode import selection_quiet  # type: ignore[no-redef]  # noqa: PLC0415
    shown = 0
    with selection_quiet():
        FoamGui.Selection.clearSelection()
        for ref in refs:
            name, _, sub = str(ref).partition(".")
            if document.getObject(name) is not None:
                FoamGui.Selection.addSelection(document.Name, name, sub)
                shown += 1
    if shown and frame and FoamGui.ActiveDocument is not None:
        FoamGui.SendMsgToActiveView("ViewSelection")
    return shown


class IssueListWidget:  # pragma: no cover - GUI
    """The issue list as a widget a panel puts in its layout (``.widget``).

    objectNames: ``FoamCADIssueList`` (the QWidget), ``FoamCADIssueRows`` (QListWidget),
    ``FoamCADIssuePrevious``, ``FoamCADIssueNext``, ``FoamCADIssueFix`` (QPushButtons),
    ``FoamCADIssueSummary`` (QLabel).
    """

    def __init__(self, parent=None, issues=(), *, frame=True, on_fixed=None):
        _, _, QtWidgets = _qt()
        self.model = IssueList(issues)
        self._icons = {}   # BUG-2628: one stock icon per kind; standardIcon per row took ~4 ms (2172 rows: 8 s)
        self.frame = frame
        self.on_fixed = on_fixed
        self.widget = QtWidgets.QWidget(parent)
        self.widget.setObjectName("FoamCADIssueList")
        layout = QtWidgets.QVBoxLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)
        self.summary = QtWidgets.QLabel(self.widget)
        self.summary.setObjectName("FoamCADIssueSummary")
        self.summary.setWordWrap(True)
        self.rows = QtWidgets.QListWidget(self.widget)
        self.rows.setObjectName("FoamCADIssueRows")
        self.rows.setUniformItemSizes(True)  # BUG-2628: one-line rows, one icon size; no per-row measuring
        # D-B035-5: the chosen row in full, wrapped; a narrow dock cut the one-line rows mid-sentence
        self.detail = QtWidgets.QLabel(self.widget)
        self.detail.setObjectName("FoamCADIssueDetail")
        self.detail.setWordWrap(True)
        buttons = QtWidgets.QHBoxLayout()
        self.previous = QtWidgets.QPushButton(tr("Previous"), self.widget)
        self.previous.setObjectName("FoamCADIssuePrevious")
        self.next = QtWidgets.QPushButton(tr("Next"), self.widget)
        self.next.setObjectName("FoamCADIssueNext")
        self.fix = QtWidgets.QPushButton(tr("Fix"), self.widget)
        self.fix.setObjectName("FoamCADIssueFix")
        for button in (self.previous, self.next, self.fix):
            buttons.addWidget(button)
        layout.addWidget(self.summary)
        layout.addWidget(self.rows, 1)
        layout.addWidget(self.detail)
        layout.addLayout(buttons)
        self.rows.currentRowChanged.connect(self._chosen)
        self.previous.clicked.connect(lambda: self._step(-1))
        self.next.clicked.connect(lambda: self._step(1))
        self.fix.clicked.connect(self._fix)
        self._fill()

    def set_issues(self, issues):
        self.model = IssueList(issues)
        self._fill()

    def _icon(self, issue):
        _, _, QtWidgets = _qt()
        pixmap = {"error": QtWidgets.QStyle.SP_MessageBoxCritical,
                  "warning": QtWidgets.QStyle.SP_MessageBoxWarning}.get(issue.level,
                                                                       QtWidgets.QStyle.SP_MessageBoxInformation)
        pixmap = QtWidgets.QStyle.SP_DialogApplyButton if issue.state == "fixed" else pixmap
        icon = self._icons.get(pixmap)
        if icon is None:
            icon = self._icons[pixmap] = self.widget.style().standardIcon(pixmap)
        return icon

    def _fill(self):
        _, _, QtWidgets = _qt()
        self.rows.blockSignals(True)
        self.rows.setUpdatesEnabled(False)  # BUG-2628: one repaint for the whole list, not one per row
        try:
            self.rows.clear()
            for issue in self.model.issues:
                item = QtWidgets.QListWidgetItem(self._icon(issue), row_text(issue), self.rows)
                item.setToolTip(row_text(issue))  # D-B035-5
            if self.model.current >= 0:
                self.rows.setCurrentRow(self.model.current)
        finally:
            self.rows.setUpdatesEnabled(True)
            self.rows.blockSignals(False)
        self._update()

    def _update(self):
        issue = self.model.issues[self.model.current] if self.model.current >= 0 else None
        self.summary.setText("%s  ·  %s" % (self.model.summary(), self.model.position()))
        self.detail.setText(row_text(issue) if issue is not None else "")
        self.fix.setText(issue.fix_label if issue is not None and issue.fix_label else tr("Fix"))
        self.fix.setEnabled(issue is not None and issue.fix is not None and issue.state != "fixed")
        self.previous.setEnabled(len(self.model) > 1)
        self.next.setEnabled(len(self.model) > 1)

    def _chosen(self, index):
        issue = self.model.select(index)
        if issue is not None and issue.refs:
            show_refs(issue.refs, frame=self.frame)
        self._update()

    def _step(self, delta):
        issue = self.model.step(delta)
        if issue is not None:
            self.rows.setCurrentRow(self.model.current)  # selects and frames through _chosen

    def _fix(self):
        index = self.model.current
        self.model.settled = self._show  # a worker-run fix reports here when it ends
        self._show(index, self.model.run_fix(index))

    def _show(self, index, text):
        item = self.rows.item(index)
        if item is not None:
            issue = self.model.issues[index]
            item.setText(row_text(issue))
            item.setToolTip(row_text(issue))
            item.setIcon(self._icon(issue))
        self._update()  # a refused fix may be tried again; a fixed row may not
        self.summary.setText(text)
        if self.on_fixed is not None and self.model.issues[index].state != FIXING:  # once it has ended
            self.on_fixed(self.model.issues[index], text)


__all__ = ["FIXING", "Issue", "IssueList", "IssueListWidget", "LEVELS", "row_text", "show_refs"]
