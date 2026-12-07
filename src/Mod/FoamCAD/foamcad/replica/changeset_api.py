# SPDX-License-Identifier: LGPL-2.1-or-later
"""The one seam between the sync protocol and the document binding.

The protocol (master/worker) talks only to a `ChangeSetApi`. `FoamAppApi` implements it over the C++
`Document.exportChangeSet` / `applyChangeSet` bindings (P2-DES section 1.5); tests substitute an in-memory fake.
It never imports `FoamApp`; the host passes the module in (layering: only the adapter packages may).
"""

from __future__ import annotations

import contextlib
import io
import re
import sys
import threading
import zipfile
from typing import Any, Protocol

from . import digest as _digest
from .errors import RESYNC_JOURNAL, RESYNC_TOMBSTONES


class ApiResyncRequired(Exception):
    """Raised by an adapter when `export` cannot serve `from_seq` (journal floor / tombstone cap)."""

    def __init__(self, reason: str = RESYNC_JOURNAL, detail: str = ""):
        super().__init__(detail or reason)
        self.reason = reason


class ApiConflict(Exception):
    """Raised by an adapter when `apply` refused the set; nothing was changed."""


class ChangeSetApi(Protocol):
    def seq(self, doc: Any) -> int: ...
    def tomb_floor(self, doc: Any) -> int: ...
    def doc_uuid(self, doc: Any) -> str: ...
    def export(self, doc: Any, from_seq: int) -> tuple[bytes, dict]:
        """(payload, info{from,to,nObjects,nDeleted,nCreated}); raises ApiResyncRequired."""
    def apply(self, doc: Any, data: bytes, *, strict: bool, record: bool, adopt_seq: bool,
              rederive_expressions: bool = False) -> dict:
        """info dict; raises ApiConflict. Nothing changes on a refusal."""
    def adopt_seq(self, doc: Any, seq: int) -> None: ...
    def object_digests(self, doc: Any) -> dict[int, str]: ...
    def save_snapshot(self, doc: Any, path: str) -> None: ...
    def open_snapshot(self, path: str, name: str) -> Any: ...
    def new_blank(self, name: str, uid: str) -> Any:
        """BUG-2586: a new, empty document that `doc_uuid` reports as `uid` (the master's)."""
    def close(self, doc: Any) -> None: ...
    def transaction(self, doc: Any, label: str) -> contextlib.AbstractContextManager: ...


def classify_resync(exc: Exception) -> str:
    """Reason for a refused export: the adapter's own, or guessed from the message."""
    reason = getattr(exc, "reason", None)
    if reason:
        return reason
    return RESYNC_TOMBSTONES if "tomb" in str(exc).lower() else RESYNC_JOURNAL


def _normalise(data, info) -> tuple[bytes, dict]:
    """The frozen C++ keys are objects / deleted / created; the protocol (and the fake) use nObjects ..."""
    info = dict(info)
    for wire, key in (("objects", "nObjects"), ("deleted", "nDeleted"), ("created", "nCreated")):
        if wire in info:
            info[key] = info[wire]
    return bytes(data), info


