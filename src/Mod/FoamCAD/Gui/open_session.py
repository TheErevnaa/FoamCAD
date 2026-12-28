# SPDX-License-Identifier: LGPL-2.1-or-later
"""Stepped document open (PLAN-019 P6-OPEN).

``FoamApp.openDocument`` reads the whole file in one call and its progress sequencer pumps a nested
event loop, so the GUI is frozen (or re-entered) for seconds on a big model. ``open_document`` opens
the same file in slices of a few milliseconds from a single-shot timer instead: the C++ side is
``App.Document.beginRestore`` / ``stepRestore`` (``src/App/RestoreSession.cpp``), which runs the same
object, file and after-restore code as the synchronous open. Between slices the Qt event loop is a
flat, ordinary one - there is no ``processEvents`` here and no waiting.

Progress is a stock ``QProgressBar`` and a text ``Cancel`` button in the status bar (no new icons).

A file that links other documents cannot be opened this way (the linked-document chain belongs to the
synchronous open): the C++ session reports ``linked``, the half-open document is closed and the file
is opened with ``FoamApp.openDocument``. ``FOAMCAD_EXECUTION=inline`` (or ``FOAMCAD_STEPPED_OPEN=0``)
keeps the synchronous open.

After a successful open each callable in ``AFTER_OPEN`` is called with ``(document, path)``, one per tick
(BUG-4495), or in the last slice when its ``at_once`` is true (BUG-5034); the replica pool attaches workers there (P3). Hooks must not raise; one that does is reported and skipped.
"""

from __future__ import annotations

import os
import time
from typing import Callable, Optional

from foamcad.support import open_files
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

def _stage(name: str, owner: str, detail: str):
    """The GUI stall monitor's stage (a no-op context when it is not loaded)."""
    try:
        from .stall_monitor import stage  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path, or plain CPython without Qt
        import contextlib  # noqa: PLC0415

        return contextlib.nullcontext()
    return stage(name, owner, detail)


#: Milliseconds of work per slice. Leaves headroom under the 50 ms responsiveness gate (the slices
#: end between objects, so a slice can overrun by the cost of one object or one data file).
SLICE_MS = 8.0
#: BUG-4271: a slice longer than this (the responsiveness gate) is recorded with the restore stage and progress it
#: ran in and its slowest object or data file (Document.restoreSlowestItem), so a GUI session's open-time stalls
#: split per document, stage and object.
LONG_SLICE_MS = 50.0
#: the most long slices one session keeps (the report view gets every one)
LONG_SLICES_KEPT = 50

def note_undo_starts(document, _path) -> None:
    """BUG-3677/BUG-3834: undo history is not saved in the file; say so once the document is open."""
    try:
        from .statusbar import user_message  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from statusbar import user_message  # type: ignore[no-redef]  # noqa: PLC0415
    user_message(tr("[FoamCAD] Opened {label}. Undo history starts here: it is not saved in the file.\n").format(
        label=getattr(document, "Label", "") or getattr(document, "Name", "")))


def note_save_target(_document, path) -> None:
    """BUG-3748/BUG-3753: a read-only or legacy .FCStd file says on open that Save will ask for a new file."""
    try:
        from .save_driver import save_redirect_reason  # noqa: PLC0415
        from .statusbar import user_message  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from save_driver import save_redirect_reason  # type: ignore[no-redef]  # noqa: PLC0415
        from statusbar import user_message  # type: ignore[no-redef]  # noqa: PLC0415
    reason = save_redirect_reason(str(path or ""))
    if reason:
        user_message("[FoamCAD] " + reason + " " + tr("Save will ask for the new file name.") + "\n")


def _component(row, document=None) -> str:
    """BUG-3693: the component a row is about, by its label: the link (``owner``) that shows the part, not the
    part's object in the other file (``name``, e.g. 'Body'); a layout row has no component, so its master."""
    if row.get("kind") == "layout_master" or not row.get("owner"):
        return row.get("name") or row.get("owner") or "?"
    obj = document.getObject(row["owner"]) if document is not None else None
    label = getattr(obj, "Label", "") or row["owner"]
    return "%s (%s)" % (label, row["name"]) if row.get("name") and row["name"] != label else label


