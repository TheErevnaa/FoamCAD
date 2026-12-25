# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI timer wiring for FC11 integrity-checked recovery checkpoints."""

from __future__ import annotations

import os
import time

import FoamApp
import FoamGui
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

_TIMER = [None]
_STORE = [None]


def recovery_store():
    """Return the application-lifetime store used by recovery observers."""
    from foamcad.release import RecoveryStore

    if _STORE[0] is None:
        params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
        root = os.path.join(FoamApp.getUserAppDataDir(), "Recovery")
        _STORE[0] = RecoveryStore(root, keep=max(1, params.GetInt("AutosaveKeep", 10)))
    return _STORE[0]


#: A tick that lands in the middle of a mouse drag, or while a governed command
#: or preview owns a document, waits (``saveCopy`` holds the GUI thread for as
#: long as the document takes to serialize: seconds on a large model, and the
#: save would tear down a live preview) and tries again, up to
#: ``_MAX_DEFERRALS`` times; then it runs.
_RETRY_MS = 1000
_MAX_DEFERRALS = 60
_DEFERRED = [0]

#: N9-03b: a failed or refused checkpoint is retried after ``_FAILURE_RETRY_MS``
#: (at most ``_MAX_FAILURE_RETRIES`` times in a row) rather than a whole interval
#: later, so one disk hiccup does not double the unprotected time.
_FAILURE_RETRY_MS = 30_000
_MAX_FAILURE_RETRIES = 3
_FAILURES = [0]

#: Why the next checkpoint is being held off, or None: shown in the status bar.
_STATE = [None]
_REASON_TEXT = {
    "drag": "a mouse drag is in progress",
    "command": "a command or preview is active",
    "dialog": "a dialog is open",
    "busy": "the model is being recomputed",
    "worker": "the previous checkpoint is still being written",
    "retry": "the last checkpoint failed",
    "sliced": "the document changed while it was being copied",
    "opening": "a document is still opening",
}

#: BUG-342: the share of wall-clock time checkpoints may hold the GUI thread.
#: A document whose last checkpoint held it for ``c`` seconds is not
#: checkpointed again until ``c / _GUI_TIME_BUDGET`` seconds have passed (about
#: 85 s for the airliner's 1.7 s idle); a cheap document is never throttled.
_GUI_TIME_BUDGET = 0.02
_clock = time.monotonic
_STARTED = [time.monotonic()]  # the age floor for a document never checkpointed
_LAST = {}  # document name -> (GUI-thread seconds, clock at the end of that checkpoint)

#: The history observer (Gui/history_observer.py), which sees every document
#: change and so knows what changed since its last checkpoint (BUG-343:
#: ``App.Document`` has no ``isModified()``). None until installed.
_TRACKER = [None]


def set_tracker(tracker):
    _TRACKER[0] = tracker


def _is_modified(document):
    """Changed since its last checkpoint; unknown means yes."""
    is_modified = getattr(document, "isModified", None)
    if callable(is_modified):
        return bool(is_modified())
    tracker = _TRACKER[0]
    return True if tracker is None else bool(tracker.unsaved_changes(document))


def _throttled(name):
    last = _LAST.get(name)
    return last is not None and _clock() - last[1] < last[0] / _GUI_TIME_BUDGET


def _report(document, record, error):
    """Worker-thread completion: only failures are interesting."""
    if error is None:
        _FAILURES[0] = 0
        return
    tracker = _TRACKER[0]
    if tracker is not None:
        tracker.mark_changed(document)  # nothing durable was written: due again
    FoamApp.Console.PrintError(
        "[FoamCAD] recovery checkpoint failed for %s: %s\n"
        % (getattr(document, "Name", "<unknown>"), error)
    )
    _retry_soon("retry")


def _retry_soon(reason):
    """Schedule one early retry of a checkpoint that did not happen."""
    _set_state(reason)  # stays visible until a checkpoint next runs
    if _FAILURES[0] >= _MAX_FAILURE_RETRIES:
        return
    _FAILURES[0] += 1
    _single_shot(_FAILURE_RETRY_MS, checkpoint_when_idle)


