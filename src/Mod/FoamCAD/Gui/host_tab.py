# SPDX-License-Identifier: LGPL-2.1-or-later
"""This window as a tab of Erevnaa.AI (BUG-4907, Handover_for_Foam_Apps_Inside_Erevnaa.md).

* ``EREVNAA_TAB_ID``: the files open here are locked against the other FoamCAD tabs (`foamcad.support.open_files`).
* ``EREVNAA_TAB_DIR``: Erevnaa.AI's requests to open a file are taken from ``open/`` (section 4), and ``state.json``
  says what this window holds and does (section 5).

Each variable is judged on its own and only the main window comes here (InitGui.py); without them nothing is started.

What counts as work: a background operation of the job bar, or a save, that has run for `RUN_S`. It is ``finished``
when it committed (a save: when the file was written), ``idle`` when the person cancelled it, else ``failed``. Shorter
ones are not runs, and previews and recovery checkpoints never are. ``waiting`` is a modal question on screen.
"""

from __future__ import annotations

import os
import threading
import time

import FoamApp

from foamcad.support import host_tab as files
from foamcad.support import open_files

try:
    from . import open_session
    from .i18n import tr
    from .statusbar import user_error, user_warning
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import open_session  # type: ignore[no-redef]
    from i18n import tr  # type: ignore[no-redef]
    from statusbar import user_error, user_warning  # type: ignore[no-redef]

#: How often the window looks at its documents and the requests; state.json is written at most this often.
TICK_MS = 2000
#: ``updated`` goes on at least this often while something runs (the format asks for 10 s).
BEAT_S = 7.0
RUN_S = 1.0
_DONE_OUTCOMES = ("committed", "requires_review", "planned")
_STOPPED_OUTCOMES = ("cancelled", "superseded")
_EXPORTS = ("DOC.EXPORT", "DRAWING.EXPORT", "PUB.IFC_EXPORT", "PUB.PUBLISH_", "PUB.GENERATE_HANDOFF",
            "CAD.ASSEMBLY.EXPORT", "CAD.SPREADSHEET.EXPORT", "SEM.REGIONS.EXPORT_CSV", "SKETCH.EXPORT.DXF")


def refusal(problem, path) -> tuple:
    """``(code, message)`` for a request that is not taken; the message is shown to the person as it is."""
    name = os.path.basename(path)
    if problem == "import":
        return "file_refused", tr("FoamCAD does not import a file into an open document this way. Open the file on its "
                                  "own, or use File > Import in FoamCAD.")
    if problem == "suffix":
        return "file_refused", tr("FoamCAD cannot open {name}. It opens .foamcad and .FCStd files.").format(name=name)
    if problem == "unreadable":
        return "file_refused", tr("{name} is missing, empty or cannot be read.").format(name=name)
    if problem == "elsewhere":
        return "failed", open_session.elsewhere_text(path)
    if problem == "question":
        return "busy", tr("FoamCAD is showing a question. Answer it, then try again.")
    return "failed", tr("FoamCAD did not understand the request.")


def outcome_state(outcome) -> str:
    outcome = str(outcome).lower()  # a command's status is upper case, the scheduler's own words are not
    return "finished" if outcome in _DONE_OUTCOMES else "idle" if outcome in _STOPPED_OUTCOMES else "failed"


def job_kind(command_id) -> str:
    return "export" if str(command_id).startswith(_EXPORTS) else "other"


def _documents():
    return [doc for doc in FoamApp.listDocuments().values() if not doc.Temporary]


def _modified(doc) -> bool:  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415

    gui = FoamGui.getDocument(doc.Name)
    return bool(gui is not None and gui.Modified)


def _stamp(path):
    try:
        found = os.stat(path)
        return found.st_mtime_ns, found.st_size
    except OSError:
        return None


def _saves() -> dict:  # pragma: no cover - GUI
    from .save_driver import driver  # noqa: PLC0415

    return {name: job for name, job in driver().jobs.items() if job.kind == "save"}


def _question():  # pragma: no cover - GUI
    """The modal window on screen, or None. A progress box is modal too, but asks nothing."""
    from PySide6 import QtWidgets  # noqa: PLC0415

    return QtWidgets.QApplication.activeModalWidget()


