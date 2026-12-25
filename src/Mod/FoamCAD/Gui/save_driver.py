# SPDX-License-Identifier: LGPL-2.1-or-later
"""Save and autosave written by a worker replica (PLAN-019 P6-SAVE, design section 2).

``Document.save()`` serialises the whole model on the GUI thread (seconds on a big model). Here a worker replica
that stands at the document's revision writes the archive instead; the GUI thread only does the short parts:

1. ``beginExternalSave`` - the preamble and ``StartSave`` of a stock save, so the history observer persists the
   FoamCAD workflow and metadata first;
2. the sidecar - ``beginSaveCopy(guiOnly)`` in 8 ms slices: ``GuiDocument.xml`` and the thumbnail, which only the
   GUI process can write. An edit during that aborts the session and it is started again (three times); then a save
   falls back, and a checkpoint is written without them (BUG-2586: the model alone, never a blocking save);
3. read the revision S, send the replica the change set from its acknowledged revision and a ``SaveRequest``
   (document-level properties by hash, the sidecar path);
4. when the ``SaveReport`` arrives (a queued signal, never a wait): ``finishExternalSave`` - the backup policy and
   ``FinishSave`` - and compare ``ChangeSeq`` with S. **Equal: the document is clean. Different: the file is
   valid at S, the document stays modified.**

Anything that goes wrong - no worker yet, a worker that died, a replica that is not at S, an archive that is
missing - falls back to the stock inline save/checkpoint, which is also what ``FOAMCAD_EXECUTION=inline`` and
``FOAMCAD_WORKER_SAVE=0`` give from the start. BUG-4468: an explicit Save (or Save As) made while the document's worker is
still starting waits for it between GUI turns, so the first save of a session is written off the GUI thread too; only
a worker that does not come up within ``START_WAIT_S`` (or that the pool gave up on) gives the inline save. BUG-4480: a
file another process still has open (a replica reading the file just opened, a virus scan) is waited for the same way,
up to ``LOCK_WAIT_S``, before ``beginExternalSave``, whose write test reads any open handle as a read-only file.

The explicit-Save hook (``Document.setSaveHook``) is consulted by ``Gui::Document::save()`` / ``saveAs()`` only for Std_Save / Std_SaveAs
(``Gui::Document::asyncSaveAllowed``): closing a document and save-all always save synchronously. A document that is
closed mid-save waits for the file (`finish_now`), unless the close itself has just saved it: then the result is dropped.
"""

from __future__ import annotations

import os
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Callable, Optional

from foamcad.support import file_stamps, open_files
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: Milliseconds per slice of the GUI sidecar.
SLICE_MS = 8.0
#: The sidecar session is restarted this many times when an edit aborts it, then the inline save runs (a checkpoint
#: goes on without the sidecar instead, BUG-2586).
MAX_SIDECAR_ABORTS = 3
#: A worker that has not answered after this long is killed and the inline save runs (a hung worker must not
#: leave Save swallowed forever).
TIMEOUT_S = 240.0   # a first request also makes the worker open the file basis
#: BUG-4468: how long a Save waits for a worker that is still starting (polled every ``START_POLL_S``), then inline.
START_WAIT_S = 120.0
START_POLL_S = 0.1
#: BUG-4480: how long a save waits for other programs to let go of its file (polled every ``LOCK_POLL_S``), then the
#: core's "read-only" refusal stands. The core's write test opens the file with no sharing, so a worker replica still
#: reading the file it just opened, or a virus scan of a fresh copy, reads as a read-only file for seconds.
LOCK_WAIT_S = 60.0
LOCK_POLL_S = 0.25
#: BUG-5022: a temporary file that something still has open is tried again this often, this many times.
DISCARD_POLL_S = 0.5
DISCARD_TRIES = 240
#: BUG-5022: how long closing a document waits for the worker that writes its Save; then the window writes the file.
CLOSE_WAIT_S = 60.0   # half of `agent_session.QUIT_DEADLINE_S`, so that the window can still write it
QUIT_WAIT_S = 5.0   # how long quitting waits for a killed save worker, and then for its files
SLOT = "p0"   # the only slot of a one-worker WorkerPool
_MODULE = Path(__file__).resolve().parents[1]
# a legacy .FCStd document is never saved back over silently: its Save goes through Save As (stock path)
_SUFFIXES = (".foamcad",)  # i18n-ok: a file suffix, not display text


def enabled() -> bool:
    """Worker saves are on unless ``FOAMCAD_WORKER_SAVE=0`` or ``FOAMCAD_EXECUTION=inline``."""
    if os.environ.get("FOAMCAD_WORKER_SAVE", "") == "0":
        return False
    return os.environ.get("FOAMCAD_EXECUTION", "").strip().lower() != "inline"


def worker_possible(doc) -> bool:
    """BUG-2586: a worker can write checkpoints of ``doc`` here, even if it is still starting. False under
    ``FOAMCAD_WORKER_SAVE=0``, ``FOAMCAD_EXECUTION=inline``, a core budget under 2 with no scheduler pool, or a worker
    the pool gave up on: only then may autosave take a blocking checkpoint."""
    if not enabled():
        return False
    backend = driver().backends.get(getattr(doc, "Name", ""))
    if backend is not None:
        return not backend.disabled()
    try:
        from . import job_host  # noqa: PLC0415

        if job_host.host().entries.get(doc.Name) is not None:
            return True
        from foamcad.compute import budget  # noqa: PLC0415

        return budget.core_budget() >= 2
    except Exception:  # noqa: BLE001
        return False


#: Archives up to this size are also hashed against the worker's sha256 on the GUI thread (a larger one is not:
#: hashing it would be a visible stall); the manifest check below is cheap at any size.
SHA_CHECK_MAX = 64 * 1024 ** 2