def missing_reference_text(rows, document=None) -> str:
    """BUG-3693: one warning naming every linked part that did not load and its expected file ('' when none)."""
    if not rows:
        return ""
    reasons = {"file_missing": tr("file not found"), "object_missing": tr("object not in the file"),
               "unreadable": tr("file cannot be read")}
    files: dict = {}  # each file once, after all that link to it
    for row in rows:
        files.setdefault("%s (%s)" % (row.get("expected_path") or row.get("file"), reasons.get(
            row.get("reason"), str(row.get("reason")))), []).append(row)
    items = ["%s -> %s" % (", ".join(_component(row, document) for row in found), file)
             for file, found in list(files.items())[:6]]
    left = sum(len(found) for found in list(files.values())[6:])
    more = tr(" and {n} more").format(n=left) if left else ""
    return (tr("[FoamCAD] {n} linked part(s) did not load: {items}{more}. Their objects are missing from the model "
               "and joints that use them do not solve. File > Missing References... re-points them.\n")
            .format(n=len(rows), items="; ".join(items), more=more))


def note_missing_references(document, path) -> None:
    """BUG-3693: a part file moved away left only the generic 'errors while loading' box, with no file name, and
    the part silently gone; name each unresolved link and where it was looked for."""
    for _ in _missing_reference_steps(document, path):
        pass


def _missing_reference_steps(document, path):
    """BUG-4495: `note_missing_references` in steps for the open's slices (the airliner's 74 MB Document.xml was
    2.8 s in one tick): the archive is read a chunk per step, and a file that names no other file is not parsed."""
    try:
        from foamcad.cad.pack_and_go import iter_missing_references  # noqa: PLC0415
        rows = yield from iter_missing_references(str(path or ""))
    except Exception:  # noqa: BLE001 - not a readable FoamCAD file (an import): nothing to report
        return
    _warn_missing(rows, document)


def _warn_missing(rows, document) -> None:
    try:
        text = missing_reference_text(rows, document)
    except Exception:  # noqa: BLE001 - a document closed under the open: name the rows without labels
        text = missing_reference_text(rows)
    if text:
        try:
            from .statusbar import user_warning  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from statusbar import user_warning  # type: ignore[no-redef]  # noqa: PLC0415
        user_warning(text)


note_missing_references.steps = _missing_reference_steps  # BUG-4495: OpenSession runs it in slices


def hide_consumed_region_surfaces(document, _path) -> None:
    """BUG-4102: a model saved before its Revolve / Pad hid the sketch's region surface still shows that face inside
    the solid (a line over the faces, a grey wedge in a hole); hide it, as the feature now does. The view provider's
    Visibility marks the view document modified, so its earlier state is put back: opening is not an edit."""
    from foamcad.cad.region_surfaces import consumed_region_surfaces  # noqa: PLC0415

    hidden = consumed_region_surfaces(document)
    if not hidden:
        return
    import FoamGui  # noqa: PLC0415

    gui = FoamGui.getDocument(document.Name)
    was_modified = gui.Modified
    for obj in hidden:
        obj.Visibility = False
    gui.Modified = was_modified


#: ``(document, path)`` callables run after a stepped open completes (replica attach lives here).
AFTER_OPEN: list = [note_undo_starts, note_save_target, note_missing_references]
AFTER_OPEN.append(hide_consumed_region_surfaces)  # BUG-4102

_ACTIVE: list = [None]

#: BUG-2221: shape streams of at least this many bytes are decoded on a background thread ahead of the restore.
PREFETCH_MIN_BYTES = 256 * 1024


