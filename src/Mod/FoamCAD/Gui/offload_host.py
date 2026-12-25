# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI host for offloaded modelling commands (CAD.BOOLEAN.CUT first).

Owns the three things `foamcad.offload` deliberately does not know about:
the Qt owner-thread poster, the supervised-worker launcher, and the stock-widget
progress/Cancel surface. `try_submit` is called by `commands.invoke`; it returns
a job when the command was handed to a worker (the GUI stays live and the commit
arrives later on the GUI thread) or None when the command should run in-process.
"""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

import FoamApp

from foamcad.cad import offload_result, offload_tasks as tasks
from foamcad.offload.service import OffloadService
from foamcad.offload.states import JobOutcome, JobState

try:
    from PySide import QtCore, QtWidgets
except ImportError:  # pragma: no cover - flat import path
    from PySide6 import QtCore, QtWidgets  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

_DISPLAY_DELAY_MS = 30
#: Results with at least this many faces are meshed by the view provider on a worker thread (ViewProviderExt.cpp,
#: Mod/Part/BackgroundMeshFaces) when they are shown; slicing per face cannot split one face with hundreds of holes.
_BACKGROUND_MESH_FACES = int(os.environ.get("FOAMCAD_BACKGROUND_MESH_FACES", "20") or 0)  # 0 turns it off
_PREF = "User parameter:BaseApp/Preferences/Mod/FoamCAD"


def mode() -> str:
    """"on" / "off" when set (env FOAMCAD_OFFLOAD=1/0 beats the OffloadModelling preference), else "auto"."""
    value = os.environ.get("FOAMCAD_OFFLOAD")
    if value is not None:
        return "off" if value.strip().lower() in ("", "0", "false", "no", "off") else "on"
    group = FoamApp.ParamGet(_PREF)
    if "OffloadModelling" in (group.GetBools() or ()):
        return "on" if group.GetBool("OffloadModelling", False) else "off"
    return "auto"


def enabled() -> bool:
    """True when offloading is switched on explicitly (the default, "auto", offloads only heavy Booleans)."""
    return mode() == "on"


class _Owner(QtCore.QObject):
    """Marshals callables from any thread onto the GUI thread (queued signal)."""
    call = QtCore.Signal(object)

    def __init__(self):
        super().__init__()
        self.call.connect(self._run, QtCore.Qt.QueuedConnection)

    def _run(self, fn):
        from .agent_session import gui_busy

        if gui_busy():
            # Delivered while a long operation keeps the view navigable: commit after it, not inside it.
            QtCore.QTimer.singleShot(50, lambda: self._run(fn))
            return
        fn()


class _DocumentCloseObserver:
    """Tells the host a document is closing so its offload jobs are cancelled with it."""

    def __init__(self, owner):
        self._owner = owner

    def slotDeletedDocument(self, doc):  # noqa: N802 - FoamCAD observer slot name
        try:
            name = doc.Name
        except Exception:  # noqa: BLE001 - the wrapper may be dead already; the host then looks for gone services
            name = None
        self._owner.document_closed(name if isinstance(name, str) else None)


class OffloadHost:
    def __init__(self):
        from Host.offload_launcher import OffloadLauncher  # noqa: PLC0415
        self._dir = tempfile.TemporaryDirectory(prefix="foamcad-offload-")
        module = Path(__file__).resolve().parents[1]
        executable = Path(FoamApp.getHomePath()) / "bin" / ("FoamCADCmd.exe" if os.name == "nt" else "FoamCADCmd")
        if not executable.is_file():
            raise RuntimeError(tr("The bundled CAD worker executable is unavailable"))
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(module) + os.pathsep + environment.get("PYTHONPATH", "")
        threads = int(os.environ.get("FOAMCAD_OFFLOAD_OCCT_THREADS", "0") or 0) or None
        self.launcher = OffloadLauncher(self._dir.name, executable, module, environment, occt_threads=threads)
        self.owner = _Owner()
        self._services: dict = {}
        self._dialogs: dict = {}
        self.history: list = []  # finished job records, newest last (status UI / evidence)
        self.shown: list = []  # (object name, seconds) of deferred displays, newest last
        self.submitted: dict = {}  # top-level job id -> Command, for macro recording at commit (BUG-1093)
        self.receipts: dict = {}   # top-level job id -> the Receipt `invoke` returned for it (BUG-2338)
        try:
            FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Part").SetInt(
                "BackgroundMeshFaces", _BACKGROUND_MESH_FACES)
        except Exception:  # noqa: BLE001 - the stock view provider meshes on the GUI thread
            pass
        offload_result.set_display_hook(self._show_later)
        from .history_observer import prime_shape_digest  # noqa: PLC0415
        offload_result.set_identity_hook(prime_shape_digest)
        # N9-05: an open document's jobs end with it, and the application never exits with a worker running
        self._observer = _DocumentCloseObserver(self)
        FoamApp.addDocumentObserver(self._observer)
        app = QtCore.QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)

    # -- lifecycle (N9-05) -----------------------------------------------------------
    def document_closed(self, doc_name=None):
        """A document went away: cancel its jobs (they end DOCUMENT_GONE, nothing applied) and drop its service.
        `doc_name` may be unknown when the observer cannot read it; services whose document is gone are found
        instead."""
        open_documents = set(FoamApp.listDocuments())
        for name, service in list(self._services.items()):
            if name == doc_name or name not in open_documents or not service._uid():
                self._services.pop(name, None)
                service.cancel_all("document closed", JobOutcome.DOCUMENT_GONE)

    def shutdown(self, timeout: float = 30.0):
        """aboutToQuit: cancel every job, wait for the supervised workers to go away, remove the staging
        directories. Never kills the application and never force-kills a worker from here."""
        reports = {}
        for name, service in list(self._services.items()):
            try:
                reports[name] = service.shutdown(timeout=timeout)
            except Exception as exc:  # noqa: BLE001 - quitting must not be blocked by a service fault
                reports[name] = {"error": "%s: %s" % (type(exc).__name__, exc)}
        self._services.clear()
        for dialog in list(self._dialogs.values()):
            try:
                dialog.close()
            except Exception:  # noqa: BLE001
                pass
        self._dialogs.clear()
        if all(not report.get("unfinished") for report in reports.values()):
            try:
                self._dir.cleanup()
            except Exception:  # noqa: BLE001 - the OS temp cleaner takes what is left
                pass
        self.shutdown_report = reports
        return reports

    # -- deferred display ------------------------------------------------------------
    def _show_later(self, doc_name, obj_name):
        """The view provider meshes a large result when it becomes visible; with Mod/Part/BackgroundMeshFaces set it
        does so on a worker thread and draws the result when that finishes, so the GUI thread is never held for it.
        The commit turn leaves the feature hidden; this shows it once the commit's own repaint and the progress
        dialog's close have run."""
        QtCore.QTimer.singleShot(_DISPLAY_DELAY_MS, lambda: self._show(doc_name, obj_name))

    def _show(self, doc_name, obj_name):
        if doc_name not in FoamApp.listDocuments():
            return
        doc = FoamApp.getDocument(doc_name)
        obj = doc.getObject(obj_name)  # undone or deleted meanwhile: nothing to show
        if obj is None:
            return
        from .history_observer import suspend  # noqa: PLC0415
        started = time.perf_counter()
        try:
            with suspend(doc):
                obj.Visibility = True
        finally:
            self.shown.append((obj_name, time.perf_counter() - started))

    def service_for(self, doc, facade) -> OffloadService:
        cached = self._services.get(doc.Name)
        if cached is not None and cached.facade is facade:
            return cached
        name = doc.Name

        def post(fn):
            self.owner.call.emit(lambda: self._on_owner(name, fn))

        service = OffloadService(facade, self.launcher, post, stale_policy=_stale_policy())
        service.add_listener(self._listener)
        self._services[name] = service
        return service

    # -- owner-thread plumbing ----------------------------------------------
    def _on_owner(self, doc_name, fn):
        doc = FoamApp.getDocument(doc_name) if doc_name in FoamApp.listDocuments() else None
        if doc is None:
            fn()  # the service reports DOCUMENT_GONE itself
            return
        from .history_observer import suspend  # noqa: PLC0415
        with suspend(doc):
            fn()

    def _listener(self, job):
        """Called from any thread; widget work is bounced to the GUI thread."""
        self.owner.call.emit(lambda: self._update_ui(job))

    # -- progress / cancel (stock QProgressDialog) ----------------------------
    def _update_ui(self, job):
        dialog = self._dialogs.get(job.job_id)
        if job.state is JobState.FINISHED:
            if dialog is not None:
                dialog.close()
                dialog.deleteLater()
                self._dialogs.pop(job.job_id, None)
            self._finished(job)
            return
        if dialog is None:
            dialog = QtWidgets.QProgressDialog("Computing %s in a background worker..." % _title(job.command_id),
                                               "Cancel", 0, 0)
            dialog.setObjectName("FoamCADOffloadProgress")
            dialog.setWindowTitle(tr("FoamCAD"))
            dialog.setWindowModality(QtCore.Qt.NonModal)
            dialog.setAutoClose(False)
            dialog.setAutoReset(False)
            dialog.setMinimumDuration(0)
            dialog.canceled.connect(lambda jid=job.job_id: self._cancel(jid))
            self._dialogs[job.job_id] = dialog
            dialog.show()
        if job.state is JobState.CANCELLING:
            dialog.setLabelText(tr("Cancelling..."))
            dialog.setCancelButton(None)

    def _cancel(self, job_id):
        for service in self._services.values():
            if job_id in {j.job_id for j in service.jobs()}:
                service.cancel(job_id)

    def _finished(self, job):
        self.history.append(job)
        try:
            self._commit_finished(job)
        finally:
            receipt = self.receipts.pop(job.job_id, None)
            if receipt is not None:   # BUG-2338: the panel that holds it shows the result or the worker's reason
                receipt._finish(job.outcome.value, job.result, job.detail)

    def _commit_finished(self, job):
        from .commands import _report, _decorate_direct_edits  # noqa: PLC0415
        result = job.result
        command = self.submitted.pop(job.job_id, None)
        if command is not None and result is not None:
            try:  # BUG-1093: an offloaded commit is recorded like an in-process one (commands.invoke)
                from foamcad.agent.macro import recorder  # noqa: PLC0415
                recorder().record(command.command_id, command.params, result)
            except Exception:  # noqa: BLE001 - recording never blocks the commit
                pass
        if job.outcome is JobOutcome.COMMITTED and result is not None:
            service = next((s for s in self._services.values() if job.job_id in {j.job_id for j in s.jobs()}), None)
            if service is not None:
                _decorate_direct_edits(result, service.facade.document)
                if result.new_revision:
                    from foamcad.agent.persistence import save_to_document  # noqa: PLC0415
                    save_to_document(service.facade)
            _report(result)
            try:
                from .structure import refresh_structure  # noqa: PLC0415
                refresh_structure()
            except Exception:  # noqa: BLE001 - the commit stands
                pass
        elif job.outcome is JobOutcome.COMMAND_REFUSED and result is not None:
            _report(result)
        else:
            try:
                from .result_text import outcome_word  # noqa: PLC0415
            except ImportError:  # pragma: no cover - FoamCAD's flat module path
                from result_text import outcome_word  # type: ignore[no-redef]  # noqa: PLC0415
            FoamApp.Console.PrintWarning(tr("[FoamCAD] %s %s: %s\n") % (
                _title(job.command_id), outcome_word(job.outcome.value), job.detail))


