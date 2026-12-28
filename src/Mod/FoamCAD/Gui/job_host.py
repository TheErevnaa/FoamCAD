# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI half of the PLAN-019 P3 scheduler: one scheduler per document over one application worker pool, the job bar
and the job list.

2D.2a (PLAN-021): the pool (`Host/worker_pool.py`, at least two workers) starts with the GUI (`install_workers`) and
lives as long as the application. Each document is a lane of it (`WorkerPool.lane`): its executor's messages go to
that document's replica in each worker. A background warmer (`_warm`, a timer turn, never a wait) copies every open
document, saved or not, to `WARM_COPIES` workers and keeps those copies current as revisions land, so a command's
first dispatch finds a worker that already holds the document.

`submit(doc, facade, command, then)` hands a command to the document's `foamcad.sched.Scheduler` and returns its
`Receipt`. Workers are subprocess replicas (`Host/worker_pool.py`); their answers are posted to the GUI thread through
a queued signal, so every commit happens on the owner thread with the history observer suspended, as in `invoke`.

Execution mode (`mode()`): `FOAMCAD_EXECUTION=inline` (the debug flag) runs every command on the GUI thread as
before; `scheduled` routes through the scheduler. `Gui/commands.invoke(then=)` is the one caller.

Widgets are stock Qt only: `FoamCADJobBar` (a permanent status-bar widget: a busy `QProgressBar`, a label and a cancel
`QToolButton` with Qt's standard icon) and `FoamCADJobList` (a `QListWidget` popup listing running and queued jobs).
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtWidgets
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

_MODULE = Path(__file__).resolve().parents[1]
#: Bumped whenever the set of busy objects changes; the tree state cache keys on it (native_tree_states.state_key).
GENERATION = [0]
#: BUG-2248: how long quitting waits for the pool's folder to be deleted (a leftover is swept at the next start).
DISCARD_WAIT_S = 5.0


def mode() -> str:
    """"scheduled" (the default) or "inline" (env FOAMCAD_EXECUTION=inline, the debug flag)."""
    return "inline" if os.environ.get("FOAMCAD_EXECUTION", "scheduled").strip().lower() == "inline" else "scheduled"


class _Owner(QtCore.QObject):
    """Marshals callables from any thread onto the GUI thread (queued signal)."""
    call = QtCore.Signal(object)

    def __init__(self):
        super().__init__()
        self.call.connect(lambda fn: fn(), QtCore.Qt.QueuedConnection)


#: Workers that hold a copy of each open document (2D.2a); fewer when the pool is smaller.
WARM_COPIES = 2
#: BUG-4810: a document whose file is larger than this keeps one copy, and one that is not the active document and ran
#: no command for so many seconds keeps none (a copy of a 1.7 MB file with 16,000 faces took 70 MB in its worker).
ONE_COPY_BYTES = 10 * 1024 * 1024
IDLE_COPY_S = 600.0
#: Interval of the background warmer turn (ms).
WARM_INTERVAL_MS = 250
#: BUG-2525: what `keep_warm` returns when a document's copies need no further turn until something changes.
WARM_SETTLED = ("warm", "gave up", "unsupported", "refused")
#: BUG-4500: how long a background copy slice waits before it looks at the display pipeline again (ms).
YIELD_MS = 20
#: BUG-4500 (run 6h): how long the copy still waits after the display queue drains (s): the first full render of the
#: new mesh comes right after it (plate900: one 42-47 ms pass), and a slice in that turn took it to 51-62 ms.
SETTLE_S = 0.3
_last_busy = [float("-inf")]


def _display_busy(now=time.perf_counter, pending=None) -> bool:
    try:
        if pending is None:
            import PartGui  # noqa: PLC0415

            stats = PartGui.displayStats()
            pending = stats.get("pending", 0) + stats.get("adopting", 0)
    except Exception:  # noqa: BLE001 - no PartGui: nothing to yield to
        return False
    t = now()
    if pending > 0:
        _last_busy[0] = t
        return True
    return t - _last_busy[0] < SETTLE_S


def background_schedule(fn, busy=_display_busy, later=QtCore.QTimer.singleShot) -> None:
    """BUG-4500 (lane H run 6g sampler): the warmer's replica copy is written in 8 ms slices on the GUI thread, and
    while a shape was being shown a slice landed in the same event-loop turn as an adopt step and a render, which
    made the 19-32 ms stalls of the pavilion cold show. A slice of this background copy now waits while the display
    pipeline has work queued or building, and for SETTLE_S after it drains."""
    def run():
        if busy():
            later(YIELD_MS, run)
            return
        fn()

    later(2, run)


#: PLAN-038 F-17-4: how often a waiting result looks whether the user's dialog has ended (ms).
DIALOG_POLL_MS = 100


def dialog_holds_transaction() -> bool:
    """F-17-4: whether a dialog of the user is open with a transaction to accept or cancel. A transaction is one for
    the whole application, so a command that lands in any document would commit it. A sketch in edit is no such dialog:
    its tools are commands themselves and land in it (BUG-4314)."""
    if FoamApp.getActiveTransaction() is None and not any(
            d.HasPendingTransaction for d in FoamApp.listDocuments().values()):
        return False
    if QtWidgets.QApplication.activeModalWidget() is not None:
        return True
    if not FoamGui.Control.activeDialog():
        return False
    draft = getattr(FoamApp, "activeDraftCommand", None)
    if draft is not None and type(draft).__name__ != "Edit":
        return False    # a Draft tool that stays open draws through commands: each must land before the next use
    for name in FoamApp.listDocuments():
        gui = FoamGui.getDocument(name)
        view = gui.getInEdit() if gui is not None else None
        edited = getattr(view, "Object", None)   # an assembly's view provider has none
        if edited is not None and edited.isDerivedFrom("Sketcher::SketchObject"):
            return False
    return True


def open_dialog() -> str:
    """F-29-1: the title of the dialog that `dialog_holds_transaction` speaks of, or ""."""
    if not dialog_holds_transaction():
        return ""
    box = QtWidgets.QApplication.activeModalWidget()
    titles = [box.windowTitle()] if box is not None else [
        w.property("headerText") for w in FoamGui.getMainWindow().findChildren(QtWidgets.QWidget)
        if w.inherits("Gui::TaskView::TaskBox") and w.isVisible()]
    active = FoamApp.getActiveTransaction()
    return next((title for title in (*titles, active[0] if active else "") if title), "untitled")


def _label(doc_name) -> str:
    doc = FoamApp.listDocuments().get(doc_name)
    return doc.Label if doc is not None else doc_name


class _Entry:
    def __init__(self, doc_name, scheduler, pool):
        self.doc_name, self.scheduler, self.pool = doc_name, scheduler, pool
        self.used = time.monotonic()

    def copies(self, doc) -> int:
        """BUG-4810: how many workers keep a copy of the document now."""
        now = time.monotonic()
        if doc is FoamApp.ActiveDocument or self.scheduler._running or self.scheduler._queue:
            self.used = now
        if now - self.used > IDLE_COPY_S:
            return 0
        try:
            return 1 if os.path.getsize(doc.FileName) > ONE_COPY_BYTES else WARM_COPIES
        except OSError:     # not saved yet
            return WARM_COPIES


def _unsaved(doc) -> bool:
    """Whether an open document differs from its file; one that has no window is only known to be as it was opened."""
    gui = FoamGui.getDocument(doc.Name)
    return int(doc.ChangeSeq) > 0 and (gui is None or bool(gui.Modified))


def say_runs_here(doc, why) -> None:
    """BUG-4773: say in the status bar that commands of this document hold the window, and why."""
    from .result_text import reason_text  # noqa: PLC0415

    text = tr("Commands of {label} hold the window while they run: {why}. Save the linked files to avoid this.").format(
        label=doc.Label, why=reason_text(why))
    FoamApp.Console.PrintLog("[FoamCAD] %s\n" % text)
    from .statusbar import say  # noqa: PLC0415

    say(text, 10000)


def links_ready(doc) -> bool:
    """BUG-4773: whether workers can stand for a document that links to other files (True for one that does not)."""
    from foamcad.replica.linked_files import linked_documents  # noqa: PLC0415

    if not linked_documents(doc):
        return True
    entry = host().entries.get(doc.Name)
    return entry is not None and entry.scheduler.executor.link_state()[0] == "ready"


def pool_size() -> int:
    """At least two workers; FOAMCAD_POOL_MAX caps it (default 4) and the core budget bounds it (BUG-2244)."""
    from foamcad.compute import budget  # noqa: PLC0415

    try:
        cap = max(1, int(os.environ.get("FOAMCAD_POOL_MAX", "4")))
    except ValueError:
        cap = 4
    return budget.pool_workers(most=cap)


class JobHost:
    def __init__(self):
        self.owner = _Owner()
        self.entries: dict = {}
        self.bar = None
        self.label = self.progress = self.cancel_button = self.list = None
        self._observer = None
        self.pool = None          # the application pool (2D.2a), started by `start_pool`
        self._lanes = 0
        self._warmer = None
        self._warm_quiet = False  # BUG-2525: the last warmer turn found nothing to do
        self._dialog_waits: list = []   # F-17-4: (document name, call) of what waits for a dialog to end
        self._dialog_timer = None
        self.dropping: set = set()      # F-17-2: documents given up with Close and Drop, until their questions are done
        self.warm_log: list = []  # (time, document, what keep_warm started) for evidence, newest last

    # -- the application pool (2D.2a) ---------------------------------------------------------------------
    def start_pool(self):
        """Start the application's workers once; they live until `shutdown`. Never waits for them."""
        if self.pool is not None:
            return self.pool
        import tempfile  # noqa: PLC0415
        import threading  # noqa: PLC0415
        from Host.worker_pool import WorkerPool, root_prefix, sweep_stale_roots  # noqa: PLC0415

        exe = Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe"
        # BUG-2552: the supervisor passes workers an allowlisted environment, so the test delay hooks
        # (worker_facade.run_task) are forwarded explicitly when set.
        hooks = {k: os.environ[k] for k in ("FOAMCAD_PREVIEW_DELAY_S", "FOAMCAD_TASK_DELAY_S") if k in os.environ}
        # BUG-2248: the folder names this process, and folders of earlier sessions whose owner is gone are swept
        # in the background (a crashed or killed session never ran `shutdown`).
        threading.Thread(target=sweep_stale_roots, args=(tempfile.gettempdir(),), name="FoamCAD-pool-root-sweep",
                         daemon=True).start()
        self.pool = WorkerPool(tempfile.mkdtemp(prefix=root_prefix()), exe, _MODULE, dict(os.environ), pool_size(),
                               extra_env=hooks)
        self.pool.start()
        self._install_observer()
        if self._warmer is None:
            self._warmer = QtCore.QTimer()
            self._warmer.setInterval(WARM_INTERVAL_MS)
            self._warmer.timeout.connect(self._warm)
            self._warmer.start()
            from .idle_gate import manage  # BUG-2525: asleep while idle once every copy is warm and no job runs

            manage(self._warmer, quiet=lambda: self._warm_quiet)
        return self.pool

    def _warm(self):
        """One warmer turn: every open document gets a scheduler, and each keeps its worker copies current."""
        self._warm_quiet = False
        quiet = not self._tick()
        if self.pool is not None:   # BUG-4809: a worker that is old or has grown large is replaced between tasks
            lanes = [e.scheduler.executor for e in self.entries.values()]
            worn = self.pool.replace_worn({name for lane in lanes for name in lane.priming})
            for lane in lanes:
                if worn in lane.preview_slots:
                    lane.preview_slots.remove(worn)      # its copy went with it (as after a cancel, BUG-2453)
        try:
            documents = FoamApp.listDocuments()
        except Exception:  # noqa: BLE001 - the application is going away
            return
        for name, doc in documents.items():
            try:
                if doc.Temporary:
                    continue
                if doc.Restoring or doc.HasPendingTransaction:
                    quiet = False
                    continue        # mid-edit: the copy is brought up to date on a later turn
                gui = FoamGui.getDocument(name)
                if gui is not None and gui.getInEdit() is not None:
                    quiet = False
                    continue
                entry = self.entries.get(name)
                if entry is None or entry.scheduler.facade.document is not doc:
                    from .commands import session_if_ready  # noqa: PLC0415
                    facade = session_if_ready(doc)
                    if facade is None:
                        continue    # BUG-4523: its history is restoring in slices; a later turn starts the copy
                    entry = self.entry_for(doc, facade)
                    from .preview_jobs import warm_on_open  # noqa: PLC0415
                    warm_on_open(doc, entry.scheduler.facade)   # Q-A8: legacy bodies' repairs start at the open
                done = entry.scheduler.executor.keep_warm(background_schedule, entry.copies(doc), self._load)
                if done not in WARM_SETTLED:
                    quiet = False
                if done not in ("warm", "priming", "gave up"):
                    self.warm_log.append((QtCore.QTime.currentTime().toString("hh:mm:ss.zzz"), name, done))
                    del self.warm_log[:-200]
            except Exception as exc:  # noqa: BLE001 - a head start only; the command then pays its own sync
                FoamApp.Console.PrintLog("[FoamCAD] worker copy of %s not kept: %s: %s\n"
                                         % (name, type(exc).__name__, exc))
        self._warm_quiet = quiet

    def _load(self, slot_name) -> int:
        """How many documents slot `slot_name`'s worker holds a copy of (the warmer spreads copies)."""
        return sum(1 for e in self.entries.values() if e.scheduler.executor._holding(slot_name))

    def _admit_all(self):
        """A worker freed by one document can run another document's queued task (the pool is shared)."""
        for entry in list(self.entries.values()):
            entry.scheduler._admit()

    # -- scheduler per document ---------------------------------------------------------------------------
    def entry_for(self, doc, facade) -> _Entry:
        entry = self.entries.get(doc.Name)
        if entry is not None and entry.scheduler.facade is facade:
            return entry
        if entry is not None:
            self.close_document(doc.Name)
        from foamcad.replica.changeset_api import FoamAppApi  # noqa: PLC0415
        from foamcad.sched.pool_executor import PoolExecutor  # noqa: PLC0415
        from foamcad.sched.scheduler import Scheduler  # noqa: PLC0415

        self._lanes += 1
        pool = self.start_pool().lane("d%d" % self._lanes)
        name = doc.Name

        def post(fn):
            self.owner.call.emit(lambda: self._on_owner(name, fn))

        from .history_observer import prime_adopted, suspend  # noqa: PLC0415
        from foamcad.sched.adopt import POST_APPLY  # noqa: PLC0415

        if prime_adopted not in POST_APPLY:  # BUG-2349: no BREP export of an adopted shape on the GUI thread
            POST_APPLY.append(prime_adopted)
        if attach_adopted_views not in POST_APPLY:  # BUG-2632: an adopted feature gets its double-click panel
            POST_APPLY.append(attach_adopted_views)
        from .draw_session import redraw_sketch_in_edit  # noqa: PLC0415

        if redraw_sketch_in_edit not in POST_APPLY:  # BUG-4314: the sketch in edit draws routed geometry
            POST_APPLY.append(redraw_sketch_in_edit)

        def defer(seconds, fn):     # the deadline reap of an abandoned preview (scheduler `_reap_at_deadline`)
            QtCore.QTimer.singleShot(int(seconds * 1000.0) + 1, lambda: self._on_owner(name, fn))

        scheduler = Scheduler(facade, PoolExecutor(FoamAppApi(FoamApp), pool), post=post,
                              suspend=lambda d: suspend(d), defer=defer)
        scheduler.listeners.append(lambda: self.owner.call.emit(self._refresh))
        scheduler.listeners.append(lambda: self.owner.call.emit(self._admit_all))
        # BUG-4381: a preview's report or a released claim frees a shared worker without a listener call
        scheduler.executor.slot_freed = lambda: self.owner.call.emit(self._admit_all)
        scheduler.executor.background_schedule = background_schedule  # BUG-4500: the repair warm-up's copy yields
        from .drawing_ready import pinned_hold  # noqa: PLC0415

        # BUG-4262: a drawing operation run in this process waits, without blocking, for views TechDraw is still drawing
        scheduler.pinned_hold = pinned_hold(doc)
        scheduler.edit_hold = lambda again: self._wait_for_dialog(name, again)
        scheduler.executor.master.linked.modified = _unsaved        # BUG-4773
        scheduler.notice = lambda why, doc=doc: say_runs_here(doc, why)
        entry = self.entries[doc.Name] = _Entry(name, scheduler, pool)
        return entry

    def _wait_for_dialog(self, doc_name, again) -> bool:
        """F-17-4: True when `again` waits for the dialog of the user; it is called once that has ended."""
        if not dialog_holds_transaction() and not self._closing(doc_name):
            return False
        if not self._dialog_waits:
            from .statusbar import say  # noqa: PLC0415

            say(tr("A command waits until the open dialog is closed."), 10000)
        self._dialog_waits.append((doc_name, again))
        self._look_for_dialog_end()
        return True

    def _closing(self, doc_name) -> bool:
        """Whether `doc_name` was given up with Close and Drop and a question (its save, the next document) is open."""
        return doc_name in self.dropping and QtWidgets.QApplication.activeModalWidget() is not None

    def drop_on_close(self, doc_name):
        """F-17-2: no result lands in `doc_name` while the questions of its closing are open. Its commands end with
        the document (`close_document`); when a question is cancelled they go on."""
        self.dropping.add(doc_name)
        self._look_for_dialog_end()

    def _look_for_dialog_end(self):
        if self._dialog_timer is None:
            self._dialog_timer = QtCore.QTimer()
            self._dialog_timer.timeout.connect(self._dialog_ended)
        self._dialog_timer.start(DIALOG_POLL_MS)

    def _dialog_ended(self):
        # not through `defer`: each look would end a run of native edits in the history (`history_observer.suspend`)
        if dialog_holds_transaction() or any(self._closing(name) for name in self.dropping):
            return
        self.dropping.clear()    # closed by now, or the save question was cancelled: its commands go on
        self._dialog_timer.stop()
        waits, self._dialog_waits = self._dialog_waits, []
        for doc_name, again in waits:
            self._on_owner(doc_name, again)

    def _on_owner(self, doc_name, fn):
        doc = FoamApp.getDocument(doc_name) if doc_name in FoamApp.listDocuments() else None
        if doc is None or dialog_holds_transaction():
            fn()    # F-29-1: `suspend` would make a revision of what the open dialog has changed so far; no result lands
            return
        from .history_observer import suspend  # noqa: PLC0415
        with suspend(doc):
            fn()

    def _install_observer(self):
        if self._observer is None:
            host = self

            class _Close:
                def slotDeletedDocument(self, doc):  # noqa: N802 - FoamCAD observer slot name
                    entry = host.entries.get(doc.Name)
                    if entry is not None and getattr(entry.scheduler.facade, "_reverting", False):
                        return  # BUG-2538 / NEW-13: DOC.REVERT reloads the document in place, from this lane
                    host.close_document(doc.Name)

            self._observer = _Close()
            FoamApp.addDocumentObserver(self._observer)

    def close_document(self, doc_name):
        entry = self.entries.pop(doc_name, None)
        if entry is not None:
            try:
                entry.scheduler.document_closed()
                entry.scheduler.shutdown()     # closes the lane: the workers drop their copies; nothing waits
            finally:
                GENERATION[0] += 1
                self._refresh()

    def shutdown(self):
        for name in list(self.entries):
            self.close_document(name)
        if self._warmer is not None:
            from .idle_gate import release  # noqa: PLC0415 - BUG-2525: activity must not start it again

            release(self._warmer)
            self._warmer.stop()
            self._warmer = None
        pool, self.pool = self.pool, None
        if pool is not None:
            pool.close()
            # BUG-2248: wait for the foamcad-sched-* folder to go; a daemon thread left alone dies at exit with it
            pool.discard_root(DISCARD_WAIT_S, wait=True)

    def submit(self, doc, facade, command, then=None, **options):
        entry = self.entry_for(doc, facade)
        self.ensure_widgets()
        return entry.scheduler.submit(command, then=then, **options)

    def submit_preview(self, document, facade, command_id, params, then):
        """PLAN-019 P5: the exact preview of `command_id` on a worker replica, away from the GUI thread.

        Never blocks. `then(result, scope)` runs on the GUI thread with the `geometry-preview` artifacts (`scope`:
        the object names to hide under the overlay, None for all); a cancelled preview calls `then(None, None)`.
        The returned handle has an idempotent `cancel()`. No journal entry, no undo step, no job-bar entry."""
        from uuid import uuid4  # noqa: PLC0415
        from foamcad.facade import Actor, Command, Source  # noqa: PLC0415

        entry = self.entry_for(document, facade)
        command = Command(command_id=command_id, actor=Actor.USER, source=Source.GUI, expected_revision=facade.head,
                          idempotency_key="preview-" + uuid4().hex, params=params)
        return entry.scheduler.submit_preview(command, then=then)

    def warm_repairs(self, document, facade, names, limit=None):
        """BUG-3762: repair the named legacy bodies on a worker now, into the shared repair cache, so the commit of the
        edit the open tool makes finds the repair done (or waits for its rest) instead of paying it cold (25-35 s on
        VentSmall). A preview-lane task (`task_preview.WARM_COMMAND`): no journal entry, no undo step, and no Enter or
        newer value cancels it; once long it is listed in the job bar, whose Cancel ends it, and closing the document
        ends it. ``limit``: stop after that many repairs (Q-A8, the document-open warm-up)."""
        from uuid import uuid4  # noqa: PLC0415
        from foamcad.facade import Actor, Command, Source  # noqa: PLC0415
        from foamcad.replica.task_preview import WARM_COMMAND  # noqa: PLC0415

        entry = self.entry_for(document, facade)
        command = Command(command_id=WARM_COMMAND, actor=Actor.USER, source=Source.GUI, expected_revision=facade.head,
                          idempotency_key="warm-" + uuid4().hex,
                          params=dict({"bodies": list(names)}, **({} if limit is None else {"limit": int(limit)})))
        return entry.scheduler.submit_preview(command)

    def prime_preview(self, document, facade) -> str:
        """BUG-2256: at tool open, create the document's worker pool and warm a replica for the first handle preview,
        so that preview does not pay pool creation and a whole-document snapshot on the GUI thread. The snapshot is
        written in 8 ms slices on later event-loop turns (`SlicedSnapshot`); a file-backed document needs no snapshot.
        Never raises: the first preview then does its own one-time work as before."""
        try:
            entry = self.entry_for(document, facade)
            executor = entry.scheduler.executor
            return executor.prime_slot(lambda fn: QtCore.QTimer.singleShot(2, fn))
        except Exception as exc:  # noqa: BLE001 - a head start only
            log = getattr(getattr(FoamApp, "Console", None), "PrintLog", None)
            if log is not None:
                log("[FoamCAD] preview replica not primed: %s: %s\n" % (type(exc).__name__, exc))
            return "failed"

    def busy_labels(self, doc) -> set:
        entry = self.entries.get(doc.Name)
        if entry is None:
            return set()
        names = entry.scheduler.busy_objects()
        if "*" in names:
            return {(o.Label or o.Name) for o in doc.Objects}
        return {(doc.getObject(n).Label if doc.getObject(n) is not None else n) for n in names}

    def jobs(self) -> list:
        rows = []
        for entry in self.entries.values():
            for receipt, task in entry.scheduler.jobs():
                rows.append((entry, receipt, task))
        return rows

    def previews(self) -> list:
        """D2 (BUG-3756/3757): previews that take long, listed in the job bar after the jobs, with the same Cancel."""
        from .stall_monitor import PREVIEW_JOB_S  # noqa: PLC0415
        return [(entry, receipt, task) for entry in self.entries.values()
                for receipt, task in entry.scheduler.long_previews(PREVIEW_JOB_S)]

    def _tick(self):
        """A warmer turn: the bar's seconds run on, and a preview that became long (or ended) is shown (or gone).
        Returns whether the bar had anything to show."""
        rows = self.jobs() + self.previews()
        if rows:
            self.ensure_widgets()
        if self.bar is not None and (rows or self.bar.isVisible()):
            self._show_rows(rows)
        return bool(rows) or (self.bar is not None and self.bar.isVisible())

    # -- job bar / job list (stock widgets) ---------------------------------------------------------------
    def ensure_widgets(self):
        if self.bar is not None:
            return
        main = FoamGui.getMainWindow()
        bar = QtWidgets.QWidget(main)
        bar.setObjectName("FoamCADJobBar")
        layout = QtWidgets.QHBoxLayout(bar)
        layout.setContentsMargins(4, 0, 4, 0)
        self.label = QtWidgets.QToolButton(bar)
        self.label.setObjectName("FoamCADJobBarLabel")
        self.label.setAutoRaise(True)
        self.label.setToolTip(tr("Running and queued background operations"))
        self.progress = QtWidgets.QProgressBar(bar)
        self.progress.setObjectName("FoamCADJobBarProgress")
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(90)
        self.progress.setTextVisible(False)
        self.cancel_button = QtWidgets.QToolButton(bar)
        self.cancel_button.setObjectName("FoamCADJobBarCancel")
        self.cancel_button.setIcon(main.style().standardIcon(QtWidgets.QStyle.SP_DialogCancelButton))
        self.cancel_button.setToolTip(tr("Cancel the running background operation"))
        self.cancel_button.clicked.connect(self._cancel_first)
        for w in (self.label, self.progress, self.cancel_button):
            layout.addWidget(w)
        self.list = QtWidgets.QListWidget(main)
        self.list.setObjectName("FoamCADJobList")
        self.list.setWindowFlags(QtCore.Qt.Popup)
        self.list.itemClicked.connect(lambda _item: self.list.hide())
        self.label.clicked.connect(self._show_list)
        bar.setVisible(False)
        main.statusBar().addPermanentWidget(bar)
        self.bar = bar

    def _show_list(self):
        self._refresh()
        if self.list.count():
            self.list.move(self.label.mapToGlobal(QtCore.QPoint(0, -self.list.sizeHintForRow(0) * self.list.count() - 8)))
            self.list.resize(320, self.list.sizeHintForRow(0) * self.list.count() + 8)
            self.list.show()

    @staticmethod
    def _next_to_cancel(rows):
        """F-17-3: the row the Cancel button takes: the first of the active document, else the first of all."""
        active = FoamApp.ActiveDocument.Name if FoamApp.ActiveDocument is not None else ""
        return next((row for row in rows if row[0].doc_name == active), rows[0] if rows else None)

    def _cancel_first(self):
        row = self._next_to_cancel(self.jobs() + self.previews())
        if row is not None:
            row[1].cancel()

    def _refresh(self):
        GENERATION[0] += 1
        if self.bar is None:
            return
        self._show_rows(self.jobs() + self.previews())
        self._repaint_tree()

    def _show_rows(self, rows):
        running = sum(1 for _e, r, _t in rows if r.state == "running")
        self.bar.setVisible(bool(rows))
        seconds = max((int(r.elapsed) for _e, r, _t in rows), default=0)
        self.label.setText(tr("%d running, %d queued") % (running, len(rows) - running)
                           + ("  %d s" % seconds if seconds else ""))
        several = len({e.doc_name for e, _r, _t in rows}) > 1
        self.cancel_button.setToolTip(
            tr("Cancel the background operation of {name}").format(name=_label(self._next_to_cancel(rows)[0].doc_name))
            if several else tr("Cancel the running background operation"))
        self.list.clear()
        for entry, receipt, task in rows:
            place = "%s: " % _label(entry.doc_name) if several else ""
            name = receipt.command_id.split(".")[-1].capitalize() if receipt.command_id else "?"
            if receipt.command_id == "FOAMCAD.REPAIR.WARM":  # BUG-3762: `warm_repairs`
                self.list.addItem("%s%s  %s" % (place, tr("Repairing a legacy body ahead of the edit"), receipt.state))
                continue
            state = tr("waits for the open dialog") if task.extra.get("edit_hold") else receipt.state
            self.list.addItem("%s%s  %s" % (place, tr("%s preview") % name if task.kind == "preview" else name, state))

    def _repaint_tree(self):
        try:
            for widget in FoamGui.getMainWindow().findChildren(QtWidgets.QTreeWidget):
                widget.viewport().update()
        except Exception:  # noqa: BLE001 - a repaint hint never blocks a job
            pass


_HOST = [None]


def host() -> JobHost:
    if _HOST[0] is None:
        _HOST[0] = JobHost()
    return _HOST[0]


def _view_provider(obj):
    """The view provider class a FoamCAD feature gets when its operation runs in this process, or None."""
    from foamcad.cad.surface_utils import VIEW_PROVIDERS  # noqa: PLC0415

    kind = type(getattr(obj, "Proxy", None)).__name__
    if kind == "SurfaceThickenFeature":
        return VIEW_PROVIDERS.get("CAD.SURFACE.THICKEN")
    if kind == "ReplayFeature":
        return VIEW_PROVIDERS.get("CAD.SOLID_FEATURE")
    if kind == "FusedArray":
        from draftviewproviders.view_array import ViewProviderDraftArray  # noqa: PLC0415

        return ViewProviderDraftArray
    return None


def attach_adopted_views(facade, child, result):
    """`foamcad.sched.adopt.POST_APPLY` hook (BUG-2632): give the objects a worker created or modified the view
    providers their operation attaches in process (`surface_utils._finish`, `feature_common`, `features._array`,
    `assembly_operations._attach_native_view`). A worker has no view objects and a change set carries none, so an
    adopted Thicken or solid feature had no double-click / Edit panel, an array no Draft provider and a joint none."""
    document = getattr(facade, "_document", None)
    if document is None:
        return []
    objects = []
    for ref in (*getattr(result, "created", ()), *getattr(result, "modified", ())):
        obj = document.getObject(ref.identifier) if getattr(ref, "kind", "object") == "object" else None
        if obj is not None:
            objects.append(obj)
    attached = []
    for obj in objects:
        view = getattr(obj, "ViewObject", None)
        try:
            provider = _view_provider(obj) if view is not None else None
            if provider is None or isinstance(getattr(view, "Proxy", None), provider):
                continue
            from foamcad.cad.appearance_style import keep_look  # noqa: PLC0415

            proxy = keep_look(view, lambda: provider(view))  # BUG-3770: a coloured Scale result stays coloured
            # BUG-2350: `rebind_proxies` already gave the view Proxy 0, so this assignment does not call attach
            if not hasattr(proxy, "Object") and callable(getattr(proxy, "attach", None)):
                proxy.attach(view)
            if callable(getattr(proxy, "resetColors", None)):  # the Draft array provider, as `features._array`
                proxy.resetColors(view)
            attached.append(obj.Name)
        except Exception:  # noqa: BLE001 - a view provider is cosmetic; the adopted feature stands
            continue
    joints = [obj for obj in objects if type(getattr(obj, "Proxy", None)).__name__ in ("Joint", "GroundedJoint")]
    if joints:  # only then: the repair imports the Assembly module
        from foamcad.cad.assembly_operations import repair_joint_views  # noqa: PLC0415

        attached.extend(repair_joint_views(joints))
    return attached


#: BUG-2648 evidence: seconds `warm_first_submit` took at start (one entry per run)
FIRST_SUBMIT_WARMED: list = []


def _warm_first_submit():
    from foamcad.sched.scheduler import warm_first_submit  # noqa: PLC0415

    try:
        from . import viewprovider  # noqa: F401, PLC0415 - commands._decorate_direct_edits, after each commit
        FIRST_SUBMIT_WARMED.append(warm_first_submit())
    except Exception as exc:  # noqa: BLE001 - a head start only; the first command then loads it itself
        FoamApp.Console.PrintLog("[FoamCAD] first-submit tables not preloaded: %s: %s\n" % (type(exc).__name__, exc))


def install_workers():
    """GUI start (2D.2a): start the application's worker pool and its background warmer, and (BUG-2648) load the
    tables the first routed command reads from disk on an idle turn, not on that command's turn. BUG-2653: and read
    the modules the ribbon imports on a first click into the file cache, on a background thread. BUG-4908: all of it
    once the window can be used; a job before that starts the pool itself (`entry_for`)."""
    from .startup_turns import when_usable  # noqa: PLC0415

    when_usable(_start_workers, first=True)


def _start_workers():
    from . import import_prefetch  # noqa: PLC0415

    import_prefetch.start()
    if mode() == "scheduled":
        host().start_pool()
        QtCore.QTimer.singleShot(0, _warm_first_submit)


def yield_priming(doc_name, reason) -> int:
    """BUG-2597: end the worker copies the warmer is writing in slices (a save-copy session), so a save or a recovery
    checkpoint of `doc_name` can open one; the warmer starts them again later. Returns how many were ended.
    BUG-4773: of every document, as the program has one such session: the copy of a linked file, open beside
    `doc_name`, sent its save to the window's thread."""
    ended = 0
    for entry in list(_HOST[0].entries.values()) if _HOST[0] is not None else ():
        end = getattr(getattr(entry, "scheduler", None), "executor", None)
        end = getattr(end, "yield_priming", None)
        ended += end(reason) if callable(end) else 0
    return ended


def in_flight(doc_name) -> list:
    """Receipts of `doc_name`'s running, then queued, commands (PERF r7: FoamCAD Paste waits for them)."""
    entry = _HOST[0].entries.get(doc_name) if _HOST[0] is not None else None
    return [receipt for receipt, _task in entry.scheduler.jobs()] if entry is not None else []


def _jobs_of(doc_name) -> list:
    entry = _HOST[0].entries.get(doc_name) if _HOST[0] is not None else None
    return entry.scheduler.jobs() if entry is not None else []


def _undo_steps_in_flight(doc_name) -> list:
    """F-35-1: (receipt, task) of the commands in flight that will each be an undo step, newest first, down to the last
    undo or redo that waits. With a sketch of the document open, only those that change this sketch: the undo there is
    the sketch's own."""
    from foamcad.facade.dispatch import NO_UNDO_OPERATIONS, READ_ONLY_OPERATIONS  # noqa: PLC0415
    from foamcad.facade.envelope import ExecutionMode  # noqa: PLC0415
    from foamcad.facade.history import FACADE_LEVEL, REDO, UNDO  # noqa: PLC0415

    jobs = _jobs_of(doc_name)
    sketch = _sketch_in_edit(doc_name) if jobs else ""
    steps = []
    for receipt, task in sorted(jobs, key=lambda job: job[0].task_id, reverse=True):
        if receipt.command_id in (UNDO, REDO):
            break
        if (task.command.mode is ExecutionMode.EXECUTE
                and receipt.command_id not in FACADE_LEVEL | NO_UNDO_OPERATIONS | READ_ONLY_OPERATIONS
                and (not sketch or task.footprint.whole_write or sketch in task.footprint.writes)):
            steps.append((receipt, task))
    return steps


def _sketch_in_edit(doc_name) -> str:
    gui = FoamGui.getDocument(doc_name)
    edited = getattr(gui.getInEdit() if gui is not None else None, "Object", None)
    return edited.Name if edited is not None and edited.isDerivedFrom("Sketcher::SketchObject") else ""


def _step_name(command) -> str:
    from foamcad.facade.dispatch import undo_label_for  # noqa: PLC0415

    return undo_label_for(command.command_id, command.params)


def _plain(name) -> str:
    return name.removeprefix("FoamCAD: ")


def steps_in_flight(doc_name) -> list:
    """F-35-1: asked by `Gui::Document::getUndoVectorInFlight`: what Undo takes back first, for its list and its state."""
    return [_step_name(task.command) for _receipt, task in _undo_steps_in_flight(doc_name)]


#: F-35-1: True while the step of `request_history` runs in its view: that view asks again and must be let through.
_STEPPING = [False]


def waiting_text(doc_name, receipt) -> str:
    """BUG-5236: why `receipt` has not started: the command of the same objects that runs before it, or ""."""
    if receipt.state != "queued":
        return ""
    jobs = _jobs_of(doc_name)
    mine = next((task for other, task in jobs if other is receipt), None)
    ahead = next(((other, task) for other, task in jobs if mine is not None and other.state == "running"
                  and task.footprint.conflicts_with(mine.footprint)), None)
    if ahead is None:
        return ""
    return tr("{name} waits: {other} has been running for {seconds} s. To stop {other}, click the cancel button in the "
              "status bar.").format(name=_plain(_step_name(receipt.command)), other=_plain(_step_name(ahead[1].command)),
                                    seconds=int(ahead[0].elapsed))


#: BUG-5236: how long a command may wait for another one before the window says so (ms).
WAIT_NOTICE_MS = 3000


def when_waiting(doc_name, receipt, show) -> None:
    """BUG-5236: `show(text)` once when `receipt` still waits for another command after WAIT_NOTICE_MS."""
    def look():
        text = waiting_text(doc_name, receipt)
        if text:
            show(text)
    if not receipt.done:
        QtCore.QTimer.singleShot(WAIT_NOTICE_MS, look)


def script_refusal(doc_name) -> str:
    """F-35-1: asked by `App.Document.undo()` and `redo()` of a script: why not now, or ""."""
    from foamcad.facade.history import OWN_STEP  # noqa: PLC0415

    jobs = [] if _STEPPING[0] or OWN_STEP[0] else _jobs_of(doc_name)
    return "" if not jobs else tr(
        "{name} is still running in {document}. Undo and redo are possible when it has finished.").format(
            name=_plain(_step_name(jobs[0][1].command)), document=_label(doc_name))


def request_history(doc_name, view, undo, linked=()) -> bool:
    """F-35-1: asked by `Gui::Document::requestUndo` and `requestRedo` for every undo and redo of the user. False: nothing
    of the document is in flight, do it now. True: done here. Undo cancels the newest command in flight, as the job list
    does: it has changed nothing yet. What cannot be cancelled, and every redo, waits for its turn and is then sent to
    `view` again. `linked`: other documents the step spans; what runs in them is waited for too."""
    if _STEPPING[0]:
        return False
    from .statusbar import say  # noqa: PLC0415

    steps = _undo_steps_in_flight(doc_name)
    if not steps and _sketch_in_edit(doc_name):
        return False
    target = None
    if undo and steps:
        receipt, task = steps[0]
        if not (task.kind == "pinned" and receipt.state == "running"):    # that one runs in this process, right now
            receipt.cancel()
            say(tr("{name} was still running and is cancelled. The model is as before it.").format(
                name=_plain(_step_name(task.command))), 10000)
            return True
        target = receipt
    if not _jobs_of(doc_name) and not any(_commands_of(name) for name in linked):
        return False
    say(tr("Undo waits until the running command has finished.") if undo
        else tr("Redo waits until the running command has finished."), 10000)
    _submit_step(doc_name, view, undo, target, linked)
    return True


def _commands_of(doc_name) -> list:
    """The commands in flight without the undo and redo steps that wait: two of those must not wait for each other."""
    return [receipt for receipt, task in _jobs_of(doc_name) if "step" not in task.extra]


def _submit_step(doc_name, view, undo, target, linked):
    from uuid import uuid4  # noqa: PLC0415
    from foamcad.facade import Actor, Command, Source  # noqa: PLC0415
    from foamcad.facade.history import REDO, UNDO  # noqa: PLC0415

    def start(finish):
        def turn():
            waits = [r for name in linked for r in _commands_of(name)]
            if waits:
                waits[0].add_done_callback(lambda _r: QtCore.QTimer.singleShot(0, turn))
                return
            try:
                _take_step(doc_name, view, undo, target)
            finally:
                finish()
        # on a turn of its own: here the history observer is suspended, and it must see the step
        QtCore.QTimer.singleShot(0, turn)

    entry = _HOST[0].entries.get(doc_name)
    if entry is None:       # only a linked document has commands
        start(lambda: None)
        return
    facade = entry.scheduler.facade
    entry.scheduler.submit_step(Command(
        command_id=UNDO if undo else REDO, actor=Actor.USER, source=Source.GUI, expected_revision=facade.head,
        idempotency_key="step-" + uuid4().hex, params={}), start)


def _take_step(doc_name, view, undo, target):
    from .statusbar import say  # noqa: PLC0415

    doc = FoamApp.listDocuments().get(doc_name)
    if doc is None:
        return
    if target is not None and not (target.result is not None and target.result.new_revision):
        say(tr("{name} did not finish, so there is nothing of it to undo.").format(
            name=_plain(_step_name(target.command))), 10000)
        return
    names = doc.UndoNames if undo else doc.RedoNames
    if not names:
        say(tr("There is nothing to undo any more.") if undo else tr("There is nothing to redo any more."), 10000)
        return
    _STEPPING[0] = True
    try:
        try:
            view.sendMessage("Undo" if undo else "Redo")
        except (ReferenceError, RuntimeError):      # that view was closed meanwhile
            view = FoamGui.getDocument(doc_name).mdiViewsOfType("Gui::View3DInventor")[0]
            view.sendMessage("Undo" if undo else "Redo")
    finally:
        _STEPPING[0] = False
    say((tr("Undone: {name}") if undo else tr("Redone: {name}")).format(name=_plain(names[0])), 5000)


def may_close(doc_name) -> bool:
    """F-17-2: asked by `Gui::Document::canClose` before a tab, a document or the window closes (and before its save
    question): whether the document may go although a command of it runs or waits. Wait keeps it open."""
    if all(receipt.command_id == "FOAMCAD.REPAIR.WARM" for receipt in in_flight(doc_name)):
        return True   # no command, or only the repair ahead of an edit, which nobody asked for and which changes nothing
    box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Question, tr("FoamCAD"), tr(
        "A command is still running or waiting in {name}. Wait for it, or close and drop it?\n"
        "A file saved now does not hold its result.").format(name=_label(doc_name)), parent=FoamGui.getMainWindow())
    wait = box.addButton(tr("Wait"), QtWidgets.QMessageBox.RejectRole)
    drop = box.addButton(tr("Close and Drop"), QtWidgets.QMessageBox.DestructiveRole)
    box.setDefaultButton(wait)
    box.setEscapeButton(wait)
    box.exec()
    if box.clickedButton() is not drop:
        return False
    host().drop_on_close(doc_name)
    return True


def busy_labels(doc) -> set:
    """Labels of objects a running or queued job will write ("busy" overlay in the native tree)."""
    return host().busy_labels(doc) if _HOST[0] is not None else set()