def deferred_state():
    """None, or ``{"reason", "count"}`` while a checkpoint is being held off."""
    return None if _STATE[0] is None else dict(_STATE[0])


def _set_state(reason):
    count = 1 if _STATE[0] is None or _STATE[0]["reason"] != reason else _STATE[0]["count"] + 1
    _STATE[0] = {"reason": reason, "count": count}
    _notify(tr("Autosave waiting: %s") % tr(_REASON_TEXT[reason]))


def _clear_state():
    if _STATE[0] is not None:
        _STATE[0] = None
        _notify("")


#: BUG-4116: hold-off reasons re-checked every ``_RETRY_MS``; their message is re-shown on each check, so it
#: expires on its own when the checks stop (a failed document switch left "a mouse drag is in progress" for good).
_POLLED_REASONS = frozenset({"drag", "dialog", "command", "busy", "opening"})


def message_timeout(text, state) -> int:
    """Status-bar timeout (ms) for an autosave message: a polled hold-off outlives two checks, then goes;
    any other stays until cleared (0); an empty text clears at once (1)."""
    if not text:
        return 1
    return 3 * _RETRY_MS if state is not None and state.get("reason") in _POLLED_REASONS else 0


def _notify(text):  # pragma: no cover - GUI/runtime integration
    try:
        from .statusbar import say  # noqa: PLC0415

        say(text, message_timeout(text, _STATE[0]), over_tool=False)  # a tool's instructions come first
    except Exception:  # noqa: BLE001 - a status message is never worth a failure
        pass


def max_unprotected_age(document):
    """Upper bound, in seconds, on the age of the oldest change a crash would lose.

    None when the document has nothing unsaved. The oldest unprotected change
    is newer than the last checkpoint, so the time since it bounds the age.
    """
    if not _is_modified(document):
        return None
    last = _LAST.get(getattr(document, "Name", "<unknown>"))
    return _clock() - (last[1] if last is not None else _STARTED[0])


def worst_case_age_seconds(minutes=None):
    """Interval plus the longest a drag, command or dialog may hold a tick off.

    Excludes the GUI-time throttle (BUG-342), which only delays heavy documents.
    """
    if minutes is None:
        params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
        minutes = max(1, params.GetInt("AutosaveMinutes", 4))
    return minutes * 60 + _MAX_DEFERRALS * _RETRY_MS / 1000.0


def _worker_checkpoint(document):  # pragma: no cover - GUI/runtime integration
    """P6-SAVE: write this document's checkpoint with a worker replica; False = checkpoint inline.

    The first call for a document only starts its worker, so that checkpoint is the inline one.
    """
    try:
        from . import save_driver

        if not save_driver.enabled():
            return False
        return save_driver.driver().checkpoint(
            recovery_store(), document,
            lambda record, error, document=document: _report(document, record, error))
    except Exception as exc:  # noqa: BLE001 - the inline checkpoint is always available
        FoamApp.Console.PrintWarning("[FoamCAD] worker checkpoint unavailable: %s\n" % exc)
        return False


def _start_worker_checkpoint(document, name):
    """``_worker_checkpoint`` with its bookkeeping. BUG-5012: marked before the call, as a job that fails while it
    starts marks the document changed again; marked after it, the document counted as checkpointed and no retry or
    later tick wrote it until its next edit."""
    started, tracker = _clock(), _TRACKER[0]
    if tracker is not None:
        tracker.mark_checkpointed(document)
    if not _worker_checkpoint(document):
        if tracker is not None:
            tracker.mark_changed(document)
        return False
    _LAST[name] = (_clock() - started, _clock())
    return True


