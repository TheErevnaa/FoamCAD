# SPDX-License-Identifier: LGPL-2.1-or-later
"""Startup discovery and user-controlled restore for recovery checkpoints."""

from __future__ import annotations

import os
import threading
from datetime import datetime
from pathlib import Path

import FoamApp
import FoamGui

from foamcad.release.recovery_store import document_key

from .native_calls import fit_active as _fit_active
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

_DIALOG = [None]
_WATCHER = [None]
_SCAN = [None]  # the worker thread of a running background scan
_STARTUP_USED = [False]  # sticky: an asynchronous startup result must not interrupt work
_ACTIVITY_FILTER = [None]
_PROMPT = [None]


def _automatic_offer_allowed():
    if _STARTUP_USED[0] or FoamApp.listDocuments() or _tool_open():
        _STARTUP_USED[0] = True
        return False
    return True


def _reveal_requested(dialog):
    # Only an explicit recovery request may take focus once authoring starts.
    dialog._foamcad_recovery_requested = True
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog


def _offer_recovery_button(count):
    from PySide import QtWidgets
    if _PROMPT[0] is None:
        window = FoamGui.getMainWindow()
        button = QtWidgets.QPushButton(window.statusBar())
        button.setObjectName('FoamCADRecoveryAvailable')
        button.setToolTip(tr('Review recoverable checkpoints. Original files and checkpoints are retained.'))
        button.setAccessibleName('Review recoverable checkpoints')
        button.clicked.connect(_review_requested)
        window.statusBar().addPermanentWidget(button)
        _PROMPT[0] = button
    _PROMPT[0].setText(tr('Recovery available (%d)') % count)
    _PROMPT[0].show()


# BUG-3611: the native Document Recovery dialog lists an entry with one of these statuses
# (DocumentRecovery.cpp); "Later" marks it <Deferred>1</Deferred> and start-up no longer opens it.
_NATIVE_LISTED = ("Created", "Corrupted")


def deferred_native_entries(cache, executable):
    """Folders of native recovery entries the user kept with "Later" (BUG-3611), sorted."""
    import xml.etree.ElementTree as ElementTree

    try:
        entries = list(os.scandir(cache))
    except OSError:
        return []
    found = []
    for entry in entries:
        if not (entry.is_dir() and entry.name.startswith(f"{executable}_Doc_")):
            continue
        try:
            root = ElementTree.parse(os.path.join(entry.path, "fc_recovery_file.xml")).getroot()
        except (OSError, ElementTree.ParseError):
            continue
        if root.tag != "AutoRecovery" or (root.findtext("Deferred") or "").strip() != "1":
            continue
        if (root.findtext("Status") or "Created").strip() in _NATIVE_LISTED:
            found.append(entry.path)
    return sorted(found)


def _native_deferred_count():
    try:
        return len(deferred_native_entries(FoamApp.getUserCachePath(), FoamApp.ConfigGet("ExeName") or "FoamCAD"))
    except Exception as exc:  # noqa: BLE001 - the status button must not break the FoamCAD checkpoint offer
        FoamApp.Console.PrintWarning("[FoamCAD] deferred native recovery not counted: %s\n" % exc)
        return 0


def _review_requested():  # pragma: no cover - real GUI integration
    """The status button and File > Settings > Document Recovery: deferred native entries first (modal Document
    Recovery), then FoamCAD's checkpoints."""
    if _native_deferred_count():
        FoamGui.runCommand("Std_DocumentRecovery")
    discover_pending_recovery(automatic=False)


def _tell_nothing_waiting():  # pragma: no cover - real GUI integration
    from PySide import QtWidgets
    QtWidgets.QMessageBox.information(FoamGui.getMainWindow(), tr("Document Recovery"),
                                      tr("No checkpoints or documents from an earlier session are waiting "
                                         "for recovery."))