class Work:
    """``state.json``'s ``work``: the run seen now, or how the last one ended."""

    def __init__(self):
        self.now = dict(files.IDLE)
        self._receipt = self._save = None
        self._seen = time.monotonic()  # history up to here has been looked at

    def forget_end(self):
        """Another file was opened: the last run's end is no longer shown."""
        if self.now["state"] in ("finished", "failed"):
            self.now = dict(files.IDLE)

    def look(self, jobs, history, saves):
        """*jobs*: ``(receipt, cores)`` running; *history*: receipts that ended; *saves*: ``{name: file}``."""
        since, self._seen = self._seen, time.monotonic()
        if self._save is not None and self._save[0] not in saves:
            _name, path, before = self._save
            self._save = None
            self._end("finished" if _stamp(path) not in (None, before) else "failed")
        ended = [r for r in history if r is self._receipt
                 or (r.finished or 0) >= since and r.finished - r.submitted >= RUN_S]
        if ended:
            last = ended[-1]
            if last is not self._receipt:
                self._start(last.command_id, 1, last.finished - last.submitted)
            self._receipt = None
            self._end(outcome_state(last.outcome))
        for receipt, cores in jobs:
            if receipt.state != "queued" and self._seen - receipt.submitted >= RUN_S:
                if receipt is not self._receipt:
                    self._receipt = receipt
                    self._start(receipt.command_id, cores, self._seen - receipt.submitted)
                return
        if self._receipt is None and self._save is None and saves:
            name, path = next(iter(saves.items()))
            self._save = (name, path, _stamp(path))
            self._start("", 1, 0.0, tr("Saving {name}").format(name=os.path.basename(path)))

    def _start(self, command_id, cores, ago, label=""):
        self.now = {"state": "running", "kind": job_kind(command_id), "percent": None, "cores": cores,
                    "label": label or str(command_id).split(".")[-1].replace("_", " ").capitalize(),
                    "started": files.utc(time.time() - ago)}

    def _end(self, state):
        self.now = dict(files.IDLE) if state == "idle" else {
            **self.now, "state": state, "cores": 0, "percent": 100 if state == "finished" else None}