def checkpoint_modified_documents():  # pragma: no cover - GUI/runtime integration
    """Start a checkpoint of every modified document; returns how many started.

    Only ``saveCopy`` runs here (it needs the live document). Digest, metadata,
    retention and the other file work finish on the store's worker thread.
    """
    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    if not params.GetBool("AutosaveEnabled", True):
        return 0
    if sliced_enabled():
        return _start_sliced_checkpoint()
    store = recovery_store()
    saved = 0
    for document in FoamApp.listDocuments().values():
        try:
            name = getattr(document, "Name", "<unknown>")
            if _is_modified(document) and not _throttled(name):
                started = _clock()
                if _start_worker_checkpoint(document, name):
                    saved += 1
                elif store.checkpoint_async(
                    document, on_done=lambda record, error, document=document: _report(document, record, error)
                ):
                    _LAST[name] = (_clock() - started, _clock())
                    if _TRACKER[0] is not None:
                        _TRACKER[0].mark_checkpointed(document)
                    saved += 1
                elif _is_modified(document):
                    _retry_soon("worker")  # the previous checkpoint is still being written
        except Exception as exc:  # noqa: BLE001 - one document must not stop the timer
            FoamApp.Console.PrintError(
                "[FoamCAD] recovery checkpoint failed for %s: %s\n"
                % (getattr(document, "Name", "<unknown>"), exc)
            )
    return saved


# --------------------------------------------------------------------------- sliced checkpoints
#
# N9-sliced: ``saveCopy`` holds the GUI thread for the whole serialization (1.8-2.3 s on the
# 10k-light fixture). ``Document.beginSaveCopy`` / ``stepSaveCopy`` write the same file in
# slices of at most ``_SLICE_MS`` on this (the GUI) thread, between event-loop turns. Any
# change to the document while a session is open aborts it (nothing partial survives), so a
# slice never mixes two states of the model. The metric this serves is the longest single
# GUI-thread stall, not the total GUI time, which stays about what ``saveCopy`` costs.

#: Longest a single slice may run, and the pause between slices that lets the UI breathe.
_SLICE_MS = 30.0
_SLICE_GAP_MS = 25
#: A session aborted by an edit is retried after this long.
_ABORT_RETRY_MS = 2000
#: After this many consecutive aborted sessions of one document, one synchronous
#: checkpoint is taken so a document that is edited constantly is still protected,
#: but only where no worker can write it (BUG-2586, ``_worker_possible``): a worker
#: checkpoint is one atomic change-set export on this thread, which edits cannot
#: interrupt, so with a worker the next attempt goes to it instead of blocking.
_MAX_ABORTS = 3

_JOB = [None]
_ABORT_STREAK = {}
_SLICED_STATS = {
    "started": 0, "done": 0, "aborted": 0, "failed": 0, "sync_fallbacks": 0,
    "aborts_by_reason": {}, "verify_failures": 0, "verified": 0, "jobs": [],
}


def sliced_enabled():
    """FOAMCAD_AUTOSAVE_SLICED=0/1 overrides the AutosaveSliced preference (on by default).

    BUG-2349 r5: on by default. A document the worker cannot write (an unsaved one has no file basis) was
    checkpointed with one ``saveCopy`` on the GUI thread: 650 ms on the pavilion, seconds on a large model.
    """
    env = os.environ.get("FOAMCAD_AUTOSAVE_SLICED")
    if env is not None:
        return env.strip().lower() in ("1", "true", "yes", "on")
    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    return params.GetBool("AutosaveSliced", True)


def _slice_ms():
    env = os.environ.get("FOAMCAD_AUTOSAVE_SLICE_MS")
    if env:
        try:
            return max(1.0, float(env))
        except ValueError:
            pass
    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    return max(1.0, float(params.GetInt("AutosaveSliceMs", int(_SLICE_MS))))


def _slice_gap_ms():
    env = os.environ.get("FOAMCAD_AUTOSAVE_SLICE_GAP_MS")
    if env:
        try:
            return max(0, int(env))
        except ValueError:
            pass
    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    return max(0, params.GetInt("AutosaveSliceGapMs", _SLICE_GAP_MS))