def _ensure_activity_tracker():
    from PySide import QtCore, QtWidgets

    # Record meaningful input while the asynchronous scan is still pending.
    # Exclude the recovery dialog itself so reviewing startup recovery remains usable.
    if _ACTIVITY_FILTER[0] is None:
        class StartupUseFilter(QtCore.QObject):
            def eventFilter(self, watched, event, kind=None):
                if (event.type() if kind is None else kind) in (
                        QtCore.QEvent.KeyPress, QtCore.QEvent.MouseButtonPress, QtCore.QEvent.Wheel):
                    owner = watched.window() if hasattr(watched, 'window') else None
                    if owner is _DIALOG[0] and owner is not None:
                        owner._foamcad_recovery_requested = True
                    else:
                        _STARTUP_USED[0] = True
                return False
        from . import event_dispatch  # noqa: PLC0415

        _ACTIVITY_FILTER[0] = StartupUseFilter(QtWidgets.QApplication.instance())
        event_dispatch.install(QtWidgets.QApplication.instance(), _ACTIVITY_FILTER[0], (  # BUG-2662
            QtCore.QEvent.KeyPress, QtCore.QEvent.MouseButtonPress, QtCore.QEvent.Wheel))

def _parameters():
    return FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")


def _store():
    from .autosave import recovery_store
    return recovery_store()


# A checkpoint's timestamp is data, and data can be out of range: a clock that
# was wrong when the checkpoint was written, a hand-edited store, a value near
# the epoch that Windows refuses to convert to local time at all. None of that
# is a reason to withhold the checkpoint. This dialog exists to hand back work
# the user would otherwise lose, so an unformattable timestamp costs the
# timestamp -- never the candidate, and never the dialog.
_TIMESTAMP_ERRORS = (OSError, OverflowError, ValueError)


def _suggested_name(record) -> str:
    source = Path(record.source_path) if record.source_path else Path(record.document + ".foamcad")
    try:
        stamp = datetime.fromtimestamp(
            record.created_ns / 1_000_000_000
        ).strftime("%Y%m%d-%H%M%S")
    except _TIMESTAMP_ERRORS:
        stamp = f"ns{record.created_ns}"
    return str(source.with_name(f"{source.stem}-recovered-{stamp}.foamcad"))


def _format_created(created_ns: int) -> str:
    try:
        return datetime.fromtimestamp(created_ns / 1_000_000_000).astimezone().strftime(
            "%Y-%m-%d %H:%M:%S %Z"
        )
    except _TIMESTAMP_ERRORS:
        return tr("unreadable timestamp ({created_ns} ns)").format(created_ns=created_ns)