def archive_problem(tmp: str, reply, sidecar: str = "") -> str:
    """BUG-2253: why the worker's archive must not be moved into place, or "" when it passes: present, the size
    the worker reported, a readable zip whose manifest (central directory) holds `Document.xml` and every
    sidecar entry, and (up to `SHA_CHECK_MAX`) the reported sha256."""
    import hashlib  # noqa: PLC0415
    import zipfile  # noqa: PLC0415

    if not os.path.isfile(tmp) or os.path.getsize(tmp) != reply.size:
        return "the worker's archive is missing or has the wrong size"
    try:
        with zipfile.ZipFile(tmp, "r") as archive:
            names = set(archive.namelist())
            if "Document.xml" not in names:
                return "the worker's archive has no Document.xml"
            if sidecar and os.path.isfile(sidecar):
                with zipfile.ZipFile(sidecar, "r") as side:
                    missing = [n for n in side.namelist() if not n.endswith("/") and n not in names]
                if missing:
                    return "the worker's archive lacks the GUI entries " + ", ".join(sorted(missing)[:3])
    except (zipfile.BadZipFile, OSError) as exc:
        return f"the worker's archive is not a readable zip: {exc}"
    expected = getattr(reply, "sha256", "")
    if expected and os.path.getsize(tmp) <= SHA_CHECK_MAX:
        digest = hashlib.sha256()
        with open(tmp, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        if digest.hexdigest() != expected:
            return "the worker's archive does not match its sha256"
    return ""


def _end_worker_copy(doc_name) -> None:
    """G-M4PD: the warmer's worker copy may hold the document's one save-copy session; a save goes first (as a
    recovery checkpoint does, BUG-2597), or it fell back to a blocking inline save."""
    try:
        from . import job_host  # noqa: PLC0415

        job_host.yield_priming(doc_name, "a save is starting")
    except Exception:  # noqa: BLE001 - no job host: nothing holds the session
        pass


def _discard(paths) -> list:
    """Remove these files; the ones that something still has open."""
    left = []
    for path in paths:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError:
            left.append(path)
    return left


class WorkerSave:
    """One save or checkpoint in flight. All methods run on the GUI thread.

    ``kind`` is ``save`` (the document's own file) or ``checkpoint`` (an :class:`ExternalCheckpoint` payload).
    ``backend`` hides the worker: ``usable()``, ``submit(doc, tmp, sidecar, save_id, on_reply, kind=) -> int | str``
    (the revision sent, or why not) and ``resend(...)``. ``schedule(fn)`` runs ``fn`` on a later event-loop turn.
    """

    def __init__(self, doc, backend, *, kind: str = "save", checkpoint=None, skip_thumbnail: bool = False,
                 schedule: Optional[Callable] = None, on_finished: Optional[Callable] = None,
                 on_fallback: Optional[Callable[[str], None]] = None, docs=None,
                 after: Optional[Callable] = None, timeout_s: float = TIMEOUT_S, wait_for_worker: float = 0.0,
                 on_dropped: Optional[Callable] = None, warm: Optional[Callable] = None,
                 watch_view: Optional[Callable] = None, may_write: Optional[Callable] = None):
        self.doc = doc
        self.name = doc.Name
        self.backend = backend
        self.kind = kind
        self.checkpoint = checkpoint
        self.skip_thumbnail = skip_thumbnail
        self.schedule = schedule or _single_shot
        self.after = after or _after
        self.timeout_s = timeout_s
        self.on_finished = on_finished
        self.on_fallback = on_fallback
        self.on_dropped = on_dropped        # the result was not wanted (closed, superseded): the owner forgets the job
        self.wait_for_worker = wait_for_worker  # BUG-4468: > 0: wait this long for a starting worker, not inline
        self.warm = warm                    # BUG-4494: warm(doc) -> True when the open's workflow warm-up is done
        self.watch_view = watch_view        # BUG-4967: watch_view(job) sets `view_changed` until its result is called
        self.may_write = may_write          # F-1-4: may_write(doc) -> whether the file may still be replaced
        self.view_changed = False           # the display changed after the sidecar began: the file may lack it
        self.stepping = False               # our own slice is running: what it changes is part of the save
        self._unwatch: Optional[Callable] = None
        self._wait_until = 0.0
        self._lock_until = None             # BUG-4480: until when a held file is waited for (set on the first hold)
        self.docs = docs                    # name -> live document (None: FoamApp), for the closed-mid-save check
        self.save_id = uuid.uuid4().hex[:12]
        self.state = "new"  # new | starting | warming | locked | sidecar | waiting | finished | fallback | dropped
        self.reason = ""
        self.seq = -1
        self.target = ""
        self.tmp = ""
        self.sidecar = ""
        self.aborts = 0
        self.finishing = False              # our own finishExternalSave is running
        self.superseded = False             # a stock save of the same file finished meanwhile
        self.closed = False
        self.again = False                  # BUG-4967: the user saved again meanwhile: what this file lacks follows
        self.clean = False                  # the document was clean at the end (no edit during the save)
        self.model_only = False             # BUG-2586: a checkpoint written without the GUI sidecar
        self.timings: dict = {"slices": 0, "max_slice_ms": 0.0}
        self._started = time.perf_counter()
        self._retried_header = False

    # -- start -----------------------------------------------------------------------------------------------
    def start(self) -> bool:
        """False when nothing was started (the caller saves inline). True: the job now owns the save.

        BUG-4468: with ``wait_for_worker`` a worker that is still starting is waited for (state ``starting``, polled
        between GUI turns) instead of returning False, so the first save is not written inline on the GUI thread."""
        if not self.backend.usable():
            if self.wait_for_worker <= 0 or self._backend_disabled():
                return False
            self.state = "starting"
            if self.kind == "save":
                self.target = str(getattr(self.doc, "FileName", "") or "")  # a stock save of it supersedes the wait
            self._wait_until = time.perf_counter() + self.wait_for_worker
            self.after(START_POLL_S, self._poll_worker)
            return True
        return self._begin()

    def _backend_disabled(self) -> bool:
        try:
            return bool(self.backend.disabled())
        except Exception:  # noqa: BLE001 - a backend without the query is never given up on
            return False

    def _poll_worker(self) -> None:
        """BUG-4468: one look at the starting worker: begin the save once it is usable, give up to the inline save when
        the pool gave up on it or it took longer than ``wait_for_worker``."""
        if self.state != "starting":
            return None
        if self._gone():
            return self._drop("the document was closed")
        if self.superseded:
            return self._drop("a synchronous save of the same file finished first")
        try:
            usable = self.backend.usable()
        except Exception as exc:  # noqa: BLE001 - BUG-4967: the wait ended here, and every later Save waited for it
            return self._fallback(f"no save worker: {type(exc).__name__}: {exc}")
        if usable:
            self.state = "new"
            if not self._begin():
                self._fallback(self.reason or "the worker could not take the save")
            return None
        if self._backend_disabled():
            return self._fallback("the save worker could not start")
        if time.perf_counter() >= self._wait_until:
            return self._fallback(f"the save worker did not start within {self.wait_for_worker:.0f} s")
        self.after(START_POLL_S, self._poll_worker)
        return None

    def _begin(self) -> bool:
        # BUG-4494 (R30 part B): the document's workflow warm-up from the open may not have finished (on the airliner
        # it ends 2-3 s after the first checkpoint is due); beginExternalSave would encode the rest in one GUI turn
        # (139-429 ms), so it is finished first, one slice a turn (state ``warming``)
        if self.warm is not None and not self._warm_slice():
            self.state = "warming"
            self.after(0, self._warm_more)
            return True
        # BUG-4480: a save over a file another process still reads waits for it between GUI turns; the core's write
        # test (no sharing) refused it as "read-only" and the inline fallback failed the same way, behind a modal box
        own = str(getattr(self.doc, "FileName", "") or "") if self.kind == "save" else ""
        if own and self._lock_wait_left() and file_held(own):
            return self._wait_for_file()
        try:
            target = None if self.kind == "save" else str(self.checkpoint.payload)
            info = self.doc.beginExternalSave(target)
        except Exception as exc:  # noqa: BLE001
            if own and transient_lock(exc, own) and self._lock_wait_left():
                return self._wait_for_file()     # held between the look above and the core's own test
            self.reason = f"beginExternalSave: {type(exc).__name__}: {exc}"
            return False
        self.target, self.tmp = info["target"], info["tmp"]
        self.sidecar = self.tmp + ".gui"
        self.state = "sidecar"
        self._begin_sidecar()
        return True

    def _warm_slice(self) -> bool:
        try:
            return bool(self.warm(self.doc))
        except Exception:  # noqa: BLE001 - warming is an optimisation: the save encodes what is left
            return True

    def _warm_more(self) -> None:
        if self.state != "warming":
            return None
        if self._gone():
            return self._drop("the document was closed")
        if self.superseded:
            return self._drop("a synchronous save of the same file finished first")
        self.state = "new"
        if not self._begin():                # begins, warms another slice, or waits for a held file
            self._fallback(self.reason or "the save could not begin")
        return None

    def _lock_wait_left(self) -> bool:
        return self._lock_until is None or time.perf_counter() < self._lock_until

    def _wait_for_file(self) -> bool:
        """BUG-4480: the file is held by another process: look again on a later GUI turn (state ``locked``)."""
        if self._lock_until is None:
            self._lock_until = time.perf_counter() + LOCK_WAIT_S
            say_waiting_for_file(self.doc)
        if self.kind == "save" and not self.target:
            self.target = str(getattr(self.doc, "FileName", "") or "")  # a stock save of it supersedes the wait
        self.state = "locked"
        self.after(LOCK_POLL_S, self._poll_file)
        return True

    def _poll_file(self) -> None:
        if self.state != "locked":
            return None
        if self._gone():
            return self._drop("the document was closed")
        if self.superseded:
            return self._drop("a synchronous save of the same file finished first")
        self.state = "new"
        if not self._begin():                # begins, waits again, or (the wait is over) the core's refusal stands
            self._fallback(self.reason or "the file could not be written")
        return None

    def _begin_sidecar(self) -> None:
        if self._gone():                    # BUG-4967: closed before an interrupted sidecar began again: it raised
            return self._drop("the document was closed")
        _end_worker_copy(self.name)
        if self.watch_view is not None and self._unwatch is None:
            self._unwatch = self.watch_view(self)
        self.view_changed = False
        try:
            self.doc.beginSaveCopy(self.sidecar, self.skip_thumbnail, True)
        except Exception as exc:  # noqa: BLE001
            self._fallback(f"sidecar could not start: {type(exc).__name__}: {exc}")
            return
        self.schedule(self._step)

    def _step(self) -> None:
        if self.state != "sidecar":
            return
        if self._gone():
            return self._drop("the document was closed")
        t0 = time.perf_counter()
        self.stepping = True
        try:
            state = self.doc.stepSaveCopy(SLICE_MS)
        except Exception as exc:  # noqa: BLE001
            return self._fallback(f"sidecar failed: {type(exc).__name__}: {exc}")
        finally:
            self.stepping = False
        ms = (time.perf_counter() - t0) * 1000.0
        self.timings["slices"] += 1
        self.timings["max_slice_ms"] = max(self.timings["max_slice_ms"], ms)
        if state == "running":
            self.schedule(self._step)
        elif state == "done":
            self._send()
        else:  # aborted by an edit, or the session vanished
            self.aborts += 1
            if self.aborts > MAX_SIDECAR_ABORTS:
                if self.kind != "save":
                    return self._model_only()
                return self._fallback("edits kept interrupting the GUI sidecar")
            self.schedule(self._begin_sidecar)

    def _model_only(self) -> None:
        """BUG-2586: edits keep interrupting the sidecar, so this checkpoint goes without it (GuiDocument.xml and the
        thumbnail: view state, which a recovered document rebuilds). The model part is one atomic change-set export,
        which no edit can interrupt; a blocking inline checkpoint is never the answer to continuous editing."""
        self._cleanup()                     # the aborted session's partial sidecar
        self.sidecar = ""
        self.model_only = True
        self.timings["model_only"] = True
        self._send()

    # -- the worker --------------------------------------------------------------------------------------------
    def _send(self) -> None:
        self.state = "waiting"
        try:
            sent = self.backend.submit(self.doc, self.tmp, self.sidecar, self.save_id, self._reply, kind=self.kind)
        except Exception as exc:  # noqa: BLE001
            return self._fallback(f"could not send to the worker: {type(exc).__name__}: {exc}")
        if not isinstance(sent, int):
            return self._fallback(str(sent))
        self.seq = sent
        self.after(self.timeout_s, self._timeout)

    def _timeout(self) -> None:
        if self.state != "waiting":
            return
        if self._gone():                    # BUG-5022: the worker may be writing another document's save by now
            return self._drop("the document was closed")
        try:
            self.backend.abort()
        except Exception:  # noqa: BLE001
            pass
        self._fallback(f"the worker did not answer within {self.timeout_s:.0f} s")

    def _reply(self, reply) -> None:
        if self.state != "waiting":
            return self._cleanup(remove_tmp=True)
        if self._gone():
            return self._drop("the document was closed")
        if isinstance(reply, Exception):
            return self._fallback(f"worker: {type(reply).__name__}: {reply}")
        status = getattr(reply, "status", "")
        if status == "need_header" and not self._retried_header:
            self._retried_header = True
            try:
                self.backend.resend(self.save_id, tuple(reply.need))
            except Exception as exc:  # noqa: BLE001
                self._fallback(f"worker header resend: {exc}")
            return None
        if status != "done":
            return self._fallback(f"worker answered {status}: {getattr(reply, 'detail', '')}")
        problem = archive_problem(self.tmp, reply, self.sidecar)
        if problem:
            return self._fallback(problem)
        self.timings["worker_s"] = reply.seconds
        self._finish()
        return None

    # -- finish --------------------------------------------------------------------------------------------------
    def _finish(self) -> None:
        if self.superseded:
            self.reason = "a synchronous save of the same file finished first"
            return self._drop(self.reason)
        try:
            if self.kind == "save":
                if self.may_write is not None and not self.may_write(self.doc):    # F-1-4: written meanwhile
                    return self._drop("another program or window wrote the file during the save")
                if self.may_write is not None:
                    self.target = str(self.doc.FileName)    # a new model whose name was taken has another one
                self.finishing = True
                try:
                    self.doc.finishExternalSave(self.tmp, self.target)
                finally:
                    self.finishing = False
                self.clean = self.doc.ChangeSeq == self.seq and not self.view_changed
            else:
                os.replace(self.tmp, self.target)
                self.clean = self.doc.ChangeSeq == self.seq
                self.checkpoint.complete()
        except Exception as exc:  # noqa: BLE001 - the archive could not be put in place
            return self._fallback(f"finish failed: {type(exc).__name__}: {exc}")
        self.state = "finished"
        self.timings["total_s"] = time.perf_counter() - self._started
        self._cleanup()
        if self.on_finished is not None:
            self.on_finished(self)

    def ended(self) -> bool:
        return self.state in ("finished", "fallback", "dropped")

    def _gone(self) -> bool:
        if self.closed:
            return True
        try:
            docs = self.docs() if callable(self.docs) else None
            if docs is None:
                import FoamApp  # noqa: PLC0415

                docs = FoamApp.listDocuments()
            return self.name not in docs
        except Exception:  # noqa: BLE001
            return False

    def _drop(self, reason: str) -> None:
        """The result is not wanted (document closed, a newer save won): discard the files, nothing else."""
        self.state, self.reason = "dropped", reason
        if self.kind != "save" and self.checkpoint is not None:
            self.checkpoint.abandon()
        self._cleanup(remove_tmp=True)
        if self.on_dropped is not None:
            self.on_dropped(self)

    def _fallback(self, reason: str) -> None:
        if self.ended():
            return
        if self._gone():                    # BUG-5022: an inline save would look for the closed document
            return self._drop("the document was closed")
        began = self.state not in ("new", "starting", "warming", "locked")   # BUG-4468: no save-copy session before
        self.state, self.reason = "fallback", reason
        if self.kind != "save" and self.checkpoint is not None:
            self.checkpoint.abandon()
        self._cleanup(remove_tmp=True)
        if began:
            try:
                self.doc.abortSaveCopy("worker save fell back")
            except Exception:  # noqa: BLE001
                pass
        if self.on_fallback is not None:
            self.on_fallback(reason)

    def _cleanup(self, remove_tmp: bool = False) -> None:
        if self._unwatch is not None:
            self._unwatch()
            self._unwatch = None
        self._discard_later(self.files() if remove_tmp else [self.sidecar] if self.sidecar else [])

    def files(self) -> list:
        """The temporary files of this save that are there: the archive, the sidecar, and what a killed worker had begun
        (each named after the archive)."""
        if not self.tmp:
            return []
        folder, name = os.path.split(self.tmp)
        try:
            return [os.path.join(folder, n) for n in os.listdir(folder) if n.startswith(name)]
        except OSError:
            return []

    def _discard_later(self, paths, tries: int = DISCARD_TRIES) -> None:
        """BUG-5022: remove the files now, or as soon as they are let go (a killed worker, a virus scan)."""
        left = _discard(paths)
        if left and tries:
            self.after(DISCARD_POLL_S, lambda: self._discard_later(left, tries - 1))


def _single_shot(fn) -> None:  # pragma: no cover - GUI/runtime integration
    from PySide6 import QtCore

    QtCore.QTimer.singleShot(5, fn)


def _warm_workflow(doc) -> bool:  # pragma: no cover - GUI/runtime integration
    from .autosave import warm_slice  # noqa: PLC0415

    return warm_slice(doc)


def _watch_view(job) -> Callable:  # pragma: no cover - GUI/runtime integration
    """BUG-4967: note a change of the display (a colour, a line width) made while *job* runs. Such a change does not
    count in ``ChangeSeq``, so the document was marked saved while its file lacked it. Returns the call that ends it."""
    import FoamGui  # noqa: PLC0415

    class _Observer:
        def slotChangedObject(self, view, prop):  # noqa: N802 - FoamGui observer slot name
            if job.stepping or job.finishing or job.view_changed:
                return
            try:        # what the document itself takes for a change (ViewProviderDocumentObject::onChanged)
                job.view_changed = (view.Object.Document.Name == job.name
                                    and "NoModify" not in view.getPropertyStatus(prop))
            except Exception:  # noqa: BLE001 - a view provider being deleted: the model change counts already
                pass

    observer = _Observer()
    FoamGui.addDocumentObserver(observer)
    return lambda: FoamGui.removeDocumentObserver(observer)


def _after(seconds: float, fn) -> None:  # pragma: no cover - GUI/runtime integration
    from PySide6 import QtCore

    QtCore.QTimer.singleShot(int(seconds * 1000), fn)


# ------------------------------------------------------------------------------------------------ the pool backend

def _plan(master, kind, sync, name):
    """The replica sync of one save or checkpoint (`sync()` plans it; None: only a `saveCopy` would do).

    A file basis that was lost (the file changed) is armed again on the current file. BUG-2586: a checkpoint of a
    never-saved document may seed the replica from an empty document (there is no file); a save may not, since its
    archive must carry the document's own Uid, so a save first drops a replica seeded that way."""
    if kind == "save":
        master.drop_blank(name)
    master.blank_base = kind != "save"
    try:
        plan = sync()
        if plan is None:
            master.arm_file_base()
            plan = sync()
        return plan
    finally:
        master.blank_base = False


class PoolBackend:  # pragma: no cover - GUI/runtime integration (exercised by the live checks)
    """One dedicated worker process holding a replica of one document (a private ``WorkerPool`` of one)."""

    def __init__(self, doc, *, post: Callable, pool=None):
        import FoamApp  # noqa: PLC0415
        from foamcad.replica import header as header_mod  # noqa: PLC0415
        from foamcad.replica.changeset_api import FoamAppApi  # noqa: PLC0415
        from foamcad.replica.master import ReplicaMaster  # noqa: PLC0415

        self.doc = doc
        self.post = post
        self.header_mod = header_mod
        self.master = ReplicaMaster(doc, FoamAppApi(FoamApp), verify=False)
        self.master.arm_file_base()
        self.master.attach_nowait(SLOT)
        self.sent = header_mod.Sent()
        self.generation = None
        self.pool = pool or self._make_pool()
        self.pool.start()
        self._last: dict = {}
        self.syncs: list = []

    @staticmethod
    def _make_pool():
        import tempfile  # noqa: PLC0415

        import FoamApp  # noqa: PLC0415
        from Host.worker_pool import WorkerPool  # noqa: PLC0415

        from foamcad.compute import budget  # noqa: PLC0415

        exe = Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe"
        return WorkerPool(tempfile.mkdtemp(prefix="foamcad-save-"), exe, _MODULE, dict(os.environ), 1)

    def usable(self) -> bool:
        slot = self.pool.slots[SLOT]
        return bool(slot.alive and slot.ready and not slot.disabled and not self._last)

    def disabled(self) -> bool:
        return bool(self.pool.slots[SLOT].disabled)

    def submit(self, doc, tmp, sidecar, save_id, on_reply, kind="save"):
        from foamcad.replica.messages import SaveRequest  # noqa: PLC0415

        slot = self.pool.slots[SLOT]
        if self.generation != slot.generation:       # the process behind the slot was replaced: its replica is blank
            self.master.replicas[SLOT].acked_seq = None
            self.sent.forget()
            self.generation = slot.generation
        plan = _plan(self.master, kind, lambda: self.master.plan_sync(SLOT, allow_snapshot=False), SLOT)
        if plan is None:
            return "the replica needs a saveCopy snapshot (no usable file basis)"
        self.syncs.append((plan.kind, plan.bytes))
        for i, msg in enumerate(plan.messages):
            last = i == len(plan.messages) - 1
            self.pool.send(SLOT, msg, (lambda reply, plan=plan: self.post(lambda: self._acked(plan, reply)))
                           if last else None)
        if plan.messages:
            self.master.optimistic(SLOT, plan)
        collected = self.header_mod.collect(doc)
        header = self.sent.message(collected)
        request = SaveRequest(save_id, self.master.api.doc_uuid(doc), plan.to_seq, tmp, header, sidecar)
        self._last = {"request": request, "collected": collected, "on_reply": on_reply}
        self.pool.send(SLOT, request, lambda reply: self.post(lambda: self._reply(reply)))
        return plan.to_seq

    def resend(self, save_id, need):
        from dataclasses import replace  # noqa: PLC0415

        last = self._last
        header = self.sent.message(last["collected"], force=need)
        request = replace(last["request"], header=header)
        last["request"] = request
        last["resent"] = True
        self.pool.send(SLOT, request, lambda reply: self.post(lambda: self._reply(reply)))

    def _acked(self, plan, reply) -> None:
        if isinstance(reply, Exception):
            self.master.replicas[SLOT].acked_seq = None
        elif not self.master.note_ack(SLOT, plan, reply):
            self.master.replicas[SLOT].acked_seq = None

    def _reply(self, reply) -> None:
        last = self._last
        if not last:     # open-190 G: the save was given up (abort) before its reply came; nothing waits for it
            return
        status = getattr(reply, "status", "")
        if status == "need_header" and not last.get("resent"):
            pass                                     # the job asks `resend` once
        else:
            self._last = {}
            if status == "done":
                self.sent.delivered(last["request"].header)
            else:
                self.master.replicas[SLOT].acked_seq = None   # resync / error / worker gone: re-sync next time
        if last:
            last["on_reply"](reply)

    def abort(self) -> None:
        """Kill the worker (a pool starts a fresh one); the replica is re-synced from the file next time."""
        self._last = {}
        self.master.replicas[SLOT].acked_seq = None
        self.pool.kill(SLOT)

    def close(self, wait: bool = False) -> None:
        try:
            self.pool.close(wait=wait, timeout=QUIT_WAIT_S)
        finally:
            self.master.close()


class ClaimBackend:  # pragma: no cover - GUI/runtime integration (exercised by the live checks)
    """BUG-2253: the document's own scheduler pool writes its saves, so a saved document holds no extra worker
    process. A save claims an idle slot of `PoolExecutor` (the scheduler dispatches around it), syncs that slot's
    replica through the executor's own master and releases the claim when the report arrives or the save is given
    up. When every slot is busy computing, a private one-worker `PoolBackend` serves the save instead (created on
    that first contention, closed as soon as a claim succeeds again)."""

    def __init__(self, doc, executor, *, post: Callable, current: Callable):
        from foamcad.replica import header as header_mod  # noqa: PLC0415

        self.doc = doc
        self.executor = executor
        self.post = post
        self.current = current          # () -> bool: the scheduler entry this claims from is still the live one
        self.header_mod = header_mod
        self.sent = header_mod.Sent()
        self.slot = None
        self.generation = None
        self.private = None             # PoolBackend used while no slot could be claimed
        self._active = None             # the backend serving the save in flight
        self._last: dict = {}
        self._leaving = None            # BUG-5022: who hears the answer of a save whose document was closed
        self.syncs: list = []

    def valid(self) -> bool:
        return bool(self.current())

    def disabled(self) -> bool:
        return not self.executor.pool.usable() and self.private is not None and self.private.disabled()

    def _claimable(self) -> bool:
        ex = self.executor
        if ex.claimed:
            return False
        return any(n not in ex.busy and ex.pool.slots[n].ready for n in ex.pool.usable())

    def usable(self) -> bool:
        if self._last or not self.valid():
            return False
        if self._claimable():
            return True
        return self._private().usable()

    def _private(self):
        if self.private is None:
            self.private = PoolBackend(self.doc, post=self.post)
        return self.private

    def submit(self, doc, tmp, sidecar, save_id, on_reply, kind="save"):
        from foamcad.replica.linked_files import linked_documents  # noqa: PLC0415
        from foamcad.replica.messages import SaveRequest  # noqa: PLC0415

        ex = self.executor
        name = ex.claim_slot("save") if self.valid() else None
        linked = [d.Name for d in linked_documents(doc)] if kind == "save" else []
        if linked and (name is None or ex.link_state()[0] != "ready"):   # BUG-4773: another worker has no linked files
            if name is not None:
                ex.release_slot(name)
            return "no worker holds the files it links to"
        if name is None:
            self._active = self._private()
            return self._active.submit(doc, tmp, sidecar, save_id, on_reply, kind=kind)
        if self.private is not None:
            self.private.close()
            self.private = None
        self._active, self.slot = self, name
        slot = ex.pool.slots[name]
        if self.generation != (name, slot.generation):
            self.sent.forget()
            self.generation = (name, slot.generation)
        try:
            plan = _plan(ex.master, kind, lambda: ex.sync_claimed(name, allow_snapshot=False), name)
        except Exception:
            self._release()
            raise
        if plan is None:
            self._release()
            return "the replica needs a saveCopy snapshot (no usable file basis)"
        self.syncs.append((plan.kind, plan.bytes))
        collected = self.header_mod.collect(doc)
        request = SaveRequest(save_id, ex.master.api.doc_uuid(doc), plan.to_seq, tmp, self.sent.message(collected),
                              sidecar, linked=linked)
        self._last = {"request": request, "collected": collected, "on_reply": on_reply}
        ex.pool.send(name, request, lambda reply: self.post(lambda: self._reply(reply)))
        return plan.to_seq

    def resend(self, save_id, need):
        if self._active is not self:
            return self._active.resend(save_id, need)
        from dataclasses import replace  # noqa: PLC0415

        last = self._last
        request = replace(last["request"], header=self.sent.message(last["collected"], force=need))
        last["request"] = request
        last["resent"] = True
        self.executor.pool.send(self.slot, request, lambda reply: self.post(lambda: self._reply(reply)))

    def _reply(self, reply) -> None:
        last = self._last
        if not last:     # open-190 G: the save was given up (abort) before its reply came; nothing waits for it
            leaving, self._leaving = self._leaving, None
            if leaving is not None:
                leaving(reply)
            return
        status = getattr(reply, "status", "")
        if status == "need_header" and not last.get("resent"):
            pass                                     # the job asks `resend` once
        else:
            self._last = {}
            if status == "done":
                self.sent.delivered(last["request"].header)
            else:
                self.executor.master.replicas[self.slot].acked_seq = None   # resync / error / worker gone
            self._release()
        if last:
            last["on_reply"](reply)

    def _release(self) -> None:
        slot, self.slot = self.slot, None    # BUG-5022: kept, it gave up the claim of another document's save later
        if slot is not None:
            self.executor.release_slot(slot)

    def abort(self) -> None:
        if self._active is not self:
            return self._active.abort()
        self._last = {}
        self.executor.abort_claimed(self.slot)
        self._release()

    def close(self, wait: bool = False) -> None:
        """BUG-5022: a worker that writes is left to its end, and its answer still reaches the save, which then removes
        its files. Unheard, they stayed until the save's time limit."""
        if self._last:
            self._leaving, self._last = self._last["on_reply"], {}
        self._release()
        if self.private is not None:
            self.private.close(wait)


# ------------------------------------------------------------------------------------------------------ the driver

def _same_file(a, b) -> bool:
    """BUG-2666: the same file (case, separators, 8.3 short names and links resolved); an empty name is none."""
    if not a or not b:
        return False
    try:
        return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(os.path.realpath(str(b)))
    except (TypeError, ValueError, OSError):
        return False


class SaveDriver:  # pragma: no cover - GUI/runtime integration
    """Backends per document, the save hook, and the observer that keeps them honest."""

    def __init__(self):
        self.backends: dict = {}
        self.jobs: dict = {}
        self.observer = None
        self.history: list = []          # finished/fallen-back job summaries, newest last (evidence)
        self.inbox: deque = deque()      # answers of the workers on their way to the GUI thread
        self.leaving: list = []          # BUG-5022: jobs of closed documents whose files are still there
        self._inline: set = set()        # BUG-4773: documents whose stock save after a fallback is running

    # -- plumbing -----------------------------------------------------------------------------------------
    def _post(self, fn) -> None:
        from . import job_host  # noqa: PLC0415

        self.inbox.append(fn)
        job_host.host().owner.call.emit(self._take)

    def _take(self) -> bool:
        """Run the oldest answer; False when there is none (`finish_now` was faster than the event loop)."""
        try:
            fn = self.inbox.popleft()
        except IndexError:
            return False
        fn()
        return True

    def backend_for(self, doc, create: bool = True):
        backend = self.backends.get(doc.Name)
        from . import job_host  # noqa: PLC0415

        entry = job_host.host().entries.get(doc.Name) if (backend is not None or create) else None
        if isinstance(backend, ClaimBackend) and not backend.valid():    # its scheduler entry was replaced or closed
            self.backends.pop(doc.Name).close()
            backend = None
        if entry is not None and not isinstance(backend, ClaimBackend) and doc.Name not in self.jobs:
            # BUG-2253: the document has a scheduler pool now: its saves use a slot of it, the private worker goes
            if backend is not None:
                self.backends.pop(doc.Name).close()
            executor = entry.scheduler.executor
            backend = self.backends[doc.Name] = ClaimBackend(
                doc, executor, post=self._post,
                current=lambda name=doc.Name, ex=executor: getattr(job_host.host().entries.get(name), "scheduler",
                                                                  None) is not None
                and job_host.host().entries[name].scheduler.executor is ex)
        if backend is None and create:
            from foamcad.compute import budget  # noqa: PLC0415

            if budget.core_budget() < 2:
                return None
            backend = self.backends[doc.Name] = PoolBackend(doc, post=self._post)
        return backend

    def install(self) -> None:
        import FoamApp  # noqa: PLC0415

        if self.observer is not None:
            return
        driver = self

        class _Observer:
            def slotCreatedDocument(self, doc):  # noqa: N802 - FoamCAD observer slot name
                driver.hook(doc)

            def slotDeletedDocument(self, doc):  # noqa: N802
                driver.closed(doc.Name)

            def slotFinishSaveDocument(self, doc, filename=""):  # noqa: N802
                job = driver.jobs.get(doc.Name)
                # BUG-2666: only a stock save of the job's own file supersedes it; a replica copy, a recovery
                # checkpoint or an export of this document finishing meanwhile used to drop the user's save
                if job is not None and job.kind == "save" and not job.finishing and _same_file(filename, job.target):
                    job.superseded = True

        class _ViewObserver:
            def slotDeletedDocument(self, view):  # noqa: N802 - before the model and its display are deleted
                if view.Document.Name not in driver.jobs:
                    return
                from PySide6 import QtCore, QtWidgets  # noqa: PLC0415

                QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
                try:
                    driver.finish_now(view.Document.Name)
                finally:
                    QtWidgets.QApplication.restoreOverrideCursor()

        import FoamGui  # noqa: PLC0415

        self.observer, self.view_observer = _Observer(), _ViewObserver()
        FoamApp.addDocumentObserver(self.observer)
        FoamGui.addDocumentObserver(self.view_observer)
        for doc in FoamApp.listDocuments().values():
            self.hook(doc)

    def hook(self, doc) -> None:
        try:
            doc.setSaveHook(lambda document, save_as: self.on_save(document, save_as))
        except Exception:  # noqa: BLE001 - a document without the hook just saves inline
            pass

    def finish_now(self, name: str) -> None:
        """BUG-5022: *name* is about to go, and a Save of it is not in the file yet: "Discard" in the question that comes
        with the close means the changes made after that Save, and the Save itself was lost with them. The worker's
        answer is waited for; a save no worker has begun, or one that does not end, is written here."""
        until = time.perf_counter() + CLOSE_WAIT_S
        while True:
            job = self.jobs.get(name)
            if job is None or job.kind != "save" or job.superseded or job.ended():
                return None
            if job.state != "waiting" or time.perf_counter() > until:
                return job._fallback("the document is being closed")
            if not self._take():
                time.sleep(0.01)

    def finish_saves(self) -> None:
        """FoamCAD quits, its workers still run (`quit_workers.stop_workers`)."""
        for name in list(self.jobs):
            self.finish_now(name)

    def closed(self, name: str) -> None:
        job = self.jobs.pop(name, None)
        if job is not None:
            job.closed = True
            self.leaving = [j for j in self.leaving if not j.ended() or j.files()] + [job]
        backend = self.backends.pop(name, None)
        if backend is not None:
            backend.close()

    def shutdown(self) -> None:
        """FoamCAD quits: no answer and no timer comes any more, and the workers of the scheduler have ended."""
        for name in list(self.backends):
            self.closed(name)
        for job in self.leaving:
            job.backend.close(wait=True)
            if not job.ended():
                job._drop("FoamCAD was closed")
            until = time.perf_counter() + QUIT_WAIT_S
            while _discard(job.files()) and time.perf_counter() < until:
                time.sleep(0.05)

    # -- explicit Save -------------------------------------------------------------------------------------
    def eligible(self, doc, legacy: bool = False, linked: bool = False) -> bool:
        """A worker can write *doc*; *legacy*: also from a legacy .FCStd file (a Save As to a new .foamcad);
        *linked*: also a document that links to other files, while workers hold copies of them (BUG-4773: a Save under
        the same name only; under another one the links' paths change)."""
        if not enabled() or doc.Restoring or doc.isSavingCopy():
            return False
        path = str(doc.FileName or "")
        if not path or not (legacy or path.lower().endswith(_SUFFIXES)) or not os.path.isfile(path):
            return False
        try:
            if len(doc.getDependentDocuments()) > 1:
                from .job_host import links_ready  # noqa: PLC0415

                return linked and links_ready(doc)
        except Exception:  # noqa: BLE001
            return False
        return True

    def on_save(self, doc, save_as: bool) -> bool:
        """The save hook: True when a worker is writing the file (Std_Save only; see the module docstring)."""
        try:
            return self._on_save(doc, save_as)
        except Exception as exc:  # noqa: BLE001 - never let the hook fail a Save: the stock save runs
            import FoamApp  # noqa: PLC0415

            FoamApp.Console.PrintWarning("[FoamCAD] worker save unavailable, saving inline: %s: %s\n"
                                         % (type(exc).__name__, exc))
            return False

    def _on_save(self, doc, save_as: bool) -> bool:
        if doc.Name in self._inline:
            return False                  # BUG-4773: the stock save of a worker save that fell back
        job = self.jobs.get(doc.Name)
        saving = job is not None and job.kind == "save"
        reason = save_redirect_reason(str(getattr(doc, "FileName", "") or ""))
        if reason and not saving:
            # BUG-3748/3753: a legacy or read-only file is never saved over; FoamCAD's own Save As dialog asks why.
            # BUG-4344: a recovery checkpoint in flight no longer skips this (the stock save wrote the legacy file)
            return redirect_to_save_as(doc, reason, ask=not save_as)
        if save_as:
            return self._on_save_as(doc)
        if not saving and not may_write(doc):
            return True                   # F-1-4: somebody else's file, and the user said no
        if job is None:
            _end_worker_copy(doc.Name)    # BUG-4773: else `eligible` finds the session open and the save runs inline
        if not self.eligible(doc, linked=True):
            return False
        if saving:                        # a save of this document is already in flight
            job.again = True              # BUG-4967: this Save wrote nothing when the worker had an older revision
            say_save_follows(doc)
            return True
        if job is not None:
            return False                  # BUG-4344: a recovery checkpoint in flight swallowed the user's Save: inline
        backend = self.backend_for(doc)   # creating it starts the worker; BUG-4468: this save waits for it
        if backend is None:
            return False
        job = WorkerSave(doc, backend, kind="save", on_finished=self._finished, on_dropped=self._dropped,
                         on_fallback=lambda reason, name=doc.Name: self._fell_back(name, reason),
                         wait_for_worker=START_WAIT_S, warm=_warm_workflow, watch_view=_watch_view,
                         may_write=may_write)
        if not self._start(doc, job):
            return False
        if job.state == "starting":
            say_waiting_for_worker(doc)
        return True

    def _start(self, doc, job) -> bool:
        """Start *job*, known in `jobs` before it starts: one that falls back while it starts takes itself out.
        BUG-4773: it was entered afterwards, so an ended job stayed there and later Saves wrote nothing."""
        self.jobs[doc.Name] = job
        started = False
        try:
            started = job.start()
        finally:
            if not started:
                self.jobs.pop(doc.Name, None)
        return started

    def _save_again(self, job) -> None:
        """BUG-4967: the Save made while *job* ran, now that it ended and its file may lack the newest edits."""
        if job.closed:
            return
        import FoamApp  # noqa: PLC0415
        import FoamGui  # noqa: PLC0415

        doc = FoamApp.listDocuments().get(job.name)
        gui = FoamGui.getDocument(job.name) if doc is not None else None
        if gui is not None and gui.Modified and not self.on_save(doc, False):
            gui.save()

    def _on_save_as(self, doc) -> bool:
        """Save As (BUG-1483): the file dialog, the stock rename, then the same worker write as Save.

        True means this hook handled it (a cancelled dialog included); False only when it did nothing at all
        and the stock dialog should run. Once a path is chosen the answer is always True: a worker that cannot
        start writes inline to the new name, so the user is never asked twice.
        """
        # BUG-4937: the stock dialog does not know the files of the other tabs of Erevnaa.AI; there it never runs
        stock = (lambda: save_under_chosen_name(doc)) if open_files.active() else (lambda: False)
        if os.environ.get("FOAMCAD_WORKER_SAVE_AS", "") == "0" or not self.eligible(doc) or doc.Name in self.jobs:
            return stock()
        backend = self.backend_for(doc)
        if backend is None or backend.disabled():   # BUG-4468: a worker still starting is waited for
            return stock()
        name = doc.Name
        path = choose_save_as_path(doc)
        if closed_meanwhile(doc, name):
            return True
        if path is None:
            say_not_saved(doc, tr("no file name was chosen"))   # BUG-4344: as the stock Save As, never silent
            return True
        old, started = self._start_save_as(doc, backend, path)
        if started:
            return True
        try:
            doc.save()                    # the stock bracket, to the new name
        except Exception:  # noqa: BLE001 - the name must not stay switched when nothing was written
            restore_after_failed_save_as(doc, old)
            raise
        add_recent_file(path)
        return True

    def _start_save_as(self, doc, backend, path: str):
        """Name *doc* after *path* and start the worker write; (the rename's undo record, whether it started)."""
        master = getattr(backend, "master", None) or getattr(getattr(backend, "executor", None), "master", None)
        if master is not None:
            master.arm_file_base()        # the replica's base is the old file: the new name has no file until written
        old = rename_for_save_as(doc, path)
        job = WorkerSave(doc, backend, kind="save", on_finished=lambda j, p=path: self._finished_as(j, p),
                         on_fallback=lambda reason, name=doc.Name: self._fell_back(name, reason),
                         on_dropped=self._dropped, wait_for_worker=START_WAIT_S, warm=_warm_workflow,
                         watch_view=_watch_view, may_write=may_write)
        if not self._start(doc, job):
            return old, False
        if job.state == "starting":
            say_waiting_for_worker(doc)
        return old, True

    def worker_save_as(self, doc, path: str) -> bool:
        """BUG-4347: write *doc* to the chosen *path* with a worker, as Save As does (BUG-1483), also when its file is
        a legacy .FCStd (the redirect of BUG-3748): the pavilion's inline write held the GUI thread in BREP export
        for minutes. False when nothing started (the name is unchanged; the caller writes inline)."""
        if os.environ.get("FOAMCAD_WORKER_SAVE_AS", "") == "0" or doc.Name in self.jobs:
            return False
        if not self.eligible(doc, legacy=True):
            return False
        backend = self.backend_for(doc)
        if backend is None or backend.disabled():   # BUG-4468: a worker still starting is waited for
            return False
        old, started = self._start_save_as(doc, backend, path)
        if not started:
            restore_after_failed_save_as(doc, old)
        return started

    def _finished_as(self, job, path: str) -> None:
        self._finished(job)
        add_recent_file(path)

    def _finished(self, job) -> None:
        self.jobs.pop(job.name, None)
        self.history.append(self._summary(job))
        try:
            import FoamGui  # noqa: PLC0415

            gui = FoamGui.getDocument(job.name)
            if job.clean and gui is not None:
                gui.Modified = False
            elif not job.clean:
                from . import autosave  # noqa: PLC0415

                tracker = autosave._TRACKER[0]
                if tracker is not None:
                    tracker.mark_changed(job.doc)         # edits made during the save are not on disk
        except Exception:  # noqa: BLE001
            pass
        if job.again and not job.clean:
            self._save_again(job)

    def _dropped(self, job) -> None:
        """The job's result was not wanted (document closed, a stock save of the file won): forget it, or every later
        Save of the document would wait for it."""
        if self.jobs.get(job.name) is job:
            self.jobs.pop(job.name)
        self.history.append(self._summary(job))
        if job.again:
            self._save_again(job)

    def _fell_back(self, name: str, reason: str) -> None:
        job = self.jobs.pop(name, None)
        if job is not None:
            self.history.append(self._summary(job))
        import FoamApp  # noqa: PLC0415

        FoamApp.Console.PrintWarning("[FoamCAD] worker save of %s fell back to the inline save: %s\n" % (name, reason))
        try:
            import FoamGui  # noqa: PLC0415

            gui = FoamGui.getDocument(name)
            if gui is not None:
                self._inline.add(name)      # the hook stands aside, also inside Std_Save, where it would run again
                gui.save()
        except Exception as exc:  # noqa: BLE001
            FoamApp.Console.PrintError("[FoamCAD] inline save after a worker fallback failed: %s\n" % exc)
        finally:
            self._inline.discard(name)

    @staticmethod
    def _summary(job) -> dict:
        return {"document": job.name, "kind": job.kind, "state": job.state, "reason": job.reason, "seq": job.seq,
                "clean": job.clean, "aborts": job.aborts, **job.timings}

    # -- autosave --------------------------------------------------------------------------------------------
    def checkpoint(self, store, doc, on_done) -> bool:
        """Write a recovery checkpoint of ``doc`` with a worker. False: nothing started, checkpoint inline.

        The first call for a document only starts its worker (and returns False): the inline checkpoint runs.
        """
        if not enabled() or doc.Restoring or doc.isSavingCopy() or doc.Name in self.jobs:
            return False
        backend = self.backend_for(doc)
        if backend is None:
            return False
        try:
            external = store.begin_external(doc, reason="autosave", on_done=on_done)
        except Exception:  # noqa: BLE001
            return False
        job = WorkerSave(doc, backend, kind="checkpoint", checkpoint=external, skip_thumbnail=True,
                         on_finished=self._finished_checkpoint, warm=_warm_workflow,
                         on_fallback=lambda reason, name=doc.Name, store=store, doc=doc, on_done=on_done:
                         self._checkpoint_fell_back(name, reason, store, doc, on_done))
        if not self._start(doc, job):
            external.abandon()
            return False
        return True

    def _finished_checkpoint(self, job) -> None:
        self.jobs.pop(job.name, None)
        self.history.append(self._summary(job))

    def _checkpoint_fell_back(self, name, reason, store, doc, on_done) -> None:
        job = self.jobs.pop(name, None)
        if job is not None:
            self.history.append(self._summary(job))
        import FoamApp  # noqa: PLC0415

        FoamApp.Console.PrintWarning("[FoamCAD] worker checkpoint of %s fell back to the inline path: %s\n"
                                     % (name, reason))
        try:
            from . import autosave  # noqa: PLC0415 - BUG-2349 r5: sliced between GUI turns, not one saveCopy

            autosave.checkpoint_inline(store, doc, on_done)
        except Exception as exc:  # noqa: BLE001
            FoamApp.Console.PrintError("[FoamCAD] inline checkpoint after a worker fallback failed: %s\n" % exc)


def save_as_title(path: str) -> str:
    """The Label the stock ``Document.saveAs`` gives a file: its name without folder and extension."""
    return Path(path).stem


def normalise_save_as_path(path: str) -> str:
    """The dialog's answer with the one supported extension, so a bare name still saves a .foamcad file."""
    return path if path.lower().endswith(_SUFFIXES) else path + _SUFFIXES[0]


def rename_for_save_as(doc, path: str) -> dict:
    """``Document.saveAs``'s own steps, minus the write: FileName and Label follow the new path.

    Returns what ``restore_after_failed_save_as`` needs to undo it.
    """
    old = {"FileName": doc.FileName, "Label": doc.Label}
    doc.FileName = path
    doc.Label = save_as_title(path)
    return old


def restore_after_failed_save_as(doc, old: dict) -> None:
    doc.FileName = old["FileName"]
    doc.Label = old["Label"]


def file_read_only(path: str) -> bool:
    """BUG-3748: *path* is a file that cannot be written (the read-only attribute, or no write permission)."""
    return bool(path) and os.path.isfile(path) and not os.access(path, os.W_OK)


def file_held(path: str) -> bool:
    """BUG-4480: another process has *path* open, so the core's write test (``FileInfo::isWritable``: an open for
    writing with no sharing) would refuse it as read-only. The same open, closed at once; False off Windows, for a
    missing file and for any other error (a really read-only file is ``file_read_only``)."""
    if os.name != "nt" or not path or not os.path.isfile(path):
        return False
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.CreateFileW(str(path), 0x40000000, 0, None, 3, 0x80, None)  # GENERIC_WRITE, no sharing, EXISTING
    if handle is None or handle == ctypes.c_void_p(-1).value:
        return ctypes.get_last_error() in (32, 33)   # ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION
    kernel.CloseHandle(handle)
    return False


def transient_lock(exc: Exception, path: str) -> bool:
    """BUG-3910/BUG-4480: *exc* is the core's "read-only" refusal of a file that is writable (held, not read-only)."""
    return "read-only" in str(exc) and bool(path) and os.path.isfile(path) and not file_read_only(path)


#: BUG-4333: pauses between the tries of ``save_retrying`` (3.75 s in all). 0.8 s was too short on a fresh copy of a
#: file: the open's worker replicas read it and the on-access virus scan holds it for seconds on a busy machine.
SAVE_RETRY_PAUSES_S = (0.25, 0.5, 1.0, 2.0)


def save_retrying(save, path: str, pauses=SAVE_RETRY_PAUSES_S, sleep=None):
    """BUG-3910: ``save()``, tried again when it fails as "read-only" on a file that is writable.

    The core save opens the file with no sharing first (``FileInfo::isWritable``), so a short-lived handle of another
    reader (a worker opening its file basis, a virus scanner) reads as a read-only file; a minute later the same save
    worked. A file that really is read-only fails at once. One try more than ``pauses``, waiting longer each time."""
    for attempt in range(len(pauses) + 1):
        try:
            return save()
        except Exception as exc:  # noqa: BLE001 - re-raised unless it is the transient lock
            if attempt >= len(pauses) or "read-only" not in str(exc) or not os.path.isfile(path)                     or file_read_only(path):
                raise
            (sleep or time.sleep)(pauses[attempt])
    return None


def save_redirect_reason(path: str) -> str:
    """BUG-3748/BUG-3753: why a Save of the file at *path* must go to a new file (FoamCAD's Save As), or "".

    A legacy .FCStd file is kept as it is (Save wrote nothing to it and opened a native dialog with no word why); a
    read-only file cannot be saved over (Save failed with a message that named no file and offered no way out)."""
    if not path:
        return ""
    if not path.lower().endswith(_SUFFIXES):
        return tr("'{file}' is a legacy .FCStd file. FoamCAD keeps it unchanged and saves the model as a new "
                  ".foamcad file.").format(file=path)
    if file_read_only(path):
        return tr("'{file}' is read-only, so it cannot be saved over. Save the model under a new name.").format(
            file=path)
    return ""


def redirect_to_save_as(doc, reason: str, ask: bool = True) -> bool:  # pragma: no cover - GUI
    """Say *reason* and save *doc* under a name chosen in FoamCAD's Save As dialog (written inline, as the stock
    Save As). Always True: the stock save never runs after this (it would open the native dialog or fail)."""
    import FoamGui  # noqa: PLC0415
    from PySide6 import QtWidgets  # noqa: PLC0415

    from .statusbar import say, user_message  # noqa: PLC0415

    user_message("[FoamCAD] " + reason + "\n")
    if ask:
        name = doc.Name
        answer = QtWidgets.QMessageBox.question(
            FoamGui.getMainWindow(), tr("Save under a new name"), reason + "\n\n" + tr("Choose a new file name now?"),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.Yes)
        if answer != QtWidgets.QMessageBox.Yes:
            say(tr("Saving aborted"), 2000)
            return True
        if closed_meanwhile(doc, name):  # BUG-5047
            return True
    return save_under_chosen_name(doc)


def save_under_chosen_name(doc) -> bool:  # pragma: no cover - GUI
    """FoamCAD's Save As dialog and the write, by a worker where one can; always True (handled)."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415
    from PySide6 import QtWidgets  # noqa: PLC0415

    name = doc.Name
    path = choose_save_as_path(doc)
    if closed_meanwhile(doc, name):
        return True
    if path is None:
        say_not_saved(doc, tr("no file name was chosen"))   # BUG-4344: the legacy pavilion's Save As said nothing
        return True
    try:
        if driver().worker_save_as(doc, path):
            return True                   # BUG-4347: a worker writes it; `_finished_as` clears Modified, adds the file
    except Exception as exc:  # noqa: BLE001 - the inline write below is always available
        FoamApp.Console.PrintWarning("[FoamCAD] worker save unavailable, saving inline: %s: %s\n"
                                     % (type(exc).__name__, exc))
    old = {"FileName": doc.FileName, "Label": doc.Label}
    try:
        doc.saveAs(path)                  # names the document after the new file, then writes it
    except Exception as exc:  # noqa: BLE001 - say what failed and where
        restore_after_failed_save_as(doc, old)   # BUG-149: saveAs names the document before it writes
        FoamApp.Console.PrintError("[FoamCAD] Saving {label} to '{file}' failed: {error}\n".format(
            label=doc.Label, file=path, error=exc))
        QtWidgets.QMessageBox.warning(FoamGui.getMainWindow(), tr("Could not save document"),
                                      tr("Saving to '{file}' failed:\n{error}").format(file=path, error=exc))
        return True
    gui = FoamGui.getDocument(doc.Name)
    if gui is not None:
        gui.Modified = False
    add_recent_file(path)
    return True


def may_write(doc) -> bool:  # pragma: no cover - GUI
    """F-1-4: whether a save of *doc* may replace its file, also asked by src/Gui/Document.cpp (closing, Save All).

    A file somebody else wrote since it was opened or saved here is asked about: Save As names the model after another
    file, which the caller then writes. A new model that was never saved and
    whose name was taken meanwhile (two windows, both with Design_00) gets the next free name, and the status bar says
    so."""
    if not file_stamps.changed(doc):
        return True
    name = os.path.basename(str(doc.FileName))
    if file_stamps.never_had_file(doc):
        from .scene_fx import pb_scene  # noqa: PLC0415
        from .statusbar import say, user_message  # noqa: PLC0415

        free = file_stamps.take_free_name(doc)
        pb_scene.file_name_given(doc.Name, doc.FileName)
        text = tr("{name} is taken by another program or window; this model is saved as {free}").format(
            name=name, free=os.path.basename(free))
        user_message("[FoamCAD] " + text + "\n")
        say(text, 10000)
        return True
    import FoamGui  # noqa: PLC0415
    from PySide6 import QtWidgets  # noqa: PLC0415

    called = doc.Name
    box = QtWidgets.QMessageBox(FoamGui.getMainWindow())
    box.setIcon(QtWidgets.QMessageBox.Warning)
    box.setWindowTitle(tr("Save FoamCAD Document"))
    box.setText(tr("{name} was changed by another window or program since it was opened here.").format(name=name))
    box.setInformativeText(tr("Overwrite replaces those changes with this model. Save As keeps both."))
    other_name = box.addButton(tr("Save As..."), QtWidgets.QMessageBox.AcceptRole)
    overwrite = box.addButton(tr("Overwrite"), QtWidgets.QMessageBox.DestructiveRole)
    cancel = box.addButton(QtWidgets.QMessageBox.Cancel)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    if closed_meanwhile(doc, called):
        return False
    chosen = box.clickedButton()
    if chosen == other_name:
        path = choose_save_as_path(doc)
        if closed_meanwhile(doc, called):
            return False
        if path is None:
            say_not_saved(doc, tr("no file name was chosen"))
            return False
        rename_for_save_as(doc, path)
        add_recent_file(path)
    elif chosen != overwrite:
        say_not_saved(doc, tr("another program or window changed its file"))
        return False
    file_stamps.accept(doc)
    return True


def closed_meanwhile(doc, name: str) -> bool:
    """BUG-5046: whether *doc*, called *name*, was closed while a file dialog was open; the status bar says so."""
    import FoamApp  # noqa: PLC0415

    if FoamApp.listDocuments().get(name) is doc:
        return False
    from .statusbar import say  # noqa: PLC0415

    say(tr("Not saved: the document was closed"), 5000)
    return True


def say_not_saved(doc, why: str) -> None:
    """BUG-4344: a Save or Save As that writes nothing says so -- "Saving aborted" in the status bar, as the stock
    dialog's cancel does, and why in the Report view. The pavilion's Save As wrote no file and said nothing."""
    import FoamApp  # noqa: PLC0415

    label = getattr(doc, "Label", "") or getattr(doc, "Name", "")
    FoamApp.Console.PrintMessage("[FoamCAD] %s\n" % tr("{label} was not saved: {why}").format(label=label, why=why))
    try:
        from .statusbar import say  # noqa: PLC0415

        say(tr("Saving aborted"), 2000)
    except Exception:  # noqa: BLE001 - no main window (headless): the Report view line stands
        pass


def say_waiting_for_worker(doc) -> None:
    """BUG-4468: a Save waiting for its starting worker says so (the document keeps its modified mark until written)."""
    import FoamApp  # noqa: PLC0415

    label = getattr(doc, "Label", "") or getattr(doc, "Name", "")
    text = tr("Saving {label}: the save worker is starting").format(label=label)
    FoamApp.Console.PrintLog("[FoamCAD] %s\n" % text)
    try:
        from .statusbar import say  # noqa: PLC0415

        say(text, 5000)
    except Exception:  # noqa: BLE001 - no main window (headless): the Report view line stands
        pass


def say_save_follows(doc) -> None:
    """BUG-4967: a Save made while the worker still writes the one before says that it comes next."""
    import FoamApp  # noqa: PLC0415

    label = getattr(doc, "Label", "") or getattr(doc, "Name", "")
    text = tr("Saving {label}: the newest changes are written as soon as the save under way ends").format(label=label)
    FoamApp.Console.PrintLog("[FoamCAD] %s\n" % text)
    try:
        from .statusbar import say  # noqa: PLC0415

        say(text, 5000)
    except Exception:  # noqa: BLE001 - no main window (headless): the Report view line stands
        pass


def say_waiting_for_file(doc) -> None:
    """BUG-4480: a Save waiting for another program to let go of its file says so (written once it is free)."""
    import FoamApp  # noqa: PLC0415

    label = getattr(doc, "Label", "") or getattr(doc, "Name", "")
    text = tr("Saving {label}: waiting for another program to release the file").format(label=label)
    FoamApp.Console.PrintLog("[FoamCAD] %s\n" % text)
    try:
        from .statusbar import say  # noqa: PLC0415

        say(text, 5000)
    except Exception:  # noqa: BLE001 - no main window (headless): the Report view line stands
        pass


def choose_save_as_path(doc):  # pragma: no cover - GUI
    """The Save As file dialog; None when cancelled or *doc* went. The stock dialog's title, start name and filter."""
    import FoamApp  # noqa: PLC0415

    from .options_host import file_dialog  # noqa: PLC0415

    # 2C.5: beside the document once saved; a new one opens in the folder the last document went to.
    start = os.path.splitext(doc.FileName)[0] if doc.FileName else doc.Label
    called = doc.Name
    path = file_dialog("save", None, tr("Save FoamCAD Document"), "FoamCAD Document (*.foamcad)", key="document",
                       name=start, any_document=True)
    if not path or FoamApp.listDocuments().get(called) is not doc:  # BUG-5047: the caller says closed_meanwhile
        return None
    path = normalise_save_as_path(path)
    if refuse_open_elsewhere(path):
        return choose_save_as_path(doc)
    other = open_in_another_tab(doc, path, FoamApp.listDocuments().values())
    return None if other is not None and not confirm_replace_open(other, path) else path


def refuse_open_elsewhere(path: str) -> bool:  # pragma: no cover - GUI
    """BUG-4937: whether another FoamCAD tab has *path* open; the user is told, and the caller asks for another name.
    Also asked by the stock dialogs of Save a Copy, Save All and closing (src/Gui/Document.cpp)."""
    path = normalise_save_as_path(path)
    if not open_files.elsewhere(path):
        return False
    import FoamGui  # noqa: PLC0415
    from PySide6 import QtWidgets  # noqa: PLC0415

    QtWidgets.QMessageBox.warning(FoamGui.getMainWindow(), tr("Save FoamCAD Document"), elsewhere_text(path))
    return True


def elsewhere_text(path: str) -> str:
    """BUG-4937: why nothing is saved to *path*: another FoamCAD window has it open and would save over it."""
    return tr("{name} is open in another FoamCAD tab, so it cannot be saved over. Choose another file name.").format(
        name=os.path.basename(path))


def open_in_another_tab(doc, path: str, documents):
    """BUG-3746: the other open document whose file *path* is, or None."""
    return next((d for d in documents if d.Name != doc.Name and _same_file(d.FileName, path)), None)


def confirm_replace_open(other, path: str) -> bool:  # pragma: no cover - GUI
    """The same question as stock Document::saveAs asks (src/Gui/Document.cpp)."""
    import FoamGui  # noqa: PLC0415
    from PySide6 import QtWidgets  # noqa: PLC0415

    answer = QtWidgets.QMessageBox.question(
        FoamGui.getMainWindow(), tr("File open in another tab"),
        tr("'{file}' is open in the tab '{label}'. Saving here replaces its file; that tab keeps the old model and "
           "could save it over this one. Replace it?").format(file=path, label=other.Label),
        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
    return answer == QtWidgets.QMessageBox.Yes


def add_recent_file(path: str) -> None:  # pragma: no cover - GUI
    """Stock saveAs puts the file on File > Recent; the worker path does it when the write finishes."""
    try:
        import FoamGui  # noqa: PLC0415
        from PySide6 import QtCore  # noqa: PLC0415

        action = FoamGui.getMainWindow().findChild(QtCore.QObject, "recentFiles")
        if action is not None:
            QtCore.QMetaObject.invokeMethod(action, "appendFile", QtCore.Qt.DirectConnection,
                                            QtCore.Q_ARG(str, path))
    except Exception:  # noqa: BLE001 - a missing recent entry never fails a save
        pass


_DRIVER = [None]


def driver() -> SaveDriver:
    if _DRIVER[0] is None:
        _DRIVER[0] = SaveDriver()
    return _DRIVER[0]


def install() -> SaveDriver:  # pragma: no cover - GUI/runtime integration
    """Hook every document's Save to the worker path; safe to call repeatedly."""
    instance = driver()
    instance.install()
    file_stamps.edited_in_window = edited
    return instance


def edited(doc) -> bool:  # pragma: no cover - GUI
    """F-1-5: whether an open document differs from its file; one without a window is as it was opened until it changes."""
    import FoamGui  # noqa: PLC0415

    gui = FoamGui.getDocument(doc.Name)
    return int(doc.ChangeSeq) > 0 and (gui is None or bool(gui.Modified))