def sliced_stats():
    """Counts, abort reasons and per-job slice timings since start (a copy)."""
    stats = dict(_SLICED_STATS)
    stats["aborts_by_reason"] = dict(_SLICED_STATS["aborts_by_reason"])
    stats["jobs"] = [dict(j) for j in _SLICED_STATS["jobs"]]
    stats["abort_rate"] = (
        _SLICED_STATS["aborted"] / _SLICED_STATS["started"] if _SLICED_STATS["started"] else 0.0)
    return stats


def reset_sliced_stats():
    for key, value in list(_SLICED_STATS.items()):
        _SLICED_STATS[key] = {} if isinstance(value, dict) else [] if isinstance(value, list) else 0
    _ABORT_STREAK.clear()


def sliced_job_active():
    return _JOB[0] is not None


def _checkpoint_document_sync(store, document):
    """The synchronous path for one document (the same code the unsliced route runs)."""
    name = getattr(document, "Name", "<unknown>")
    started = _clock()
    if store.checkpoint_async(
        document, on_done=lambda record, error, document=document: _report(document, record, error)
    ):
        _LAST[name] = (_clock() - started, _clock())
        if _TRACKER[0] is not None:
            _TRACKER[0].mark_checkpointed(document)
        return True
    return False


def _worker_possible(document):
    """BUG-2586: a worker can write this document's checkpoints (save_driver.worker_possible)."""
    try:
        from . import save_driver

        return save_driver.worker_possible(document)
    except Exception:  # noqa: BLE001 - no worker: the blocking checkpoint stays the guarantee
        return False


def _worker_job_open(document):
    """BUG-4344: a worker save or checkpoint of *document* is in flight, so its save-copy sidecar is open. A sliced
    checkpoint begun now failed loudly ("A save-copy session is already open") and only added a retry."""
    try:
        from . import save_driver

        return save_driver._DRIVER[0] is not None and getattr(document, "Name", None) in save_driver._DRIVER[0].jobs
    except Exception:  # noqa: BLE001 - no driver: no worker job
        return False


def _other_copy_open(name):
    """BUG-5012: a worker save or checkpoint of another document is being copied. The program has one save-copy
    session, so a checkpoint of *name* begun now fails ("Another document has a save-copy session open")."""
    try:
        from . import save_driver

        driver = save_driver._DRIVER[0]
        return driver is not None and any(n != name and job.state == "sidecar" for n, job in driver.jobs.items())
    except Exception:  # noqa: BLE001 - no driver: no worker job
        return False


def _last_checkpoint(name):
    last = _LAST.get(name)
    return -1.0 if last is None else last[1]


def _interval_seconds():
    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    return max(1, params.GetInt("AutosaveMinutes", 4)) * 60.0


def _next_document():
    """BUG-3859: one checkpoint runs at a time; another document whose turn this tick also is follows at once
    (a document edited all the time took every tick, and the others got no checkpoint at all)."""
    before = _clock() - _interval_seconds() / 2.0
    if any(_is_modified(d) and not _throttled(d.Name) and (d.Name not in _LAST or _last_checkpoint(d.Name) < before)
           for d in FoamApp.listDocuments().values()):
        _single_shot(_RETRY_MS, checkpoint_when_idle)