def start_shape_prefetch(path: str, prefetch: Optional[Callable[[bytes], object]] = None,
                         min_bytes: int = PREFETCH_MIN_BYTES):
    """Decode the large text-BREP entries of the .FCStd at *path* off the GUI thread (BUG-2221).

    A background thread reads each ``*.brp`` entry (largest first) and hands its bytes to ``Part.prefetchBrep``,
    which parses it on a native worker; the stepped restore of ``PartShape`` then finds the decoded shape by content
    instead of parsing it in a GUI slice. Returns the thread (None when off: ``FOAMCAD_PREFETCH_BREP=0``, or Part
    has no ``prefetchBrep``). Nothing here can fail an open: a missed or failed prefetch parses as before."""
    import threading

    if os.environ.get("FOAMCAD_PREFETCH_BREP") == "0":
        return None
    if prefetch is None:
        try:
            import importlib
            prefetch = importlib.import_module("Part").prefetchBrep  # a native hook, not geometry work
        except Exception:  # noqa: BLE001 - a build without the native hook
            return None

    def work():
        try:
            from foamcad.publish.foammesh_container import open_document_zip
            with open_document_zip(path) as archive:  # an encrypted .foamcad or a plain zip (F10)
                entries = sorted((i for i in archive.infolist()
                                  if i.filename.lower().endswith(".brp") and i.file_size >= min_bytes),
                                 key=lambda i: -i.file_size)
                for info in entries:
                    prefetch(archive.read(info))
        except Exception:  # noqa: BLE001
            pass

    thread = threading.Thread(target=work, name="FoamCAD-brep-prefetch", daemon=True)
    thread.start()
    return thread


def _clear_shape_prefetch() -> None:
    try:
        import importlib
        importlib.import_module("Part").clearBrepPrefetch()
    except Exception:  # noqa: BLE001
        pass


def enabled() -> bool:
    """Stepped open is on unless ``FOAMCAD_EXECUTION=inline`` or ``FOAMCAD_STEPPED_OPEN=0``."""
    if os.environ.get("FOAMCAD_STEPPED_OPEN", "") == "0":
        return False
    return os.environ.get("FOAMCAD_EXECUTION", "").strip().lower() != "inline"


def active() -> Optional["OpenSession"]:
    """The open in progress, if any."""
    return _ACTIVE[0]


def _document_for_path(app, path: str):
    """An already open document for this file (as Application::openDocumentPrivate checks)."""
    want = os.path.normcase(os.path.abspath(path))
    for name in app.listDocuments():
        doc = app.getDocument(name)
        file_name = getattr(doc, "FileName", "")
        if file_name and os.path.normcase(os.path.abspath(file_name)) == want:
            return doc
    return None


class _StatusBarProgress:
    """A stock QProgressBar and a Cancel button in the main window's status bar."""

    def __init__(self, text: str, on_cancel: Callable[[], None]):
        self._widgets = []
        self._bar = None
        try:
            import FoamGui
            from PySide6 import QtWidgets

            window = FoamGui.getMainWindow()
            status = window.statusBar() if window is not None else None
            if status is None:
                return
            bar = QtWidgets.QProgressBar()
            bar.setRange(0, 1000)
            bar.setFixedWidth(220)
            bar.setFormat(text + "  %p%")
            bar.setObjectName("FoamCADOpenProgress")
            button = QtWidgets.QPushButton(tr("Cancel"))
            button.setObjectName("FoamCADOpenCancel")
            button.clicked.connect(on_cancel)
            status.addPermanentWidget(bar)
            status.addPermanentWidget(button)
            self._status = status
            self._widgets = [bar, button]
            self._bar = bar
        except Exception:  # noqa: BLE001 - progress is cosmetic; the open must not depend on it
            self._widgets = []
            self._bar = None

    def update(self, fraction: float) -> None:
        if self._bar is not None:
            self._bar.setValue(int(max(0.0, min(1.0, fraction)) * 1000))

    def close(self) -> None:
        for widget in self._widgets:
            try:
                self._status.removeWidget(widget)
                widget.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        self._widgets = []
        self._bar = None


def _single_shot(callback: Callable[[], None]) -> None:
    from PySide6 import QtCore

    QtCore.QTimer.singleShot(0, callback)