def _dialog_class():
    from PySide import QtCore, QtWidgets

    class RecoveryDialog(QtWidgets.QDialog):
        def __init__(self, store, catalog, parent=None):
            super().__init__(parent)
            self.store = store
            self.catalog = catalog
            self.setObjectName("FoamCADRecoveryDialog")
            self.setWindowTitle(tr("FoamCAD Document Recovery"))
            self.resize(820, 420)
            if parent is not None and parent.screen() is not None:
                available = parent.screen().availableGeometry()
                self.resize(min(820, max(360, available.width() - 40)),
                            min(420, max(260, available.height() - 80)))
            layout = QtWidgets.QVBoxLayout(self)
            explanation = QtWidgets.QLabel(
                tr("FoamCAD found integrity-checked checkpoints newer than their saved documents. "
                "Restoring always creates a new file; the original is never overwritten.")
            )
            explanation.setWordWrap(True)
            layout.addWidget(explanation)
            self.table = QtWidgets.QTreeWidget()
            self.table.setObjectName("FoamCADRecoveryCandidates")
            self.table.setHeaderLabels((tr("Document"), tr("Checkpoint"), tr("Reason"), tr("Source"), tr("Size")))
            self.table.setRootIsDecorated(True)
            self.table.setAlternatingRowColors(True)
            self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
            groups = {}
            for index, record in sorted(enumerate(catalog.records),
                                        key=lambda entry: entry[1].created_ns, reverse=True):
                item = QtWidgets.QTreeWidgetItem(
                    (
                        record.document,
                        _format_created(record.created_ns),
                        record.reason,
                        record.source_path or tr("Unsaved document"),
                        tr("{size:.1f} KiB").format(size=record.size / 1024),
                    )
                )
                item.setData(0, QtCore.Qt.UserRole, index)
                key = document_key(record)  # F-1-2: two unsaved models of one label are two rows
                if key in groups:
                    groups[key].addChild(item)
                else:
                    groups[key] = item
                    self.table.addTopLevelItem(item)
                    item.setToolTip(0, 'Latest checkpoint; expand to see older checkpoints')
            for column in range(5):
                self.table.resizeColumnToContents(column)
            if self.table.topLevelItemCount():
                self.table.setCurrentItem(self.table.topLevelItem(0))
            layout.addWidget(self.table)
            if catalog.errors:
                warning = QtWidgets.QLabel(
                    (tr("{count} damaged recovery entry was ignored. Details were written to the report view.")
                     if len(catalog.errors) == 1 else
                     tr("{count} damaged recovery entries were ignored. Details were written to the report view."))
                    .format(count=len(catalog.errors))
                )
                warning.setObjectName("FoamCADRecoveryWarning")
                warning.setStyleSheet("color: #a06000")
                layout.addWidget(warning)
            buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
            buttons.button(QtWidgets.QDialogButtonBox.Close).setText(tr('Later'))
            self.restore_button = buttons.addButton(tr("Restore Selected…"), QtWidgets.QDialogButtonBox.AcceptRole)
            self.restore_button.clicked.connect(self.restore_selected)
            buttons.rejected.connect(self.reject)
            layout.addWidget(buttons)

        def _record(self):
            item = self.table.currentItem()
            if item is None:
                return None
            index = int(item.data(0, QtCore.Qt.UserRole))
            return self.catalog.records[index]

        def restore_selected(self):
            record = self._record()
            if record is None:
                return
            from .options_host import file_dialog  # noqa: PLC0415

            target = file_dialog("save", self, tr("Restore FoamCAD checkpoint as a new document"),
                                 "FoamCAD documents (*.foamcad)", key="document", name=_suggested_name(record),
                                 any_document=True)
            if not target:
                return
            try:
                restored = self.store.restore(record, target)
                document = FoamApp.openDocument(str(restored))
                FoamGui.activeDocument().activeView().viewAxonometric()
                _fit_active()
                _record_recovered(self.store, record, restored)
                _recount_prompt(self.store)  # M7 D-B027-11
                QtWidgets.QMessageBox.information(
                    self,
                    tr("Recovery complete"),
                    tr("Restored and opened {Label} as:\n{restored}").format(Label=document.Label, restored=restored),
                )
                self.accept()
            except Exception as exc:
                QtWidgets.QMessageBox.critical(self, tr("Recovery failed"), kernel_words(exc))

    return RecoveryDialog


def _record_recovered(store, record, restored) -> None:
    """Stop offering what was restored, and only that.

    A watermark would hide every older checkpoint of every document, so
    restoring one document lost the offer for the others (N9-03b).
    """
    try:
        store.mark_recovered(record, str(restored))
    except Exception as exc:  # noqa: BLE001 - the restored file is safe; at worst it is offered again
        FoamApp.Console.PrintWarning("[FoamCAD] could not retire recovered checkpoint: %s\n" % exc)


def update_prompt(count) -> None:
    """M7 D-B027-11: the status button shows what still waits, and goes when nothing does."""
    if count:
        _offer_recovery_button(count)
    elif _PROMPT[0] is not None:
        _PROMPT[0].hide()


def _recount_prompt(store):  # pragma: no cover - real GUI integration
    """After a restore, count again off the GUI thread: the button kept its start-up count."""
    from PySide import QtCore

    def deliver(catalog, error):
        if error is None and catalog is not None:
            update_prompt(len(catalog.records) + _native_deferred_count())

    scan_in_background(store, deliver, QtCore.QTimer.singleShot)


def _watermark() -> int:
    params = _parameters()
    high = params.GetUnsigned("RecoveryPromptedThroughHigh", 0)
    low = params.GetUnsigned("RecoveryPromptedThroughLow", 0)
    return (int(high) << 32) | int(low)


def _set_watermark(value: int) -> None:
    params = _parameters()
    params.SetUnsigned("RecoveryPromptedThroughHigh", value >> 32)
    params.SetUnsigned("RecoveryPromptedThroughLow", value & 0xFFFFFFFF)