class ExportJob:
    """BUG-3299: one `Document.beginExportChangeSet` in flight. The set's data was taken on the owner thread when it
    began; its ZIP (the shapes' BREP and the deflate, 0.3-1.5 s of a GUI turn on the pavilion) is written on a C++
    thread. `wait` may run on any thread (it does not hold the GIL); `result` and `discard` run on the owner thread."""

    def __init__(self, doc, job: int):
        self._doc, self._job = doc, job
        self._outcome = None            # (payload, info), or the exception the write raised

    def wait(self, timeout_s: float | None = None) -> bool:
        """True once the ZIP is written (or the job is gone: `result` then says why); never raises."""
        if self._outcome is not None:
            return True
        try:
            wait_ms = -1 if timeout_s is None else max(0, int(timeout_s * 1000))
            return bool(self._doc.waitExportChangeSet(self._job, wait_ms))
        except Exception:  # noqa: BLE001 - a closed document: `result` reports it on the owner thread
            return True

    def result(self):
        """(payload, info) as `FoamAppApi.export` returns them; None while it is still being written. Raises
        RuntimeError when the write failed or the job was discarded. The outcome is kept: callers may share a job."""
        if self._outcome is None:
            try:
                got = self._doc.pollExportChangeSet(self._job)
            except Exception as exc:  # noqa: BLE001 - RuntimeError (the write failed), KeyError, a closed document
                self._outcome = exc if isinstance(exc, RuntimeError) else RuntimeError(str(exc))
            else:
                if got is None:
                    return None
                self._outcome = _normalise(*got)
        if isinstance(self._outcome, BaseException):
            raise self._outcome
        return self._outcome

    def discard(self) -> None:
        if self._outcome is None:
            self._outcome = RuntimeError("the change-set export was discarded")
            try:
                self._doc.discardExportChangeSet(self._job)
            except Exception:  # noqa: BLE001 - a closed document freed it already
                pass


_OMIT_PROBE: list = []   # BUG-2664: [bool] once probed: Document.beginSaveCopy accepts `omit`


def _save_copy_takes_omit(doc, app=None) -> bool:
    """True when this build's `Document.beginSaveCopy` has the `omit` parameter (read once from its docstring,
    never by calling it: a TypeError raised by a real save must not be mistaken for a missing parameter)."""
    if not _OMIT_PROBE:
        _OMIT_PROBE.append("omit:" in (getattr(doc.beginSaveCopy, "__doc__", None) or ""))
        if not _OMIT_PROBE[0]:
            message = "[FoamCAD] replica copies keep the workflow history: this build's beginSaveCopy has no omit" + chr(10)
            console = getattr(app, "Console", None)
            if console is not None and hasattr(console, "PrintLog"):
                console.PrintLog(message)
            else:
                sys.stderr.write(message)
    return _OMIT_PROBE[0]


_HEAD_END = b"</Objects>"
_HEAD_OBJECT = re.compile(rb'<Object type="[^"]*" name="([^"]*)" id="[0-9]+"([^>]*)>')
_HEAD_PROPS = re.compile(rb' Props="([^"]*)" Removed="([0-9]+)"')
_HEAD_COUNTS = re.compile(rb'<Deleted Count="([0-9]+)">.*<Objects Count="([0-9]+)">', re.S)