def _start_sliced_checkpoint():  # pragma: no cover - GUI/runtime integration
    """Begin one sliced checkpoint (one document at a time, the longest unprotected first); returns how many began."""
    if _JOB[0] is not None:
        return 0
    store = recovery_store()
    documents = sorted(FoamApp.listDocuments().values(),
                       key=lambda d: _last_checkpoint(getattr(d, "Name", "<unknown>")))
    for document in documents:
        name = getattr(document, "Name", "<unknown>")
        try:
            if not (_is_modified(document) and not _throttled(name)):
                continue
            if store.worker_busy(document) or _worker_job_open(document):
                _retry_soon("worker")
                continue
            if _other_copy_open(name):
                _single_shot(_RETRY_MS, checkpoint_when_idle)
                return 0
            if _start_worker_checkpoint(document, name):
                _next_document()
                return 1
            if _ABORT_STREAK.get(name, 0) >= _MAX_ABORTS and not _worker_possible(document):
                _SLICED_STATS["sync_fallbacks"] += 1
                _ABORT_STREAK[name] = 0
                FoamApp.Console.PrintWarning(
                    "[FoamCAD] autosave of %s was interrupted by edits %d times in a row; "
                    "taking one blocking checkpoint\n" % (name, _MAX_ABORTS))
                if _checkpoint_document_sync(store, document):
                    _next_document()
                    return 1
                continue
            _begin_sliced(store, document, name,
                          lambda record, error, document=document: _report(document, record, error))
            return 1
        except Exception as exc:  # noqa: BLE001 - one document must not stop the timer
            _SLICED_STATS["failed"] += 1
            FoamApp.Console.PrintError(
                "[FoamCAD] recovery checkpoint could not start for %s: %s\n" % (name, exc))
            _retry_soon("retry")
    return 0


def _begin_sliced(store, document, name, on_done):
    """Open a sliced session of *document*; `_sliced_tick` steps it between GUI turns."""
    _yield_replica_copy(name)
    began = time.perf_counter()
    job = store.begin_sliced(document, on_done=on_done)
    begin_ms = (time.perf_counter() - began) * 1000.0
    if _TRACKER[0] is not None:
        _TRACKER[0].mark_checkpointed(document)
    _SLICED_STATS["started"] += 1
    _JOB[0] = {"job": job, "document": document, "name": name, "begin_ms": begin_ms,
               "t0": time.perf_counter(), "held": 0}
    _single_shot(_slice_gap_ms(), _sliced_tick)


def _yield_replica_copy(name):
    """BUG-2597: a worker copy of the document being written in slices (the job host's warmer) holds the document's
    one save-copy session; on the never-saved pavilion the warmer kept one open nearly all the time, and every
    recovery checkpoint failed to start ("A save-copy session is already open"). The checkpoint goes first; the
    copy is started again later."""
    try:
        from . import job_host

        job_host.yield_priming(name, "a recovery checkpoint is starting")
    except Exception as exc:  # noqa: BLE001 - the checkpoint then reports its own start failure as before
        FoamApp.Console.PrintLog("[FoamCAD] worker copy of %s not paused: %s\n" % (name, exc))


def checkpoint_inline(store, document, on_done):
    """The checkpoint a worker could not write (BUG-2349 r5): sliced between GUI turns, not one ``saveCopy``.

    ``save_driver`` calls this when a worker checkpoint falls back. True when a checkpoint started; False when
    it will be retried (a sliced session is already open, or this one could not start).
    """
    if not sliced_enabled():
        return store.checkpoint_async(document, on_done=on_done)
    name = getattr(document, "Name", "<unknown>")
    if _JOB[0] is None:
        try:
            _begin_sliced(store, document, name, on_done)
            return True
        except Exception as exc:  # noqa: BLE001 - loud, and due again
            _SLICED_STATS["failed"] += 1
            FoamApp.Console.PrintError(
                "[FoamCAD] recovery checkpoint could not start for %s: %s\n" % (name, exc))
    if _TRACKER[0] is not None:
        _TRACKER[0].mark_changed(document)
    _retry_soon("worker" if _JOB[0] is not None else "retry")
    return False