class OpenSession:
    """One stepped open. Create with :func:`open_document`; ``start`` begins, ``cancel`` aborts."""

    def __init__(
        self,
        path: str,
        *,
        app=None,
        on_done: Optional[Callable[[object], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
        schedule: Optional[Callable[[Callable[[], None]], None]] = None,
        progress: bool = True,
        slice_ms: float = SLICE_MS,
    ):
        if app is None:
            import FoamApp as app  # noqa: N813
        self.app = app
        self.path = os.path.abspath(path)
        self.on_done = on_done
        self.on_error = on_error
        self.slice_ms = float(slice_ms)
        self._schedule = schedule or _single_shot
        self._want_progress = progress
        self._progress = None
        self.document = None
        self.name = ""
        self.state = "new"  # new | running | done | cancelled | failed | fallback
        self.reason = ""
        self.slices = 0
        self.longest_slice_ms = 0.0
        self.long_slices: list = []  # BUG-4271: see LONG_SLICE_MS
        self.started = 0.0
        self.finished = 0.0

    # -- lifecycle ---------------------------------------------------------------------------

    def start(self) -> "OpenSession":
        if _ACTIVE[0] is not None:
            raise RuntimeError(tr("another document is being opened"))
        if not os.path.isfile(self.path):
            raise FileNotFoundError(self.path)
        existing = _document_for_path(self.app, self.path)
        if existing is not None:
            # as the synchronous open: an open document is just made current
            self.document = existing
            self.name = existing.Name
            self.app.setActiveDocument(existing.Name)
            self.state = "done"
            self._finish_callbacks(opened=False)
            return self
        base = os.path.splitext(os.path.basename(self.path))[0]
        # BUG-3743: the label is given, as Application::openDocumentPrivate does; without it newDocument
        # made the name "unique" against the open documents and dropped a trailing digit (saveas1 -> saveas).
        self.document = self.app.newDocument(base, base)
        self.name = self.document.Name
        try:
            self.document.beginRestore(self.path)
        except Exception:
            self._close_document()
            raise
        self.state = "running"
        self.started = time.perf_counter()
        _ACTIVE[0] = self
        start_shape_prefetch(self.path)  # BUG-2221
        if self._want_progress:
            self._progress = _StatusBarProgress("Opening %s" % base, self.cancel)
        self._schedule(self._tick)
        return self

    def cancel(self, reason: str = "cancelled by the user") -> None:
        """Abort the open and close the half-open document."""
        if self.state != "running":
            return
        try:
            self.document.abortRestore(reason)
        except Exception:  # noqa: BLE001
            pass
        self._end("cancelled", reason)
        self._close_document()
        self._finish_callbacks(opened=False)

    # -- the slices --------------------------------------------------------------------------

    def _tick(self) -> None:
        if self.state != "running":
            return
        before = self._where()
        t0 = time.perf_counter()
        try:
            with _stage("open.restore", "open:" + self.name, before[0]):   # BUG-4271: stalls name the open
                result = self.document.stepRestore(self.slice_ms)
        except Exception as exc:  # noqa: BLE001 - the C++ session has ended; leave nothing half open
            if not self._still_open():  # BUG-5049: closed by the user between two slices, no error box
                self.name = ""  # nothing left to close; another document may have the name by now
                self._end("cancelled", "cancelled: the document was closed while it was opened")
            else:
                self._end("failed", "%s: %s" % (type(exc).__name__, exc))
            self._close_document()
            self._finish_callbacks(opened=False)
            return
        elapsed = (time.perf_counter() - t0) * 1000.0
        self.slices += 1
        self.longest_slice_ms = max(self.longest_slice_ms, elapsed)
        if elapsed > LONG_SLICE_MS:
            self._note_long_slice(elapsed, before, self._where() if result == "running" else (result, 1.0))
        if result == "running":
            if self._progress is not None:
                try:
                    self._progress.update(self.document.restoreProgress())
                except Exception:  # noqa: BLE001
                    pass
            self._schedule(self._tick)
        elif result == "done":
            self._end("done", "")
            self._finish_callbacks(opened=True)
        elif result == "linked":
            reason = self.document.restoreAbortReason()
            self._end("fallback", reason)
            self._close_document()
            self._open_synchronously()
        else:  # "aborted" or "idle": the session ended without a document
            reason = self.document.restoreAbortReason() or "the open ended early"
            self._end("failed", reason)
            self._close_document()
            self._finish_callbacks(opened=False)

    def _open_synchronously(self) -> None:
        """Linked documents: the stock open handles the chain (one blocking call)."""
        try:
            self.document = self.app.openDocument(self.path)
            self.name = self.document.Name if self.document is not None else ""
            self.state = "done"
            self._finish_callbacks(opened=self.document is not None)
        except Exception as exc:  # noqa: BLE001
            self.document = None
            self.state = "failed"
            self.reason = "%s: %s" % (type(exc).__name__, exc)
            self._finish_callbacks(opened=False)

    # -- helpers -----------------------------------------------------------------------------

    def _where(self) -> tuple:
        """(restore stage, progress 0..1) of the C++ session: objects | files | after, as RestoreSession.cpp names
        them; ("", -1.0) when the document cannot say."""
        try:
            return str(self.document.restoreStage()), round(float(self.document.restoreProgress()), 3)
        except Exception:  # noqa: BLE001 - an older document type, or the session just ended
            return "", -1.0

    def _slowest_item(self) -> tuple:
        """BUG-4271: (item, ms) of the last slice's slowest object or data file, as the C++ session timed it
        ("create|restore <object>", "file <name> (<object>.<property>)", "afterRestore|onDocumentRestored
        <doc>#<object>", or "<stage>" for work between items); ("", -1.0) when the document cannot say."""
        try:
            item, item_ms = self.document.restoreSlowestItem()
            return str(item), round(float(item_ms), 1)
        except Exception:  # noqa: BLE001 - a build without the item clock
            return "", -1.0

    def _note_long_slice(self, ms: float, before: tuple, after: tuple) -> None:
        """BUG-4271: one slice over LONG_SLICE_MS, kept on the session and written to the report view's log."""
        item, item_ms = self._slowest_item()
        row = {"slice": self.slices, "ms": round(ms, 1), "stage": before[0], "stage_after": after[0],
               "progress": before[1], "progress_after": after[1], "item": item, "item_ms": item_ms}
        if len(self.long_slices) < LONG_SLICES_KEPT:
            self.long_slices.append(row)
        try:
            import FoamApp

            FoamApp.Console.PrintLog(
                "[FoamCAD] open %s: slice %d took %.1f ms in %s (progress %.3f -> %.3f, %s); slowest: %s %.1f ms\n" % (
                    os.path.basename(self.path), row["slice"], row["ms"], row["stage"] or "?", row["progress"],
                    row["progress_after"], row["stage_after"] or "?", item or "?", item_ms))
        except Exception:  # noqa: BLE001 - no console (plain CPython): the session keeps the row
            pass

    def _end(self, state: str, reason: str) -> None:
        self.state = state
        self.reason = reason
        self.finished = time.perf_counter()
        _clear_shape_prefetch()
        if _ACTIVE[0] is self:
            _ACTIVE[0] = None
        if self._progress is not None:
            self._progress.close()
            self._progress = None

    def _close_document(self) -> None:
        name, self.document = self.name, None
        if not name:
            return
        try:
            self.app.closeDocument(name)
        except Exception:  # noqa: BLE001 - already gone
            pass

    def _finish_callbacks(self, *, opened: bool) -> None:
        if opened and self.document is not None:
            # BUG-4495: every hook in one tick took 250-440 ms (W3a-2, BP4) and 2.8-4.1 s (the airliner)
            hooks = [hook for hook in AFTER_OPEN if not getattr(hook, "at_once", False)]
            for hook in AFTER_OPEN:
                if hook not in hooks:  # BUG-5034: a held click is delivered before the next tick
                    try:
                        hook(self.document, self.path)
                    except Exception as exc:  # noqa: BLE001
                        self._report("after-open hook failed: %s: %s" % (type(exc).__name__, exc))
            self._schedule(lambda: self._run_hooks(hooks))
            return
        self._call_back()

    def _run_hooks(self, hooks: list, steps=None) -> None:
        """BUG-4495: one AFTER_OPEN hook per tick. A hook with a ``steps`` attribute is run as
        ``steps(document, path)``, a generator stepped in slices of ``slice_ms``. The callback follows the last."""
        if not self._still_open():  # closed by the user between the hooks' ticks (BUG-4938: no hook runs then)
            self.state, self.reason = "cancelled", "cancelled: the document was closed while it was opened"
            self._call_back()
            return
        try:
            if steps is None and hooks:
                hook = hooks.pop(0)
                stepped = getattr(hook, "steps", None)
                if stepped is None:
                    hook(self.document, self.path)
                else:
                    steps = stepped(self.document, self.path)
            if steps is not None:
                deadline = time.perf_counter() + self.slice_ms / 1000.0
                for _ in steps:
                    if time.perf_counter() >= deadline:
                        self._schedule(lambda: self._run_hooks(hooks, steps))
                        return
        except Exception as exc:  # noqa: BLE001
            self._report("after-open hook failed: %s: %s" % (type(exc).__name__, exc))
        if hooks:
            self._schedule(lambda: self._run_hooks(hooks))
            return
        if not self._still_open():
            self.state, self.reason = "cancelled", "cancelled: the document was closed while it was opened"
        self._call_back()

    def _still_open(self) -> bool:
        try:  # a closed document raises here, also when a new one has its name
            return self.document.Name in self.app.listDocuments()
        except Exception:  # noqa: BLE001
            return False

    def _call_back(self) -> None:
        if self.state in ("done", "fallback") and self.document is not None:
            if self.on_done is not None:
                self.on_done(self.document)
        elif self.on_error is not None:
            self.on_error(self.reason or self.state)

    def _report(self, text: str) -> None:
        try:
            import FoamApp

            FoamApp.Console.PrintWarning(text + "\n")
        except Exception:  # noqa: BLE001
            pass


def open_document(path: str, **kwargs) -> OpenSession:
    """Open ``path`` in slices; returns the running session (see :class:`OpenSession`)."""
    return OpenSession(path, **kwargs).start()


# -- Std_Open / drag-drop entry (W3-SAVE) --------------------------------------------------------
#
# ``src/Gui/SteppedOpen.cpp`` calls ``open_from_gui`` for a FoamCAD document chosen in Std_Open or
# dropped on the main window, then polls ``request_state`` and finishes the open the way
# ``Gui::Application::open`` does (restore warnings, recompute prompt, recent files) once it is no
# longer ``pending``. ``False`` from ``open_from_gui`` means "use the stock synchronous open".

_REQUESTS: dict = {}
_QUEUE: list = []
#: BUG-3157: True while a ``_pump`` is queued for the next event-loop turn
_PUMP_QUEUED: list = [False]
_NATIVE_SUFFIXES = (".foamcad", ".fcstd")


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _autocreated_empty(app) -> str:
    """The name of an untouched start-up document (as ``Gui::Application::open``), or ``""``.

    Owner 2026-12-12: untouched is unchanged and never saved, not "no objects": FoamCAD's Design_00 has its scene
    objects (and their undo steps) from the start, so the stock test never let it go and every open left it behind."""
    try:
        act = app.ActiveDocument
        return act.Name if act is not None and untouched_start(act) else ""
    except Exception:  # noqa: BLE001 - cosmetic; the open goes on without it
        return ""


def untouched_start(document) -> bool:
    """Whether *document* is a start-up document that nobody changed or saved."""
    if not document.isAutoCreated() or (document.FileName and os.path.isfile(document.FileName)):
        return False
    import FoamGui

    gui = FoamGui.getDocument(document.Name)
    return gui is not None and not gui.Modified


def _close_document_named(app, name: str) -> None:
    try:
        app.closeDocument(name)
    except Exception:  # noqa: BLE001 - cosmetic, as above
        pass


def open_from_gui(path: str) -> bool:
    """Queue a stepped open of ``path``; True when the stepped driver has taken the file.

    False (use the stock open) when stepping is off, the file is not a FoamCAD document, it is
    missing (the stock open reports that), or it is already open (the stock open reloads it).
    """
    if os.path.splitext(path)[1].lower() not in _NATIVE_SUFFIXES or not os.path.isfile(path):
        return False
    key = _key(path)
    if not open_files.take(path):  # BUG-4907: open in another tab of Erevnaa.AI; the caller reports the reason
        _REQUESTS[key] = {"state": "failed", "name": "", "reason": elsewhere_text(path), "path": path}
        return True
    if not enabled():
        return False
    if key in _REQUESTS and _REQUESTS[key]["state"] == "pending":
        return True  # already opening or queued
    # A finished request nobody took (open_router.open_dialog does not poll) is replaced (P24-W6OD-A-002).
    try:
        import FoamApp

        if _document_for_path(FoamApp, path) is not None:
            return False
    except Exception:  # noqa: BLE001
        return False
    _REQUESTS[key] = {"state": "pending", "name": "", "reason": "", "path": path}
    _QUEUE.append(key)
    _pump_soon()
    return True


def elsewhere_text(path: str) -> str:
    return tr("{name} is already open in another FoamCAD tab. Go to that tab to work on it.").format(
        name=os.path.basename(path))


def pending_paths() -> list:
    """The files that are being opened or wait for it."""
    return [r["path"] for r in _REQUESTS.values() if r["state"] == "pending"] + (
        [_ACTIVE[0].path] if _ACTIVE[0] is not None else [])


def _pump_soon() -> None:
    """BUG-3157: start the queue on the next event-loop turn, not inside the Std_Open or drop event that asked."""
    if _PUMP_QUEUED[0]:
        return
    _PUMP_QUEUED[0] = True

    def run() -> None:
        _PUMP_QUEUED[0] = False
        _pump()

    _single_shot(run)


def _pump() -> None:
    """Start the next queued open once the one in progress has ended."""
    if not _QUEUE:
        return
    if _ACTIVE[0] is not None:
        # a session this queue did not start (a script): look again shortly
        try:
            from PySide6 import QtCore

            QtCore.QTimer.singleShot(100, _pump)
        except Exception:  # noqa: BLE001
            pass
        return
    key = _QUEUE.pop(0)
    request = _REQUESTS.get(key)
    if request is None:
        return _pump()
    holder: list = []

    def finish(state: str, name: str = "", reason: str = "") -> None:
        request.update(state=state, name=name, reason=reason)
        _pump()

    def done(document) -> None:
        finish("done", document.Name)

    def failed(reason: str) -> None:
        finish("cancelled" if reason.startswith("cancelled") else "failed", "", reason)

    try:
        import FoamApp

        # BUG-3157: the start-up document goes after the new one has its view. Closed first, it took the last GL
        # context with it, and the new view's context reloaded the graphics driver inside this turn (0.3-1.8 s).
        empty = _autocreated_empty(FoamApp)
        holder.append(open_document(request["path"], on_done=done, on_error=failed))
        if empty:
            _close_document_named(FoamApp, empty)
    except Exception as exc:  # noqa: BLE001
        if request["state"] == "pending":
            finish("failed", "", "%s: %s" % (type(exc).__name__, exc))


def request_state(path: str) -> str:
    """``pending`` while the open is queued or running, else ``done``/``failed``/``cancelled``."""
    request = _REQUESTS.get(_key(path))
    return request["state"] if request is not None else "unknown"


def take_request(path: str) -> tuple:
    """``(state, document name, reason)`` of a finished request; forgets it."""
    request = _REQUESTS.pop(_key(path), None)
    if request is None:
        return ("unknown", "", "")  # i18n-ok: a state, never shown
    return (request["state"], request["name"], request["reason"])