class HostTab:  # pragma: no cover - GUI
    def __init__(self):
        from PySide6 import QtCore, QtWidgets  # noqa: PLC0415

        self._qt = QtCore
        self._shared: set = set()  # files another tab has open too, already said
        self.folder = files.tab_dir()
        self.requests = os.path.join(self.folder, "open") if self.folder else None
        self.work = Work()
        self._stamps: dict = {}    # {document name: (file, its stamp when it was read or written here, modified)}
        self._opening: list = []   # files a request opens
        self._taken: set = set()   # ids answered but not removed (another program holds the file)
        self._front = ("", "")     # the active document's file and label
        self._written, self._written_at, self._writer = None, 0.0, None
        self.timer = QtCore.QTimer()
        self.timer.timeout.connect(self.tick)
        self.timer.start(TICK_MS)
        FoamApp.addDocumentObserver(self)
        QtWidgets.QApplication.instance().aboutToQuit.connect(self.leave)
        if self.requests:
            os.makedirs(self.requests, exist_ok=True)
            self.again = QtCore.QTimer(singleShot=True)
            self.again.timeout.connect(self.take_requests)
            self.watcher = QtCore.QFileSystemWatcher([self.requests])
            self.watcher.directoryChanged.connect(lambda _folder: self.take_requests())
            QtCore.QTimer.singleShot(0, self.tick)

    def leave(self):
        open_files.keep_only(())

    def slotDeletedDocument(self, _doc):  # noqa: N802 - FoamCAD observer slot name
        self._qt.QTimer.singleShot(0, self.sync_files)  # the file is free for another tab at once

    def slotFinishSaveDocument(self, doc, _path):  # noqa: N802 - FoamCAD observer slot name
        self._stamps.pop(doc.Name, None)

    def tick(self):
        self.sync_files()
        if self.folder:
            self.take_requests()
            self.report()

    # -- section 6.6 ---------------------------------------------------------------------------------------
    def sync_files(self):
        """The locks follow the documents: a Save As takes the new file, a closed one is let go."""
        opened = [doc.FileName for doc in _documents() if doc.FileName]
        for path in opened:
            if open_files.take(path):
                self._shared.discard(path)
            elif path not in self._shared:  # a Save As onto it, or a part of an assembly
                self._shared.add(path)
                user_warning(tr("[FoamCAD] {name} is open in another FoamCAD tab too: the one saved last replaces the "
                                "other's changes.\n").format(name=os.path.basename(path)))
        open_files.keep_only([*opened, *open_session.pending_paths()])

    # -- section 4 -----------------------------------------------------------------------------------------
    def take_requests(self):
        for request in files.requests(self.requests):
            if request in self._taken:
                continue
            path, problem = files.read_request(self.requests, request)
            if problem == "later":
                if not self.again.isActive():
                    self.again.start(200)
                continue
            if not problem and _question() is not None:
                problem = "question"
            if not problem and not open_files.take(path):
                problem = "elsewhere"
            code, message = refusal(problem, path) if problem else ("", "")
            try:
                files.answer(self.requests, request, code, message)
            except OSError as exc:  # looked at again in 2 s
                user_warning(tr("[FoamCAD] Erevnaa.AI could not be answered: {reason}\n").format(reason=exc))
                continue
            self._taken.add(request)
            if not problem:
                self._qt.QTimer.singleShot(0, lambda path=path: self.open(path))

    def open(self, path):
        """Open *path* beside the other documents, by the normal way; one that is open comes to the front."""
        doc = open_session._document_for_path(FoamApp, path)
        if doc is not None:
            self.bring_forward(doc)
            return
        try:
            if open_session.open_from_gui(path):
                self._opening.append(path)
                self._qt.QTimer.singleShot(200, self.follow_open)
            else:
                self.opened(path, "done" if FoamApp.openDocument(path) is not None else "failed", "")
        except Exception as exc:  # noqa: BLE001 - the person is told
            self.opened(path, "failed", str(exc))

    def follow_open(self):
        for path in list(self._opening):
            if open_session.request_state(path) != "pending":
                self._opening.remove(path)
                state, _name, reason = open_session.take_request(path)
                self.opened(path, state, reason)
        if self._opening:
            self._qt.QTimer.singleShot(200, self.follow_open)

    def opened(self, path, state, reason):
        if state == "done":
            from .save_driver import add_recent_file  # noqa: PLC0415

            add_recent_file(path)
        elif state == "failed":
            import FoamGui  # noqa: PLC0415
            from PySide6 import QtWidgets  # noqa: PLC0415

            text = tr("{name} could not be opened: {reason}").format(name=os.path.basename(path), reason=reason)
            user_error("[FoamCAD] %s\n" % text)
            box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Warning, "FoamCAD", text, QtWidgets.QMessageBox.Ok,
                                        FoamGui.getMainWindow())
            box.setObjectName("FoamCADHostOpenFailed")
            box.setAttribute(self._qt.Qt.WA_DeleteOnClose)
            box.setModal(False)
            box.show()
        self.tick()

    def bring_forward(self, doc):
        """Show *doc*; when its file was written by another program since, read it again, unless that loses work."""
        import FoamGui  # noqa: PLC0415

        name = doc.Name
        FoamApp.setActiveDocument(name)
        FoamGui.setActiveDocument(name)
        FoamGui.activateView("Gui::View3DInventor", False)
        known = self._stamps.get(name)
        if known is None or known[1] == _stamp(doc.FileName):
            return
        if _modified(doc) or known[2] or name in _saves() or self._jobs(name):
            user_warning(tr("[FoamCAD] {name} was changed on disk. It was not read again, because the open document has "
                            "unsaved changes or is being worked on.\n").format(name=os.path.basename(doc.FileName)))
            return
        from .commands import invoke  # noqa: PLC0415
        from .commands_export import clear_modified_after_revert  # noqa: PLC0415

        def done(result):
            clear_modified_after_revert(name, result)
            self._stamps.pop(name, None)

        invoke("DOC.REVERT", discard_unsaved=True, then=done)

    # -- section 5 -----------------------------------------------------------------------------------------
    @staticmethod
    def _entries():
        from . import job_host  # noqa: PLC0415

        return job_host._HOST[0].entries if job_host._HOST[0] is not None else {}

    def _jobs(self, name=None):
        return [(receipt, entry.scheduler._threads()) for key, entry in self._entries().items()
                if name in (None, key) for receipt, _task in entry.scheduler.jobs()]

    def report(self):
        opening = open_session.active()  # named from the first slice on, but not open yet
        documents = [doc for doc in _documents() if opening is None or doc.Name != opening.name]
        saves = _saves()
        stamps, known = {}, self._stamps
        for doc in documents:
            if doc.FileName:
                was, modified = known.get(doc.Name), _modified(doc)
                keep = was is not None and was[0] == doc.FileName and doc.Name not in saves and not (
                    was[2] and not modified)  # changed and now clean: it was saved here
                stamps[doc.Name] = (doc.FileName, was[1] if keep else _stamp(doc.FileName), modified)
        if {s[0] for s in stamps.values()} - {k[0] for k in known.values()}:
            self.work.forget_end()
        self._stamps = stamps
        self.work.look(self._jobs(), [r for entry in self._entries().values() for r in entry.scheduler.history],
                       {name: FoamApp.getDocument(name).FileName for name in saves if name in FoamApp.listDocuments()})
        active = FoamApp.ActiveDocument
        if active is None or active.Temporary:
            self._front = ("", "")
        elif opening is None or active.Name != opening.name:  # else the one before it stays in front until it is open
            self._front = (active.FileName, active.Label)
        work, question = self.work.now, _question()
        if question is not None and not question.inherits("QProgressDialog"):
            work = {**files.IDLE, "state": "waiting", "label": question.windowTitle()}
        self.write(files.state([doc.FileName for doc in documents if doc.FileName],
                               *self._front, any(_modified(doc) for doc in documents), work))

    def write(self, body):
        """On its own thread: a slow or locked disk never holds the window."""
        since = time.monotonic() - self._written_at
        beat = self.work.now["state"] == "running" and since >= BEAT_S
        if since < 0.9 * TICK_MS / 1000 or (body == self._written and not beat):
            return
        if self._writer is not None and self._writer.is_alive():
            return

        def work():
            try:
                files.write_state(self.folder, body, time.time())
                self._written, self._written_at = body, time.monotonic()
            except OSError:  # Erevnaa.AI is reading it: again in 2 s
                pass

        self._writer = threading.Thread(target=work, name="FoamCAD-host-state", daemon=True)
        self._writer.start()


_TAB = [None]


def install():  # pragma: no cover - GUI
    """Start this window's part, once; None when no variable asks for it."""
    if _TAB[0] is None and (open_files.active() or files.tab_dir()):
        _TAB[0] = HostTab()
    return _TAB[0]