def _sliced_tick():  # pragma: no cover - GUI/runtime integration
    job_info = _JOB[0]
    if job_info is None:
        return
    job, document, name = job_info["job"], job_info["document"], job_info["name"]
    # While the user drags or a dialog is up, keep the session open but do not step.
    tracker = _TRACKER[0]
    if (_mouse_down() or _modal_open() or (tracker is not None and tracker.interacting())) \
            and job_info["held"] < _MAX_DEFERRALS:
        job_info["held"] += 1
        _single_shot(_RETRY_MS, _sliced_tick)
        return
    try:
        state = job.step(_slice_ms())
    except Exception as exc:  # noqa: BLE001 - loud: nothing durable was written
        _JOB[0] = None
        if name not in FoamApp.listDocuments():      # closed meanwhile: there is nothing left to protect
            _next_document()
            return
        _SLICED_STATS["failed"] += 1
        if tracker is not None:
            tracker.mark_changed(document)
        FoamApp.Console.PrintError(
            "[FoamCAD] recovery checkpoint failed for %s: %s\n" % (name, exc))
        _retry_soon("retry")
        return
    if state == "running":
        _single_shot(_slice_gap_ms(), _sliced_tick)
        return
    _JOB[0] = None
    slices = list(job.slice_ms)
    gui_ms = job_info["begin_ms"] + sum(slices)
    record = {
        "document": name, "state": state, "begin_ms": round(job_info["begin_ms"], 2),
        "slices": len(slices), "max_slice_ms": round(max(slices), 2) if slices else 0.0,
        "total_gui_ms": round(gui_ms, 1), "wall_ms": round((time.perf_counter() - job_info["t0"]) * 1000.0, 1),
        "slice_ms": [round(v, 2) for v in slices],
    }
    _LAST[name] = (gui_ms / 1000.0, _clock())
    if state == "done":
        _SLICED_STATS["done"] += 1
        _ABORT_STREAK[name] = 0
        _verify_reload(document, job.payload, record)
        _next_document()
    else:
        _SLICED_STATS["aborted"] += 1
        _ABORT_STREAK[name] = _ABORT_STREAK.get(name, 0) + 1
        reasons = _SLICED_STATS["aborts_by_reason"]
        reasons[job.abort_reason] = reasons.get(job.abort_reason, 0) + 1
        record["abort_reason"] = job.abort_reason
        if tracker is not None:
            tracker.mark_changed(document)  # nothing durable was written: due again
        _set_state("sliced")
        _single_shot(_ABORT_RETRY_MS, checkpoint_when_idle)
    _SLICED_STATS["jobs"].append(record)
    del _SLICED_STATS["jobs"][:-200]


def _verify_reload(document, payload, record):  # pragma: no cover - GUI/runtime integration
    """FOAMCAD_AUTOSAVE_VERIFY=reload: re-open the finished payload and compare it with the live model."""
    if os.environ.get("FOAMCAD_AUTOSAVE_VERIFY", "").strip().lower() != "reload":
        return
    try:
        from . import autosave_verify

        problems = autosave_verify.reload_and_compare(document, payload)
    except Exception as exc:  # noqa: BLE001 - a verifier that cannot run is itself a finding
        problems = ["verification could not run: %s" % exc]
    record["verify_problems"] = problems[:10]
    if problems:
        _SLICED_STATS["verify_failures"] += 1
        FoamApp.Console.PrintError(
            "[FoamCAD] RECOVERY VERIFY FAILED for %s: %s\n" % (record["document"], problems[:3]))
    else:
        _SLICED_STATS["verified"] += 1


def _mouse_down():  # pragma: no cover - GUI/runtime integration
    from PySide import QtGui

    return bool(QtGui.QGuiApplication.mouseButtons())


def _modal_open():  # pragma: no cover - GUI/runtime integration
    from PySide import QtGui

    return QtGui.QGuiApplication.modalWindow() is not None


def _hold_off_reason():
    """Why a tick must wait, or None. Only when there is work to save."""
    if not any(_is_modified(d) for d in FoamApp.listDocuments().values()):
        return None
    if _mouse_down():
        return "drag"
    if _modal_open():
        return "dialog"
    tracker = _TRACKER[0]
    if tracker is not None and tracker.interacting():
        return "command"
    return None


