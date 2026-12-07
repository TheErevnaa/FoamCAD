# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2C.4: refusals and completions in one visible, persistent place, with history.

The status bar's prompt zone shows a notice for a few seconds (`statusbar.notify`).
Every notice is also recorded here, so a refusal the user did not catch is still
readable: the status bar's Notices button (``FoamCADNoticesButton``) shows how many
errors and warnings are unread and opens the history window
(``FoamCADNoticeHistory``). The pure half (`Notice`, `NoticeLog`) has no FoamCAD and
no Qt (`Test/test_notices.py`).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: Levels a notice can have; errors and warnings count as unread until the history is opened.
LEVELS = ("error", "warning", "message")
_UNREAD_LEVELS = ("error", "warning")


@dataclass(frozen=True)
class Notice:
    stamp: float
    level: str
    text: str
    source: str = ""
    #: How many times in a row the same notice arrived.
    count: int = 1


class NoticeLog:
    """The last ``limit`` notices, newest last; repeats of the newest are folded into it."""

    def __init__(self, limit=200):
        self.limit = int(limit)
        self.items: list[Notice] = []
        self._read = 0  # how many items had been seen when the history was last opened

    def record(self, text, level="message", source="", stamp=None) -> Notice | None:
        text = " ".join(str(text or "").split())
        if not text:
            return None
        level = level if level in LEVELS else "message"
        stamp = time.time() if stamp is None else float(stamp)
        last = self.items[-1] if self.items else None
        if last is not None and (last.text, last.level, last.source) == (text, level, source):
            self.items[-1] = Notice(stamp, level, text, source, last.count + 1)
            if self._read == len(self.items) and level in _UNREAD_LEVELS:
                self._read -= 1  # the repeat is news again
            return self.items[-1]
        notice = Notice(stamp, level, text, source)
        self.items.append(notice)
        overflow = len(self.items) - self.limit
        if overflow > 0:
            del self.items[:overflow]
            self._read = max(0, self._read - overflow)
        return notice

    def entries(self, levels=None) -> list:
        """Newest first, optionally only some levels."""
        return [item for item in reversed(self.items) if levels is None or item.level in levels]

    def unread(self) -> int:
        return sum(1 for item in self.items[self._read:] if item.level in _UNREAD_LEVELS)

    def mark_read(self):
        self._read = len(self.items)

    def clear(self):
        self.items.clear()
        self._read = 0


def button_text(unread) -> str:
    return tr("Notices (%d)") % unread if unread else tr("Notices")


def line(notice: Notice) -> str:
    """``"14:02:11  error  Pull: not applied: …  (×3)"``."""
    when = time.strftime("%H:%M:%S", time.localtime(notice.stamp))
    source = f"{notice.source}: " if notice.source and not notice.text.startswith(notice.source) else ""
    repeat = f"  (×{notice.count})" if notice.count > 1 else ""
    return f"{when}  {notice.level}  {source}{notice.text}{repeat}"


#: The application's notices. `statusbar.notify` records into it.
NOTICES = NoticeLog()
_LISTENERS: list = []


def record(text, level="message", source=""):
    """Record a notice and tell the Notices button; works without a GUI."""
    notice = NOTICES.record(text, level, source)
    for listener in list(_LISTENERS):
        try:
            listener()
        except Exception:  # noqa: BLE001 - a dead button never costs the notice
            _LISTENERS.remove(listener)
    return notice


# runtime ---------------------------------------------------------------------


def _qt():  # pragma: no cover - GUI
    from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415

    return QtCore, QtGui, QtWidgets


_WINDOW = [None]


def show_history(parent=None):  # pragma: no cover - GUI
    """Open (or raise) the history window and mark everything read."""
    QtCore, QtGui, QtWidgets = _qt()
    window = _WINDOW[0]
    try:
        if window is not None:
            window.isVisible()
    except RuntimeError:  # deleted with its parent
        window = None
    if window is None:
        window = QtWidgets.QDialog(parent)
        window.setObjectName("FoamCADNoticeHistory")
        window.setWindowTitle(tr("Notices"))
        window.setWindowFlags(window.windowFlags() | QtCore.Qt.Tool)
        layout = QtWidgets.QVBoxLayout(window)
        show = QtWidgets.QComboBox(window)
        show.setObjectName("FoamCADNoticeFilter")
        show.addItems([tr("All"), tr("Errors and warnings"), tr("Errors")])
        rows = QtWidgets.QListWidget(window)
        rows.setObjectName("FoamCADNoticeRows")
        rows.setWordWrap(True)
        buttons = QtWidgets.QHBoxLayout()
        copy = QtWidgets.QPushButton(tr("Copy"), window)
        copy.setObjectName("FoamCADNoticeCopy")
        clear = QtWidgets.QPushButton(tr("Clear"), window)
        clear.setObjectName("FoamCADNoticeClear")
        close = QtWidgets.QPushButton(tr("Close"), window)
        buttons.addWidget(copy)
        buttons.addWidget(clear)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addWidget(show)
        layout.addWidget(rows, 1)
        layout.addLayout(buttons)
        icons = {"error": QtWidgets.QStyle.SP_MessageBoxCritical, "warning": QtWidgets.QStyle.SP_MessageBoxWarning,
                 "message": QtWidgets.QStyle.SP_MessageBoxInformation}
        filters = {0: None, 1: ("error", "warning"), 2: ("error",)}

        def fill():
            rows.clear()
            for notice in NOTICES.entries(filters[show.currentIndex()]):
                QtWidgets.QListWidgetItem(window.style().standardIcon(icons[notice.level]), line(notice), rows)
            NOTICES.mark_read()

        def copy_all():
            QtWidgets.QApplication.clipboard().setText(
                "\n".join(rows.item(i).text() for i in range(rows.count())))

        def clear_all():
            NOTICES.clear()
            fill()

        show.currentIndexChanged.connect(lambda *_: fill())
        copy.clicked.connect(copy_all)
        clear.clicked.connect(clear_all)
        close.clicked.connect(window.close)
        window._foamcad_fill = fill
        window.resize(640, 320)
        _WINDOW[0] = window
    window._foamcad_fill()
    window.show()
    window.raise_()
    return window


def attach_button(button):  # pragma: no cover - GUI
    """Keep a status-bar button's text on the unread count, and open the history on click."""

    def refresh():
        button.setText(button_text(NOTICES.unread()))

    def open_history():
        show_history(button.window())
        refresh()

    button.clicked.connect(open_history)
    _LISTENERS.append(refresh)
    refresh()
    return refresh


__all__ = ["LEVELS", "NOTICES", "Notice", "NoticeLog", "attach_button", "button_text", "line", "record",
           "show_history"]
