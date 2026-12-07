# SPDX-License-Identifier: LGPL-2.1-or-later
"""Offer to recover an interrupted document save (BUG-240).

Two triggers, both non-modal so an agent-driven window is never blocked
(BUG-246): shortly after startup the recent-files list is scanned, and every
opened document is checked for a newer, completely written temporary save.
The decision and the file work are in ``foamcad.support.interrupted_save``.
"""

from __future__ import annotations

import os

import FoamApp
import FoamGui

from foamcad.support.interrupted_save import InterruptedSave, recover, scan, scan_many
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

_OBSERVER = [None]
_OFFERED: set[str] = set()  # temp/backup files already offered this session
_BOXES: list = []  # keep non-modal boxes alive


def recent_files() -> list[str]:
    group = FoamApp.ParamGet("User parameter:BaseApp/Preferences/RecentFiles")
    count = group.GetInt("RecentFiles", 10)  # BUG-3860: the core default (Gui/Action.cpp)
    return [path for path in (group.GetString(f"MRU{i}", "") for i in range(max(count, 0))) if path]


def offer(found: InterruptedSave, open_after: bool = True):
    """Show a non-modal prompt for ``found``; returns the box (or None if already offered)."""
    from PySide import QtWidgets

    key = os.path.normcase(found.source)
    if key in _OFFERED:
        return None
    _OFFERED.add(key)
    box = QtWidgets.QMessageBox(FoamGui.getMainWindow())
    box.setObjectName("FoamCADSaveRecovery")
    box.setIcon(QtWidgets.QMessageBox.Warning)
    box.setWindowTitle(tr("Interrupted save"))
    box.setText(found.describe())
    box.setInformativeText(tr("Folder: {dirname}\nNothing is deleted.").format(dirname=os.path.dirname(found.target)))
    action = tr("Restore") if found.state == "missing" else tr("Open recovered copy")
    restore = box.addButton(action, QtWidgets.QMessageBox.AcceptRole)
    box.addButton(tr("Not now"), QtWidgets.QMessageBox.RejectRole)
    box.setModal(False)

    def finished(_result):
        if box in _BOXES:
            _BOXES.remove(box)
        if box.clickedButton() is not restore:
            return
        try:
            path = recover(found)
            if open_after:
                FoamApp.openDocument(path)
            FoamApp.Console.PrintMessage(f"[FoamCAD] recovered interrupted save: {path}\n")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(FoamGui.getMainWindow(), tr("Recovery failed"), str(exc))

    box.finished.connect(finished)
    _BOXES.append(box)
    box.show()
    return box


def check_recent_files():
    for found in scan_many(recent_files()):
        offer(found)


def _single_shot(ms, callback):  # pragma: no cover - real GUI integration
    from PySide import QtCore

    QtCore.QTimer.singleShot(ms, callback)


class _OpenObserver:
    """Checks each opened document once its restore has finished.

    FoamCAD's Python document observers never receive
    ``slotFinishRestoreDocument`` (``App/DocumentObserverPython.cpp`` does not
    bridge that signal, NEW-1). ``slotCreatedDocument`` does fire, before the
    file name is set and the file is read, so the check is deferred to the
    event loop and repeated while the document is still restoring. A new,
    unsaved document has no file name then and is skipped.
    """

    RETRY_MS = 100
    MAX_TRIES = 600  # one minute of restoring; then give up on this document

    def __init__(self, schedule=_single_shot):
        self.schedule = schedule

    def slotCreatedDocument(self, document):  # noqa: N802 - FoamCAD API
        self.schedule(0, lambda: self.check(document, 1))

    def check(self, document, tries):
        try:
            restoring = document.Restoring
            path = document.FileName
        except Exception:  # noqa: BLE001 - closed before the event loop ran
            return
        if restoring:
            if tries < self.MAX_TRIES:
                self.schedule(self.RETRY_MS, lambda: self.check(document, tries + 1))
            return
        if not path:
            return
        found = scan(path)
        if found is not None and found.state == "newer_temp":
            offer(found)


def install_save_recovery():  # pragma: no cover - real GUI integration
    # Its own switch: FOAMCAD_DISABLE_RECOVERY_PROMPT (checkpoint dialog, used
    # by GUI checks) must not also hide a lost document.
    if os.environ.get("FOAMCAD_DISABLE_SAVE_RECOVERY_PROMPT") == "1":
        return
    from PySide import QtCore

    if _OBSERVER[0] is None:
        _OBSERVER[0] = _OpenObserver()
        FoamApp.addDocumentObserver(_OBSERVER[0])
    QtCore.QTimer.singleShot(3000, check_recent_files)
