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
#: Interval of the background warmer turn (ms).
WARM_INTERVAL_MS = 250
#: BUG-2525: what `keep_warm` returns when a document's copies need no further turn until something changes.
WARM_SETTLED = ("warm", "gave up", "unsupported")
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


class _Entry:
    def __init__(self, doc_name, scheduler, pool):
        self.doc_name, self.scheduler, self.pool = doc_name, scheduler, pool


def pool_size() -> int:
    """At least two workers; FOAMCAD_POOL_MAX caps it (default 4) and the core budget bounds it (BUG-2244)."""
    from foamcad.compute import budget  # noqa: PLC0415

    try:
        cap = max(1, int(os.environ.get("FOAMCAD_POOL_MAX", "4")))
    except ValueError:
        cap = 4
    return max(2, min(cap, budget.core_budget() // 2))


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
                done = entry.scheduler.executor.keep_warm(background_schedule, WARM_COPIES,
                                                          self._load)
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
        entry = self.entries[doc.Name] = _Entry(name, scheduler, pool)
        return entry

    def _on_owner(self, doc_name, fn):
        doc = FoamApp.getDocument(doc_name) if doc_name in FoamApp.listDocuments() else None
        if doc is None:
            fn()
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

    def _cancel_first(self):
        rows = self.jobs() + self.previews()
        if rows:
            rows[0][1].cancel()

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
        self.list.clear()
        for _entry, receipt, task in rows:
            name = receipt.command_id.split(".")[-1].capitalize() if receipt.command_id else "?"
            if receipt.command_id == "FOAMCAD.REPAIR.WARM":  # BUG-3762: `warm_repairs`
                self.list.addItem("%s  %s" % (tr("Repairing a legacy body ahead of the edit"), receipt.state))
                continue
            self.list.addItem("%s  %s" % (tr("%s preview") % name if task.kind == "preview" else name, receipt.state))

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
    the modules the ribbon imports on a first click into the file cache, on a background thread."""
    from . import import_prefetch  # noqa: PLC0415

    import_prefetch.start()
    if mode() == "scheduled":
        host().start_pool()
        QtCore.QTimer.singleShot(0, _warm_first_submit)


def yield_priming(doc_name, reason) -> int:
    """BUG-2597: end the worker copy of `doc_name` the warmer is writing in slices (its save-copy session), so a
    recovery checkpoint can open one; the warmer starts the copy again later. Returns how many were ended."""
    entry = _HOST[0].entries.get(doc_name) if _HOST[0] is not None else None
    end = getattr(getattr(entry, "scheduler", None), "executor", None)
    end = getattr(end, "yield_priming", None)
    return end(reason) if callable(end) else 0


def in_flight(doc_name) -> list:
    """Receipts of `doc_name`'s running, then queued, commands (PERF r7: FoamCAD Paste waits for them)."""
    entry = _HOST[0].entries.get(doc_name) if _HOST[0] is not None else None
    return [receipt for receipt, _task in entry.scheduler.jobs()] if entry is not None else []


def busy_labels(doc) -> set:
    """Labels of objects a running or queued job will write ("busy" overlay in the native tree)."""
    return host().busy_labels(doc) if _HOST[0] is not None else set()