#: BUG-4494: an opened document's workflow rows are encoded in slices of at most this long, this far apart, once its
#: facade exists (looked for every ``_WARM_LOOK_MS``, at most ``_WARM_LOOKS`` times).
_WARM_SLICE_S = 0.015
_WARM_GAP_MS = 30
_WARM_LOOK_MS = 200
_WARM_LOOKS = 50


def warm_workflow(document):  # pragma: no cover - GUI/runtime integration
    """BUG-4494: encode the just-opened document's workflow history between GUI turns, so its first checkpoint (or
    save) does not parse and encode it on the GUI thread in one turn (766 ms on the airliner, then 55 ms a call)."""
    from foamcad.agent import persistence

    from .commands import _RESTORES, _SESSIONS

    name, looks = getattr(document, "Name", None), [0]

    def tick():
        facade = _SESSIONS.get(name)
        if facade is None or getattr(facade, "document", None) is not document:
            looks[0] += 1
            # its facade is made on first use, or by a restore in slices (BUG-4523); a closed document never gets one
            if looks[0] < _WARM_LOOKS or name in _RESTORES:
                _single_shot(_WARM_LOOK_MS, tick)
            return
        try:
            done = persistence.warm(facade._graph, facade.journal, _WARM_SLICE_S)
        except Exception as exc:  # noqa: BLE001 - warming is an optimisation: the save encodes what is left
            FoamApp.Console.PrintLog("[FoamCAD] workflow warm-up of %s stopped: %s\n" % (name, exc))
            return
        if not done:
            _single_shot(_WARM_GAP_MS, tick)

    _single_shot(0, tick)


def warm_slice(document):  # pragma: no cover - GUI/runtime integration
    """BUG-4494 (R30 part B): one ``_WARM_SLICE_S`` slice of *document*'s workflow warm-up; True when nothing is left
    (or it has no facade). A worker save or checkpoint takes these slices between GUI turns before it begins, so the
    first one after the open neither waits for nor redoes in one turn a warm-up that has not finished."""
    from foamcad.agent import persistence

    from .commands import _SESSIONS

    facade = _SESSIONS.get(getattr(document, "Name", None))
    if facade is None or getattr(facade, "document", None) is not document:
        return True
    try:
        return persistence.warm(facade._graph, facade.journal, _WARM_SLICE_S)
    except Exception as exc:  # noqa: BLE001 - warming is an optimisation: the save encodes what is left
        FoamApp.Console.PrintLog("[FoamCAD] workflow warm-up of %s stopped: %s\n" % (document.Name, exc))
        return True


def _single_shot(ms, callback):  # pragma: no cover - GUI/runtime integration
    from PySide import QtCore

    QtCore.QTimer.singleShot(ms, callback)


def _busy():  # pragma: no cover - GUI/runtime integration
    from .agent_session import gui_busy

    return gui_busy()


def checkpoint_when_idle():
    """The timer's slot: checkpoint now, or a second later while the user is interacting.

    A recompute or agent request always waits (BUG-2166): the view stays navigable during one,
    so this timer can fire with the model half rebuilt. It does not use up the deferral budget.
    """
    from foamcad.facade.dispatch import document_restoring

    # BUG-2529: a document still being read cannot be checkpointed (the store refuses it); wait for it quietly
    # rather than printing "recovery checkpoint failed ... is still opening" on every large open
    if any(document_restoring(d) for d in FoamApp.listDocuments().values()):
        _set_state("opening")
        _single_shot(_RETRY_MS, checkpoint_when_idle)
        return 0
    if any(_is_modified(d) for d in FoamApp.listDocuments().values()) and _busy():
        _set_state("busy")
        _single_shot(_RETRY_MS, checkpoint_when_idle)
        return 0
    reason = _hold_off_reason() if _DEFERRED[0] < _MAX_DEFERRALS else None
    if reason is not None:
        _DEFERRED[0] += 1
        _set_state(reason)
        _single_shot(_RETRY_MS, checkpoint_when_idle)
        return 0
    _DEFERRED[0] = 0
    _clear_state()
    return checkpoint_modified_documents()