def _tool_open() -> bool:  # pragma: no cover - real GUI integration
    from . import options_host
    dock = options_host._find()
    return dock is not None and dock.isVisible()


def scan_in_background(store, deliver, schedule, poll_ms=50):
    """Run ``store.pending()`` on a worker thread; call ``deliver(catalog, error)`` from ``schedule`` ticks.

    BUG-1650: the scan reads every checkpoint's metadata (109 files, 3.7 s on a cold disk under antivirus), and
    it ran on the GUI thread at the first idle moment after start-up. The worker only reads files; the dialog is
    built by ``deliver`` on whichever thread calls ``schedule``'s callbacks (the GUI thread). Returns the thread.
    """
    outcome = {}

    def work():
        try:
            outcome["catalog"] = store.pending()
        except BaseException as exc:  # noqa: BLE001 - reported to the caller, never lost on the worker
            outcome["error"] = exc

    worker = threading.Thread(target=work, name="FoamCADRecoveryScan", daemon=True)

    def poll():
        if worker.is_alive():
            schedule(poll_ms, poll)
            return
        deliver(outcome.get("catalog"), outcome.get("error"))

    worker.start()
    schedule(poll_ms, poll)
    return worker


def restart_offer(catalog, hung_pid):
    """BUG-4129: ``(catalog, automatic)`` to show after a hang restart. The hung window's own checkpoints are forced
    on screen; with none (it had no unsaved work) the start is a quiet one: the status entry, no dialog."""
    mine = restart_records(catalog.records, hung_pid)
    if not mine:
        return catalog, True
    return type(catalog)(mine, catalog.errors), False


def discover_pending_recovery(automatic=True, hung_pid=None):  # pragma: no cover - real GUI integration
    """Scan for recoverable checkpoints off the GUI thread, then offer them (BUG-1650). ``hung_pid``: the window
    a hang restart replaced (BUG-4129)."""
    from PySide import QtCore

    _ensure_activity_tracker()
    if _DIALOG[0] is not None:
        return _DIALOG[0] if automatic else _reveal_requested(_DIALOG[0])
    if _SCAN[0] is not None:
        return None

    def deliver(catalog, error):
        _SCAN[0] = None
        if error is not None:
            FoamApp.Console.PrintWarning("[FoamCAD] recovery scan failed: %s\n" % error)
            return
        auto = automatic
        if hung_pid:
            catalog, auto = restart_offer(catalog, hung_pid)
        show_pending_recovery(catalog, automatic=auto)

    _SCAN[0] = scan_in_background(_store(), deliver, QtCore.QTimer.singleShot)
    return _SCAN[0]