def _title(command_id: str) -> str:
    return command_id.split(".")[-1].capitalize()


def _stale_policy() -> str:
    value = os.environ.get("FOAMCAD_OFFLOAD_STALE", "revision")
    return value if value in ("revision", "inputs") else "revision"


_HOST: OffloadHost | None = None


def host() -> OffloadHost:
    global _HOST
    if _HOST is None:
        _HOST = OffloadHost()
    return _HOST


def try_submit(doc, facade, command):
    """Hand `command` to a worker if it is offloadable and offloading is on; else None."""
    batch = command.command_id == "CAD.BATCH"
    if not (batch or command.command_id in tasks.OFFLOAD_COMMANDS):
        return None
    chosen = mode()
    # BUG-368: undecided means offload what is heavy enough to freeze the GUI (a large Boolean ran 163 s on the
    # event loop); a batch stays opt-in because its steps are not sized here.
    if chosen == "off" or (chosen == "auto" and (batch or not tasks.auto_wanted(doc, command))):
        return None
    try:
        service = host().service_for(doc, facade)
        job = service.submit_batch(command) if batch else service.submit(command)
        host().submitted[job.job_id] = command
        return job
    except tasks.OffloadRefused as exc:
        FoamApp.Console.PrintLog("[FoamCAD] not offloaded (%s); running in-process\n" % exc)
        return None


def submit_receipt(doc, facade, command):
    """`try_submit` for `commands.invoke`: a pending `foamcad.sched.Receipt` that finishes with the job (BUG-2338),
    or None when the command runs in-process."""
    job = try_submit(doc, facade, command)
    if job is None:
        return None
    from foamcad.sched.tasks import Receipt  # noqa: PLC0415

    receipt = host().receipts[job.job_id] = Receipt(command)
    receipt.state = "running"
    receipt.cancel_hook = lambda _r, jid=job.job_id: host()._cancel(jid)
    return receipt