def install_autosave():  # pragma: no cover - GUI/runtime integration
    """Install one application-lifetime timer; safe to call repeatedly."""
    if _TIMER[0] is not None:
        return _TIMER[0]
    from PySide import QtCore

    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    minutes = max(1, params.GetInt("AutosaveMinutes", 4))
    timer = QtCore.QTimer(FoamGui.getMainWindow())
    timer.setObjectName("FoamCADRecoveryTimer")
    timer.setInterval(minutes * 60 * 1000)
    timer.timeout.connect(checkpoint_when_idle)
    timer.start()
    _TIMER[0] = timer
    gate_stock_autosaver()  # BUG-4347 (b): only FoamCAD's autosave writes while it is on
    try:
        from . import save_driver

        save_driver.install()       # P6-SAVE: explicit Save and autosave are written by a worker replica
    except Exception as exc:  # noqa: BLE001 - saves stay inline
        FoamApp.Console.PrintWarning("[FoamCAD] worker save unavailable: %s\n" % exc)
    FoamApp.Console.PrintLog(
        "[FoamCAD] recovery checkpoints enabled every %d minute(s)\n" % minutes
    )
    return timer


# --------------------------------------------------------------------------- stock AutoSaver
#
# BUG-4347 (b), decided 2026-12-02: the stock C++ ``Gui::AutoSaver`` (Document preferences
# "Auto save", every 15 min) writes the whole document on the GUI thread, which stalls large
# documents. While FoamCAD's recovery checkpoints are on, an event filter on the AutoSaver drops
# its timer ticks, so only FoamCAD's autosave writes. The stock preferences are never written:
# with FoamCAD's autosave off the ticks pass and the stock saver works as the user set it.

_STOCK_GATE = [None]
#: The AutoSaver is made after InitGui runs (StartupPostProcess::setAutoSaving), so look again.
_STOCK_TRIES = 60
_STOCK_RETRY_MS = 1000


def foamcad_autosave_on():
    """True while FoamCAD's recovery checkpoints run: timer installed and "Save recovery copies" on."""
    if _TIMER[0] is None:
        return False
    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    return params.GetBool("AutosaveEnabled", True)


def stock_autosaver(app):
    """The stock ``Gui::AutoSaver`` (a child of the application), or None before it exists."""
    for child in app.children():
        if child.metaObject().className() == "Gui::AutoSaver":
            return child
    return None


def _stock_gate_class():
    from PySide import QtCore

    class StockAutoSaverGate(QtCore.QObject):
        """Drops the AutoSaver's timer ticks while FoamCAD's autosave is on."""

        def __init__(self, parent=None):
            super().__init__(parent)
            self.dropped = 0

        def eventFilter(self, _watched, event):  # noqa: N802 - Qt API
            if event.type() == QtCore.QEvent.Type.Timer and foamcad_autosave_on():
                self.dropped += 1
                return True
            return False

    return StockAutoSaverGate


def gate_stock_autosaver(app=None, schedule=None, tries=_STOCK_TRIES):
    """Install the gate on the stock AutoSaver once; returns it, or None while it is not there yet."""
    if _STOCK_GATE[0] is not None:
        return _STOCK_GATE[0]
    from PySide import QtWidgets

    app = app or QtWidgets.QApplication.instance()
    saver = stock_autosaver(app) if app is not None else None
    if saver is None:
        if tries > 0:
            (schedule or _single_shot)(
                _STOCK_RETRY_MS, lambda: gate_stock_autosaver(app, schedule, tries - 1))
        return None
    gate = _stock_gate_class()(saver)
    saver.installEventFilter(gate)
    _STOCK_GATE[0] = gate
    FoamApp.Console.PrintLog(
        "[FoamCAD] stock auto-save paused while FoamCAD recovery checkpoints are on\n")
    return gate