def show_pending_recovery(catalog=None, *, automatic=True):  # pragma: no cover - real GUI integration
    """Show at most one non-modal startup dialog when recoverable work exists.

    ``catalog`` is a finished scan (``discover_pending_recovery``); without one the scan runs here, on this thread.
    """
    _ensure_activity_tracker()
    if _DIALOG[0] is not None:
        return _DIALOG[0] if automatic else _reveal_requested(_DIALOG[0])
    store = _store()
    # No watermark: "Later" must leave every checkpoint on offer for the next start.
    if catalog is None:
        catalog = store.pending()
    for error in catalog.errors:
        FoamApp.Console.PrintWarning("[FoamCAD] recovery entry ignored: %s\n" % error)
    native = _native_deferred_count()  # BUG-3611: entries kept with "Later" in Document Recovery
    if not catalog.records:
        if native:
            _offer_recovery_button(native)
        elif _PROMPT[0] is not None:
            _PROMPT[0].hide()
        if not automatic and not native:
            _tell_nothing_waiting()
        return None
    if automatic:
        # BUG-4653 (owner 2026-12-09): start-up opens on the start screen, never on this dialog. The checkpoints
        # stay on offer: the status button and File > Settings > Document Recovery open it.
        _offer_recovery_button(len(catalog.records) + native)
        return None
    RecoveryDialog = _dialog_class()
    dialog = RecoveryDialog(store, catalog, FoamGui.getMainWindow())

    def finished(_result):
        if _WATCHER[0] is not None:
            _WATCHER[0].stop()
            _WATCHER[0].deleteLater()
            _WATCHER[0] = None
        _DIALOG[0] = None

    dialog.finished.connect(finished)
    dialog.setModal(False)
    _DIALOG[0] = dialog
    _offer_recovery_button(len(catalog.records) + native)
    _reveal_requested(dialog)

    # FoamCAD can open its own recovery/upgrade modal after FoamCAD startup
    # callbacks have already run. Keep our dialog alive but hidden while any
    # other modal owns the application, then restore it after that dialog
    # closes. Polling is deliberate: native dialogs are created outside the
    # Qt signal path available to this module, and this catches late dialogs
    # without racing their constructor.
    from PySide import QtCore, QtWidgets

    main_window = FoamGui.getMainWindow()

    def native_modal_visible():
        active = QtWidgets.QApplication.activeModalWidget()
        return active is not None and active is not dialog and active.isVisible()

    def watch_native_modal():
        if _DIALOG[0] is not dialog:
            return
        if native_modal_visible():
            if dialog.isVisible():
                dialog.hide()
            return
        requested = dialog._foamcad_recovery_requested
        if not requested and not _automatic_offer_allowed():
            if dialog.isVisible():
                dialog.hide()
            return
        if not dialog.isVisible() and not dialog.isModal():
            # A native modal just ended. Reappearance must never reactivate a
            # dialog over the model; explicit requests already activate above.
            dialog.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
            dialog.show()

    watcher = QtCore.QTimer(main_window)
    watcher.setObjectName("FoamCADRecoveryModalWatcher")
    watcher.setInterval(200)
    watcher.timeout.connect(watch_native_modal)
    watcher.start()
    _WATCHER[0] = watcher
    return dialog


def restart_records(records, hung_pid):
    """BUG-4129: the checkpoints the hung window itself wrote (record ``owner`` ``"<pid>:<start>"``). After a hang
    restart only these are worth a forced offer: the restart reopened the saved files, and every other checkpoint
    (670 of other sessions on the replay machine) was already on offer at the starts before it."""
    prefix = "%d:" % int(hung_pid)
    return tuple(record for record in records if str(getattr(record, "owner", "") or "").startswith(prefix))


def read_restart_flag(text):
    """The hung window's pid from the flag `native_stacks.restart_target` writes (``"<time> <pid>"``), else 0."""
    parts = str(text or "").split()
    try:
        return int(parts[1]) if len(parts) > 1 else 0
    except ValueError:
        return 0


def _consume_restart_flag(max_age_s=600.0):
    """Once after the hang watchdog restarted FoamCAD at the user's request (Gui/native_stacks.py): the hung
    window's pid (0 when the flag names none), else None. The offer of that window's checkpoints is then forced
    (an explicit request, so it takes focus) instead of waiting for a quiet start."""
    import time

    from .stall_monitor import restart_flag_path

    path = restart_flag_path()
    try:
        fresh = time.time() - os.path.getmtime(path) < max_age_s
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        os.remove(path)
    except OSError:
        return None
    return read_restart_flag(text) if fresh else None


def install_recovery_discovery():  # pragma: no cover - real GUI integration
    """Defer discovery until the main window has completed startup."""
    _ensure_activity_tracker()
    if os.environ.get("FOAMCAD_DISABLE_RECOVERY_PROMPT") == "1":
        return
    from PySide import QtCore, QtWidgets

    quiet_checks = [0]

    def after_native_dialogs():
        # Require a short quiet window, then continue watching after the
        # non-modal FoamCAD dialog is shown for native dialogs created later.
        if QtWidgets.QApplication.activeModalWidget() is not None:
            quiet_checks[0] = 0
            QtCore.QTimer.singleShot(500, after_native_dialogs)
            return
        quiet_checks[0] += 1
        if quiet_checks[0] < 4:
            QtCore.QTimer.singleShot(500, after_native_dialogs)
            return
        hung = _consume_restart_flag()
        discover_pending_recovery(automatic=hung is None, hung_pid=hung or None)

    QtCore.QTimer.singleShot(2500, after_native_dialogs)