def changed_objects(data) -> dict | None:
    """BUG-2240: {object name: frozenset of the property names it carries} of a change set that only changes objects
    that exist (none created, deleted or with a property removed); None for any other set or one that cannot be read.
    An object the set marks Invalid also carries "#invalid"; one listed for its Touched flag alone carries nothing.
    Reads the head of the set's Document.xml only (its Deleted and Objects lists come before the property data)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive, archive.open("Document.xml") as xml:
            head = b""
            while _HEAD_END not in head:
                block = xml.read(1 << 14)
                if not block:
                    return None
                head += block
    except (TypeError, KeyError, zipfile.BadZipFile, OSError, ValueError, EOFError):
        return None
    head = head[:head.index(_HEAD_END)]
    counts = _HEAD_COUNTS.search(head)
    if counts is None or counts.group(1) != b"0":
        return None
    objects = {}
    for match in _HEAD_OBJECT.finditer(head, counts.end()):
        attrs = match.group(2)
        props = _HEAD_PROPS.search(attrs)
        if b' Created="' in attrs or props is None or props.group(2) != b"0":
            return None
        names = {p for p in props.group(1).decode("utf-8").split(",") if p}
        if b' Invalid="' in attrs:
            names.add("#invalid")
        objects[match.group(1).decode("utf-8")] = frozenset(names)
    return objects if len(objects) == int(counts.group(2)) else None


class FoamAppApi:
    """The real binding. Needs `Document.exportChangeSet` etc. in the running FoamApp."""

    def __init__(self, app):
        """`app` is the `FoamApp` module, handed in by the host: `foamcad/replica` stays import-free of it."""
        self._app = app
        self._prepared: dict = {}             # change-set sha256 -> [(entry bytes, binary) | (naming token, None)]
        self._prepared_lock = threading.Lock()
        self._uid_alias: dict = {}            # BUG-2586: document Name -> the master uuid a blank base answers to

    # BUG-2219 (a): the staged apply. `prepare` (any thread; the pool executor calls it on the reply path's reader
    # thread) queues each shape side file of a change set for decoding on Part's C++ decode threads, with no GIL and
    # into detached shapes nothing else sees; `apply` (GUI thread) is the unchanged applyChangeSet, whose
    # RestoreDocFile takes the decoded shape by content instead of decoding it (journal, undo and signals are the
    # same code path). Element maps, the string hasher and the document stay on the GUI thread: they are restored
    # from Document.xml by `apply`, never in `prepare`. A build without `prefetchBrep(bytes, binary)` decodes as before.
    # BUG-4511: when the set carries exactly one string table (then every element map in it was written against that
    # table), the table and the maps are parsed on Part's naming threads too (`prefetchNaming`): the apply's hasher
    # adopts the parsed table and each map restore takes its parsed map by content. Two or more tables, or a build
    # without `prefetchNaming`: the maps are read on the GUI thread as before.
    def prepare(self, data, key: str) -> int:
        part = sys.modules.get("Part")
        prefetch = getattr(part, "prefetchBrep", None)
        naming = getattr(part, "prefetchNaming", None)
        if prefetch is None or not data:
            return 0
        queued, tables, maps = [], [], []
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for info in archive.infolist():
                    name = info.filename.lower()
                    if naming is not None and name.endswith(".txt"):
                        entry = archive.read(info)
                        if entry.startswith(b"StringTableStart"):
                            tables.append(entry)
                        elif entry.startswith(b"BeginElementMap"):
                            maps.append(entry)
                        continue
                    if not name.endswith((".bin", ".brp")):
                        continue
                    entry, binary = archive.read(info), name.endswith(".bin")
                    if prefetch(entry, True) if binary else prefetch(entry):
                        queued.append((entry, binary))
            if len(tables) == 1 and maps:
                token = naming(tables[0], maps)
                if token:
                    queued.append((token, None))
        except (TypeError, zipfile.BadZipFile, OSError, ValueError):
            pass   # TypeError: a build whose prefetchBrep takes no `binary`; the apply decodes the rest itself
        if queued:
            with self._prepared_lock:
                self._prepared.setdefault(key, []).extend(queued)
        return len(queued)

    def changed_objects(self, data) -> dict | None:
        """BUG-2240: see `changed_objects`; what a deferring replica (`task_recompute.RecomputeWorker`) keeps."""
        return changed_objects(data)

    def release(self, key) -> None:
        """After the apply: forget what it did not take (a refused apply, or an entry no object restored)."""
        with self._prepared_lock:
            queued = self._prepared.pop(key, ())
        part = sys.modules.get("Part")
        drop, drop_naming = getattr(part, "dropBrepPrefetch", None), getattr(part, "dropNamingPrefetch", None)
        for entry, binary in queued:
            if binary is None:          # BUG-4511: a prefetchNaming token
                if drop_naming is not None:
                    drop_naming(entry)
            elif drop is not None:
                drop(entry, binary)

    @staticmethod
    def available(app) -> bool:
        """True when the running core has the change-set bindings (P2-CPP is in the build)."""
        documents = app.listDocuments()
        probe = documents[next(iter(documents))] if documents else app.newDocument("_ChangeSetProbe")
        try:
            return hasattr(probe, "exportChangeSet") and hasattr(probe, "applyChangeSet")
        finally:
            if not documents:
                app.closeDocument(probe.Name)

    def seq(self, doc):
        return int(doc.ChangeSeq)

    def tomb_floor(self, doc):
        return int(doc.ChangeTombFloor)

    def doc_uuid(self, doc):
        return self._uid_alias.get(doc.Name) or str(doc.Uid)

    def export(self, doc, from_seq):
        err = getattr(self._app, "ResyncRequired", ())
        try:
            data, info = doc.exportChangeSet(int(from_seq))
        except err as exc:  # noqa: PIE786 - tuple of 0/1 classes
            raise ApiResyncRequired(classify_resync(exc), str(exc)) from exc
        return _normalise(data, info)

    def begin_export(self, doc, from_seq):
        """BUG-3299: `export` whose ZIP is written off the owner thread: an `ExportJob`, or None when this build's
        Document has no `beginExportChangeSet` (the caller exports as before). Raises ApiResyncRequired like
        `export`, at once."""
        begin = getattr(doc, "beginExportChangeSet", None)
        if begin is None:
            return None
        err = getattr(self._app, "ResyncRequired", ())
        try:
            job = begin(int(from_seq))
        except err as exc:  # noqa: PIE786 - tuple of 0/1 classes
            raise ApiResyncRequired(classify_resync(exc), str(exc)) from exc
        return ExportJob(doc, job)

    def apply(self, doc, data, *, strict, record, adopt_seq, rederive_expressions=False, prepared=None):
        err = getattr(self._app, "ChangeSetConflict", ())
        try:
            return dict(doc.applyChangeSet(data, strict=strict, record=record, adopt_seq=adopt_seq,
                                           rederive_expressions=rederive_expressions))
        except err as exc:
            raise ApiConflict(str(exc)) from exc
        finally:
            if prepared is not None:
                self.release(prepared)

    def adopt_seq(self, doc, seq):
        doc.adoptChangeSeq(int(seq))

    def object_digests(self, doc):
        return _digest.document_digests(doc)

    def save_snapshot(self, doc, path):
        doc.saveCopy(path)

    # BUG-2256: the same file as `save_snapshot`, written in short slices so the GUI thread never holds for a whole
    # document (`Document.beginSaveCopy` / `stepSaveCopy`); an edit during the session aborts it.
    def begin_snapshot(self, doc, path, omit=()):
        # BUG-2664: `omit` names document properties left out of the copy (a binding without the parameter,
        # an older build, is detected once from its docstring; it then writes them, as before)
        if omit and _save_copy_takes_omit(doc, self._app):
            doc.beginSaveCopy(str(path), True, False, list(omit))
        else:
            doc.beginSaveCopy(str(path), True)

    def step_snapshot(self, doc, budget_ms):
        return doc.stepSaveCopy(float(budget_ms))     # "running" | "done" | "aborted"

    def abort_snapshot(self, doc, reason=""):
        doc.abortSaveCopy(reason)

    def snapshot_busy(self, doc):
        return bool(doc.isSavingCopy())

    def open_snapshot(self, path, name):
        return self._app.openDocument(path)

    def new_blank(self, name, uid):
        doc = self._app.newDocument(name, name, True)    # hidden: nothing to show in a GUI process
        self._uid_alias[doc.Name] = str(uid)
        return doc

    def close(self, doc):
        self._uid_alias.pop(doc.Name, None)
        self._app.closeDocument(doc.Name)

    @contextlib.contextmanager
    def transaction(self, doc, label):
        doc.openTransaction(label)
        try:
            yield
        except BaseException:
            doc.abortTransaction()
            raise
        else:
            doc.commitTransaction()
            close = getattr(self._app, "closeActiveTransaction", None)
            if close is not None:
                close()  # else the next change to any document lands in a stray transaction


__all__ = ["ChangeSetApi", "FoamAppApi", "ExportJob", "ApiResyncRequired", "ApiConflict", "classify_resync",
           "changed_objects"]
