# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI commands for the Model workspace (Master Plan FC3, 5.1).

Master Plan 3.5:

    All FoamCAD-owned GUI workflows ... must pass through the FoamCAD Facade.
    The GUI must not contain a second independent implementation of FoamCAD
    business logic.

So every command here is a thin wrapper: collect parameters, build a Command,
call `execute`, report the result. There is no geometry in this file and there
must never be. If a command needs a new capability, it goes in
`foamcad.cad.handlers` where the CLI, FoamStudy, and FoamAgent can reach it
too.

This is the Gui side. Architecture Contract 7 forbids `foamcad/` importing it,
and the Worker profile never installs it (19.5).
"""

from __future__ import annotations

import gc
import os
import threading
import time

import FoamApp
import FoamGui
try:  # status-bar feedback for refusals (TI-B-011)
    from .statusbar import user_error, user_message, user_warning, user_warnings
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error, user_message, user_warning, user_warnings  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr, trn
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr, trn  # type: ignore[no-redef]
from uuid import uuid4

from foamcad.capability import CapabilityRegistry
from foamcad.cad.support_reference import DATUM_PLANE_TYPES
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Quantity, Source
from foamcad.revision import OperationJournal, RevisionGraph, SoftwareStamp
from foamcad.semantic import RegionTable

#: One Facade per document. 3.12's single-writer rule is per document, and a
#: shared Facade across documents would let one document's head govern another.
_SESSIONS: dict[str, Facade] = {}
_COUNTER = [0]


def session(doc) -> Facade:
    """Get or create the Facade governing `doc`.

    Every handler family registers, not just CAD. This used to register
    `foamcad.cad` alone, which left the Direct Edit toolbar's DIRECT.*
    buttons -- and every SEM./PREP./CFD. command -- failing at runtime with
    "no handler registered". The headless checks never caught it because each
    check builds its own Facade and registers what it tests; only the GUI path
    went through here.
    """
    # Cached by NAME, so the cache must be checked against the document that
    # actually arrived, not merely for the presence of a key.
    #
    # `forget()` exists to invalidate this and was never called from anywhere:
    # no document-close hook was ever wired to it. Close a document and open
    # another with the same name -- the default `Unnamed` makes that ordinary,
    # not exotic -- and every command afterwards failed with "Cannot access
    # attribute 'openTransaction' of deleted object", because the cached Facade
    # still held the destroyed one.
    #
    # Identity is the test rather than liveness: FoamCAD builds a new Document
    # object for the reopened file, so a stale entry is detectable without
    # touching the dead object at all. Asking the corpse whether it is alive is
    # exactly the access that raises.
    cached = _SESSIONS.get(doc.Name)
    if cached is not None and getattr(cached, "document", None) is not doc:
        forget(doc.Name)
        cached = None

    if cached is None:
        pending = _RESTORES.get(doc.Name)
        if pending is not None:
            if pending.doc is not doc:
                pending.drop()
            elif not getattr(doc, "Restoring", False):
                return pending.finish()  # BUG-4523: needed now, so the rest of its restore runs in this turn
            # M7 D-B027-5: still being read, `finish` would build on the empty document and keep it for good (a
            # docked panel following the new document asked here, and the reopened model lost its revision history);
            # the restore stays queued and the build below is not kept
        from foamcad.agent.persistence import SchemaVersionError, load_from_document, run_steps
        _watch_property_writes()
        try:
            restored_graph, restored_journal = load_from_document(doc)
        except SchemaVersionError as exc:
            # BUG-430: a history from a newer FoamCAD is not a crash. Work goes on with a fresh
            # in-memory history; persistence.save_to_document never overwrites the stored one.
            FoamApp.Console.PrintWarning("FoamCAD: %s\n" % exc)
            restored_graph = restored_journal = None
        built = run_steps(_build_steps(doc, restored_graph, restored_journal))
        if getattr(doc, "Restoring", False):
            # M7 D-B058-1: the file is still being read, so its history, names and parameters are not there yet.
            # Keeping this Facade would govern the document on an empty registry for good; the next call builds
            # it again from the restored document.
            return built
        _SESSIONS[doc.Name] = built
    return _SESSIONS[doc.Name]


def _live_session(doc):
    """The Facade already governing `doc`, or None; never creates one (the FoamMesh section asks at save time)."""
    cached = _SESSIONS.get(getattr(doc, "Name", None))
    return cached if cached is not None and getattr(cached, "document", None) is doc else None


def _watch_property_writes():
    from foamcad.agent import persistence
    if persistence._WATCH[0] is None:  # BUG-4494: count the property's writes, so the first save need not read it
        persistence._WATCH[0] = persistence._PropertyWrites()
        FoamApp.addDocumentObserver(persistence._WATCH[0])


def _tell_config_notes(regions):
    """F-12-22: name what an older file leaves suppressed without a configuration listing it."""
    from foamcad.param.registry import registry_of
    from .kernel_texts import translated
    for note in getattr(registry_of(regions), "config_notes", ()):
        FoamApp.Console.PrintWarning("FoamCAD: %s\n" % translated(note))


def _build_steps(doc, restored_graph, restored_journal):
    """The Facade governing `doc` on its restored history, with every handler family registered: a generator that
    yields between the registrations (BUG-4523)."""
    from foamcad.revision.persistence import carry_to_head, load_from_document as load_regions, shown_members
    from foamcad.cad import register_all as register_cad
    from foamcad.cfd import register_all as register_cfd
    from foamcad.direct import register_all as register_direct
    from foamcad.naming import register_all as register_naming
    from foamcad.param import register_all as register_param
    from foamcad.prep import register_all as register_prep
    from foamcad.publish import register_all as register_publish

    graph = restored_graph or RevisionGraph(
        root_actor="user",
        software=SoftwareStamp(
            foamcad=FoamApp.ConfigGet("ExeVersion") or "0.0.0",
            core=".".join(FoamApp.Version()[0:3]),
            occt="bundled",
        ),
    )
    dropped = {}
    regions = load_regions(doc, dropped)
    for sem_id, members in dropped.items():  # F-11-22: told in the language of the window
        FoamApp.Console.PrintWarning("[FoamCAD] %s\n" % tr(
            "{file}: a named region that is no longer in the file still had entries there ({region}: {members}). They "
            "were left out; all other names are kept.").format(file=doc.Label, region=sem_id,
                                                               members=shown_members(members)))
    _tell_config_notes(regions)
    if restored_graph is None:
        carry_to_head(regions, graph.head)  # FC-5: names stored without their history keep their faces
    facade = Facade(
        graph=graph,
        regions=regions,
        capabilities=CapabilityRegistry.from_csv(),
        journal=restored_journal if restored_journal is not None else OperationJournal(),
        document=doc,
        policy=getattr(FoamApp, "__foamcad_policy__", None),
    )
    for register in (
        register_cad,
        register_cfd,
        register_direct,
        register_naming,
        register_param,
        register_prep,
        register_publish,
    ):
        yield
        register(facade)
    return facade


#: BUG-4523: document name -> the slice-by-slice restore of its session under way (`_Restore`)
_RESTORES: dict = {}
#: how long one restore slice runs before the event loop gets its turn back
RESTORE_SLICE_S = 0.025
#: the gc thresholds while a restore runs. At the default (2000, 10, 10) the airliner's ~4 M new objects cost ~650
#: passes, and the full collections among them take 200-350 ms each. A young threshold of 5,000 keeps each
#: young/middle pass at or under ~30 ms. The full-collection threshold holds full passes until the restore ends.
#: A full pass is then due over the new history (150-155 ms on ERE-3), so a built restore freezes it instead, as
#: `icon_cache.settle_gc` does the startup heap (BUG-2192); its document's close collects and refreezes (`_refreeze`).
RESTORE_GC_YOUNG = 5_000
RESTORE_GC_FULL = 1_000_000_000
#: [restores holding the raised thresholds, the thresholds to put back]
_GC_HOLD = [0, None]
#: names of the open documents whose restored history is frozen (gc.freeze)
_FROZEN: set = set()
#: [the App document observer that collects a frozen history when its document closes]
_CLOSE_OBSERVER: list = []
#: document name -> the document whose sliced restore failed: polls leave it to `session(doc)`, which reports why
_FAILED: dict = {}
#: [True while `_Restore.finish` processes events between slices]
_WAITING = [False]


def session_if_ready(doc, then=None):
    """The Facade governing `doc` when it is built; else None, and its history starts restoring in slices between
    GUI turns (BUG-4523). For the ribbon's IsActive polls and other callers that can take the cheap answer now;
    *then* (no arguments) is called once the session exists. `session(doc)` still builds it at once."""
    cached = _SESSIONS.get(doc.Name)
    if cached is not None:
        if getattr(cached, "document", None) is doc:
            return cached
        forget(doc.Name)
    if _FAILED.get(doc.Name) is doc:
        return None
    pending = _RESTORES.get(doc.Name)
    if pending is None or pending.doc is not doc:
        if pending is not None:
            pending.drop()
        pending = _Restore(doc)
    if then is not None and then not in pending.waiting:
        pending.waiting.append(then)
    return None


def _later(fn, ms=0):
    from PySide import QtCore  # noqa: PLC0415
    QtCore.QTimer.singleShot(ms, fn)


def _call_each(callbacks):
    for callback in callbacks:
        try:
            callback()
        except Exception as exc:  # noqa: BLE001 - one waiter (a closed dock, say) must not stop the others
            FoamApp.Console.PrintLog("[FoamCAD] session waiter failed: %s: %s\n" % (type(exc).__name__, exc))


class _Restore:
    """BUG-4523: the session of a just-opened document, restored in slices between GUI turns.

    The first `session(doc)` of the airliner restored its 47 MB history in one 4-6 s turn, from whichever ribbon
    IsActive poll or warmer turn asked first. Now those callers start this and take the cheap answer. Each slice runs
    `load_steps` and `_build_steps` for RESTORE_SLICE_S, the next slice is queued behind the events that came in
    meanwhile, and the young gc threshold stays raised until the end. A caller that needs the session before the
    end calls `session(doc)`, which waits for the rest with the event loop turning (`finish`)."""

    def __init__(self, doc):
        self.doc, self.name, self.waiting = doc, doc.Name, []
        self.steps = self._steps()
        _RESTORES[self.name] = self
        if _GC_HOLD[0] == 0:
            _GC_HOLD[1] = gc.get_threshold()
            young, middle, full = _GC_HOLD[1]
            gc.set_threshold(max(young, RESTORE_GC_YOUNG), middle, max(full, RESTORE_GC_FULL))
        _GC_HOLD[0] += 1
        _later(self.slice)

    def _steps(self):
        from foamcad.agent.persistence import SchemaVersionError, load_steps
        _watch_property_writes()
        try:
            graph, journal = yield from load_steps(self.doc)
        except SchemaVersionError as exc:  # BUG-430, as in `session`
            FoamApp.Console.PrintWarning("FoamCAD: %s\n" % exc)
            graph = journal = None
        yield
        return (yield from _build_steps(self.doc, graph, journal))

    def slice(self, requeue=True):
        if _RESTORES.get(self.name) is not self:
            return  # finished by `session(doc)`, or dropped
        if FoamApp.listDocuments().get(self.name) is not self.doc:
            self.drop()  # closed meanwhile
            return
        if getattr(self.doc, "Restoring", False):
            _later(self.slice, 100)  # the file is still loading: its history is not all there yet
            return
        deadline = time.perf_counter() + RESTORE_SLICE_S
        try:
            next(self.steps)
            while time.perf_counter() < deadline:
                next(self.steps)
        except StopIteration as stop:
            self._done(stop.value)
            return
        except Exception as exc:  # noqa: BLE001 - `session(doc)` restores it again when asked, and reports why
            self.drop()
            _FAILED[self.name] = self.doc
            FoamApp.Console.PrintWarning("[FoamCAD] history of %s not restored: %s: %s\n"
                                         % (self.name, type(exc).__name__, exc))
            return
        if requeue:
            _later(self.slice)

    def finish(self):
        """The session, for a caller that needs it now. The rest of the restore runs slice by slice with the
        events other than user input processed in between, so painting and timers go on while the caller waits.
        Nested in another such wait, off the GUI thread, or with the document still loading or mid-transaction, it
        runs at once."""
        if not _WAITING[0] and threading.current_thread() is threading.main_thread() \
                and not getattr(self.doc, "Restoring", False) and not getattr(self.doc, "HasPendingTransaction", False):
            from PySide import QtCore, QtGui  # noqa: PLC0415 - FoamCAD's Qt shim
            _WAITING[0] = True
            try:
                while _RESTORES.get(self.name) is self:
                    # not queued again: one queued slice per pass, or each pass would run one more (ERE-3 r33: 113 to
                    # 560 ms passes)
                    self.slice(requeue=False)
                    if _RESTORES.get(self.name) is self:
                        QtGui.QApplication.processEvents(QtCore.QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
            finally:
                _WAITING[0] = False
            # built; else closed meanwhile or failed, and the synchronous restore says why
            return session(self.doc)
        from foamcad.agent.persistence import run_steps
        try:
            facade = run_steps(self.steps)
        except BaseException:
            self.drop()
            raise
        return self._done(facade)

    def _done(self, facade):
        self.drop(built=True)
        cached = _SESSIONS.get(self.name)
        if cached is None or getattr(cached, "document", None) is not self.doc:  # else adopted meanwhile: keep it
            _SESSIONS[self.name] = facade
        if self.waiting:
            _later(lambda: _call_each(self.waiting))
        return _SESSIONS[self.name]

    def drop(self, built=False):
        if _RESTORES.get(self.name) is not self:
            return
        del _RESTORES[self.name]
        if built and os.environ.get("FOAMCAD_GC_FREEZE", "") != "0":
            _FROZEN.add(self.name)
            _watch_closes()
        _GC_HOLD[0] -= 1
        if _GC_HOLD[0] == 0:
            if _FROZEN:
                gc.freeze()  # before the thresholds go back, so the full pass they would make due never runs
            gc.set_threshold(*_GC_HOLD[1])


class _ClosedDocuments:
    """BUG-4523: when a document whose history was frozen closes, its session goes and, one turn later, the frozen
    heap is collected and frozen again, so the closed history's cycles are freed rather than kept for good."""

    def slotDeletedDocument(self, document):  # noqa: N802 - FoamCAD observer slot name
        name = document.Name
        if name in _FROZEN:
            _FROZEN.discard(name)
            forget(name)
            _later(_refreeze)


def _watch_closes():
    if not _CLOSE_OBSERVER:
        _CLOSE_OBSERVER.append(_ClosedDocuments())
        FoamApp.addDocumentObserver(_CLOSE_OBSERVER[0])


def _refreeze():
    """One full pass over what is frozen (the startup heap, the open documents' histories) once a frozen history's
    document closed, then freeze again. Not while a restore holds the thresholds: it freezes at its end."""
    if _GC_HOLD[0]:
        _later(_refreeze, 100)
        return
    gc.unfreeze()
    gc.collect()
    gc.freeze()


def forget(doc_name: str) -> None:
    if getattr(_SESSIONS.get(doc_name), "_reverting", False):
        return  # NEW-13: DOC.REVERT reloads this document in place; keep its facade and session
    try:
        from .agent_session import stop_live_agent_session
    except ImportError:  # pragma: no cover - FoamCAD flat module path
        try:
            from agent_session import stop_live_agent_session  # type: ignore[no-redef]
        except ImportError:
            stop_live_agent_session = None
    if stop_live_agent_session is not None:
        stop_live_agent_session(doc_name)
    _SESSIONS.pop(doc_name, None)
    _FAILED.pop(doc_name, None)
    if doc_name in _RESTORES:
        _RESTORES[doc_name].drop()


def start_agent_session(doc=None):
    """Explicitly expose the active document to a local MCP/IPC agent.

    With "Allow agent sessions automatically" on (the default) every document
    already has one (``agent_session.install_agent_access``); with it off,
    this is the only way the user publishes the document currently in view.
    """
    target = doc or FoamApp.ActiveDocument
    if target is None:
        raise RuntimeError(tr("Open a document before starting an agent session"))
    try:
        from .agent_session import start_live_agent_session
    except ImportError:  # pragma: no cover - FoamCAD flat module path
        from agent_session import start_live_agent_session  # type: ignore[no-redef]
    return start_live_agent_session(session(target))


def _report(result) -> None:
    """Surface the outcome. 3.8 forbids silent geometry modification.

    Read-only analyses report their numbers rather than "committed", and the
    status bar echoes the line (TD-L5-010, TD-L4-008).
    """
    try:
        from .result_text import humanize, named_operation, report_line
    except ImportError:  # pragma: no cover - flat import path
        from result_text import humanize, named_operation, report_line  # type: ignore[no-redef]
    if result.succeeded:
        user_message(f"[FoamCAD] {report_line(result)}\n")
    elif result.needs_review:
        user_warning(
            tr("[FoamCAD] {humanize}: requires review — {message}\n").format(
                humanize=humanize(result.command_id), message=result.message)
        )
    else:
        # BUG-4117: "<Name>: rolled back — CAD.X: ..." gave the status code and the raw message; the line reads
        # as the panel's does ("<Name>: Not applied: <reason in the user's words>").
        name, line = humanize(named_operation(result)), report_line(result)
        user_error(f"[FoamCAD] {line if line.startswith(name) else name + ': ' + line}\n")
    user_warnings(f"[FoamCAD]   {kernel_words(warning)}\n" for warning in result.warnings)  # BUG-2628: one write for all
    from .ribbon import after_command
    after_command()  # BUG-383: enabled state can depend on what the command changed



def _decorate_direct_edits(result, doc):
    """Give any Direct Edit Stack nodes this command created in *doc* a view provider.

    Called from the Gui side after the Facade returns, because Contract 7
    forbids foamcad from importing the Gui -- the dependency points one way, and
    this is the end of it that is allowed to know about both.

    Purely cosmetic: it makes the stack legible in the tree (7.7). A failure
    here must never fail the edit, which has already been committed and
    journalled.
    """
    if result is None or not result.succeeded:
        return

    from foamcad.direct import is_direct_edit

    from .viewprovider import ViewProviderDirectEdit

    for entity in result.created:
        obj = doc.getObject(entity.identifier)
        # W7-X32 (BUG-123): a section curve (CAD.CURVE.INTERSECT of two whole bodies) does not consume its bodies
        if obj is not None and getattr(obj, 'TypeId', '') == 'Part::Section':
            # M7 D-B038-7: the stock Boolean view provider hid both bodies when the section was computed in this
            # document, after the handler had restored them; a section curve keeps them shown.
            for operand in (getattr(obj, 'Base', None), getattr(obj, 'Tool', None)):
                if operand is not None and hasattr(operand, 'Visibility'):
                    operand.Visibility = True
        elif obj is not None:
            for operand_attr in ('Base', 'Tool'):
                operand = getattr(obj, operand_attr, None)
                if operand is not None and hasattr(operand, 'Visibility'):
                    try:
                        operand.Visibility = False
                    except Exception:
                        pass
        if obj is not None and hasattr(obj, 'ResultPolicy') and hasattr(obj, 'Source'):
            if getattr(obj, 'ViewObject', None) is not None:
                from foamcad.cad.appearance_style import keep_look  # noqa: PLC0415
                from .dimension_edit import ViewProviderPullResult
                keep_look(obj.ViewObject, lambda: ViewProviderPullResult(obj.ViewObject))  # BUG-5144
        if obj is None or not is_direct_edit(obj):
            continue
        view_object = getattr(obj, "ViewObject", None)
        if view_object is not None and not isinstance(
            getattr(view_object, "Proxy", None), ViewProviderDirectEdit
        ):
            try:
                from foamcad.cad.appearance_style import keep_look  # noqa: PLC0415
                proxy = keep_look(view_object, lambda: ViewProviderDirectEdit(view_object))  # BUG-5144
                # BUG-2350: an object adopted from a worker already had its view provider attached (with Proxy 0,
                # `sched.executors.rebind_proxies`), so assigning this proxy does not call `attach` again
                if not hasattr(proxy, "Object"):
                    proxy.attach(view_object)
            except Exception as exc:  # noqa: BLE001 - cosmetic only
                FoamApp.Console.PrintLog(
                    "[FoamCAD] could not attach a view provider to %s: %s\n"
                    % (obj.Name, exc)
                )

def invoke(command_id: str, *, mode: "ExecutionMode | None" = None, then=None, priority=None, follow=False,
           **params):
    """Run a Facade command on the active document.

    The single entry point every toolbar button uses. Note the actor is USER
    and the source is GUI: the capability registry holds automation to a
    stricter standard than a human at a GUI (15.5), and that distinction is
    expressed here as data, not as a different code path.

    `mode` reaches §15.2's dry run, which "requires a dry-run/preview mode on
    every mutating command". This used to hardcode EXECUTE, so a panel wanting
    to show a user what an operation would do before doing it could not get at
    it -- one family wrote its own `preview()` beside this to work around it,
    and another shipped a textual disclosure instead of a preview because it
    could not. §3.8 asks for a preview where practical; a GUI that cannot
    request one makes "practical" false by construction.

    `mode` is keyword-only on purpose. Every parameter a handler takes arrives
    through `**params`, so a positional second argument would silently become
    an operation parameter named `mode` on some future handler that has one.

    `then(result)` (PLAN-019 P3) runs on the GUI thread with the final result once the command has ended. In
    inline mode (the debug flag `FOAMCAD_EXECUTION=inline`) that is before `invoke` returns and the result is
    returned as always. In `scheduled` mode (2D.2, BUG-2349) every executed command goes to the scheduler whether
    or not the caller passed `then`: an instant or pinned one runs at once and `invoke` returns its result; any other
    runs in a worker and `invoke` returns its pending `foamcad.sched.Receipt` (`pending(value)` tells the two apart),
    so the GUI thread never waits for it. Code that reads the result belongs in `then`, which then runs exactly once
    with a `CommandResult`: the worker's, or a FAILED one naming why there is none (cancelled, crashed; see
    `receipt_result`). A preview (`mode` PREVIEW_ONLY, BUG-4778) goes the same way and changes nothing (a card
    shows it with `CardPreview`). A dry run and a macro replay step still run inline. `priority` (a
    `foamcad.sched.Priority`, default USER) is the scheduler class; it has no effect in inline mode.

    `follow` (BUG-4246) runs an automatic rebuild that follows a change made elsewhere (D17's assembly refresh)
    with `Facade.follow`: inline, outside the undo history, no revision, and not recorded in a macro.
    """
    if mode is not None and not isinstance(mode, ExecutionMode):
        # The operation's own `mode` parameter (Chamfer, Sweep, Project...),
        # not the execution mode (BUG-143).
        params["mode"], mode = mode, None
    doc = FoamApp.ActiveDocument
    if doc is None:
        user_error(tr("[FoamCAD] no active document\n"))
        return None
    if isinstance(params.get("base"), str) or isinstance(params.get("targets"), (list, tuple)):
        from .open_part import component_base  # PLAN-027 D17: a body picked in another file's part (BUG-3863)
        params = component_base(params, doc, FoamGui.Selection.getSelectionEx("", 0))

    facade = session(doc)
    from .history_observer import install as install_history
    install_history().reconcile(doc, "Native changes before modeling command")
    if mode is None or mode is ExecutionMode.EXECUTE:
        from .preview import clear
        clear()
    _COUNTER[0] += 1

    from .history_observer import suspend
    with suspend(doc):
        command = Command(
            command_id=command_id,
            actor=Actor.USER,
            source=Source.GUI,
            expected_revision=facade.head,
            idempotency_key=f"gui-{doc.Name}-{uuid4().hex}",
            params=params,
            **({"mode": mode} if mode is not None else {}),
        )
        if mode in (None, ExecutionMode.EXECUTE, ExecutionMode.PREVIEW_ONLY) and not _replaying() and not follow:
            from . import job_host
            if job_host.mode() == "scheduled" and mode is ExecutionMode.PREVIEW_ONLY:
                receipt = job_host.host().submit(doc, facade, command)   # nothing to decorate, report or record
                if then is not None:
                    when_done(receipt, then)
                return receipt.result if receipt.done else receipt
            if job_host.mode() == "scheduled":
                # 2D.2 (BUG-2349): routed whether or not the caller passed `then`; the commit, decoration, report and
                # macro recording run on this thread when the worker's result is adopted, then the caller's `then`.
                options = {} if priority is None else {"priority": priority}  # foamcad.sched.Priority
                receipt = job_host.host().submit(doc, facade, command, **options)
                receipt.add_done_callback(lambda done, _doc=doc, _facade=facade: _routed_done(
                    command_id, params, _doc, _facade, done, then))
                job_host.when_waiting(doc.Name, receipt, lambda text: user_warning("[FoamCAD] %s\n" % text))
                return receipt.result if receipt.done else receipt
            from .offload_host import submit_receipt
            receipt = submit_receipt(doc, facade, command) if mode is not ExecutionMode.PREVIEW_ONLY else None
            if receipt is not None:
                # Inline mode only: computed in a supervised worker; the commit, report, decoration and macro
                # recording (BUG-1093) happen on this thread when it finishes. BUG-2338: the caller gets a pending
                # Receipt (not None, which a panel read as "no active document").
                if then is not None:
                    receipt.add_done_callback(lambda done: then(receipt_result(done)))
                return receipt
        result = facade.follow(command) if follow else facade.execute(command)
        if mode is None or mode is ExecutionMode.EXECUTE:
            _after_execute(command_id, doc, facade, result)

    # A dry run changed nothing, so the two things that report and decorate a
    # change must not run for it. `_report` would announce a commit that did
    # not happen, and `_decorate_direct_edits` would attach view state to
    # geometry the document does not have.
    if mode is not None and mode is not ExecutionMode.EXECUTE:
        if then is not None and result is not None:  # a dry run is inline; its caller still gets `then`
            then(result)
        return result

    _finish_committed(command_id, params, result, record=not follow)
    if then is not None and result is not None:
        then(result)
    return result


def pending(value) -> bool:
    """Whether `invoke` returned a command still running in a worker (a `Receipt` not yet done)."""
    return hasattr(value, "add_done_callback") and not getattr(value, "done", True)


def when_done(value, then) -> None:
    """`then(result)` with what `invoke` returned: now for a result, when its worker ends for a pending Receipt
    (with `receipt_result`). For a caller that cannot pass `then` to `invoke` itself."""
    if hasattr(value, "add_done_callback"):
        value.add_done_callback(lambda done: then(receipt_result(done)))
    else:
        then(value)


def receipt_result(receipt):
    """The final `CommandResult` of a finished Receipt; a FAILED one that names why when there is none (cancelled,
    superseded, crashed: the worker's text), so a panel shows the reason instead of nothing (BUG-2338)."""
    if receipt.result is not None:
        return receipt.result
    from foamcad.facade.envelope import CommandResult, LifecycleState  # noqa: PLC0415

    try:
        from .result_text import facade_text, outcome_word  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from result_text import facade_text, outcome_word  # type: ignore[no-redef]  # noqa: PLC0415
    why = facade_text(receipt.detail) or (outcome_word(receipt.outcome) if receipt.outcome else tr("no result"))
    state = LifecycleState.CANCELLED if receipt.outcome in ("cancelled", "superseded") else LifecycleState.FAILED
    return CommandResult(status=state, command_id=receipt.command_id,
                         message=tr("%s did not finish in its worker: %s") % (receipt.command_id, why))


def _routed_done(command_id, params, doc, facade, receipt, then):
    """A routed command ended (adopted, refused, cancelled or crashed): what `invoke` does after an inline commit."""
    result = receipt_result(receipt)
    if receipt.result is not None:
        _after_execute(command_id, doc, facade, result)
    _finish_committed(command_id, params, result)
    if then is not None:
        then(result)


def _after_execute(command_id, doc, facade, result):
    """What `invoke` does right after a committed command, inside the history-observer suspension."""
    _decorate_direct_edits(result, doc)
    if result is not None and result.succeeded and result.created:
        try:
            from .native_calls import frame_new

            frame_new(doc, {ref.identifier for ref in result.created})  # BUG-5182 / 5202
        except Exception as exc:  # noqa: BLE001 - view failure cannot undo a CAD commit
            FoamApp.Console.PrintLog(f"[FoamCAD] new result view: {exc}\n")
    if result is not None and result.succeeded:
        from .toolmode import applied

        applied(command_id)  # OD-1: a single click works once
    if command_id.startswith("DIRECT.PULL.") and result is not None and result.succeeded:
        from .sketch_surface import ensure_region_display

        for ref in result.created:  # BUG-4736: the areas the Pull left are shown at once
            region = doc.getObject(ref.identifier)
            if hasattr(region, "UsedAreas"):
                ensure_region_display(region)
    if (command_id == "CAD.SKETCH.REGION.SYNC" and result is not None
            and result.succeeded):
        try:
            from .sketch_surface import ensure_region_display

            for artifact in result.artifacts:
                if artifact.kind == "sketch_region_sync":
                    region = doc.getObject(artifact.payload.get("result", ""))
                    if region is not None:
                        ensure_region_display(region)
        except Exception as exc:  # view failure cannot undo a CAD commit
            FoamApp.Console.PrintWarning(
                f"[FoamCAD] could not initialize a sketch region view: {exc}\n"
            )
    if command_id.startswith("DRAWING.") and result is not None and result.succeeded:
        # BUG-4262: a view this process left drawing on TechDraw's thread is checked when it is done, never waited for
        try:
            from .drawing_ready import watch_pending

            watch_pending(doc, result)
        except Exception as exc:  # noqa: BLE001 - the committed drawing stays; only the late check is lost
            FoamApp.Console.PrintWarning(f"[FoamCAD] could not watch the drawing views: {exc}\n")
    if result is not None and result.new_revision:
        from foamcad.agent.persistence import save_to_document
        save_to_document(facade)


def _finish_committed(command_id, params, result, record=True):
    """Report, macro-record and refresh the tree after a committed command (shared by inline and scheduled).
    ``record`` False (BUG-4246): a followed rebuild is not a step of the user's macro."""
    _report(result)
    try:  # D8 (UX-10): a recording macro keeps the committed Facade call
        from foamcad.agent.macro import recorder
        if record:
            recorder().record(command_id, params, result)
            _stock_macro_line(command_id, params, result)
    except Exception:  # noqa: BLE001 - recording never blocks the command
        pass
    if result is not None and result.new_revision:  # F-11-16: an open Named Regions panel follows every tool
        from PySide import QtCore  # noqa: PLC0415
        from .panel import _run_followers  # noqa: PLC0415

        QtCore.QTimer.singleShot(0, _run_followers)
    if result is not None and result.succeeded:
        try:
            from .structure import refresh_structure

            refresh_structure()
        except Exception:  # noqa: BLE001 - the committed operation remains authoritative
            pass


def _stock_macro_line(command_id, params, result):
    """D-B089-1: the stock Record Macro keeps the committed Facade call as a runnable line (it kept the selection
    only). The Python console shows it as it shows every stock command."""
    from foamcad.agent.macro import _NOT_RECORDED, _NOT_RECORDED_PREFIXES, stock_line

    if result is None or not (getattr(result, "succeeded", False) or getattr(result, "needs_review", False)):
        return
    if command_id in _NOT_RECORDED or command_id.startswith(_NOT_RECORDED_PREFIXES):
        return
    FoamGui.doCommandSkip(stock_line(command_id, params))


def invoke_then(command_id: str, then, **params):
    """`invoke(command_id, then=then, **params)` with `then` positional (PLAN-019 P3), for call sites that used
    the result after the call: that code moves into `then(result)`, which runs on the GUI thread with the final
    result once the command committed, so the site never blocks the GUI on a worker.

    The caller returns this value to its panel: the result in inline mode and for instant ops, the pending Receipt
    while a routed command runs (2D.2: also for the offload worker in inline mode, BUG-2338).
    """
    from .family_async import call  # noqa: PLC0415 - P3-L4's shared helper

    return call(invoke, command_id, then, **params)


def no_follow_up(result) -> None:
    """The `then` of a command whose caller does nothing with the result (the options host reads it from the
    Receipt): passing it still routes the command to the pool, so a heavy apply stops blocking the GUI thread."""


def invoke_scheduled(command_id: str, **params):
    """`invoke` for a tool-panel apply that just returns the result: scheduled in the pool, the panel gets the
    pending Receipt (it stays open, "Working in the background...") and the final result when it finishes."""
    return invoke_then(command_id, no_follow_up, **params)


def scheduled(invoke_fn, command_id: str, **params):
    """`invoke_scheduled` through the caller's own `invoke` binding (a family module, or a check that replaces
    its `invoke`): `scheduled(invoke, op, **params)`."""
    from .family_async import call  # noqa: PLC0415

    return call(invoke_fn, command_id, no_follow_up, **params)


def _replaying() -> bool:
    """A macro replay needs each step's result at once, so it runs in-process (BUG-1093)."""
    try:
        from foamcad.agent.macro import recorder
        return recorder().replaying
    except Exception:  # noqa: BLE001 - never blocks the command
        return False


def preview(command_id: str, **params):
    """What would this command do? Ask without doing it (§15.2, §3.8)."""
    from .preview import show
    return show(command_id, params)


def show_result_in_inspect(title: str, result, summary: str = ""):
    """Render a command result on the shared Inspect surface (GP3)."""
    if result is None:
        return None
    status = getattr(result, "status", None)
    payload = {
        "status": str(getattr(status, "value", status) or "unknown"),
        "message": str(getattr(result, "message", "") or ""),
        "artifacts": [
            {"kind": artifact.kind, "payload": artifact.payload}
            for artifact in getattr(result, "artifacts", ())
        ],
        "warnings": list(getattr(result, "warnings", ()) or ()),
    }
    try:
        from .panel_query import show_inspect_payload
    except ImportError:  # pragma: no cover - flat import path
        from panel_query import show_inspect_payload  # type: ignore[no-redef]
    return show_inspect_payload(title, payload, summary)


def _result_was_applied(result) -> bool:
    """Whether a governed command changed state, including review-required.

    ``REQUIRES_REVIEW`` is a committed revision, not a rollback.  A composed
    GUI flow may therefore use the object it created, while preserving the
    review requirement on every stage and on the final result.
    """
    return bool(
        result is not None
        and (getattr(result, "succeeded", False) or getattr(result, "needs_review", False))
    )


def _opening_caps_from_artifact(result) -> tuple[str, tuple[str, ...]]:
    """Return ``(capped object, cap members)`` from backend identity evidence.

    The GUI deliberately does not inspect ``Shape.Faces``.  OCCT face order is
    not stable, so automatic naming is allowed only when PREP.CAP_OPENING says
    that every created cap was uniquely matched and carries a persisted
    geometric signature.
    """
    artifacts = [
        artifact
        for artifact in getattr(result, "artifacts", ())
        if getattr(artifact, "kind", "") == "opening_caps"
    ]
    if len(artifacts) != 1:
        raise RuntimeError(
            tr("PREP.CAP_OPENING returned no unique opening_caps identity artifact; "
            "automatic cap naming is refused")
        )

    payload = getattr(artifacts[0], "payload", {}) or {}
    caps = list(payload.get("caps") or ())
    expected = int(payload.get("expected_count", 0) or 0)
    if (
        payload.get("schema") != "foamcad.opening-caps.v1"
        or not payload.get("complete")
        or expected < 1
        or len(caps) != expected
    ):
        unresolved = payload.get("unresolved") or []
        detail = "; ".join(str(item.get("reason", "unresolved")) for item in unresolved)
        raise RuntimeError(
            tr("PREP.CAP_OPENING could not prove every cap's stable identity; automatic cap naming is "
               "refused{value}").format(value=f": {detail}" if detail else "")
        )

    target = str(payload.get("target") or "")
    members = []
    for cap in caps:
        member = str(cap.get("member") or "")
        signature = cap.get("signature") or {}
        if (
            str(cap.get("object") or "") != target
            or not member
            or not str(signature.get("content_hash") or "")
        ):
            raise RuntimeError(
                tr("PREP.CAP_OPENING returned incomplete cap identity evidence; "
                "automatic cap naming is refused")
            )
        members.append(member)
    if len(set(members)) != len(members):
        raise RuntimeError(
            tr("PREP.CAP_OPENING returned duplicate cap identities; automatic cap "
            "naming is refused")
        )
    return target, tuple(members)


class _FoamCADCommand:
    """Base for FoamCAD GUI commands.

    Availability comes from the capability registry rather than a hardcoded
    rule, so the toolbar reflects recorded evidence (3.10, 15.6) and cannot
    drift into offering something uncertified without saying so.
    """

    operation_id: str = ""
    menu_text: str = ""
    tool_tip: str = ""

    def GetResources(self):
        capability = None
        registry = getattr(FoamApp, "__foamcad_capabilities__", None)
        if registry is not None and self.operation_id in registry:
            capability = registry.get(self.operation_id)

        tip = self.tool_tip
        if capability is not None and not capability.is_certified:
            # 27: "capability is visible but uncertified -> user assumes
            # unsupported automation or semantic safety". Disclose it.
            tip = f"{tip}\n\n{capability.disclosure()}"

        try:
            from .icon_map import command_icon_path
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from icon_map import command_icon_path  # type: ignore[no-redef]

        try:  # BUG-1011/1012: command text follows the interface language
            from .i18n import tr
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from i18n import tr  # type: ignore[no-redef]

        return {
            "MenuText": tr(self.menu_text) if self.menu_text else self.menu_text,
            "ToolTip": tr(tip) if tip else tip,
            "Pixmap": command_icon_path(self),
        }

    def IsActive(self):
        if FoamApp.ActiveDocument is None:
            return False
        registry = getattr(FoamApp, "__foamcad_capabilities__", None)
        if registry is None or self.operation_id not in registry:
            return False
        return registry.get(self.operation_id).is_available_in_gui

    def Activated(self):  # pragma: no cover - requires a GUI session
        raise NotImplementedError


def primitive_placement(values):
    """Translate visible world coordinates to the shared primitive API."""
    params = dict(values)
    params["position"] = [params.pop(axis) for axis in ("x", "y", "z")]
    if params.get("reference") == "World":
        params.pop("reference")
    if not str(params.get("name") or "").strip():  # 3-B (BUG-2764): blank keeps the operation's name
        params.pop("name", None)
    else:
        params["name"] = str(params["name"]).strip()
    return params


def primitive_orientation_fields():
    from .options_host import OptionField
    references = ("World",) + tuple(obj.Name for obj in FoamGui.Selection.getSelection()
                                    if hasattr(obj, "Placement"))
    return (
        OptionField("reference", "Coordinates", "choice", "World", references, group="Placement", remember=False),
        OptionField("axis", "Rotate about", "choice", "Z", ("X", "Y", "Z"), group="Placement", remember=False),
        OptionField("rotation", "Rotation", "angle", 0.0, group="Placement"),
        # 3-B (BUG-2764): every primitive's CAD.PRIMITIVE.CREATE name
        OptionField("name", "Name", "text", "", group="Advanced", remember=False,
                    help="Name of the new primitive; empty: named after its kind"),
    )


def primitive_frame(dock, kind, turn=None):  # pragma: no cover - GUI
    """BUG-4632: a new primitive's handles ride its preview, not an unrelated selection or the origin.

    Each size drags from the face, rim or cap it moves (`pick_anchor.primitive_handle`); X/Y/Z and the rotation
    ring sit on the base point; all follow the Coordinates reference, the rotation and its axis. ``turn`` gives the
    rotation of a form that states a direction in their place (Helix).
    """
    if dock is None:
        return
    import math
    from foamcad.cad.pick_anchor import primitive_handle
    from .manipulator import SCALES
    fields = dock._foamcad_fields
    angles = ("rotation", "angle")

    def number(key):
        widget, units = fields.get(key) or (None, None)
        if widget is None:
            return 0.0
        unit = units.currentText() if units else ""
        value = float(widget.value())
        if key in angles:
            return math.degrees(value) if unit == "rad" else value
        return value * SCALES.get(unit or "mm", 1.0)

    def choice(key):
        widget = (fields.get(key) or (None,))[0]
        return widget.currentText() if hasattr(widget, "currentText") else ""

    def frame(_handle, name):
        reference = FoamApp.Placement()
        base = choice("reference")
        doc = FoamApp.ActiveDocument
        if base and base != "World" and doc is not None and doc.getObject(base) is not None:
            reference = doc.getObject(base).Placement
        axis = FoamApp.Vector(*{"X": (1, 0, 0), "Y": (0, 1, 0)}.get(choice("axis"), (0, 0, 1)))
        position = FoamApp.Vector(number("x"), number("y"), number("z"))
        placement = reference.multiply(FoamApp.Placement(
            position, turn() if turn is not None else FoamApp.Rotation(axis, number("rotation"))))
        if name in ("x", "y", "z"):
            along = FoamApp.Vector(*(1.0 if key == name else 0.0 for key in "xyz"))
            start = reference.multVec(position - along * number(name))
            direction = reference.Rotation.multVec(along)
        elif name == "rotation":
            start, direction = reference.multVec(position), reference.Rotation.multVec(axis)
        elif name == "angle":
            start, direction = placement.Base, placement.Rotation.multVec(FoamApp.Vector(0, 0, 1))
        else:
            local = primitive_handle(kind, name, {key: number(key) for key in ("length", "width", "height", "radius", "radius1", "radius2")})
            if local is None:
                return None
            start = placement.multVec(FoamApp.Vector(*local[0]))
            direction = placement.Rotation.multVec(FoamApp.Vector(*local[1]))
        return (start.x, start.y, start.z), (direction.x, direction.y, direction.z)

    def turned(*_):
        handle = getattr(dock, "_foamcad_handle", None)
        if handle is None:
            return
        if handle.moving:
            handle._rebuild_after_drag = True  # never mid-drag: the dragger is the drag's
        else:
            handle.rebuild()

    for key in ("rotation", "reference"):
        widget = (fields.get(key) or (None,))[0]
        for signal in ("valueChanged", "currentIndexChanged"):
            if hasattr(widget, signal):
                getattr(widget, signal).connect(turned)
                break
    dock._foamcad_frame = frame
    if turn is None:  # a new primitive takes no target: the Target line does not name the selection
        dock._foamcad_target = tr("none, a new {kind}").format(kind=tr(kind))
        from .options_host import _qt
        label = dock.findChild(_qt()[2].QLabel, "FoamCADOptionsTarget")
        if label is not None:
            label.setText(tr("Target: {shown}{note}").format(shown=dock._foamcad_target, note=""))
    turned()


class CreateBox(_FoamCADCommand):
    operation_id = "CAD.PRIMITIVE.CREATE"
    menu_text = "Box"
    tool_tip = "Create a box primitive"

    def Activated(self):  # pragma: no cover
        from .options_host import OptionField, show_options

        # TI-B-015: sizes are floored at 0.0001 so a negative box is unreachable.
        fields = tuple(OptionField(name, label, default=default,
                                   minimum=-1.0e6 if name in ("x", "y", "z") else 0.0001,
                                   group="Placement" if name in ("x", "y", "z") else "") for name, label, default in (
            ("length", "Length", 10.0),
            ("width", "Width", 10.0),
            ("height", "Height", 10.0),
            ("x", "X", 0.0),
            ("y", "Y", 0.0),
            ("z", "Z", 0.0),
        )) + primitive_orientation_fields()
        primitive_frame(show_options(
            "Box", "Create Box", fields,
            lambda values: invoke(self.operation_id, kind="box", **primitive_placement(values)),
            preview=lambda values: preview(self.operation_id, kind="box", **primitive_placement(values)),
            prompt=tr("Type the box size and position."),
        ), "box")


class CreateCylinder(_FoamCADCommand):
    operation_id = "CAD.PRIMITIVE.CREATE"
    menu_text = "Cylinder"
    tool_tip = "Create a cylinder primitive"

    def Activated(self):  # pragma: no cover
        from .options_host import OptionField, show_options

        fields = (
            OptionField("radius", "Radius", default=5.0, minimum=0.0001),
            OptionField("height", "Height", default=20.0, minimum=0.0001),
            OptionField("x", "X", group="Placement"),
            OptionField("y", "Y", group="Placement"),
            OptionField("z", "Z", group="Placement"),
        ) + primitive_orientation_fields()
        primitive_frame(show_options(
            "Cylinder", "Create Cylinder", fields,
            lambda values: invoke(self.operation_id, kind="cylinder", **primitive_placement(values)),
            preview=lambda values: preview(self.operation_id, kind="cylinder", **primitive_placement(values)),
            prompt=tr("Type the cylinder size and position."),
        ), "cylinder")


#: A2-22: the size fields of the primitives beyond Box and Cylinder (CAD.PRIMITIVE.CREATE), as
#: (name, label, default); the Exact... dock (`panel._PRIMITIVE_FIELDS`) uses the same sizes.
PRIMITIVE_SIZES = {
    "sphere": (("radius", "Radius", 5.0),),
    "cone": (("radius1", "Bottom radius", 5.0), ("radius2", "Top radius", 0.0), ("height", "Height", 20.0)),
    "torus": (("radius1", "Ring radius", 10.0), ("radius2", "Tube radius", 2.0)),
}


def primitive_fields(kind):
    """A2-22: the Box/Cylinder form for a sphere, cone or torus: sizes, sweep angle, placement."""
    from .options_host import OptionField

    sizes = tuple(OptionField(name, label, default=default,
                              minimum=0.0 if (kind, name) == ("cone", "radius2") else 0.0001)
                  for name, label, default in PRIMITIVE_SIZES[kind])
    return sizes + (
        OptionField("angle", "Sweep angle", "angle", 360.0, minimum=0.0001, maximum=360.0,
                    help="Less than 360 degrees cuts a wedge out of the solid"),
        OptionField("x", "X", group="Placement"),
        OptionField("y", "Y", group="Placement"),
        OptionField("z", "Z", group="Placement"),
    ) + primitive_orientation_fields()


class _PrimitiveCommand(_FoamCADCommand):
    """Sphere, Cone and Torus: the shared primitive form with live preview (A2-22)."""

    operation_id = "CAD.PRIMITIVE.CREATE"
    kind = ""

    def Activated(self):  # pragma: no cover
        from .options_host import show_options

        primitive_frame(show_options(
            self.menu_text, tr("Create %s") % tr(self.menu_text), primitive_fields(self.kind),
            lambda values: invoke(self.operation_id, kind=self.kind, **primitive_placement(values)),
            preview=lambda values: preview(self.operation_id, kind=self.kind, **primitive_placement(values)),
            prompt=tr("Type the size and position."),
        ), self.kind)


class CreateSphere(_PrimitiveCommand):
    kind = "sphere"
    menu_text = "Sphere"
    tool_tip = "Create a sphere primitive"


class CreateCone(_PrimitiveCommand):
    kind = "cone"
    menu_text = "Cone"
    tool_tip = "Create a cone primitive (a zero top radius gives a point)"


class CreateTorus(_PrimitiveCommand):
    kind = "torus"
    menu_text = "Torus"
    tool_tip = "Create a torus primitive"


#: What the sketch support choice reads when the user has a planar face picked.
#: A label rather than a plane name, because the value is not a datum plane --
#: `sketch_arguments` reads this back and sends `support=` instead of `plane=`.
PICKED_FACE_CHOICE = "Selected face"


def planar_face_pick(selection_ex):
    """The one planar face in a selection, or None.

    Pure. `selection_ex` is what `Selection.getSelectionEx()` returns, and the
    only things read off it are `Object.Name`, `SubElementNames` and
    `SubObjects`, so a plain stand-in exercises this in the unit suite.

    None for anything that is not exactly one face: no pick, several picks, a
    whole object, an edge, a vertex, or a curved face. P12 is "click a flat
    face and sketch there", and every other pick is a request this cannot
    honour -- offering it anyway would put a control on screen that does not
    work, which 3.10 forbids.
    """
    if len(selection_ex) != 1:
        return None
    entry = selection_ex[0]
    names = tuple(getattr(entry, "SubElementNames", ()) or ())
    type_id = getattr(getattr(entry, "Object", None), "TypeId", "")
    if not names and type_id in DATUM_PLANE_TYPES:
        return entry.Object.Name, 1
    if len(names) != 1:
        return None
    name_str = str(names[0])
    import re
    m = re.search(r"(?:^|[.:;])Face(\d+)(?:$|[.:;])", name_str)
    if not m:
        return None
    try:
        index = int(m.group(1))
    except ValueError:
        return None

    subs = tuple(getattr(entry, "SubObjects", ()) or ())
    sub = None
    if len(subs) == 1:
        sub = subs[0]
    elif hasattr(getattr(entry, "Object", None), "Shape") and hasattr(entry.Object.Shape, "Faces"):
        shape = entry.Object.Shape
        if 1 <= index <= len(shape.Faces):
            sub = shape.Faces[index - 1]
    if sub is None:
        return None

    surface = getattr(sub, "Surface", None)
    is_planar = False
    if surface is not None:
        surf_name = type(surface).__name__
        if surf_name == "Plane":
            is_planar = True
        elif hasattr(surface, "isPlanar") and callable(surface.isPlanar):
            try:
                is_planar = bool(surface.isPlanar())
            except Exception:
                pass
        elif hasattr(surface, "Plane"):
            is_planar = True
    if not is_planar and hasattr(sub, "isPlanar") and callable(sub.isPlanar):
        try:
            is_planar = bool(sub.isPlanar())
        except Exception:
            pass
    if not is_planar and hasattr(sub, "findPlane"):
        try:
            if sub.findPlane() is not None:
                is_planar = True
        except Exception:
            pass

    if not is_planar:
        return None

    return entry.Object.Name, index


def support_reference_pick(selection_ex):
    """Return the full serializable reference for one planar GUI selection.

    ``planar_face_pick`` stays as the legacy pure API used by existing forms.
    This companion retains document ownership and the literal selected member
    for the facade, REST, and MCP command record.
    """
    pick = planar_face_pick(selection_ex)
    if pick is None or len(selection_ex) != 1:
        return None
    obj = getattr(selection_ex[0], "Object", None)
    document = getattr(getattr(obj, "Document", None), "Name", None)
    if not isinstance(document, str) or not document:
        return None
    names = tuple(getattr(selection_ex[0], "SubElementNames", ()) or ())
    type_id = getattr(obj, "TypeId", "")
    return {
        "schema": "foamcad.support-reference.v1",
        "document": document,
        "object": pick[0],
        "subelement": "" if not names and type_id in DATUM_PLANE_TYPES else f"Face{pick[1]}",
    }


def sketch_arguments(values, pick):
    """Turn the options form's values into CAD.SKETCH.CREATE's arguments.

    Pure, and the reason the GUI half of P12 is testable at all. `values` is
    what the form collected; `pick` is `planar_face_pick`'s answer.

    The form shows one control, because the user is answering one question --
    where does this sketch go. Here that one answer splits into the two
    mutually exclusive forms the handler accepts, and `plane` is *removed*
    rather than left alongside `support`: the handler rejects being given both,
    on purpose, and sending both would turn its guard into a bug report.
    """
    arguments = dict(values)
    if arguments.get("plane") != PICKED_FACE_CHOICE:
        return arguments
    if pick is None:
        # The pick went away between opening the form and pressing Apply.
        # The label goes through UNTRANSLATED so the handler's plane guard
        # refuses it. Falling back to XY would sketch somewhere the user never
        # asked for, and sending an empty support= would make the handler
        # report a missing object rather than a missing selection. Neither the
        # handler nor this function may guess; refusing is the honest answer,
        # and 3.5 forbids teaching the geometry layer a GUI label.
        return arguments
    name, index = pick
    arguments.pop("plane", None)
    arguments["support"] = name
    arguments["support_face"] = index
    return arguments


def sketch_choices(pick):
    """What the one support control offers, first entry first.

    Reuses the existing choice field -- no new widget, per the reuse-only
    constraint; the pick changes the field's choices, not its identity. The
    picked face leads because it is what the user just clicked, and
    SpaceClaim's behaviour is that clicking a face is itself the request to
    sketch on it. Leading also means defaulting: the caller seeds the field
    from `choices[0]`, so the two can never drift apart.
    """
    if pick is None:
        return ("XY", "XZ", "YZ")
    return (PICKED_FACE_CHOICE, "XY", "XZ", "YZ")


#: D9 (BUG-3982): the way a positive Offset goes on each plane (`handlers._sketch_rotations`): 115 on XZ is y = -115.
SKETCH_NORMALS = {"XY": "+Z", "XZ": "-Y", "YZ": "+X"}  # D47: YZ is the stock +X normal


def sketch_offset_label(plane, face=""):
    """D9: the Offset row's label, naming the way a positive offset goes (pure)."""
    if str(face or "") or plane not in SKETCH_NORMALS:
        return tr("Offset (along the face normal)")
    return tr("Offset (along {axis})").format(axis=SKETCH_NORMALS[plane])


def sketch_help(pick):
    """Which face "Selected face" means, so the user can check it before Apply."""
    if pick is None:
        return ""
    name, index = pick
    return f"{name}.Face{index}"


def sketch_instructions(pick):
    """What the form says above the control."""
    if pick is None:
        return (
            tr("Choose the construction plane before creating the sketch. "
            "Pick a flat face first to sketch on it instead.")
        )
    name, index = pick
    return (
        tr("Sketching on {face}. The sketch stays attached to that "
           "face and moves with it. Choose a datum plane instead to sketch there.").format(
               face=f"{name}.Face{index}")  # i18n-ok: an element name
    )


def sketch_prompt(pick):
    """The form's one visible line (PLAN-034 E0); ``sketch_instructions`` is its hover text."""
    if pick is None:
        return tr("Choose the sketch plane, or pick a flat face first.")
    name, index = pick
    return tr("Sketching on {face}; choose a datum plane to sketch there instead.").format(
        face=f"{name}.Face{index}")  # i18n-ok: an element name


def sketch_face_from_pick(values, pick):
    """PLAN-021 A3-05: the form's "face" pick field (``"Box.Face3"``) as the support, in place of the plane.

    Pure. Returns ``(values without "face", pick)``: a picked face sets ``plane`` to the picked-face choice and
    becomes the pick `sketch_arguments` reads; an empty or non-face pick leaves both as they were.
    """
    import re

    values = dict(values)
    match = re.fullmatch(r"(.+)\.Face(\d+)", str(values.pop("face", "") or ""))
    if match is None:
        return values, pick
    values["plane"] = PICKED_FACE_CHOICE
    return values, (match.group(1), int(match.group(2)))


def sketch_form_params(arguments, document=None):
    """P24 lane 3-C (BUG-2769): the New Sketch form's name and position on top of `sketch_arguments`' answer.

    Pure. A name the document would change is refused beside its field (``FieldRefusal``); an empty name
    takes the operation's default. The Advanced ``position`` goes as mm quantities only on a plane, and only
    when it is not the origin (the handler refuses it with ``support=``). A face picked in the form also
    names its document in ``support_ref``, as a face selected before the command does.
    """
    try:
        from .drafting_panels import FieldRefusal, name_problem  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from drafting_panels import FieldRefusal, name_problem  # type: ignore[no-redef]  # noqa: PLC0415
    from foamcad.facade import Quantity  # noqa: PLC0415

    arguments = dict(arguments)
    name = str(arguments.pop("name", "") or "").strip()
    problem = name_problem(name)
    if problem:
        raise FieldRefusal("name", problem)
    if name:
        arguments["name"] = name
    position = arguments.pop("position", None) or (0.0, 0.0, 0.0)
    if "support" in arguments:
        if document and arguments.get("support_face") is not None:
            arguments["support_ref"] = {"schema": "foamcad.support-reference.v1", "document": document,
                                        "object": arguments["support"],
                                        "subelement": "Face%d" % arguments["support_face"]}
    elif any(abs(float(getattr(c, "value", c))) > 1e-12 for c in position):
        arguments["position"] = [c if isinstance(c, Quantity) else Quantity(float(c), "mm") for c in position]
    return arguments


def _begin_created_sketch(result) -> None:  # pragma: no cover - GUI
    """then= of the sketch-creating commands: open the new sketch for drawing once it is committed.

    BUG-2578: on the next event-loop turn, not in the turn that adopted the commit (adoption, save_to_document,
    report and tree refresh): the first sketch edit of a session is ~400 ms of native Sketcher panel build by itself,
    and the two together were one 612-2197 ms GUI turn (CreateSketch|box armed->panel)."""
    if result is not None and result.succeeded and result.created:
        from PySide import QtCore  # noqa: PLC0415
        from .draw_session import begin  # noqa: PLC0415

        document, name = FoamApp.ActiveDocument, result.created[-1].identifier
        # BUG-3256: an empty sketch closed at once is taken back by undoing this create (0 undo steps)
        revision = result.new_revision if result.command_id == "CAD.SKETCH.CREATE" else None

        def open_for_drawing():
            try:
                if document is None or FoamApp.ActiveDocument is not document or document.getObject(name) is None:
                    return   # the document was closed or switched before this turn
                begin(document, name, created=True, revision=revision)
            except ReferenceError:
                return
            except RuntimeError as exc:
                FoamApp.Console.PrintWarning("[FoamCAD] %s\n" % exc)

        QtCore.QTimer.singleShot(0, open_for_drawing)


class CreateSketch(_FoamCADCommand):
    operation_id = "CAD.SKETCH.CREATE"
    menu_text = "Sketch"
    tool_tip = "Create a sketch on a plane, or on a selected planar face"

    def Activated(self):  # pragma: no cover
        from .options_host import OptionField, show_options

        selection_ex = FoamGui.Selection.getSelectionEx()
        pick = planar_face_pick(selection_ex)
        support_ref = support_reference_pick(selection_ex)
        selected = FoamGui.Selection.getSelection()
        if len(selected) == 1 and selected[0].TypeId.startswith("Sketcher::"):
            from .draw_session import begin
            return begin(selected[0].Document, selected[0].Name)
        if pick is not None:
            support_params = {"support": pick[0], "support_ref": support_ref}
            if support_ref is None or support_ref["subelement"]:
                support_params["support_face"] = pick[1]
            return invoke_then(self.operation_id, _begin_created_sketch, **support_params)
        choices = sketch_choices(pick)
        fields = (
            OptionField(
                "plane", "Support", "choice", choices[0], choices,
                help=sketch_help(pick), remember=False,
            ),
            # TI-C-011: stand the sketch off its plane/face along its normal.
            OptionField("offset", "Offset", default=0.0,
                        help="Distance along the sketch normal"),
            # PLAN-021 A3-05: with nothing selected the form opens picking a face (2C.1 arm-then-pick).
            OptionField("face", "Or pick a face", "pick", default="", kinds=("Face",), limit=1,
                        help="A flat face to sketch on, in place of the plane above"),
            # P24 lane 3-C (BUG-2769): the operation's name and position keys.
            OptionField("name", "Name", "text", "Sketch", remember=False,
                        help="Letters, digits and _; empty takes Sketch"),
            OptionField("position", "Position", "pick", (0.0, 0.0, 0.0), kinds=("Point",), group="Advanced",
                        remember=False, help="Where the sketch's origin sits, mm (a plane only, not a face)"),
        )

        def params(values):
            curved_pick = form_curved_face(values.get("face"), FoamApp.ActiveDocument)
            if curved_pick:  # BUG-2848: refused beside the field, with the reason
                from .drafting_panels import FieldRefusal  # noqa: PLC0415

                raise FieldRefusal("face", tr(CURVED_FACE_TEXT).format(face=curved_pick))
            return sketch_form_params(sketch_arguments(*sketch_face_from_pick(values, pick)),
                                      getattr(FoamApp.ActiveDocument, "Name", None))

        def create_and_draw(values):
            from .drafting_panels import FieldRefusal  # noqa: PLC0415
            from .options_host import FieldError  # noqa: PLC0415

            try:
                return invoke_then(self.operation_id, _begin_created_sketch, **params(values))
            except FieldRefusal as exc:
                raise FieldError(exc.field, exc.text) from exc  # D9: refused beside its field

        curved = curved_face_pick(selection_ex) if pick is None else ""
        dock = show_options(
            "Sketch", "Create Sketch", fields,
            lambda values: create_and_draw(values),
            # TI-C-015: CAD.SKETCH.CREATE is not previewable (an empty sketch
            # has no shape), so offering Preview only ever answered CANCELLED.
            # BUG-2848: a curved face picked first is named, with why it cannot carry the sketch
            instructions=(tr(CURVED_FACE_TEXT).format(face=curved) + " " + tr("Choose a plane below.")
                          if curved else sketch_instructions(pick)),
            prompt=(tr(CURVED_FACE_TEXT).format(face=curved) + " " + tr("Choose a plane below.")
                    if curved else sketch_prompt(pick)),
        )
        if dock is None:
            return
        plane_box, face_box = dock._foamcad_fields["plane"][0], dock._foamcad_fields["face"][0]
        # BUG-3828: a picked face is the support; the plane box does not go on reading XY as if it were
        face_box.textChanged.connect(lambda text: plane_box.setEnabled(not text.strip()))

        def offset_direction(*_):
            dock._foamcad_set_label("offset", sketch_offset_label(plane_box.currentText(), face_box.text()))

        plane_box.currentIndexChanged.connect(offset_direction)
        face_box.textChanged.connect(offset_direction)
        offset_direction()


#: BUG-2848: why New Sketch does not sketch on a picked curved face.
CURVED_FACE_TEXT = "{face} is curved: a sketch needs a flat face or a plane."


def curved_face_pick(selection_ex) -> str:
    """BUG-2848: ``"Obj.FaceN"`` when the selection is one face that is not flat (`planar_face_pick` refuses
    it), else ""."""
    if len(selection_ex) != 1 or planar_face_pick(selection_ex) is not None:
        return ""
    entry = selection_ex[0]
    names = tuple(getattr(entry, "SubElementNames", ()) or ())
    leaf = str(names[0]).split(".")[-1] if len(names) == 1 else ""
    if not leaf.startswith("Face") or not leaf[4:].isdigit():
        return ""
    return f"{entry.Object.Name}.{leaf}"


def form_curved_face(face, document) -> str:
    """BUG-2848: the New Sketch form's picked ``"Obj.FaceN"`` when that face is curved, else ""."""
    from types import SimpleNamespace  # noqa: PLC0415

    obj_name, _, leaf = str(face or "").rpartition(".")
    obj = document.getObject(obj_name) if document is not None and obj_name else None
    if obj is None:
        return ""
    return curved_face_pick([SimpleNamespace(Object=obj, SubElementNames=(leaf,), SubObjects=())])


class SketchAtStation(_FoamCADCommand):
    """SM-43: a sketch on the plane at a typed offset along an axis, in one action.

    The station is an origin axis, a datum line or a picked straight edge; the
    plane is normal to it. While the offset is typed or dragged a view-only
    clip plane sits on the station so the body's section there is visible;
    Done makes the sketch (``CAD.SKETCH.CREATE`` with ``station=``) and opens
    it for drawing, Cancel or Esc leaves the document unchanged.
    """

    operation_id = "CAD.SKETCH.CREATE"
    menu_text = "Sketch at Station"
    tool_tip = ("Sketch on the plane at an offset along X, Y, Z, a datum line or a "
                "selected straight edge; the section at the station shows while you type")
    icon_key = "clip"

    def Activated(self):  # pragma: no cover - GUI
        from types import SimpleNamespace  # noqa: PLC0415

        from . import sketch_station  # noqa: PLC0415
        from .options_host import OptionField, show_options  # noqa: PLC0415

        document = FoamApp.ActiveDocument
        view = FoamGui.ActiveDocument.ActiveView
        pick = sketch_station.selection_pick(FoamGui.Selection.getSelectionEx())
        choices = sketch_station.station_choices(sketch_station.document_lines(document), pick)
        fields = (
            OptionField("axis", "Station axis", "choice", choices[0], choices,
                        help="The sketch plane is normal to this axis", remember=False),
            OptionField("offset", "Offset", default=0.0,
                        help="Distance along the axis from its origin (a line's start)"),
        )

        def station(values):
            from foamcad.cad.units import to_mm  # noqa: PLC0415

            offset = values["offset"]
            return {"axis": values["axis"], "offset": offset}, to_mm(offset)

        def preview(values):
            try:
                _station, offset = station(values)
                sketch_station.show_clip(document, view,
                                         sketch_station.station_placement(document, values["axis"], offset))
            except (ValueError, AttributeError) as exc:
                return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False,
                                       message=str(exc), artifacts=())
            return SimpleNamespace(status="COMMITTED", succeeded=True, needs_review=False, artifacts=(),
                                   message=tr("Section at %s %+.4g mm; nothing is created until Done.")
                                           % (values["axis"], offset))

        def apply(values):
            sketch_station.clear_clip(document.Name, view)
            return invoke_then(self.operation_id, _begin_created_sketch, station=station(values)[0])

        dock = show_options(
            "SketchAtStation", self.menu_text, fields, apply, preview=preview,
            instructions=(tr("The view cuts at the station as you type the offset. Done "
                          "creates the sketch there and opens it; a datum line or edge "
                          "station stays attached and follows the line.")),
            prompt=tr("Type the offset along the line; the view cuts there."),
        )
        if dock is None:
            return
        from PySide import QtCore  # noqa: PLC0415
        from .options_host import _event_filter  # noqa: PLC0415

        def remove_clip(watched, event):
            if event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide):
                sketch_station.clear_clip(document.Name, view)
            return False

        dock._foamcad_station_clip = _event_filter(remove_clip, dock)  # BUG-215
        dock.installEventFilter(dock._foamcad_station_clip)


#: BUG-2459: an underlay's geometric settings in words (the Lock refusal names them); the keys stay keys.
_UNDERLAY_WORDS = {"plane": "plane", "offset": "offset", "width": "width", "height": "height",
                   "scale": "scale"}


def underlay_panel(command, document, path=None, target=None):  # pragma: no cover - GUI
    """SM-42: the options panel for placing (`path`) or editing (`target`) an underlay.

    An outline shows where the picture will sit while values change; nothing
    in the document changes until Done. Only the values the user changed are
    sent, so typing a width alone keeps the picture's aspect. When editing,
    two clicks on the picture plus the real distance between them scale it
    about the first click.
    """
    from types import SimpleNamespace  # noqa: PLC0415

    from foamcad.cad import reference_image as ri  # noqa: PLC0415
    from foamcad.cad.units import to_mm  # noqa: PLC0415

    from . import underlay  # noqa: PLC0415
    from .options_host import OptionField, _event_filter, show_options  # noqa: PLC0415

    view = FoamGui.ActiveDocument.ActiveView
    obj = document.getObject(target) if target else None
    pixels = None
    if obj is not None:
        plane = obj.UnderlayPlane if getattr(obj, "UnderlayPlane", "") in ri.PLANES else "XY"
        start = {"plane": plane, "offset": obj.Placement.Base[ri.PLANES[plane][2]],
                 "width": obj.XSize.getValueAs("mm").Value, "height": obj.YSize.getValueAs("mm").Value,
                 "opacity": int(round(100 * getattr(obj, "UnderlayOpacity", ri.DEFAULT_OPACITY))),
                 "lock": bool(getattr(obj, "UnderlayLocked", False))}
    else:
        with open(path, "rb") as handle:
            pixels = ri.image_size(handle.read(65536))
        width, height = ri.fit_size(pixels) if pixels else (100.0, 100.0)
        start = {"plane": "XY", "offset": 0.0, "width": width, "height": height,  # i18n-ok: plane code
                 "opacity": int(round(100 * ri.DEFAULT_OPACITY)), "lock": False}
    fields = [
        OptionField("plane", "Plane", "choice", start["plane"], tuple(ri.PLANES),
                    help="XY: picture across X and Y; XZ: across X and Z; YZ: across Y and Z", remember=False),
        # BUG-3168: the offset places the plane, so like the plane it is not carried to the next picture (an XY
        # picture after an XZ one at offset 30 stood 30 mm up Z, off where the user clicked).
        OptionField("offset", "Offset", default=start["offset"],
                    help="Distance of the plane from the origin along its free axis (Z, Y or X)", remember=False),
        OptionField("width", "Width", default=start["width"], minimum=1e-6,
                    help="Picture width; change one side alone to keep the picture's aspect"),
        OptionField("height", "Height", default=start["height"], minimum=1e-6),
        OptionField("opacity", "Opacity (%)", "int", start["opacity"], minimum=0, maximum=100),
        OptionField("lock", "Lock", "bool", start["lock"],
                    help="A locked underlay cannot be moved or scaled and does not take picks"),
    ]
    if obj is not None:
        fields.append(OptionField("distance", "Real distance", default=0.0, minimum=0.0,
                                  help="Click two points on the picture, then type their real distance"))
    else:  # BUG-3324: the new underlay's name (CAD.REFERENCE.IMAGE `name`)
        fields.append(OptionField("name", "Name", "text", "", remember=False,
                                  help="Name of the new underlay; blank keeps the default (Underlay)"))
    picks = []

    def params(values):
        changed = {}
        if obj is None and str(values.get("name", "") or "").strip():
            changed["name"] = str(values["name"]).strip()
        for key in ("plane", "lock"):
            if values[key] != start[key]:
                changed[key] = values[key]
        if values["opacity"] != start["opacity"]:
            changed["opacity"] = values["opacity"] / 100.0
        for key in ("offset", "width", "height"):
            if abs(to_mm(values[key]) - start[key]) > 1e-9:
                changed[key] = values[key]
        if obj is None and pixels is None:
            # The op cannot read this picture's size, so it takes both sides.
            changed["width"], changed["height"] = values["width"], values["height"]
        if obj is not None and len(picks) == 2 and to_mm(values["distance"]) > 0:
            mm = lambda p: [Quantity(c, "mm") for c in p]  # noqa: E731
            changed["scale"] = {"points": [mm(picks[0]), mm(picks[1])], "distance": values["distance"]}
        return changed

    def outcome(values):
        """(params, placement, width, height): what the op will make, for the outline."""
        changed = params(values)
        moves = [key for key in ri._GEOMETRIC if key in changed]
        if start["lock"] and moves and changed.get("lock") is not False:
            raise ValueError(tr("Locked: untick Lock to change %s") % ", ".join(
                tr(_UNDERLAY_WORDS.get(key, key)) for key in moves))
        plane = values["plane"]
        same = obj is not None and plane == start["plane"]
        base = FoamApp.Vector(obj.Placement.Base) if same else FoamApp.Vector()
        base[ri.PLANES[plane][2]] = to_mm(values["offset"])
        rotation = obj.Placement.Rotation if same else \
            FoamApp.Rotation(FoamApp.Vector(*ri.PLANES[plane][0]), ri.PLANES[plane][1])
        width, height = to_mm(values["width"]), to_mm(values["height"])
        if ("width" in changed) != ("height" in changed):
            if obj is None:
                width, height = ri.fit_size(pixels, width if "width" in changed else None,
                                            height if "height" in changed else None)
            else:
                aspect = start["width"] / start["height"]
                width, height = (width, width / aspect) if "width" in changed else (height * aspect, height)
        elif not changed.keys() & {"width", "height"}:
            width, height = start["width"], start["height"]
        placement = FoamApp.Placement(base, rotation)
        if "scale" in changed:
            local = [placement.inverse().multVec(FoamApp.Vector(*p)) for p in picks]
            factor, (bx, by) = ri.scale_about((0.0, 0.0), (local[0].x, local[0].y),
                                              (local[1].x, local[1].y), to_mm(values["distance"]))
            width, height = width * factor, height * factor
            placement = FoamApp.Placement(placement.multVec(FoamApp.Vector(bx, by, 0)), rotation)
        return changed, placement, width, height

    def preview(values):
        try:
            _changed, placement, width, height = outcome(values)
        except ValueError as exc:
            underlay.clear_frame(document.Name)
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False,
                                   message=str(exc), artifacts=())
        underlay.show_frame(document, view, underlay.corners(placement, width, height))
        note = ""
        if obj is not None:
            note = tr(" Picked %d of 2 points%s.") % (
                len(picks), tr(" (%.4g mm apart)") % underlay.distance(*picks) if len(picks) == 2 else "")
        return SimpleNamespace(status="COMMITTED", succeeded=True, needs_review=False, artifacts=(),
                               message=tr("%.4g x %.4g mm on %s; nothing changes until Done.%s")
                                       % (width, height, values["plane"], note))

    callback = [None]

    def finish():
        underlay.clear_frame(document.Name)
        if callback[0] is not None:
            view.removeEventCallbackPivy(callback[0][0], callback[0][1])
            callback[0] = None

    def apply(values):
        changed = outcome(values)[0]
        finish()
        if obj is None:
            return invoke(command.operation_id, file=path, **changed)
        return invoke(command.operation_id, target=obj.Name, **changed)

    if obj is None:
        title, text = "Image Underlay", ("The outline shows where the picture goes. Done places "
                                         "it; it is a drawing reference and is never exported.")
        prompt = tr("Set where the picture goes and its size.")
    else:
        title, text = "Edit Underlay", ("Click two points on the picture, type the real distance "
                                        "between them, and Done scales it about the first point.")
        prompt = tr("Click two points on the picture, then type their real distance.")
    dock = show_options(command.__class__.__name__, title, tuple(fields), apply, preview=preview,
                        instructions=text,
                        prompt=prompt)
    if dock is None:
        return None
    if obj is not None:
        from pivy import coin  # noqa: PLC0415

        def on_click(node):
            # A scale pick is not a selection: the click is consumed so it
            # never re-targets the panel or selects the model.
            event = node.getEvent()
            if event.getButton() != coin.SoMouseButtonEvent.BUTTON1:
                return
            node.setHandled()
            if event.getState() != coin.SoButtonEvent.DOWN:
                return
            point = underlay.view_point(view, tuple(event.getPosition().getValue()), obj.Placement)
            if point is None:
                return
            if len(picks) == 2:
                picks.clear()
            picks.append(point)
            # BUG-2589: an SoEventCallback runs inside Coin's event traversal; the preview adds and removes
            # scene nodes, so it runs on the next event-loop turn.
            from PySide6 import QtCore  # noqa: PLC0415

            QtCore.QTimer.singleShot(0, dock._foamcad_preview)

        kind = coin.SoMouseButtonEvent.getClassTypeId()
        callback[0] = (kind, view.addEventCallbackPivy(kind, on_click))
        dock._foamcad_underlay_picks = picks
    from PySide import QtCore  # noqa: PLC0415

    def on_close(watched, event):
        if event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide):
            finish()
        return False

    dock._foamcad_underlay_finish = _event_filter(on_close, dock)  # BUG-215
    dock.installEventFilter(dock._foamcad_underlay_finish)
    dock._foamcad_preview()
    return dock


class ReferenceImage(_FoamCADCommand):
    """SM-42: place a blueprint picture on XY / XZ / YZ to draw over."""

    operation_id = "CAD.REFERENCE.IMAGE"
    menu_text = "Image Underlay"
    tool_tip = ("Place a picture (a blueprint or a photo) on a plane to sketch over; "
                "it is a drawing reference and never exported")
    icon_key = "underlay"

    def Activated(self):  # pragma: no cover - GUI
        from .options_host import file_dialog  # noqa: PLC0415

        path = file_dialog("open", FoamGui.getMainWindow(), tr(self.menu_text),
                           "Images (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.svg);;All files (*)", key="image")
        if not path:
            return
        try:
            import os  # noqa: PLC0415

            from foamcad.cad import reference_image as ri  # noqa: PLC0415

            with open(path, "rb") as handle:
                if ri.picture_kind(handle.read(65536)) is None:
                    # BUG-3319 (W7-X7): refused with the reason, as the op refuses it, before a panel is shown
                    user_error(tr("[FoamCAD] Image Underlay: %s %s\n") % (os.path.basename(path), ri.NOT_A_PICTURE))
                    return
            underlay_panel(self, FoamApp.ActiveDocument, path=path)
        except OSError as exc:  # BUG-186: a missing or unreadable picture is a message, not a traceback
            user_error(tr("[FoamCAD] Image Underlay: no image file at %s (%s)\n") % (path, exc.strerror or exc))


class CameraPanel(_FoamCADCommand):
    """Exact camera entry: eye, target, projection, field of view, px/mm scale, image size."""

    operation_id = "CAD.CAMERA.SET"
    menu_text = "Camera"
    tool_tip = ("Set the 3D view's camera by exact numbers (position, target, field of view, pixels per mm) "
                "and store it on the document for view_capture")
    icon_key = "camerapanel"

    def IsActive(self):
        from .commands_views import active_view  # noqa: PLC0415

        return active_view() is not None  # F-13-3: a drawing page has no camera

    def unavailable_reason(self):
        return "" if self.IsActive() else "open a document with a 3D view first"

    def Activated(self):  # pragma: no cover - GUI
        from .camera_panel import camera_panel  # noqa: PLC0415

        camera_panel(self, FoamApp.ActiveDocument)


def _stored_cameras(then, allow_none=False):
    """`then(names)` with the cameras stored on the active document, read with CAD.CAMERA.GET (2D.2: in a worker);
    `then` is not called, and a message says so, when there is none (unless `allow_none`)."""
    def done(result):
        names = []
        if result is not None and result.succeeded:
            for artifact in result.artifacts:
                if artifact.kind == "cameras":
                    names = list(artifact.payload.get("names", ()))
        if not names and not allow_none:
            user_message(tr("[FoamCAD] No stored camera: use Camera.\n"))  # M7 D-B063-3: fits a 1280 window
            return
        then(names)

    invoke("CAD.CAMERA.GET", then=done)


def _pick_camera(title, names):
    from PySide import QtWidgets  # noqa: PLC0415

    from .options_host import document_left  # noqa: PLC0415

    before = FoamApp.ActiveDocument  # BUG-5047
    name, accepted = QtWidgets.QInputDialog.getItem(FoamGui.getMainWindow(), title, tr("Camera:"), names, 0, False)
    return name if accepted and not document_left(before) else None


class DeleteCamera(_FoamCADCommand):
    """Remove a stored camera from the document."""

    operation_id = "CAD.CAMERA.DELETE"
    menu_text = "Delete Camera..."
    tool_tip = "Remove one of the cameras stored on this document (the 3D view is not changed)"
    icon_key = "delete"

    def Activated(self):  # pragma: no cover - GUI
        def picked(names):
            name = _pick_camera(tr(self.menu_text), names)
            if name:
                invoke(self.operation_id, name=name)

        _stored_cameras(picked)


class RenderCamera(_FoamCADCommand):
    """Write a PNG picture from a stored camera without needing the 3D view."""

    operation_id = "CAD.CAMERA.RENDER"
    menu_text = "Render Camera Image..."
    tool_tip = ("Write a PNG of the visible parts from a stored camera at its image size, with the same "
                "exact scale a view_capture from that camera gets")
    icon_key = "screenshot"

    def Activated(self):  # pragma: no cover - GUI
        from .camera_panel import render_panel  # noqa: PLC0415

        # BUG-2751: a panel with every CAD.CAMERA.RENDER key, not a camera list and a save dialog
        # BUG-4625: saved views are stored cameras too, and with none stored the panel still draws (this view)
        _stored_cameras(lambda names: render_panel(self, FoamApp.ActiveDocument, names), allow_none=True)


class MatchPhotoCamera(_FoamCADCommand):
    """Match a photo's camera: overlay the picture, pair model points with photo pixels, solve."""

    operation_id = "CAD.CAMERA.SOLVE"
    menu_text = "Match Photo Camera"
    tool_tip = ("Lay a photo over the view (opacity slider), pair points on the model with the same points "
                "in the photo, and solve the camera that took it")
    icon_key = "matchphoto"

    def IsActive(self):
        from .commands_views import active_view  # noqa: PLC0415

        return active_view() is not None  # F-13-3: a drawing page has no camera

    def unavailable_reason(self):
        return "" if self.IsActive() else "open a document with a 3D view first"

    def Activated(self):  # pragma: no cover - GUI
        from .camera_panel import match_photo_panel  # noqa: PLC0415
        from .options_host import file_dialog  # noqa: PLC0415

        path = file_dialog("open", FoamGui.getMainWindow(), tr(self.menu_text),
                           "Images (*.png *.jpg *.jpeg *.bmp);;All files (*)", key="image")
        if not path:
            return
        try:
            match_photo_panel(self, FoamApp.ActiveDocument, path)
        except OSError as exc:
            user_error(tr("[FoamCAD] Match Photo Camera: %s\n") % kernel_words(exc))


class EditUnderlay(_FoamCADCommand):
    """SM-42: opacity, lock, plane, size and the two-point scale of an underlay."""

    operation_id = "CAD.REFERENCE.IMAGE"
    menu_text = "Edit Underlay"
    tool_tip = ("Change the selected underlay's opacity, lock, plane or size, or scale it "
                "by two clicked points and their real distance")
    icon_key = "underlayedit"

    def Activated(self):  # pragma: no cover - GUI
        from . import underlay  # noqa: PLC0415

        document = FoamApp.ActiveDocument
        target = underlay.selected_underlay(document, FoamGui.Selection.getSelection())
        if target is None:
            user_error(tr("[FoamCAD] Edit Underlay: select one image underlay (in the tree "
                       "when it is locked)\n"))
            return
        underlay_panel(self, document, target=target)


def profile_and_base(selection):
    """(base, profile) for Pad and Pocket, whatever order they were picked (#30).

    The profile is the first picked sketch or 2D object; without one it is the
    first pick. The base is the first other object, or None.
    """
    def is_profile(obj):
        type_id = str(getattr(obj, "TypeId", ""))
        return type_id.startswith("Sketcher::") or type_id.startswith("Part::Part2DObject")

    selection = list(selection)
    profile = next((obj for obj in selection if is_profile(obj)),
                   selection[0] if selection else None)
    base = next((obj for obj in selection if obj is not profile), None)
    return base, profile


def imprint_source(obj):
    """BUG-4112: the sketch of a sketch's imprint on its solid (`<Solid>_Imprint`, the region selected after Close),
    else `obj`. Pad on that pick was refused as "'Body002_Imprint' is a solid, not a sketch"; picked in the tree
    the sketch pads."""
    source = getattr(obj, "SourceSketch", None)
    shape = getattr(obj, "Shape", None)
    return source if source is not None and getattr(shape, "Solids", None) else obj


def revolve_default_axis(profile):
    """An axis that lies in the profile's plane, so Revolve opens valid.

    A sketch revolves about its own vertical axis. Another planar profile
    takes the X/Y/Z axis most nearly in its plane; "Z" when the plane is unknown.
    """
    if str(getattr(profile, "TypeId", "")).startswith("Sketcher::"):
        # R1-B9: a sketch that draws its own centre line revolves about it.
        try:
            if any(profile.getConstruction(i) and type(g).__name__ == "LineSegment"
                   for i, g in enumerate(profile.Geometry)):
                return "auto"
        except Exception:  # noqa: BLE001 - the sketch's own vertical axis is always a valid default
            pass
        return _uncrossed_axis(profile)
    try:
        normal = profile.Shape.Faces[0].normalAt(0, 0)
        parts = (abs(normal.x), abs(normal.y), abs(normal.z))
    except (AttributeError, IndexError, TypeError):
        return "Z"
    return "XYZ"[parts.index(min(parts))]


def _uncrossed_axis(profile, choices=("V_Axis", "H_Axis", "Y", "X", "Z")):
    """BUG-2839: the first of `choices` whose axis line does not cross the sketch's region (a profile centred on
    its sketch origin is crossed by its own V_Axis, and Revolve opened on a refusal); V_Axis when every one does,
    or when the sketch cannot be read (the run then names the crossing). PLAN-027 B2 (BUG-3826): only an axis the
    profile touches is taken; a profile that touches none opens on Picked edge (`revolve_axis_pick`)."""
    try:
        from foamcad.cad.handlers import revolve_axis_gap, revolve_crossing
        from foamcad.cad.partdesign import container_frame

        shape = profile.Shape.copy()
        shape.transformShape(container_frame(profile).toMatrix())  # in the world, as revolve_axis_line is
        tried = []
        for choice in choices:
            line = revolve_axis_line(profile, {"axis": choice})
            if line is None:
                continue
            if revolve_crossing(shape, line[0], line[1]) is not None:
                tried.append((choice, True, 0.0))
                continue
            gap = revolve_axis_gap(shape, line[0], line[1])
            tried.append((choice, False, 0.0 if gap is None else gap))  # unmeasured: kept as before
        return revolve_axis_pick(tried, max(shape.BoundBox.DiagonalLength, 1.0) * 1e-7)
    except Exception:  # noqa: BLE001 - a sketch that cannot be tested keeps its own vertical axis
        pass
    return "V_Axis"


def revolve_axis_pick(tried, tolerance=1e-6):
    """PLAN-027 B2 (BUG-3826): the Revolve form's opening axis from ``(choice, crosses, distance)`` rows in
    preference order: the first axis the profile touches without crossing it; Picked edge when the profile
    touches none of them (a sketch drawn away from its origin revolved about the far origin axis, a wrong solid,
    with no word); V_Axis when every axis crosses it (the run then names the crossing)."""
    uncrossed = [(choice, distance) for choice, crosses, distance in tried if not crosses]
    touching = next((choice for choice, distance in uncrossed if distance <= tolerance), None)
    if touching is not None:
        return touching
    return PICKED_AXIS if uncrossed else "V_Axis"


def shortest_edge(shape, edges=()):
    """Shortest length among ``edges`` (1-based) of ``shape``, or all its edges.

    Scale-aware defaults read this (#18); None when nothing can be measured.
    BUG-4306: over all edges, a sliver edge (shorter than Check's short-edge limit for the part) is no feature to
    size a default by: the shelled K06_sweep has four 3e-5 mm edges on its miter, and the Shell form kept open on
    it read Thickness 1e-05 (and dropped the committed 3 mm, as a default that changed with the target).
    """
    try:
        pool = [shape.Edges[index - 1] for index in edges] if edges else list(shape.Edges)
        lengths = [n for n in (edge.Length for edge in pool) if n > 1e-12]  # BUG-2578: each length once
    except Exception:  # noqa: BLE001 - a default must never block the tool
        return None
    if not edges:
        from foamcad.prep.diagnose import RELATIVE_SHORT_EDGE, SHORT_EDGE_MM
        diagonal = getattr(getattr(shape, "BoundBox", None), "DiagonalLength", 0.0)
        floor = max(SHORT_EDGE_MM, RELATIVE_SHORT_EDGE * float(diagonal or 0.0))
        lengths = [n for n in lengths if n >= floor] or lengths
    return min(lengths) if lengths else None


def surface_kinds(shape, faces):
    """Surface class names (``Plane``, ``Cylinder`` ...) of 1-based ``faces``."""
    kinds = []
    for index in faces:
        try:
            kinds.append(type(shape.Faces[index - 1].Surface).__name__)
        except Exception:  # noqa: BLE001 - an unreadable face is left to the handler
            continue
    return kinds


def measure_entities(entities):
    """CAD.MEASURE takes one or two picks; say so rather than drop the third."""
    if len(entities) > 2:
        raise ValueError(
            tr("Measure takes one or two picks at a time; %d are selected. "
            "Clear the extra picks, then choose Done.") % len(entities))
    return list(entities)


#: PartDesign end conditions offered by Pad, Pocket and Revolve (ADR-IA-001).
END_CONDITIONS = ("Dimension", "Through All", "Up To First", "Up To Last",
                  "Up To Face", "Symmetric", "Two Sides")


def _picked_refs(prefix, skip=()):
    """Picked sub-elements "Obj.FaceN"/"Obj.EdgeN", read when the tool opens.

    A new pick re-opens the tool on that pick, so a target such as an up-to
    face or an axis edge is picked together with the profile, before the tool
    is started.
    """
    refs = []
    for entry in FoamGui.Selection.getSelectionEx():
        if entry.ObjectName in skip:
            continue
        for name in entry.SubElementNames:
            if name.startswith(prefix) and name[len(prefix):].isdigit():
                refs.append("%s.%s" % (entry.ObjectName, name))
    return refs


def straight_refs(refs):
    """The "Obj.EdgeN" picks that are straight edges: an axis can be read from no other (BUG-3942)."""
    straight = []
    for ref in refs:
        name, _, sub = ref.partition(".")
        try:
            if FoamApp.ActiveDocument.getObject(name).Shape.getElement(sub).Curve.TypeId == "Part::GeomLine":
                straight.append(ref)
        except Exception:  # noqa: BLE001 - an edge that cannot be read is not offered
            continue
    return tuple(straight)


def _end_condition_params(values, size_key, second_key, up_to_face):
    """Options-dock values -> the CAD.PAD/POCKET/REVOLVE end-condition params."""
    values = dict(values)
    end = values.pop("end_condition").lower().replace(" ", "_")
    second = values.pop(second_key)
    payload = {"body": bool(values.pop("body", True)), "end_condition": end}
    if values.pop("reversed", False):
        payload["reversed"] = True
    taper = values.pop("taper", None)
    if taper is not None and abs(float(getattr(taper, "value", taper))) > 1e-12:
        payload["taper"] = taper
    if end in ("dimension", "symmetric", "two_sides"):
        payload[size_key] = values.pop(size_key)
    else:
        values.pop(size_key)
    if end == "two_sides":
        payload[second_key] = second
    if end == "up_to_face" and up_to_face:
        payload["up_to_face"] = up_to_face
    payload.update(values)
    return payload


def _wire_end_condition(dock, size_key, second_key):
    """Show the size for sized end conditions and the second size for Two Sides."""
    if dock is None:
        return
    widget = dock._foamcad_fields["end_condition"][0]

    def update(*_):
        end = widget.currentText()
        dock._foamcad_show_field(size_key, end in ("Dimension", "Symmetric", "Two Sides"))
        dock._foamcad_show_field(second_key, end == "Two Sides")
        if "up_to" in dock._foamcad_fields:  # A2-02: the Up to pick box only for Up To Face
            dock._foamcad_show_field("up_to", end == "Up To Face")

    widget.currentIndexChanged.connect(update)
    update()


#: A2-02: the Revolve axis choice that takes the Axis edge pick box.
def _field_error(name, text):
    """A1-13 / A2-30: a refusal about one field, shown beside it (2B ``options_host.FieldError``)."""
    try:
        from .options_host import FieldError  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat path
        from options_host import FieldError  # type: ignore
    return FieldError(name, text)


PICKED_AXIS = "Picked edge"
AXIS_DIRECTION = "Direction"  # BUG-2480: the Axis direction field's vector
#: BUG-2480: the axis choices an Axis point applies to (an edge or a sketch line already fixes where the axis is)
POINTED_AXES = ("X", "Y", "Z", AXIS_DIRECTION)


def axis_edge_ref(reference):
    """A datum line picked in the view ("DL.Line", its one element) as the edge CAD.REVOLVE reads ("DL.Edge1")."""
    head, dot, last = str(reference).rpartition(".")
    return head + ".Edge1" if dot and last == "Line" else str(reference)


def round_face_axis(face):
    """BUG-3773: (a point on the axis, the axis direction) of a cylindrical or conical face, as tuples; None for any
    other face."""
    surface = getattr(face, "Surface", None)
    if type(surface).__name__ not in ("Cylinder", "Cone"):
        return None
    return tuple(float(c) for c in surface.Center), tuple(float(c) for c in surface.Axis)


def revolve_face_axis(values, face, to_body):
    """BUG-3773: a round face in the Axis edge box revolves about its axis: a Direction through a point on it, in the
    Body coordinates `to_body(point, direction)` returns."""
    line = round_face_axis(face)
    if line is None:
        raise _field_error("axis_ref", tr("Axis: a picked face must be round (a cylinder or cone); its axis is used"))
    point, direction = to_body(*line)
    values.update(axis=AXIS_DIRECTION, axis_ref="", axis_direction=direction, axis_point=point)
    return values


def revolve_axis_choice(values):
    """A2-02: Revolve's `axis` from the Axis choice and the Axis edge pick box; ValueError when the pick is missing.

    Pops `axis_ref`, `axis_direction` and `axis_point` from ``values`` and sets `axis` (and `axis_base`, BUG-2480:
    the Axis point, for X / Y / Z or a Direction, when it is not the origin)."""
    reference = str(values.pop("axis_ref", "") or "").strip()
    direction = values.pop("axis_direction", None)
    point = values.pop("axis_point", None)
    choice = values.get("axis")
    if choice == PICKED_AXIS:
        if not reference:
            raise _field_error("axis_ref", tr("Axis: pick a straight edge in the Axis edge box, or choose an axis"))
        values["axis"] = axis_edge_ref(reference)
    elif choice == AXIS_DIRECTION:
        if direction is None:
            raise _field_error("axis_direction", tr("Axis direction: choose an axis, or pick an edge or a face"))
        values["axis"] = [float(c) for c in direction]
    if choice in POINTED_AXES and point is not None and any(float(c) != 0.0 for c in point):
        values["axis_base"] = [Quantity(float(c), "mm") for c in point]
    return values


def revolve_axis_line(profile, values, base=None):
    """BUG-2480: the revolve axis the form describes, as (point, unit direction) in world mm, or None.

    For the in-canvas axis: X / Y / Z or a Direction through the Axis point, in the frame of the Body the
    feature is built in (`partdesign.body_frame` of `profile` and `base`), a picked straight edge or datum line,
    or the profile sketch's V_Axis / H_Axis / first construction line ("auto")."""
    import FoamApp

    from foamcad.cad.partdesign import body_frame

    V = FoamApp.Vector
    choice = values.get("axis")
    if choice in POINTED_AXES:
        vector = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}.get(choice) or values.get("axis_direction")
        point = values.get("axis_point") or (0.0, 0.0, 0.0)
        if vector is None:
            return None
        direction = V(*(float(c) for c in vector))
        if direction.Length <= 1e-12:
            return None
        frame = body_frame(profile, base)
        return frame.multVec(V(*(float(c) for c in point))), frame.Rotation.multVec(direction).normalize()
    if choice == PICKED_AXIS:
        name, _, sub = axis_edge_ref(values.get("axis_ref") or "").partition(".")
        obj = FoamApp.ActiveDocument.getObject(name) if FoamApp.ActiveDocument and name else None
        try:
            edge = obj.getSubObject(sub) if obj is not None and sub else None
            # the edge is in its container's coordinates (a Body's, a Part's): take it to the world
            from foamcad.cad.partdesign import container_frame  # noqa: PLC0415 - a component (App::Link) has no getGlobalPlacement
            frame = container_frame(obj) if edge is not None else None
        except Exception:  # noqa: BLE001 - a stale pick draws no axis
            edge = None
        if edge is None or type(getattr(edge, "Curve", None)).__name__ not in ("Line", "LineSegment"):
            return None
        if len(edge.Vertexes) < 2:   # BUG-2539: a PartDesign::Line datum is an infinite edge, with no end points
            direction = frame.Rotation.multVec(edge.Curve.Direction)
            return (frame.multVec(edge.Curve.Location), direction.normalize()) if direction.Length > 1e-12 else None
        start, end = frame.multVec(edge.Vertexes[0].Point), frame.multVec(edge.Vertexes[-1].Point)
        return (start, (end - start).normalize()) if (end - start).Length > 1e-12 else None
    placement = profile.getGlobalPlacement() if hasattr(profile, "getGlobalPlacement") else None
    if placement is None or not str(getattr(profile, "TypeId", "")).startswith("Sketcher::"):
        return None
    if choice == "auto":
        lines = [g for i, g in enumerate(profile.Geometry)
                 if profile.getConstruction(i) and type(g).__name__ == "LineSegment"]
        if lines:
            start, end = placement.multVec(lines[0].StartPoint), placement.multVec(lines[0].EndPoint)
            return (start, (end - start).normalize()) if (end - start).Length > 1e-12 else None
        choice = "V_Axis"
    local = {"V_Axis": V(0, 1, 0), "H_Axis": V(1, 0, 0)}.get(choice)
    return (placement.Base, placement.Rotation.multVec(local)) if local is not None else None


def _revolve_axis_overlay(dock, profile, base=None):  # pragma: no cover - GUI
    """BUG-2480: draw the Revolve form's axis in the view (dashed, unpickable, through the Axis point), redrawn by
    the returned callable on every axis edit and removed when the form closes. Returns the redraw callable."""
    from .analysis_overlay import Overlay

    overlay = Overlay()

    def redraw(*_):
        overlay.remove()
        if not dock.isVisible():
            return
        try:
            line = revolve_axis_line(profile, dock._foamcad_values(), base)
        except Exception:  # noqa: BLE001 - a half-typed form draws no axis yet
            line = None
        document = FoamApp.ActiveDocument
        if line is None or document is None:
            return
        point, direction = line
        box = profile.Shape.BoundBox  # in the profile's container's coordinates
        centre = profile.getGlobalPlacement().multiply(profile.Placement.inverse()).multVec(box.Center)
        middle = point + direction * (centre - point).dot(direction)
        half = 0.75 * box.DiagonalLength + 1.0
        overlay.add_segment(document.Name, middle - direction * half, middle + direction * half)

    dock.visibilityChanged.connect(lambda shown: redraw() if shown else overlay.remove())
    dock.destroyed.connect(lambda *_: overlay.remove())
    dock._foamcad_axis_overlay = overlay  # the live check reads it
    return redraw


def revolve_up_to(values, picked=None):
    """A2-02: the Up To Face target from the Up to pick box (pops `up_to`); ValueError when it is not a face."""
    reference = str(values.pop("up_to", "") or picked or "").strip()
    if values.get("end_condition") != "Up To Face":
        return None
    if not reference:
        raise _field_error("up_to", tr("Up To Face: pick the face in the Up to box"))
    if not reference.partition(".")[2].startswith("Face"):
        raise _field_error("up_to", tr("Up To Face: pick a face (got {reference})").format(reference=reference))
    return reference


class Pad(_FoamCADCommand):
    operation_id = "CAD.PAD"
    menu_text = "Pad"
    tool_tip = "Extrude the selected profile into a solid"

    def Activated(self):  # pragma: no cover
        from .solid_options import activate_pad

        activate_pad(self)


def mark_center_of_mass(result):
    """FT-16: a datum point at the centre of mass a Measure result reports (mm)."""
    for artifact in getattr(result, "artifacts", ()):
        com = (artifact.payload or {}).get("center_of_mass_mm") if isinstance(artifact.payload, dict) else None
        if com:
            invoke("CAD.DATUM.CREATE", kind="point", name="CenterOfMass",
                   position=[Quantity(float(c), "mm") for c in com])
            return True
    user_warning(tr("[FoamCAD] Measure: the result carries no centre of mass to mark\n"))
    return False


def wire_whole_body(dock, whole_body, readings):
    """BUG-4250: the Measure form's "Measure the whole body" switch sets ``whole_body[0]`` and reads the current
    picks again at once (``readings``: the live reading panels), so a face picked in the view shows its body's
    volume without a tree pick."""
    if dock is None:
        return
    control = dock._foamcad_fields["whole_body"][0]

    def update(*_):
        whole_body[0] = bool(control.isChecked())
        for reading in readings:
            refresh = getattr(reading, "_foamcad_refresh", None)
            if refresh is not None:
                refresh()

    control.toggled.connect(update)
    update()


class Measure(_FoamCADCommand):
    operation_id = "CAD.MEASURE"
    menu_text = "Measure"
    tool_tip = (
        "Report volume, area, bounding box, mass properties and cross-section of a body; "
        "distance (closest and farthest points, X/Y/Z deltas, projected) between two picks"
    )

    PLANES = ("None", "XY", "XZ", "YZ")

    def Activated(self):  # pragma: no cover
        from .options_host import OptionField, show_options

        _end_replaced_tool(self)  # BUG-4249: Measure ends an armed tool (Fill) as every other tool command does
        from .measure_live import panel as live_reading
        from foamcad.cad import materials

        # PLAN-021 A4-04: no quantity tick boxes; the reading above the fields shows every value of the
        # selection at once and draws it in the view. These fields only shape Done's full report.
        whole_body, readings = [False], []  # BUG-4250: the switch below, read by the live reading and by Done
        fields = (
            OptionField("whole_body", "Measure the whole body", "bool", False, remember=False,
                        help="Read a picked face, edge or vertex as the whole body it is on: its volume, area "
                             "and mass, without picking the body in the tree"),
            OptionField("project_on", "Project distance on", "choice", "None", self.PLANES,
                        group="Two picks",
                        help="Also report the closest-point distance projected onto this plane", remember=False),
            OptionField("mass", "Mass override", "text", "", group="Body",
                        help="A weighed mass, e.g. 2.5 kg or 500 g: the density follows from it, so the "
                             "inertia matches the real part. Blank uses the material density"),
            # PLAN-024 W3-H (BUG-2785): the density behind the mass properties, as MCP's density / material.
            OptionField("material", "Material", "choice", "None", ("None", *materials.names()), group="Body",
                        help="A library material whose density gives the mass properties. "
                             "None uses the body's own material", remember=False),
            OptionField("density", "Density", "text", "", group="Body",
                        help="e.g. 7850 (kg/m3) or 7.85 g/cm3; wins over Material. A Mass override wins over both"),
            OptionField("section_plane", "Section plane", "choice", "None", self.PLANES, group="Body",
                        help="Area, centroid and second moments of the cross-section this plane cuts", remember=False),
            OptionField("section_offset", "Section offset", "length", 0.0, minimum=-1.0e6, group="Body",
                        help="Shift the section plane along its normal"),
            OptionField("show_com", "Mark centre of mass", "bool", False, group="Body",
                        help="Drop a datum point at the centre of mass of the measured body"),
        )

        def run(values):
            # Read the selection at Apply, so the dock stays open while the
            # user picks one or two faces/edges/vertices (TI-E-007).
            quantities = ["distance", "angle", "radius", "area"]
            # BUG-2787: a whole body counts as a pick, so two bodies are both measured (MCP entities=[A, B]);
            # one whole body alone is [] and gets its body report below.
            from .measure_live import done_refs

            entities = done_refs(FoamGui.Selection.getSelectionEx(), whole_body=bool(values.get("whole_body")))

            def show(result):
                show_result_in_inspect("Measure", result, "Full report")

            if len(entities) > 2:
                # A4-04: three or more picks read as totals in the panel; the full report is per pair.
                # BUG-5165: a run that returns None reads "no active document" in the panel
                raise ValueError(tr("the totals of %d picks are in the panel; the full report takes one or two "
                                    "picks") % len(entities))
            if entities:
                extra = {"project_on": values["project_on"]} if values.get("project_on", "None") != "None" else {}
                return invoke_then(self.operation_id, show, entities=measure_entities(entities),
                                   quantities=quantities, **extra)
            else:
                selection = FoamGui.Selection.getSelection()
                if not selection:
                    raise ValueError(tr("pick a face, an edge or a body first"))
                extra = {}
                if str(values.get("mass", "")).strip():
                    extra["mass"] = str(values["mass"]).strip()
                if str(values.get("density", "")).strip():
                    extra["density"] = str(values["density"]).strip()
                if values.get("material", "None") not in ("", "None"):
                    extra["material"] = values["material"]
                if values.get("section_plane", "None") != "None":
                    extra["section_plane"] = values["section_plane"]
                    extra["section_offset"] = values["section_offset"]
                show_com = bool(values.get("show_com"))

                def show_target(result):
                    if show_com:
                        mark_center_of_mass(result)
                    show(result)

                return invoke_then(self.operation_id, show_target, target=selection[0].Name,
                                   quantities=quantities, **extra)

        dock = show_options(
            "Measure", "Measure", fields, run,
            instructions=tr("Pick faces, edges, vertices or bodies (Ctrl+click to add; Alt+click steps to the face "
            "behind, front to back, so a wall needs no hiding): the values show at once above and in the view. "
            "Done writes the full report to Inspect."),
            follows_selection=True,
            header=lambda body: readings.append(live_reading(body, whole_body)) or readings[-1],
            prompt=tr("Pick one or two items to measure. Ctrl+click adds."),
        )
        wire_whole_body(dock, whole_body, readings)


class _Boolean(_FoamCADCommand):
    # Only a cut depends on operand order; fuse and intersect are symmetric.
    swappable = False
    merge_type = "fuse"

    def Activated(self):  # pragma: no cover
        selection = FoamGui.Selection.getSelection()
        if len(selection) != 2:
            user_error(
                tr("[FoamCAD] {menu_text} needs exactly two selected objects\n").format(menu_text=tr(self.menu_text))
            )
            return
        from .options_host import OptionField, show_options

        first, second = selection[0].Name, selection[1].Name
        # Same default Part::Boolean itself takes, so the dock changes nothing
        # unless the user does.
        refine = FoamApp.ParamGet(
            "User parameter:BaseApp/Preferences/Mod/Part/Boolean"
        ).GetBool("RefineModel", True)
        fields = [OptionField("refine", "Refine result", "bool", refine,
                              help="Merge coplanar faces left by the boolean"),
                  # ISSUE-40: 0 is the stock boolean; a gap closes attached slivers.
                  OptionField("merge_gap", "Merge gap", "length", 0.0, minimum=0.0,
                              help="Treat faces closer than this as touching, so no thin "
                                   "sliver stays attached to the result (0 = off)")]
        if self.swappable:
            fields.append(OptionField("swap", "Swap operands", "bool", False,
                                      help=tr("Cut %s from %s instead") % (first, second)))
        # IA-A-04: merging Bodies is a PartDesign Boolean inside the first
        # Body; the default follows whether an operand already is one.
        in_body = any(obj.TypeId == "PartDesign::Body" or (
            obj.getParentGeoFeatureGroup() is not None
            and obj.getParentGeoFeatureGroup().TypeId == "PartDesign::Body")
            for obj in selection)
        fields.append(OptionField("body_merge", "Merge as PartDesign Body", "bool", in_body,
                                  help="Combine into the first Body with a PartDesign Boolean; "
                                       "the other Body stays editable and hidden"))

        def params(values):
            values = dict(values)
            base, tool = ((second, first) if values.get("swap") else (first, second))
            if values.get("body_merge"):
                return {"base": base, "tools": [tool], "type": self.merge_type}
            gap = values.get("merge_gap")
            extra = {"merge_gap": gap} if float(getattr(gap, "value", gap) or 0.0) > 0.0 else {}
            return {"base": base, "tool": tool, "refine": bool(values["refine"]), **extra}

        def commit(values):
            if values.get("body_merge"):
                return invoke("CAD.BODY.MERGE", **params(values))
            return invoke(self.operation_id, **params(values))

        def show_preview(values):
            if values.get("body_merge"):
                return preview("CAD.BODY.MERGE", **params(values))
            return preview(self.operation_id, **params(values))

        show_options(
            self.menu_text, self.menu_text, tuple(fields),
            commit,
            preview=show_preview,
            instructions=tr("%s %s and %s. The operands are kept, hidden, under "
            "the result.") % (tr(self.menu_text), first, second),
            prompt=tr("%s %s and %s.") % (tr(self.menu_text), first, second),
        )


class Fuse(_Boolean):
    operation_id = "CAD.BOOLEAN.FUSE"
    menu_text = "Fuse"
    tool_tip = "Union the two selected solids"


class Cut(_Boolean):
    operation_id = "CAD.BOOLEAN.CUT"
    menu_text = "Cut"
    tool_tip = "Subtract the second selected solid from the first"
    merge_type = "cut"
    swappable = True


class Common(_Boolean):
    operation_id = "CAD.BOOLEAN.COMMON"
    menu_text = "Intersect"
    tool_tip = "Keep only the overlap of the two selected solids"
    merge_type = "common"




def _arm_tool(command) -> bool:
    """Arm *command* as a persistent tool instead of refusing (R5 P2).

    This is the whole of act-then-select on the command side. A direct command
    used to read the selection, find it empty, print an error and vanish -- so
    the ribbon click had to come after the pick, every time. Now an empty
    selection arms the tool when the command has an arming contract, and the
    user picks *through* it.

    Returns True when the tool armed and the caller should return quietly.
    PLAN-021 2C.2: every command arms *its own* mode (`toolmode.resolve_mode`):
    its `TOOL_MODES` row or registration, else a prompt built from its title,
    its `selection_hint`, `required_selection` and pick kinds (`pick_kinds`, or
    faces for a `_FaceCommand`). False only when the command cannot be named
    and its operation has no mode; it then prints its own error as before.
    """
    try:
        from .toolmode import arm_if_empty, pick_minimum  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        try:
            from toolmode import arm_if_empty, pick_minimum  # type: ignore[no-redef]  # noqa: PLC0415
        except ImportError:
            return False
    try:
        return bool(
            arm_if_empty(
                getattr(command, "operation_id", ""),
                getattr(command, "menu_text", ""),
                command=getattr(command, "_foamcad_command", ""),
                accepts=getattr(command, "pick_kinds", None)
                or (("Face",) if isinstance(command, _FaceCommand) else None),
                minimum=pick_minimum(getattr(command, "min_picks", 0),
                                     getattr(command, "required_selection", 1)),
                hint=getattr(command, "selection_hint", "") or "",
            )
        )
    except Exception:  # noqa: BLE001 - a broken mode must not cost the command
        return False


def _short_of_picks(count, min_picks) -> bool:
    try:
        from .toolmode import short_of_picks  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from toolmode import short_of_picks  # type: ignore[no-redef]  # noqa: PLC0415
    return short_of_picks(count, min_picks)


def _end_replaced_tool(command):  # pragma: no cover - GUI
    try:
        from .toolmode import end_replaced_tool  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from toolmode import end_replaced_tool  # type: ignore[no-redef]  # noqa: PLC0415
    end_replaced_tool(getattr(command, "_foamcad_command", ""))


def without_geometry(objects):
    """PLAN-038 F-13-4: the first of `objects` that no modelling tool can act on (a spreadsheet, a group), or None."""
    return next((obj for obj in objects if hasattr(obj, "isDerivedFrom")
                 and not hasattr(obj, "Shape") and not hasattr(obj, "Placement")), None)


def refuse_without_geometry(title, objects) -> bool:
    """Say what to pick instead when `objects` holds one without geometry; True when the tool must stop."""
    odd = without_geometry(objects)
    if odd is not None:
        user_error(tr("[FoamCAD] %s: %s has no geometry; select a body, sketch, face or edge\n")
                   % (tr(title), odd.Label))
    return odd is not None


class _SelectionCommand(_FoamCADCommand):
    """A command driven by the current selection.

    Selection handling is the one thing that legitimately belongs to the GUI:
    it is interaction, not business logic. What the selection *means* is still
    decided by the handler behind the Facade (3.5).
    """

    #: Objects the command needs. None means "one or more".
    required_selection = 1
    #: Picks the tool waits for before it runs (Rib, Wrap: 2): fewer arms it and prompts for the rest.
    #: 0 keeps the old rule, where only an empty selection arms.
    min_picks = 0
    #: What to pick, in order, when the count is wrong ("the solid, then the
    #: sketch profile"); None keeps the plain count message.
    selection_hint = None

    def _selected(self):
        _end_replaced_tool(self)  # BUG-3514: another tool's command ends the armed tool, even when it refuses
        selection = FoamGui.Selection.getSelection()
        if _short_of_picks(len(selection), self.min_picks) and _arm_tool(self):
            # P2: nothing picked and this tool is modal, so it is now armed and
            # waiting. The refusal below is for the genuinely wrong selection
            # -- one body where two are needed -- which arming cannot fix.
            return None
        if self.required_selection is None:
            if not selection:
                user_error(
                    tr("[FoamCAD] %s: select at least one object\n") % tr(self.menu_text)
                )
                return None
        elif len(selection) != self.required_selection:
            if self.selection_hint:
                user_error(
                    tr("[FoamCAD] %s: select %s (%d selected)\n")
                    % (tr(self.menu_text), tr(self.selection_hint), len(selection))
                )
            else:
                user_error(
                    tr("[FoamCAD] %s: select exactly %d object(s)\n")
                    % (tr(self.menu_text), self.required_selection)
                )
            return None
        if refuse_without_geometry(self.menu_text, selection):
            return None
        return selection


class Revolve(_SelectionCommand):
    operation_id = "CAD.REVOLVE"
    menu_text = "Revolve"
    tool_tip = ("Revolve the selected profile about an axis, adding material or cutting "
                "a groove (select the solid first, then the profile, to groove it)")
    required_selection = None
    OPERATIONS = ("Add (Revolution)", "Cut (Groove)")

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if not selection:
            return
        if len(selection) > 2:
            user_error(tr("[FoamCAD] Revolve: select a profile, or a solid then a profile\n"))
            return
        if len(selection) == 2 and not getattr(getattr(selection[0], "Shape", None), "Solids", None):
            # BUG-3966: two sketches made a groove of the second into the first (or revolved one); refused by name
            picks = _pick_set()
            refuse_unused("Revolve", picks, picks.refs(selection[1].Name),
                          tr("Revolve takes one profile, or a solid then a profile"), "Revolve each sketch in turn")
            return
        from .options_host import NO_REFERENCE_ENDS, OptionField, show_options

        base = selection[0].Name if len(selection) == 2 else None
        profile = selection[-1].Name
        own_body = sketch_body(selection[-1])  # BUG-3774: the Body its sketch is in is named
        edges = _picked_refs("Edge", skip=(profile,))
        faces = _picked_refs("Face", skip=(profile,))
        up_to_face = faces[0] if faces else None
        from foamcad.cad.partdesign import into_body_frame

        def body_pick(point, direction, _values=None, _profile=selection[-1], _base=selection[0] if base else None):
            """BUG-2485: a view pick (world) in the Body's coordinates, which the Axis point and direction are."""
            return into_body_frame(_profile, _base, point, direction)

        fields = (
            OptionField("operation", "Operation", "choice",
                        self.OPERATIONS[1] if base else self.OPERATIONS[0], self.OPERATIONS),
            OptionField("axis", "Axis", "choice",
                        PICKED_AXIS if edges else revolve_default_axis(selection[-1]),
                        (PICKED_AXIS, "auto", "X", "Y", "Z", AXIS_DIRECTION, "V_Axis", "H_Axis"),
                        help="X/Y/Z are the Body's axes and Direction the Axis direction, through the Axis point; "
                             "V_Axis/H_Axis are the sketch's; auto uses the sketch's first construction line, "
                             "else its V_Axis; Picked edge uses the Axis edge box", remember=False),
            # A2-02: the axis edge and the up-to face are picked while Revolve is open.
            OptionField("axis_ref", "Axis edge", "pick", edges[0] if edges else "", kinds=("Edge", "Line", "Face"),
                        limit=1, help="A straight edge or datum line to revolve about, or a round face (its axis)"),
            # BUG-2480: an axis in any direction, through any point
            OptionField("axis_direction", "Axis direction", "direction", "+Z",
                        help="The axis direction, in the Body's coordinates: an axis, or pick an edge (its "
                             "direction) or a face (its normal)",
                        remember=False, pick_frame=body_pick),
            OptionField("axis_point", "Axis point", "pick", (0.0, 0.0, 0.0), kinds=("Point",),
                        help="A point the axis passes through, in mm in the Body's coordinates (typed numbers are "
                             "along the Body's X, Y, Z): type it, or pick a vertex or a point on an edge or a face "
                             "(the picked point is converted)", remember=False, pick_frame=body_pick),
            OptionField("up_to", "Up to", "pick", up_to_face or "", kinds=("Face",), limit=1,
                        help="Up To Face: the face the revolution ends at"),
            OptionField("angle", "Angle", "angle", 360.0, minimum=-3600.0, maximum=3600.0),
            OptionField("end_condition", "End", "choice", "Dimension", END_CONDITIONS, remember=NO_REFERENCE_ENDS),
            OptionField("angle2", "Second angle", "angle", 90.0, minimum=-3600.0, maximum=3600.0,
                        help="Angle on the other side of the profile (Two Sides)"),
            OptionField("reversed", "Reverse direction", "bool", False),
            OptionField("thin", "Thin feature", "bool", False,
                        help="Revolve a wall from the profile instead of filling it", remember=False),
            OptionField("thin_thickness", "Wall thickness", default=2.0, minimum=0.0001, remember=False),
            OptionField("thin_side", "Wall side", "choice", "Inside",
                        ("Inside", "Outside", "Both"),
                        help="Which side of the profile the wall grows (an open profile "
                             "is centred)", remember=False),
            # PLAN-029 P29-175: an axis out of the profile plane is projected onto it (off: refused as before)
            OptionField("project_axis", "Project axis onto profile", "bool", False, group="Advanced",
                        help="Revolve about the axis's projection onto the profile plane, so an axis that is not "
                             "in that plane can be used", remember=False),
            # 3-B (BUG-2764 key ledger): the feature name; blank keeps Revolution / Groove, as over MCP
            OptionField("name", "Name", "text", "", group="Advanced", remember=False),
        )

        def params(values):
            values = _named(values)
            groove = values.pop("operation") == self.OPERATIONS[1]
            project = values.pop("project_axis", False)
            thin = values.pop("thin", False)
            wall = (values.pop("thin_thickness"), values.pop("thin_side", "Inside"))
            reference = str(values.get("axis_ref") or "").strip()
            if values.get("axis") == PICKED_AXIS and reference.rpartition(".")[2].startswith("Face"):
                root, _, sub = reference.partition(".")  # BUG-3773: a round face revolves about its axis
                picked = FoamApp.ActiveDocument.getObject(root)
                # the face is in its container's coordinates (a Body's): to the world, as revolve_axis_line does
                from foamcad.cad.partdesign import container_frame  # noqa: PLC0415 - a component (App::Link) has no getGlobalPlacement
                frame = container_frame(picked)
                revolve_face_axis(values, picked.getSubObject(sub), lambda p, d: body_pick(
                    tuple(frame.multVec(FoamApp.Vector(*p))), tuple(frame.Rotation.multVec(FoamApp.Vector(*d)))))
            revolve_axis_choice(values)
            target = revolve_up_to(values)
            payload = _end_condition_params(values, "angle", "angle2", target)
            payload["profile"] = profile
            payload["body"] = True
            if thin:
                payload["thin"] = True
                payload["thin_thickness"] = wall[0]
                payload["thin_side"] = str(wall[1]).lower()
            if groove:
                payload["groove"] = True
            if project:
                payload["project_axis"] = True
            if base:
                payload["base"] = base
            elif groove:  # BUG-3596: a cut of a sketch alone takes the solid the sketch is drawn on or lies in
                own = own_solid(selection[-1])
                if own is not None:
                    payload["base"] = own.Name
            return payload

        dock = show_options(
            "Revolve", "Revolve", fields,
            lambda values: invoke(self.operation_id, **params(values)),
            preview=lambda values: preview(self.operation_id, **params(values)),
            instructions=merges_note(own_body)
                         + tr("Pick the axis edge and, for Up To Face, the end face in the view; Done commits "
                              "one undo step."),
            prompt=merges_note(own_body) + tr("Pick the axis edge, then set the angle."),
        )
        _wire_end_condition(dock, "angle", "angle2")
        if dock is not None:
            axis_box = dock._foamcad_fields["axis"][0]
            axis_overlay = _revolve_axis_overlay(dock, selection[-1], selection[0] if base else None)

            def show_axis_fields(*_):
                choice = axis_box.currentText()
                dock._foamcad_show_field("axis_ref", choice == PICKED_AXIS)
                dock._foamcad_show_field("axis_direction", choice == AXIS_DIRECTION)
                dock._foamcad_show_field("axis_point", choice in POINTED_AXES)  # BUG-2480
                axis_overlay()

            axis_box.currentIndexChanged.connect(show_axis_fields)
            show_axis_fields()
            dock._foamcad_fields["axis_ref"][0].textChanged.connect(
                lambda text: text.strip() and axis_box.setCurrentIndex(axis_box.findText(PICKED_AXIS)))
            dock._foamcad_fields["axis_ref"][0].textChanged.connect(lambda *_: axis_overlay())
            for name in ("axis_direction", "axis_point"):
                dock._foamcad_fields[name][0].valueChanged.connect(axis_overlay)
            thin_box = dock._foamcad_fields["thin"][0]

            def show_wall(*_):
                for name in ("thin_thickness", "thin_side"):
                    dock._foamcad_show_field(name, thin_box.isChecked())

            thin_box.toggled.connect(show_wall)
            show_wall()


class Pocket(_SelectionCommand):
    operation_id = "CAD.POCKET"
    menu_text = "Pocket"
    tool_tip = "Cut an extruded profile out of a solid (select solid, then profile)"
    required_selection = 2
    selection_hint = "the solid, then the sketch profile"

    def _selected(self):
        # BUG-2835: a lone sketch pockets the solid it belongs to (its Body, or the solid it is attached to), as a
        # lone sketch pads; with no such solid the two-pick refusal below still says what is missing
        selection = FoamGui.Selection.getSelection()
        if len(selection) == 1 and str(getattr(selection[0], "TypeId", "")).startswith("Sketcher::"):
            base = own_solid(selection[0])  # BUG-3889: else the Body it lies on
            if base is not None:
                return [base, selection[0]]
        return super()._selected()

    def Activated(self):  # pragma: no cover
        from .solid_options import activate_pocket

        activate_pocket(self)


def pocket_base_for(sketch):
    """BUG-2835: the solid a lone sketch is pocketed into: its PartDesign Body, else the first object it is
    attached to that has a solid; None when it has neither."""
    try:
        group = sketch.getParentGeoFeatureGroup()
    except Exception:  # noqa: BLE001 - a sketch outside any group
        group = None
    if group is not None and str(getattr(group, "TypeId", "")) == "PartDesign::Body":
        return group
    for support in getattr(sketch, "AttachmentSupport", None) or ():
        obj = support[0] if isinstance(support, (tuple, list)) else support
        if getattr(getattr(obj, "Shape", None), "Solids", None):
            return obj
    return None


def touched_body(profile):
    """BUG-3886: the one visible Body a sketch attached to nothing lies on or in, or None (none, or several)."""
    found = []
    for obj in getattr(profile.Document, "Objects", ()):
        if str(getattr(obj, "TypeId", "")) != "PartDesign::Body" or not obj.Visibility or not obj.Shape.Solids:
            continue
        try:
            if obj.Shape.BoundBox.intersect(profile.Shape.BoundBox) and                     obj.Shape.distToShape(profile.Shape)[0] <= 1e-6:
                found.append(obj)
        except Exception:  # noqa: BLE001 - an empty or unreadable sketch touches nothing
            continue
    return found[0] if len(found) == 1 else None


def own_solid(profile):
    """BUG-3596 / 3886 / 3889: the solid a lone profile is drawn on or in (`pocket_base_for`), else for a sketch
    the one visible Body it touches (`touched_body`); None when it has neither."""
    own = pocket_base_for(profile)
    if own is None and str(getattr(profile, "TypeId", "")).startswith("Sketcher::"):
        own = touched_body(profile)
    return own


def sketch_body(profile):
    """BUG-3774: the PartDesign Body a profile is in, which its Revolve merges with; None outside a Body."""
    owner = profile.getParentGeoFeatureGroup()
    return owner if owner is not None and str(getattr(owner, "TypeId", "")) == "PartDesign::Body" else None


def merges_note(body):
    """BUG-3774 / 3886: the form's opening words naming the Body a feature merges with ("" for none)."""
    return tr("Merges with {label}. ").format(label=body.Label) if body is not None else ""


def _picked_face():
    """The first picked face as (object, "FaceN", picked point or None)."""
    for entry in FoamGui.Selection.getSelectionEx():
        points = tuple(getattr(entry, "PickedPoints", ()) or ())
        for index, name in enumerate(entry.SubElementNames):
            if name.startswith("Face"):
                point = points[index] if index < len(points) else None
                return entry.Object, name, point
    return None, None, None


def _up_to_default(base_name):
    """Object.FaceN / Object.VertexN of a second selected object: the face or vertex a hole ends at."""
    for entry in FoamGui.Selection.getSelectionEx():
        if entry.Object.Name == base_name:
            continue
        for name in entry.SubElementNames:
            if name.startswith(("Face", "Vertex")):
                return "%s.%s" % (entry.Object.Name, name)
    return ""


def hole_up_to_missing(end):
    """BUG-3832: the Hole refusal for an Up To Surface / Vertex / Offset end with nothing in Up to, in panel words
    (the operation's own message names its up_to= parameter)."""
    return tr("{end}: pick the face or vertex the hole ends at in the Up to box (Pick, then click it in the view)"
              ).format(end=end)


def hole_points(text):
    """FT-6: the Hole panel's "More hole centres" text, "x,y,z; x,y,z" in mm, as CAD.HOLE `positions`."""
    from foamcad.cad.number_text import read_list
    points = []
    for item in str(text).split(";"):
        if not item.strip():
            continue
        try:
            x, y, z = read_list(item, 3)
        except ValueError:
            raise ValueError(tr("More hole centres: write each as x,y,z in mm, e.g. 10,5,0; 20,5,0 "
                             "(got %r)") % item.strip()) from None
        points.append((Quantity(x, "mm"), Quantity(y, "mm"), Quantity(z, "mm")))
    return points


def hole_series(text):
    """FT-6: the Hole panel's "Stepped stages" text, "dia:depth; dia", as CAD.HOLE `series`."""
    from foamcad.cad.number_text import list_number
    stages = []
    for item in str(text).split(";"):
        if not item.strip():
            continue
        diameter, _, depth = item.partition(":")
        try:
            stage = {"diameter": Quantity(list_number(diameter), "mm")}
            if depth.strip():
                stage["depth"] = Quantity(list_number(depth), "mm")
        except ValueError:
            raise ValueError(tr("Stepped stages: write each as diameter:depth, e.g. 6:10; 10 (got %r)")
                             % item.strip()) from None
        stages.append(stage)
    return stages


#: A2-04: the Standard size dropdown's first and last rows.
HOLE_BY_DIAMETER = "(use Diameter)"  # i18n-ok: choice value, read back by text
HOLE_OTHER_SIZE = "Other size..."  # i18n-ok: choice value, read back by text
#: Where the hole centre is taken from (A2-04); BUG-4218: measured from two picked edges.
HOLE_CENTRES = ("Picked point", "Face centre", "From edges")
#: BUG-4218: the "From edges" fields, shown only for that centre.
HOLE_EDGE_FIELDS = ("edge1", "edge1_distance", "edge2", "edge2_distance")


def hole_sizes(standard):
    """A2-04: the Standard size dropdown for a thread standard, fed by the kernel's own size tables.

    A standard without a table offers only "(use Diameter)" and "Other size..." (typed)."""
    from foamcad.cad.hole import _ISO_COARSE, _NPT, _PIPE  # noqa: PLC0415 - pure tables

    sizes = {"ISO metric": ["M%g" % d for d in sorted(_ISO_COARSE)],
             "NPT": list(_NPT), "BSP": list(_PIPE)}.get(standard, [])
    return (HOLE_BY_DIAMETER, *sizes, HOLE_OTHER_SIZE)


def hole_size(choice, other=""):
    """The CAD.HOLE `size` of the dropdown (and the typed box behind "Other size..."); "" = use Diameter."""
    if choice == HOLE_OTHER_SIZE:
        return str(other).strip()
    return "" if choice in (HOLE_BY_DIAMETER, "") else str(choice)


def hole_face(ref):
    """("Obj", "FaceN") of the Face pick box; ValueError (shown in the panel) when it is empty or not a face."""
    obj, _, sub = str(ref or "").strip().partition(".")
    if not obj:
        raise ValueError(tr("pick the face to drill"))
    if not sub.startswith("Face"):
        raise ValueError(tr("the hole is drilled into a face: pick a face in the Face box (got %r)") % ref)
    return obj, sub


def hole_edges(values):
    """BUG-4218: CAD.HOLE `from_edges` from the From edge 1 / 2 picks and their distances (mm)."""
    rows = []
    for index in (1, 2):
        ref = values.get("edge%d" % index)
        if isinstance(ref, (list, tuple)):
            ref = ref[0] if ref else ""
        ref = str(ref or "").strip()
        if ".Edge" not in ref:
            raise _field_error("edge%d" % index, tr("From edges: pick a straight edge of the face in From edge %d "
                                                     "(click in the box, then on the edge)") % index)
        rows.append({"edge": ref, "distance": Quantity(float(values.get("edge%d_distance" % index) or 0.0), "mm")})
    return rows


def hole_centres(centre, position, vertex_points=(), text="", edges=None):
    """A2-04: CAD.HOLE `position`/`positions` from the Hole centre box, the picked vertices and the typed list.

    `centre` is one of HOLE_CENTRES; `position` the point box (x, y, z) in mm; `vertex_points` the
    picked vertices' points; `edges` the `from_edges` rows of "From edges" (BUG-4218). Returns {} for the face
    centre alone."""
    if centre == "From edges":
        if list(vertex_points) or str(text or "").strip():
            raise ValueError(tr("More centres do not combine with a centre from edges: make one hole per pair of "
                                "edges, or set Centre to Picked point"))
        return {"from_edges": list(edges or ())}
    here = [tuple(Quantity(float(c), "mm") for c in position)] if centre == "Picked point" else []
    extra = [tuple(Quantity(float(c), "mm") for c in point) for point in vertex_points]
    extra += hole_points(text)
    if not extra:
        return {"position": here[0]} if here else {}
    if not here:
        raise ValueError(tr("more hole centres need the first centre as a picked point: set Centre to "
                         "Picked point and pick it on the face"))
    return {"positions": here + extra}


def hole_pick_on_face(point, face_ref):
    """BUG-4320: a view-picked hole centre put on the exact surface of the Face box's face ("Obj.FaceN"), both in
    the drilled object's Shape frame. The view picks the display mesh, up to its deflection off a curved face
    (0.034 mm on the drone airframe), which the BUG-4216 0.01 mm centre check refused. Only a pick within the
    object's mesh deflection whose foot lies inside the face moves; a typed centre never comes here."""
    from foamcad.cad.hole import pick_deflection, snap_pick  # noqa: PLC0415

    name, _, sub = str(face_ref or "").partition(".")
    doc = FoamApp.ActiveDocument
    obj = doc.getObject(name) if doc is not None and name and sub.startswith("Face") else None
    if obj is None or point is None:
        return point
    try:
        face = obj.Shape.getElement(sub)
    except Exception:  # noqa: BLE001 - a stale face name: the facade names it
        return point
    box = obj.Shape.BoundBox
    deviation = float(getattr(getattr(obj, "ViewObject", None), "Deviation", 0.5) or 0.5)
    here = snap_pick(face, FoamApp.Vector(*point), pick_deflection(box.XLength, box.YLength, box.ZLength, deviation))
    return (float(here.x), float(here.y), float(here.z))


def _vertex_points(refs, frame=None, values=None):  # pragma: no cover - reads the model in a GUI session
    """The points of picked vertices ("Obj.VertexN"), read from the document (no model change). BUG-2487 item 3:
    with `frame` (a ``pick_frame``) each point is taken to the world and into that frame, the hole's."""
    from foamcad.cad.partdesign import container_frame  # noqa: PLC0415

    doc = FoamApp.ActiveDocument
    points = []
    for ref in refs or ():
        name, _, sub = str(ref).partition(".")
        obj = doc.getObject(name) if doc is not None else None
        vertex = obj.getSubObject(sub) if obj is not None and sub else None
        point = getattr(vertex, "Point", None)
        if point is None:
            raise ValueError(tr("More centres: %r is not a vertex") % ref)
        if frame is not None:
            point = container_frame(obj).multVec(point)  # getSubObject leaves out the containers above obj
            point = FoamApp.Vector(*frame((point.x, point.y, point.z), None, values)[0])
        points.append((point.x, point.y, point.z))
    return points


class Hole(_SelectionCommand):
    operation_id = "CAD.HOLE"
    #: A2-04 / A2-12: an empty selection arms the tool for a face pick; the picked point is the centre.
    pick_kinds = ("Face",)
    selection_hint = "the face to drill, at the hole centre"
    menu_text = "Hole"
    tool_tip = (
        "Drill a simple, counterbore, countersink, tapped, slot or pipe-tap hole into the "
        "selected face at the picked point; ends Through All, Blind, Up To Next / Surface / "
        "Vertex or Offset, several centres at once, stepped stages"
    )

    TYPES = ("Simple", "Counterbore", "Countersink", "Tapped", "Slot", "Pipe tap")
    ENDS = ("Through All", "Blind", "Up To Next", "Up To Surface", "Up To Vertex", "Offset")
    _TYPE_FIELDS = {
        "Counterbore": ("cbore_diameter", "cbore_depth"),
        "Countersink": ("csink_diameter", "csink_angle"),
        "Tapped": ("thread",),
        "Slot": ("slot_length", "slot_angle"),
        "Pipe tap": ("pipe_thread",),
    }
    _END_FIELDS = {"Blind": ("depth", "tip_angle"), "Up To Surface": ("up_to",),
                   "Up To Vertex": ("up_to",), "Offset": ("up_to", "end_offset")}

    @classmethod
    def _type_end_fields(cls, kind, end):
        """The fields of a hole type and an end; a slot has a flat bottom, so no tip angle (BUG-3831)."""
        names = cls._TYPE_FIELDS.get(kind, ()) + cls._END_FIELDS.get(end, ())
        return tuple(name for name in names if not (kind == "Slot" and name == "tip_angle"))

    STANDARDS = {"ISO metric": "iso", "ISO metric fine": "iso_fine", "UNC": "unc",
                 "UNF": "unf", "UNEF": "unef", "NPT": "npt", "BSP": "bsp"}
    CUTS = ("By type", "ISO 4762", "ISO 4762 + 7089", "ISO 10642", "ISO 2009", "ISO 7046",
            "ISO 14583", "DIN 7984", "Counterdrill")

    def Activated(self):  # pragma: no cover
        obj, face, picked = _picked_face()
        if obj is None:
            selection = self._selected()
            if not selection:
                return
            obj = selection[0]
        self.open_form(obj, face, picked)

    def open_form(self, obj, face, picked, show=None):  # pragma: no cover
        """The Hole form on *face* ("FaceN" or None) of *obj*. BUG-4818: a re-edit passes ``show(fields, params)``,
        which opens the same form on its stored values and returns the dock."""
        from .options_host import NO_REFERENCE_ENDS, OptionField, picked_point, show_options, target_frame

        # A2-04: the face, the centre and further centres are pick boxes, re-pickable after the tool opens.
        picked = picked_point(picked)

        def drilled(values, _opened=obj.Name):
            """BUG-2487 item 3: CAD.HOLE reads the centre in the frame of the drilled object's Shape."""
            return (str(values.get("face") or "").partition(".")[0] or _opened,)

        hole_frame = target_frame(drilled)
        opened_face = "%s.%s" % (obj.Name, face) if face else ""

        def centre_frame(point, direction, values=None):
            """BUG-4320: a view pick of the centre, in the drilled object's frame and on the Face box's face."""
            point, direction = hole_frame(point, direction, values)
            return hole_pick_on_face(point, (values or {}).get("face") or opened_face), direction

        if picked:  # the view's picked point is in the world
            picked = centre_frame(picked, None, {})[0]

        fields = (
            OptionField("face", "Face", "pick", "%s.%s" % (obj.Name, face) if face else "",
                        kinds=("Face",), limit=1, help="The face the hole is drilled into"),
            # BUG-4199: the type, end and sizes come before the centre rows, so Diameter is in view when
            # the form opens on a short dock (as BUG-3607 did for Sweep)
            OptionField("hole_type", "Type", "choice", "Simple", self.TYPES),
            OptionField("end_condition", "End", "choice", "Through All", self.ENDS, remember=NO_REFERENCE_ENDS),
            OptionField("diameter", "Diameter", default=6.0, minimum=0.0001,
                        help="Hole diameter; for a tapped hole, the tap-drill diameter"),
            OptionField("depth", "Depth", default=10.0, minimum=0.0001,
                        help="Depth of the full diameter; the drill tip goes further"),
            OptionField("tip_angle", "Tip angle", "angle", 118.0, minimum=0.0, maximum=179.0,
                        help="Drill-point angle at the bottom of a blind hole; 0 gives a flat bottom"),
            OptionField("cbore_diameter", "Counterbore dia.", default=11.0, minimum=0.0001),
            OptionField("cbore_depth", "Counterbore depth", default=6.0, minimum=0.0001),
            OptionField("csink_diameter", "Countersink dia.", default=12.0, minimum=0.0001),
            OptionField("csink_angle", "Countersink angle", "angle", 90.0, minimum=1.0, maximum=179.0),
            OptionField("thread", "Thread", "text", "M6x1.0",
                        help="Thread designation recorded on the hole (cosmetic)"),
            OptionField("pipe_thread", "Pipe thread", "text", "G1/4",
                        help="G1/4 (parallel), Rc3/8 or R1/2 (tapered BSP), NPT1/2: the tap drill and, for the "
                             "tapered ones, the 1:16 cone are derived from it"),
            OptionField("slot_length", "Slot length", default=20.0, minimum=0.0001,
                        help="Centre-to-centre length of the slot; Diameter is its width"),
            OptionField("slot_angle", "Slot angle", "angle", 0.0, minimum=-360.0, maximum=360.0,
                        help="Turn of the slot about the drilling axis"),
            OptionField("up_to", "Up to", "pick", _up_to_default(obj.Name), kinds=("Face", "Vertex"),
                        limit=1, help="The face (or vertex) the hole ends at, picked in the view"),
            OptionField("end_offset", "Offset", default=0.0, minimum=-1.0e6,
                        help="Distance past (+) or short of (-) the Up-to face"),
            OptionField("centre", "Centre", "choice", "Picked point" if picked else "Face centre",
                        HOLE_CENTRES, remember=False,
                        help="The picked point (below), the middle of the face, or From edges: distances from two "
                             "edges, kept so the hole follows the edges when the part is resized"),
            OptionField("position", "Hole centre", "pick", picked or (0.0, 0.0, 0.0), kinds=("Point",),
                        help="Click the face where the hole goes, or type the point in mm",
                        pick_frame=centre_frame),
            OptionField("edge1", "From edge 1", "pick", "", kinds=("Edge",), limit=1, remember=False,
                        help="A straight edge of the face the centre is measured from (BUG-4218)"),
            OptionField("edge1_distance", "Distance 1", default=10.0, minimum=0.0,
                        help="Distance of the hole centre from edge 1, in the face"),
            OptionField("edge2", "From edge 2", "pick", "", kinds=("Edge",), limit=1, remember=False,
                        help="A second straight edge, at an angle to edge 1"),
            OptionField("edge2_distance", "Distance 2", default=10.0, minimum=0.0,
                        help="Distance of the hole centre from edge 2, in the face"),
            OptionField("start_offset", "Start offset", default=0.0, minimum=-1.0e6, group="Advanced",
                        help="Start the hole this far into the material (+) or above the face (-); "
                             "depths are measured from the start (P29-172)"),
            OptionField("more_vertices", "More centres", "pick", (), kinds=("Vertex",), group="Pattern of holes",
                        help="Pick sketch points or vertices: each is another centre cut by the same feature"),
            OptionField("more_points", "More centres (typed)", "text", "", group="Pattern of holes",
                        help="Further centres written x,y,z; x,y,z in mm (paste-in fallback)"),
            OptionField("series", "Stepped stages", "text", "", group="Pattern of holes",
                        help="Diameter:depth; diameter:depth; ... for a stepped hole (the last depth is optional)"),
            OptionField("body", "In PartDesign Body", "bool", bool(face),
                        help="Build a PartDesign Hole in a Body (IA-A-14): standard sizes, "
                             "screw cut types, modelled threads. Needs a picked face"),
            OptionField("standard", "Thread standard", "choice", "ISO metric",
                        tuple(self.STANDARDS), group="Standard"),
            OptionField("size", "Standard size", "choice", HOLE_BY_DIAMETER, hole_sizes("ISO metric"),
                        group="Standard", help="Sizes of the chosen standard; a size builds a PartDesign Hole"),
            OptionField("size_other", "Other size", "text", "", group="Standard",
                        help="e.g. M8x1.0 or 1/4-20, for a size the list does not hold"),
            OptionField("cut_type", "Screw cut", "choice", "By type", self.CUTS,
                        group="Standard",
                        help="Size the counterbore or countersink for a screw standard"),
            OptionField("fit", "Clearance fit", "choice", "Medium", ("Medium", "Fine", "Coarse"),
                        group="Standard", help="Clearance of an untapped standard hole"),
            OptionField("modelled_thread", "Model the thread", "bool", False, group="Standard",
                        help="Cut the real helical thread instead of a cosmetic one"),
            OptionField("name", "Name", "text", "", group="Advanced", remember=False,  # BUG-3418
                        help="Name of the new Hole feature; blank keeps the default (Hole)"),
        )

        def params(values):
            values = dict(values)
            kind = values["hole_type"]
            end = values["end_condition"]
            base, face = hole_face(values.get("face"))
            payload = {
                "base": base,
                "face": face,
                "hole_type": kind.lower().replace(" ", "_"),
                "end_condition": end.lower().replace(" ", "_"),
            }
            if kind != "Pipe tap":  # a pipe thread sets its own tap-drill diameter
                payload["diameter"] = values["diameter"]
            from_edges = values.get("centre") == "From edges"
            centres = hole_centres(values.get("centre"), values.get("position") or (0.0, 0.0, 0.0),
                                   _vertex_points(values.get("more_vertices") or (), hole_frame, values),
                                   values.get("more_points", ""), hole_edges(values) if from_edges else None)
            extra = "positions" in centres or from_edges  # BUG-4218: a centre from edges is the Part hole's
            payload.update(centres)
            stages = hole_series(values.get("series", ""))
            if stages:
                payload["series"] = stages
            for name in self._type_end_fields(kind, end):
                if name == "pipe_thread":
                    payload["thread"] = values[name]
                elif name == "up_to":
                    if not str(values[name]).strip():  # BUG-3832: said in panel words, beside the Up to box
                        raise _field_error("up_to", hole_up_to_missing(end))
                    payload[name] = str(values[name]).strip()
                else:
                    payload[name] = values[name]
            size = hole_size(values["size"], values.get("size_other", ""))
            # The default-on "In PartDesign Body" box only applies to what a PartDesign Hole can do:
            # slot / pipe-tap types, extra centres, stepped stages and up-to ends use the Part hole.
            body_can = (kind in ("Simple", "Counterbore", "Countersink", "Tapped")
                        and end in ("Through All", "Blind") and not extra and not stages)
            # BUG-4745: a cut or thread box the type hides, still set from an earlier hole, is not used
            cut_type = values["cut_type"] if kind in ("Counterbore", "Countersink") else "By type"
            modelled = values["modelled_thread"] and kind == "Tapped"
            if kind in ("Slot", "Pipe tap"):  # their staged panel hides the standard-hole group
                size = ""
            elif (values["body"] and body_can) or size or modelled or cut_type != "By type":
                # The PartDesign Hole path (IA-A-14); it needs the picked face.
                payload["body"] = True
                if size:
                    payload["size"] = size
                    payload["standard"] = self.STANDARDS[values["standard"]]
                    if kind != "Tapped" and values["fit"] != "Medium":
                        payload["fit"] = values["fit"]
                if cut_type != "By type":
                    payload["cut_type"] = cut_type
                if modelled:
                    payload["modelled_thread"] = True
            if values.get("start_offset"):  # P29-172: sent only when set, so a default hole's request is unchanged
                payload["start_offset"] = values["start_offset"]
            payload.setdefault("body", False)  # BUG-3023: no body= is a Body now; the Part hole says so
            if str(values.get("name", "") or "").strip():
                payload["name"] = str(values["name"]).strip()
            return payload

        dock = show(fields, params) if show is not None else show_options(
            "Hole", "Hole", fields,
            lambda values: invoke(self.operation_id, **params(values)),
            preview=lambda values: preview(self.operation_id, **params(values)),
            instructions=(
                tr("Pick the face to drill, then click where the hole goes (or type the centre). Pick vertices "
                "or sketch points under More centres for several holes; Centre From edges measures the centre "
                "from two picked edges, so the hole follows them. Done commits one undo step.")
            ),
            prompt=tr("Pick the face to drill, then click where the hole goes."),
        )
        if dock is not None:
            kind_widget = dock._foamcad_fields["hole_type"][0]
            end_widget = dock._foamcad_fields["end_condition"][0]

            def update_hole_fields(*_):
                shown = set(self._type_end_fields(kind_widget.currentText(), end_widget.currentText()))
                for names in list(self._TYPE_FIELDS.values()) + list(self._END_FIELDS.values()):
                    for name in names:
                        dock._foamcad_show_field(name, name in shown)
                # R1-B17: the rest of the wizard follows the type too -- a pipe tap sets its own drill, and
                # the standard-hole group only applies to the types a PartDesign Hole can make.
                kind = kind_widget.currentText()
                standard = kind in ("Simple", "Counterbore", "Countersink", "Tapped")
                staged = {"diameter": kind != "Pipe tap",
                          "body": standard, "size": standard, "standard": standard,
                          "cut_type": kind in ("Counterbore", "Countersink"),
                          "fit": kind != "Tapped" and standard,
                          "modelled_thread": kind == "Tapped"}
                for name, visible in staged.items():
                    dock._foamcad_show_field(name, visible)

            kind_widget.currentIndexChanged.connect(update_hole_fields)
            end_widget.currentIndexChanged.connect(update_hole_fields)
            update_hole_fields()
            centre_widget = dock._foamcad_fields["centre"][0]
            standard_widget = dock._foamcad_fields["standard"][0]
            size_widget = dock._foamcad_fields["size"][0]

            def update_centre(*_):
                dock._foamcad_show_field("position", centre_widget.currentText() == "Picked point")
                for name in HOLE_EDGE_FIELDS:  # BUG-4218
                    dock._foamcad_show_field(name, centre_widget.currentText() == "From edges")

            def update_sizes(*_):
                # A2-04: the size list follows the standard; "Other size..." opens the typed box.
                current = size_widget.currentText()
                sizes = hole_sizes(standard_widget.currentText())
                if [size_widget.itemText(i) for i in range(size_widget.count())] != list(sizes):
                    size_widget.blockSignals(True)
                    size_widget.clear()
                    size_widget.addItems(list(sizes))
                    size_widget.setCurrentIndex(max(0, size_widget.findText(current)))
                    size_widget.blockSignals(False)
                visible = kind_widget.currentText() in ("Simple", "Counterbore", "Countersink", "Tapped")
                dock._foamcad_show_field("size_other", visible and size_widget.currentText() == HOLE_OTHER_SIZE)

            centre_widget.currentIndexChanged.connect(update_centre)
            standard_widget.currentIndexChanged.connect(update_sizes)
            size_widget.currentIndexChanged.connect(update_sizes)
            kind_widget.currentIndexChanged.connect(update_sizes)
            update_centre()
            update_sizes()
        return dock


def shell_face_thickness(text, label="Wall thicknesses"):
    """FT-9: "3:4; 5:1.5" (1-based face : mm) as CAD.SHELL `face_thickness` [{face, thickness}]; blank gives none."""
    import re
    from foamcad.cad.number_text import list_number
    rows = []
    for item in re.split(r";|,(?=\s*\d+\s*:)", str(text)):
        if not item.strip():
            continue
        face, _, thick = item.partition(":")
        try:
            rows.append({"face": int(face), "thickness": Quantity(list_number(thick), "mm")})
        except ValueError:
            raise ValueError(tr("%s: write each as face:thickness, e.g. 3:4; 5:1.5 (face number, wall in mm; got %r)")
                             % (label, item.strip())) from None
    return rows


class Shell(_SelectionCommand):
    operation_id = "CAD.SHELL"
    menu_text = "Shell"
    tool_tip = (
        "Hollow a solid: open the picked faces (or none for a closed skin), inward or outward, "
        "with a different wall on chosen faces"
    )

    def _activate_many(self, groups):  # pragma: no cover - GUI
        from .options_host import OptionField, scaled_default, show_options

        if len(FoamGui.Selection.getSelectionEx()) > len(groups):
            user_error(tr("[FoamCAD] Shell: every selected body needs picked faces; pick the faces to open on "
                          "each body, or shell a closed skin one body at a time\n"))
            return
        least = min(scaled_default(2.0, shortest_edge(o.Shape), 0.5) for o, _faces in groups)
        show_options(
            "Shell", "Shell",
            (OptionField("thickness", "Thickness", default=least, minimum=min(0.0001, least)),
             OptionField("direction", "Wall", "choice", "Inward", ("Inward", "Outward"), remember=False)),
            lambda values: invoke_each(shell_requests(groups, values, self.operation_id)),
            instructions=tr("%s are opened together, one undo step. Preview, per-face walls and a closed skin "
                         "are available for one body.") % _object_count_word(groups, "faces").capitalize(),
            prompt=tr("%s are opened together. Type the wall thickness.") % _object_count_word(groups, "faces").capitalize(),
        )

    def Activated(self):  # pragma: no cover
        if not FoamGui.Selection.getSelectionEx() and _arm_tool(self):
            return  # BUG-3964: nothing picked arms Shell; the face picks then open this form (FORM_OPENING_COMMANDS)
        groups = _selected_faces_by_object()
        if len(groups) > 1:  # BUG-3963: faces on several bodies: every body is shelled, one undo step
            self._activate_many(groups)
            return
        obj, faces = _selected_faces()
        if obj is None or not getattr(getattr(obj, "Shape", None), "Solids", None):
            user_error("[FoamCAD] %s\n" % shell_refusal(obj))
            return
        self.open_form(obj, faces)

    def open_form(self, obj, faces, show=None):  # pragma: no cover
        """The Shell form on *faces* (1-based) of *obj*. BUG-4818: a re-edit passes ``show(fields, params)``, which
        opens the same form on its stored values and returns the dock."""
        from .commands_direct import name_field
        from .options_host import OptionField, scaled_default, show_options

        base = obj.Name
        thickness = scaled_default(2.0, shortest_edge(obj.Shape), 0.5)
        # ISSUE-35: a body picked without faces makes a closed skin (no opening).
        openings = ("Selected faces", "None (closed skin)")
        fields = (
            OptionField("thickness", "Thickness", default=thickness, minimum=min(0.0001, thickness)),
            OptionField("direction", "Wall", "choice", "Inward", ("Inward", "Outward"), remember=False),
            OptionField("openings", "Openings", "choice", openings[0] if faces else openings[1], openings,
                        help="Remove the faces in Faces to open, or keep every face for a closed "
                             "hollow skin", remember=False),
            # A2-03: the faces to open are picked while Shell is open.
            OptionField("open_faces", "Faces to open", "pick", tuple("%s.Face%d" % (base, f) for f in faces),
                        kinds=("Face",), help="The faces of the solid the shell leaves open"),
            OptionField("face_thickness", "Wall by face", "text", "", group="Per-face thickness",
                        help="A different wall on chosen faces, face:thickness; face:thickness (face numbers of "
                             "the solid, mm), e.g. 3:4; 5:1.5. Inward, planar walls; the rest take Thickness"),
            name_field(),  # BUG-3418: CAD.SHELL / DIRECT.SHELL `name`
        )

        def _resolve(values):
            """(op, params): one Shell tool. Opening faces of an inward shell run as DIRECT.SHELL, which falls
            back to a sturdier offset-and-cut on filleted bodies; every other case is CAD.SHELL."""
            values = dict(values)
            values["inward"] = values.pop("direction", "Inward") == "Inward"
            if not str(values.get("name") or "").strip():
                values.pop("name", None)
            closed = values.pop("openings", openings[0]) == openings[1]
            picked = shell_open_faces(values.pop("open_faces", ()), base)
            per_face = shell_face_thickness(values.pop("face_thickness", ""))
            if per_face:
                values["face_thickness"] = per_face
            if not closed and not picked:
                raise _field_error("open_faces", tr("Shell: pick the faces to open, or choose None (closed skin)"))
            opened = [] if closed else picked
            op = "DIRECT.SHELL" if opened and values["inward"] else self.operation_id
            return op, dict(base=base, faces=opened, **values)

        def operation(values):
            return _resolve(values)[0]

        def params(values):
            return _resolve(values)[1]

        if show is not None:
            return show(fields, params)
        return show_options("Shell", "Shell", fields,
                            lambda values: invoke(operation(values), **params(values)),
                            preview=lambda values: preview(operation(values), **params(values)),
                            prompt=tr("Type the wall thickness; the picked faces are opened."))


def shell_requests(groups, values, cad_operation="CAD.SHELL") -> list:
    """PLAN-027 B (BUG-3963): one Shell per ``(object, [faces])`` group with the same wall; an inward shell of
    opened faces is DIRECT.SHELL (the sturdier route, as one body's form picks), outward is CAD.SHELL."""
    inward = values.get("direction", "Inward") == "Inward"
    operation = "DIRECT.SHELL" if inward else cad_operation
    return [(operation, {"base": obj.Name, "faces": list(faces), "thickness": values["thickness"],
                         "inward": inward}) for obj, faces in groups]
def shell_refusal(obj) -> str:
    """Why Shell does not open on *obj* (None: nothing picked). BUG-3713: a surface or a sketch picked was told to
    "select the face(s) to open on the solid", which read as nothing happening; it is named, with the tool that
    gives a surface a wall."""
    if obj is None:
        return tr("Shell: select the face(s) to open on the solid, or the solid itself for a closed hollow skin, "
                  "then run Shell")
    return not_a_solid_text("Shell", obj, tr("Shell hollows solids; to give a surface a wall use Surface > Thicken"))


def not_a_solid_text(tool, obj, why="") -> str:
    """BUG-3713/3931: a tool that works on solids, refused on *obj* (a surface or a sketch) by what it is."""
    shape = getattr(obj, "Shape", None)
    sketch = "Sketch" in str(getattr(obj, "TypeId", "")) or (shape is not None and not getattr(shape, "Faces", ()))
    what = tr("a sketch or wire") if sketch else tr("a surface")
    text = tr("{tool}: {label} is {what}, not a solid").format(
        tool=tr(tool), label=getattr(obj, "Label", "") or getattr(obj, "Name", ""), what=what)
    return "%s. %s" % (text, why) if why else text


def shell_open_faces(refs, base):
    """A2-03: the Faces to open pick box as 1-based face numbers of ``base``; ValueError names a face elsewhere."""
    faces = []
    for ref in refs if isinstance(refs, (list, tuple)) else (refs,) if refs else ():
        name, _, sub = str(ref).partition(".")
        if name != base or not (sub.startswith("Face") and sub[4:].isdigit()):
            raise _field_error("open_faces",
                               tr("Faces to open: {ref} is not a face of {base}").format(ref=ref, base=base))
        if int(sub[4:]) not in faces:
            faces.append(int(sub[4:]))
    return faces


def fillet_stations(text):
    """SM-61: the Fillet panel's Stations text, "at:radius; at:radius", as
    CAD.FILLET.VARIABLE `stations` ({at, radius}); `at` is the fraction of the
    edge's length from its first vertex. Blank gives none."""
    from .fillet_stations import parse_stations

    return parse_stations(text)


def fillet_request(values, base, edges, faces=()):
    """(op, params) for the Fillet panel: a constant radius is CAD.FILLET; a plain
    variable one is CAD.FILLET.VARIABLE, start to end through any stations; radius rows,
    chordal width, full round, rolling ball and tangent propagation off go to
    CAD.FILLET (B2 FT-7)."""
    from .fillet_stations import request

    return request(values, base, edges, faces)


def face_edges(shape, faces):
    """The edge indices (1-based, of *shape*) bounding the faces *faces* (1-based), in face order. BUG-4476: looked
    up in the shape's own edge map (`findSubShape`, the `isSame` match); `shape.Edges` was listed again for every
    edge of the face (307 ms for one four-edged face of the 6508-edge pavilion, Fillet's armed-to-panel turn)."""
    out, every = [], shape.Faces
    for index in faces:
        for _kind, found in shape.findSubShape(every[index - 1].Edges):
            if found and found not in out:
                out.append(found)
    return out


def chamfer_opening(shape, edges, faces):
    """The edges (1-based, of *shape*) a Chamfer opens on for the picked *edges* / *faces*.

    PLAN-027 RP2 (BUG-3710): a face with no edge picked was refused ("it cannot use the picked face"); it now
    chamfers the face's edges, as Fillet does (BUG-3614) and as SpaceClaim and SolidWorks do. A seam (a closed
    face meeting itself) or a degenerate edge is no corner and is left out (the facade refuses a seam).
    """
    edges = list(edges)
    if edges or not faces:
        return edges
    for index in faces:
        face = shape.Faces[index - 1]
        for edge in face.Edges:
            if getattr(edge, "Degenerated", False) or edge.isSeam(face):
                continue
            found = next((i for i, own in enumerate(shape.Edges, 1) if own.isSame(edge)), None)
            if found is not None and found not in edges:
                edges.append(found)
    return edges


def fillet_opening(shape, edges, faces, held=""):
    """(edges, Fillet type) the Fillet form opens with for the picked *edges* / *faces*.

    BUG-3614: one face (or three or more) with no edge opened at Full round, which refuses an ordinary face
    ("face 17 has 4 neighbouring faces"); a face pick now rounds the face's edges at one radius, as in
    SpaceClaim. Full round stays a choice (the picked faces go with it); two faces open at Face fillet.
    """
    edges = list(edges)
    if len(faces) == 2 and not edges:
        return edges, "Face fillet"
    if faces and not edges:
        edges = face_edges(shape, faces)
    return edges, ("Hold line" if held and edges else "Constant")


def chain_note(picked, chain, length_mm) -> str:
    """PLAN-027 B3 (BUG-3738): what a round of the *picked* edges really covers when OCCT blends their whole
    tangent *chain* (1-based edge sets, *length_mm* the chain's total length); "" when the chain is the pick."""
    extra = len(set(chain) - set(picked))
    if extra <= 0:
        return ""
    return tr("The round follows the tangent chain: {count} more edge(s) with the pick, {length} mm in all "
              "(untick Propagate along tangent edges in Advanced to refuse instead).").format(
        count=extra, length="%.2f" % length_mm)


def fillet_chain_note(shape, edges) -> str:  # pragma: no cover - needs OCC shapes
    """`chain_note` for picked *edges* of *shape*; "" when the chain cannot be read."""
    try:
        from foamcad.cad.fillet_suite import tangent_chain  # noqa: PLC0415
        chain = tangent_chain(shape, edges)
        return chain_note(edges, chain, sum(shape.getElement("Edge%d" % i).Length for i in chain))
    except Exception:  # noqa: BLE001 - the note is advisory; the form opens without it
        return ""
#: BUG-3610: a plain click on the next edge applies the open round first (auto-apply), so each root became its
#: own operation; Ctrl+click extends the open Fillet to every picked edge, one operation and one undo step.
FILLET_MORE_EDGES_HINT = ("Ctrl+click more edges (on this body or others) to round them all together, one "
                          "undo step. A plain click on another edge applies this round first.")


class Fillet(_SelectionCommand):
    operation_id = "CAD.FILLET"
    menu_text = "Fillet"
    tool_tip = ("Round the edges of the selected solid: constant, variable (stations table), "
                "chordal width, per-edge radius rows, or a full round between three faces")

    def _selected(self):  # pragma: no cover
        # PLAN-016 4.2.1: edges on several solids are rounded together
        targets, _refused = _solid_edges_by_object(self)
        if targets:
            return [obj for obj, _edges in targets]
        # E4: the solid plus an edge on a second object (the hold line) is a valid pick
        entries = FoamGui.Selection.getSelectionEx()
        if len(entries) == 2 and entries[1].SubElementNames and all(
                sub.startswith('Edge') for sub in entries[1].SubElementNames):
            return [entry.Object for entry in entries]
        return super()._selected()

    def _activate_many(self, targets):  # pragma: no cover
        """Round the picked edges of every body with one radius: one CAD.BATCH, one undo step."""
        from . import fillet_stations as fs
        from .options_host import OptionField, scaled_default, show_options

        lengths = [shortest_edge(obj.Shape, edges) for obj, edges in targets]
        radius = scaled_default(1.0, min((n for n in lengths if n), default=None), 0.25)
        fields = (
            OptionField("radius", "Radius", default=radius, minimum=min(0.0001, radius)),
            OptionField("propagate", "Propagate along tangent edges", "bool", True, group="Advanced",
                        help="Round the edges tangent to the picked ones as well. OCCT always blends "
                             "a tangent chain, so with this off a pick that does not cover the "
                             "whole chain is refused, naming the missing edges"),
            OptionField("method", "Method", "choice", fs.METHODS[0], fs.METHODS, group="Advanced",
                        help="Edge: Part's fillet. Rolling ball: concave edge loops, a constant radius"),
        )

        def requests(values):
            return [fillet_request(dict(values, radius_mode="Constant"), obj.Name, edges)
                    for obj, edges in targets]

        show_options(
            "Fillet", "Fillet", fields,
            lambda values: invoke_each(requests(values)),
            instructions=tr("%s are rounded together with one radius, one undo step. Preview and the "
                         "per-edge tables are available for one body.") % _object_count_word(targets, "edges").capitalize(),
            prompt=tr("%s are rounded together. Type the radius.") % _object_count_word(targets, "edges").capitalize(),
        )

    def Activated(self):  # pragma: no cover
        targets, refused = _solid_edges_by_object(self)
        if refused:
            return
        if targets:
            self._activate_many(targets)
            return
        selection = self._selected()
        if selection:
            from . import fillet_panel
            from . import fillet_stations as fs
            from .options_host import OptionField, scaled_default, show_options

            base = selection[0].Name
            picked = [sub for entry in FoamGui.Selection.getSelectionEx()
                      if entry.Object.Name == base for sub in entry.SubElementNames]
            edges = [int(sub[4:]) for sub in picked if sub.startswith('Edge')]
            faces = [int(sub[4:]) for sub in picked if sub.startswith('Face')]
            # E4: an edge picked on another object is the hold line
            held = next(("%s.%s" % (entry.Object.Name, sub) for entry in FoamGui.Selection.getSelectionEx()
                         if entry.Object.Name != base for sub in entry.SubElementNames
                         if sub.startswith('Edge')), "")
            shape = selection[0].Shape
            if edges or not faces:
                shortest = shortest_edge(shape, edges)
            else:  # BUG-2578: the picked faces' edges, not all 6508 of the pavilion's (146 ms at launch)
                shortest = min((n for n in (shortest_edge(shape.Faces[i - 1]) for i in faces) if n), default=None)
            radius = scaled_default(1.0, shortest, 0.25)
            least = min(0.0001, radius)
            edges, mode = fillet_opening(shape, edges, faces, held)
            fields = (
                OptionField("radius_mode", "Fillet type", "choice", mode,
                            fs.MODES,
                            # BUG-2542: only a mode the form can rebuild alone is remembered; Variable needs its
                            # Stations (text, never remembered) and the others need this opening's picks
                            remember=fs.REMEMBERED_MODES,
                            help="Constant: one radius (a table gives different radii to different edges); "
                                 "Variable: Start to End through the Stations table; Chordal width: the "
                                 "straight width of the blend; Full round: round a face away between its "
                                 "two neighbours (pick the face, then optionally both side faces); Conic: "
                                 "two distances and a rho; Face fillet: between two picked faces that need "
                                 "not share an edge; Hold line: the round touches a curve picked beside it"),
                OptionField("radius", "Radius", default=radius, minimum=least),
                OptionField("radius_start", "Start radius", default=radius, minimum=least,
                            help="Radius at each edge's first vertex"),
                OptionField("radius_end", "End radius", default=2 * radius, minimum=least,
                            help="Radius at each edge's last vertex"),
                OptionField("width", "Chordal width", default=2 * radius, minimum=least,
                            help="Straight distance between the blend's two contact edges; the radius "
                                 "follows from the angle between the faces"),
                OptionField("distance1", "Distance 1", default=radius, minimum=least,
                            help="Setback along the lower-numbered face of each edge"),
                OptionField("distance2", "Distance 2", default=2 * radius, minimum=least,
                            help="Setback along the other face"),
                OptionField("rho", "Rho", "number", 0.0, minimum=0.0, maximum=0.99,
                            help="Conic shape: 0 circular, 0.5 parabola, below elliptic, above hyperbolic"),
                OptionField("setback", "Vertex setback", default=0.0, minimum=0.0,
                            help="Constant radius: where three picked edges meet at a convex corner the "
                                 "round stops this far short of the vertex and the corner ends in a flat "
                                 "facet (0 = the rounds meet at the vertex)"),
                OptionField("hold_line", "Hold line", "pick", held or "", kinds=("Edge", "Body"), limit=1,
                            help="The curve (or one edge of it) on a face beside the edge that the round "
                                 "touches"),
                OptionField("stations", "Stations", "text", "",
                            help="Kept in step with the Stations table, as at:radius separated by ';'"),
                OptionField("radius_rows", "Radius rows", "text", "",
                            help="Kept in step with the Radius rows table, as edges:radius separated by ';'"),
                OptionField("propagate", "Propagate along tangent edges", "bool", True, group="Advanced",
                            help="Round the edges tangent to the picked ones as well. OCCT always blends "
                                 "a tangent chain, so with this off a pick that does not cover the "
                                 "whole chain is refused, naming the missing edges"),
                OptionField("keep_features", "Keep features", "pick", (), kinds=("Face",), group="Advanced",
                            help="Faces of a boss, rib or pad the round must not cut into: the material the "
                                 "round would take from inside those faces is put back"),
                OptionField("method", "Method", "choice", fs.METHODS[0], fs.METHODS, group="Advanced",
                            help="Edge: Part's fillet. Rolling ball: concave edge loops, a constant radius"),
                # 3-B (BUG-2764): blank keeps Fillet, as over MCP
                OptionField("name", "Name", "text", "", group="Advanced", remember=False),
            )
            if not edges and not faces:
                # TI-B-007: a body alone is not a request to round every edge.
                user_error(tr("[FoamCAD] Fillet: select the edge(s) to round on the solid, "
                           "then run Fillet\n"))
                return
            tables = fillet_panel.FilletTables(selection[0].Shape, edges)

            def request(call, values):
                op, params = fillet_request(values, base, edges, faces)
                return call(op, **params)

            dock = show_options(
                "Fillet", "Fillet", fields,
                lambda values: request(invoke, values),
                preview=lambda values: request(preview, values),
                header=tables.header,
                instructions=tr(FILLET_MORE_EDGES_HINT) + ("" if faces else " " + fillet_chain_note(shape, edges)).rstrip(),
                prompt=tr("Type or drag the radius. Ctrl+click adds edges."),
            )
            if dock is not None:
                try:
                    view = FoamGui.activeDocument().activeView()
                except Exception:  # noqa: BLE001
                    view = None
                fillet_panel.attach(dock, tables, view)


class Chamfer(_SelectionCommand):
    operation_id = "CAD.CHAMFER"
    menu_text = "Chamfer"
    tool_tip = (
        "Chamfer the selected edges (equal, two distances, distance and angle, offset face) "
        "or cut the selected vertices (corner chamfer)"
    )

    MODES = {"Equal distance": "equal", "Two distances": "two_distances", "Distance and angle": "distance_angle",
             "Offset face": "offset_face", "Vertex": "vertex"}
    _MODE_FIELDS = {
        "Two distances": ("distance2",),
        "Distance and angle": ("angle", "flip"),
        "Vertex": ("distance2", "distance3"),
    }

    def _fields(self, distance, modes, mode):
        from .options_host import OptionField

        return (
            OptionField("mode", "Method", "choice", mode, modes,
                        help="Equal distance, Two distances, Distance and angle, Offset face (the distance is how far "
                             "the two faces are offset inward) on edges; Vertex cuts the corners at the picked vertices"),
            OptionField("distance", "Distance", default=distance, minimum=min(0.0001, distance)),
            OptionField("distance2", "Distance 2", default=distance, minimum=min(0.0001, distance),
                        help="Second side (Two distances) or second corner edge (Vertex)"),
            OptionField("distance3", "Distance 3", default=distance, minimum=min(0.0001, distance),
                        help="Third corner edge of an unequal corner chamfer"),
            OptionField("angle", "Angle", "angle", 45.0, minimum=0.001, maximum=89.999,
                        help="Angle from the first face for Distance and angle"),
            OptionField("flip", "Flip sides", "bool", False,
                        help="Swap which face takes the distance (Distance and angle)"),
        )

    def _params(self, values, base, edges, vertices=()):
        values = dict(values)
        mode = values.pop("mode")
        payload = {"base": base, "mode": self.MODES[mode], "distance": values["distance"]}
        for name in self._MODE_FIELDS.get(mode, ()):
            payload[name] = values[name]
        if mode == "Vertex":
            payload["vertices"] = list(vertices)
        else:
            payload["edges"] = edges
        if mode == "Distance and angle" and not payload.get("flip"):
            payload.pop("flip", None)
        return payload

    def _follow_mode(self, dock):
        mode_widget = dock._foamcad_fields["mode"][0]

        def update_chamfer_fields(*_):
            shown = set(self._MODE_FIELDS.get(mode_widget.currentText(), ()))
            for names in self._MODE_FIELDS.values():
                for name in names:
                    dock._foamcad_show_field(name, name in shown)

        mode_widget.currentIndexChanged.connect(update_chamfer_fields)
        update_chamfer_fields()

    def _activate_many(self, targets):  # pragma: no cover
        """PLAN-016 4.2.1: edges on several solids are chamfered together, one CAD.BATCH, one undo step."""
        from .options_host import scaled_default, show_options

        lengths = [n for n in (shortest_edge(obj.Shape, found) for obj, found in targets) if n]
        distance = scaled_default(1.0, min(lengths, default=None), 0.25)
        modes = tuple(mode for mode in self.MODES if mode != "Vertex")

        def requests(values):
            return [(self.operation_id, self._params(values, obj.Name, found)) for obj, found in targets]

        dock = show_options(
            "Chamfer", "Chamfer", self._fields(distance, modes, "Equal distance"),
            lambda values: invoke_each(requests(values)),
            instructions=tr("%s are chamfered together with the same settings, one undo step. Preview is "
                         "available for one body.") % _object_count_word(targets, "edges").capitalize(),
            prompt=tr("%s are chamfered together. Type the size.") % _object_count_word(targets, "edges").capitalize(),
        )
        if dock is not None:
            self._follow_mode(dock)

    def Activated(self):  # pragma: no cover
        targets, refused = _solid_edges_by_object(self)
        if refused:
            return
        if targets:
            self._activate_many(targets)
            return
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, scaled_default, show_options

        base = selection[0].Name
        picks = [(entry, sub) for entry in FoamGui.Selection.getSelectionEx()
                 if entry.Object.Name == base for sub in entry.SubElementNames]
        edges = [int(sub[4:]) for _entry, sub in picks if sub.startswith("Edge")]
        vertices = [int(sub[6:]) for _entry, sub in picks if sub.startswith("Vertex")]
        faces = [int(sub[4:]) for _entry, sub in picks if sub.startswith("Face")]
        edges = chamfer_opening(selection[0].Shape, edges, faces)  # PLAN-027 RP2 (BUG-3710): a face, its edges
        if not edges and not vertices:
            # TI-B-007: a body alone is not a request to chamfer every edge. BUG-3710: the same words as the armed
            # tool's Enter, naming what was picked
            from .toolmode import TOOL_MODES, not_ready_reason  # noqa: PLC0415
            user_error("[FoamCAD] %s\n" % not_ready_reason(TOOL_MODES["FoamCAD_Chamfer"],
                                                          [sub for _entry, sub in picks] or [""]))
            return
        distance = scaled_default(1.0, shortest_edge(selection[0].Shape, edges), 0.25)
        modes = tuple(self.MODES) if edges else ("Vertex",)

        from .commands_direct import name_field

        def params(values):
            return _named({**self._params(values, base, edges, vertices), "name": values.get("name")})

        fields = (
            OptionField("mode", "Method", "choice", "Equal distance" if edges else "Vertex", modes,
                        help="Equal distance, Two distances, Distance and angle, Offset face (the distance is how far "
                             "the two faces are offset inward) on edges; Vertex cuts the corners at the picked vertices"),
            OptionField("distance", "Distance", default=distance, minimum=min(0.0001, distance)),
            OptionField("distance2", "Distance 2", default=distance, minimum=min(0.0001, distance),
                        help="Second side (Two distances) or second corner edge (Vertex)"),
            OptionField("distance3", "Distance 3", default=distance, minimum=min(0.0001, distance),
                        help="Third corner edge of an unequal corner chamfer"),
            OptionField("angle", "Angle", "angle", 45.0, minimum=0.001, maximum=89.999,
                        help="Angle from the first face for Distance and angle"),
            OptionField("flip", "Flip sides", "bool", False,
                        help="Swap which face takes the distance (Distance and angle)"),
            name_field(),  # BUG-4789
        )

        dock = show_options(
            "Chamfer", "Chamfer", fields,
            lambda values: invoke(self.operation_id, **params(values)),
            preview=lambda values: preview(self.operation_id, **params(values)),
            prompt=tr("Choose the chamfer type and type its size."),
        )
        if dock is not None:
            self._follow_mode(dock)


#: A2-02: the Mirror plane choice that takes the Plane face pick box.
PICKED_PLANE = "Picked face"


def view_pick_body(obj, picked_in_view):
    """BUG-3624 (ADR-DM-001): the PartDesign Body a face or edge picked in the view stands for. Such a pick
    resolves to the Body feature that shows the face (its Tip), so Mirror copied that feature into the source
    Body (V 24000 -> 48000) instead of making the separate copy of the Body the user picked. A feature picked
    whole (in the tree), or an object outside a Body, is kept as it is."""
    if not picked_in_view:
        return obj
    try:
        group = obj.getParentGeoFeatureGroup()
    except Exception:  # noqa: BLE001 - an object outside any group
        return obj
    return group if group is not None and str(getattr(group, "TypeId", "")) == "PartDesign::Body" else obj


def body_face_ref(ref, feature, body):
    """BUG-3624: "Feature.FaceN" picked on a Body's shown feature as "Body.FaceN" (the Body's shape is its Tip's,
    face for face), so a mirror of the whole Body does not link into the Body from outside it."""
    name, dot, sub = str(ref).partition(".")
    return f"{body}.{sub}" if dot and name == feature and body != feature else ref


def mirror_plane(values):
    """A2-02: Mirror's `plane` from the plane choice and the Plane face box (pops `plane_ref`)."""
    reference = str(values.pop("plane_ref", "") or "").strip()
    if values.get("plane") == PICKED_PLANE:
        if not reference:
            raise _field_error("plane_ref",
                               tr("Mirror plane: pick a planar face in the Plane face box, or choose XY, XZ or YZ"))
        values["plane"] = reference
    return values


class Mirror(_SelectionCommand):
    operation_id = "CAD.MIRROR"
    menu_text = "Mirror"
    tool_tip = "Mirror the selected object (or the picked Body feature) about a plane"

    SCOPES = {"Automatic": "auto", "Whole bodies": "bodies", "Picked feature (Body)": "features"}

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if selection:
            from .options_host import OptionField, show_options

            feature = selection[0].Name
            # BUG-3624: a face picked in the view on a Body mirrors the whole Body (a separate copy); the
            # "Picked feature (Body)" scope still mirrors the feature that shows it
            in_view = any(entry.ObjectName == feature and entry.SubElementNames
                          for entry in FoamGui.Selection.getSelectionEx())
            base = view_pick_body(selection[0], in_view).Name
            # A planar face picked on the solid is offered as the mirror plane;
            # in a Body the result is a PartDesign Mirrored.
            planes = tuple(_picked_refs("Face"))
            fields = (
                OptionField("plane", "Mirror plane", "choice", PICKED_PLANE if planes else "YZ",
                            ("XY", "XZ", "YZ", PICKED_PLANE),
                            help="XY/XZ/YZ, or the planar face in the Plane face box (the mirror follows it)",
                            remember=False),
                # A2-02: the mirror face is picked while Mirror is open.
                OptionField("plane_ref", "Plane face", "pick", planes[0] if planes else "", kinds=("Face",),
                            limit=1, help="A planar face to mirror about"),
                OptionField("scope", "Mirror", "choice", "Automatic", tuple(self.SCOPES),
                            help="Whole bodies mirrors the whole solid (a Body mirrors its whole shape); Picked "
                                 "feature mirrors only the selected feature of a PartDesign Body; Automatic does "
                                 "the second for a Body feature and the first otherwise"),
                OptionField("fuse", "Fuse with original", "bool", False,
                            help="Also fuse the original and its mirror image into one solid (loose solids only)"),
                # BUG-3418: the point the XY/XZ/YZ plane passes through, and the result name.
                OptionField("pivot", "Plane through", "pick", (0.0, 0.0, 0.0), kinds=("Point",), group="Advanced",
                            help="A point on the XY/XZ/YZ mirror plane (loose solids), typed or picked; 0,0,0 is "
                                 "the origin", remember=False),
                OptionField("name", "Name", "text", "", group="Advanced",
                            help="Name of the mirror result; blank keeps the default (Mirror)"),
            )

            def params(values):
                values = mirror_plane(_named(values))
                pivot = values.pop("pivot", None)
                if pivot and values.get("plane") in ("XY", "XZ", "YZ") and any(float(c) for c in pivot):
                    values["pivot"] = [Quantity(float(c), "mm") for c in pivot]
                values["scope"] = self.SCOPES[values["scope"]]
                if values["scope"] == "auto":
                    values.pop("scope")
                if not values.get("fuse"):
                    values.pop("fuse", None)
                if values.get("scope") == "features":
                    return dict(base=feature, **values)
                values["plane"] = body_face_ref(values.get("plane", ""), feature, base)
                return dict(base=base, **values)

            dock = show_options(
                "Mirror", "Mirror", fields,
                lambda values: invoke(self.operation_id, **params(values)),
                preview=lambda values: preview(self.operation_id, **params(values)),
                prompt=tr("Choose the mirror plane, or pick a flat face."),
            )
            if dock is not None:
                plane_box = dock._foamcad_fields["plane"][0]
                plane_box.currentIndexChanged.connect(
                    lambda *_: dock._foamcad_show_field("plane_ref", plane_box.currentText() == PICKED_PLANE))
                dock._foamcad_show_field("plane_ref", plane_box.currentText() == PICKED_PLANE)
                dock._foamcad_fields["plane_ref"][0].textChanged.connect(
                    lambda text: text.strip() and plane_box.setCurrentIndex(plane_box.findText(PICKED_PLANE)))


def _named(values, *keys):
    """Option values without blank name fields: a blank name keeps the default."""
    values = dict(values)
    for key in keys or ("name",):
        if not values.get(key):
            values.pop(key, None)
    return values


def pattern_bases(picks, base, axes=()) -> list:
    """PLAN-027 B (BUG-3949, BUG-3940): the bodies a pattern repeats: *base*, then every other object picked
    whole or by a face. ``picks`` is a `pick_set.PickSet`. Lead ruling Q-A1 (b), BUG-4243: a face Ctrl-picked on
    another body adds that body (it was the Up to reference); Up to comes only from the panel's pick slot. A face
    in *axes* (Circular Pattern's cylinder to turn about, BUG-3936) gives the axis, not a body."""
    return [base] + [name for name in picks.objects if name != base and (
        picks.is_whole(name) or any("%s.%s" % (name, sub) not in axes for sub in picks.subs(name, "Face")))]


def pattern_requests(operation, bases, params) -> list:
    """One pattern per body with the same options; the picked faces belong to the first body only."""
    out = []
    for name in bases:
        one = dict(params, base=name)
        if name != bases[0]:
            one.pop("faces", None)
        out.append((operation, one))
    return out


def show_many_patterns(command, title, fields, base, params, axes=()):  # pragma: no cover - GUI
    """With bodies picked whole or by a face beside *base*, open the pattern form on all of them (one pattern per
    body, one CAD.BATCH, one undo step; preview is for one body, as Offset Face) and return its dock (True when it
    has none); else False."""
    from .options_host import show_options

    bases = pattern_bases(_pick_set(), base, axes)
    if len(bases) == 1:
        return False
    return show_options(
        "Pattern", title, fields,
        lambda values: invoke_each(pattern_requests(command.operation_id, bases, params(values))),
        instructions=tr("%s are patterned together with the same options, one undo step. Preview is available "
                     "for one body.") % ", ".join(bases),
        prompt=tr("%s are patterned together. Set the count and spacing.") % ", ".join(bases),
    ) or True


def _base_face_picks(base):
    """1-based faces picked on the object `base` (a pattern of faces patterns the feature they enclose)."""
    return [int(name[4:]) for entry in FoamGui.Selection.getSelectionEx() if entry.ObjectName == base
            for name in entry.SubElementNames if name.startswith("Face") and name[4:].isdigit()]


def faces_make_feature(base, faces):
    """Whether "Pattern picked faces" starts ticked: some faces of the solid are picked, and they are not just
    one plane. A click on a body lands on one of its faces; one planar face encloses no feature, so that click
    means the body (BUG-2340, build 2 live: Done refused "the picked faces enclose no valid volume"). One curved
    face is a feature only when it encloses one (a hole's wall); a loft's side, or a cylinder's own wall, which
    encloses the whole body, means the body (BUG-3820: the first Enter was refused)."""
    return bool(feature_face_picks(base, faces))


def feature_face_picks(base, faces):
    """The faces "Pattern picked faces" patterns, or [] when the pick means the whole body (`faces_make_feature`).
    BUG-4292: one curved face that is not itself a hole's wall (a blind hole's drill-tip cone, clicked on the
    Pusher_Drone airframe) grows to the feature it belongs to (`_feature_around`), so the pattern copies the hole
    instead of the whole airframe."""
    if not faces:
        return []
    if len(faces) > 1:
        return list(faces)
    from foamcad.cad import pattern_ext

    try:
        shape = FoamApp.ActiveDocument.getObject(base).Shape
        every = shape.Faces
        if type(every[faces[0] - 1].Surface).__name__ == "Plane":
            return []
        try:
            near = _FaceNeighbours(shape, every)  # BUG-4474: one box per face; edges read only where boxes meet
        except AttributeError:  # faces without boxes: the pick itself, as `_face_opens_into_others` answers
            near = None
        picked = list(faces) if near is None or _face_opens_into_others(near, faces[0]) \
            else _feature_around(shape, faces[0], near)
        if not picked:
            return []
        volume = pattern_ext.feature_volume(shape, picked).Volume
        return picked if abs(volume - abs(shape.Volume)) > 1e-6 * volume else []
    except Exception:  # noqa: BLE001 - the pattern's own refusal, or OCC's: no feature
        return []


#: BUG-4292: a feature grown from one face larger than this is not a hole or a boss; the click means the body
_FEATURE_FACES_MAX = 200


class _FaceNeighbours:
    """BUG-4474: the faces that share an edge with a face of a shape, read only where needed. `_feature_around` read
    every face's edges and outer outline again for each face it grew to, and `_face_opens_into_others` every face's
    once: 17-20 s from armed to panel for Linear, Circular and Driven Pattern on the 2172-face pavilion.

    The candidates for an edge are the faces whose bounding boxes hold its end points (a face's box holds its
    boundary's vertices, whatever way it was bounded; one box per face, read once: ~25 ms on the pavilion). Whether
    two faces share an edge is looked up in the larger face's own sub-shape map (`findSubShape`, the `isSame` match)
    with the smaller face's edges, so a face with a thousand edges is never listed for a neighbour with four. Only a
    face with more than one wire has an inner outline, so only such a face's outer outline is ever read."""

    def __init__(self, shape, faces=None):
        import numpy  # noqa: PLC0415 - prefetched at GUI start (statusbar, BUG-2226)

        self.faces = shape.Faces if faces is None else faces
        boxes = [face.BoundBox for face in self.faces]
        self._box = numpy.array([(float(b.XMin), float(b.YMin), float(b.ZMin), float(b.XMax), float(b.YMax),
                                  float(b.ZMax)) for b in boxes], dtype=float).reshape(-1, 6)
        span = self._box[:, 3:].max(axis=0) - self._box[:, :3].min(axis=0) if boxes else numpy.zeros(3)
        self._gap = 1e-6 * float(numpy.linalg.norm(span)) + 1e-6  # rounding; each vertex adds its own tolerance
        self._edges, self._outer, self._count, self._holed = {}, {}, {}, {}

    def _holding(self, edges, near):
        """For each of `edges`, the 1-based numbers of the faces among `near` (0-based) whose boxes hold all of its
        end points (all of `near` for an edge without any); one array pass for the lot."""
        import numpy  # noqa: PLC0415

        rows, owner = [], []
        for at, edge in enumerate(edges):
            for vertex in edge.Vertexes:
                point = vertex.Point
                rows.append((float(point.x), float(point.y), float(point.z), self._gap + float(vertex.Tolerance)))
                owner.append(at)
        hit = numpy.ones((len(edges), len(near)), dtype=bool)
        if rows:
            box, ends = self._box[near], numpy.array(rows, dtype=float)
            low, high, slack = box[None, :, :3], box[None, :, 3:], ends[:, None, 3:]
            inside = numpy.all((low <= ends[:, None, :3] + slack) & (high >= ends[:, None, :3] - slack), axis=2)
            for at, row in zip(owner, inside):
                hit[at] &= row
        return [(near[row] + 1).tolist() for row in hit]

    def around(self, number):
        """(other face, [(hashCode, edge)] it shares with face `number`) for each face beside it, found a few edges
        at a time among the faces whose boxes meet its own, so a caller that stops early never looks at the far side
        of a face with many edges."""
        import numpy  # noqa: PLC0415

        own = self._box[number - 1]
        near = numpy.flatnonzero(numpy.all((self._box[:, :3] <= own[3:] + self._gap)
                                           & (self._box[:, 3:] >= own[:3] - self._gap), axis=1))
        seen, edges = {number}, [edge for _key, edge in self.edges(number)]
        for start in range(0, len(edges), 32):
            for holding in self._holding(edges[start:start + 32], near):
                for other in holding:
                    if other in seen:
                        continue
                    seen.add(other)
                    shared = self.shared(number, other)
                    if shared:
                        yield other, shared

    def edges(self, number):
        """Face `number`'s edges as [(hashCode, edge)], read once."""
        if number not in self._edges:
            self._edges[number] = [(edge.hashCode(), edge) for edge in self.faces[number - 1].Edges]
        return self._edges[number]

    def outer(self, number):
        """The edges of face `number`'s outer outline as {hashCode: [edges]}, read once."""
        if number not in self._outer:
            keyed = {}
            for edge in self.faces[number - 1].OuterWire.Edges:
                keyed.setdefault(edge.hashCode(), []).append(edge)
            self._outer[number] = keyed
        return self._outer[number]

    def _counted(self, number, kind):
        cache = self._count if kind == "Edge" else self._holed
        if number not in cache:
            cache[number] = int(self.faces[number - 1].countElement(kind))
        return cache[number]

    def holed(self, number) -> bool:
        """Whether face `number` has an inner outline (more than one wire)."""
        return self._counted(number, "Wire") > 1

    def shared(self, number, other):
        """[(hashCode, edge)] of the edges faces `number` and `other` share (the smaller face's edges, looked up in
        the larger one's map)."""
        small, large = (number, other) if self._counted(number, "Edge") <= self._counted(other, "Edge") \
            else (other, number)
        pairs = self.edges(small)
        found = self.faces[large - 1].findSubShape([edge for _key, edge in pairs]) if pairs else []
        return [pair for pair, (_kind, index) in zip(pairs, found) if index]

    def on_outer(self, number, shared) -> bool:
        """Whether one of `shared` [(hashCode, edge)] lies on face `number`'s outer outline (always, for a face
        without an inner one)."""
        if not self.holed(number):
            return True
        outer = self.outer(number)
        return any(any(edge.isSame(e) for e in outer.get(key, ())) for key, edge in shared)


def _feature_around(shape, index, near=None):
    """BUG-4292: the faces of the hole or boss face `index` (1-based) belongs to: grown across edges that lie on
    the outer outline of the face beyond, stopped at a face whose inner outline the edge lies on (the face the
    feature opens into). [] when the growth never meets such a face or reaches the whole body: a sweep's leg or a
    loft's side, whose neighbours all meet it on their outer outlines (BUG-3958), still means the body. BUG-4474:
    the neighbours come from `near` (a `_FaceNeighbours` of `shape`), not from a pass over every face per step."""
    near = near or _FaceNeighbours(shape)
    group, todo, opens = {index}, [index], False
    while todo:
        for number, shared in near.around(todo.pop()):
            if number in group:
                continue
            if not near.on_outer(number, shared):
                opens = True  # the face the feature opens into
                continue
            group.add(number)
            todo.append(number)
            if len(group) > _FEATURE_FACES_MAX:
                return []
    return sorted(group) if opens and len(group) < len(near.faces) else []


def _face_opens_into_others(near, index):
    """BUG-3958: whether one curved face (`index`, 1-based, of the `_FaceNeighbours` `near`) is the wall of a hole or
    boss: one of its edges lies on an inner outline of the face across it (the opening it makes there). A sweep's
    leg, a cylinder's side or a loft's side meets only the outer outlines of caps and neighbours, so a click on it
    means the body (it patterned half a K06 sweep). BUG-4474: only the faces with an inner outline are asked."""
    try:
        for other in range(1, len(near.faces) + 1):
            if other == index or not near.holed(other):
                continue
            if any(not near.on_outer(other, [pair]) for pair in near.shared(index, other)):
                return True
    except AttributeError:
        return True
    return False


def extent_along(box, direction) -> float:
    """PLAN-027 B2 (BUG-3728): the length of bounding box *box* (XMin..ZMax) along *direction* (any length)."""
    import itertools  # noqa: PLC0415
    import math  # noqa: PLC0415

    norm = math.sqrt(sum(float(c) ** 2 for c in direction))
    if norm <= 0:
        return 0.0
    unit = [float(c) / norm for c in direction]
    spans = ((box.XMin, box.XMax), (box.YMin, box.YMax), (box.ZMin, box.ZMax))
    reach = [sum(u * c for u, c in zip(unit, corner)) for corner in itertools.product(*spans)]
    return max(reach) - min(reach)


def clear_spacing(extent, nominal=20.0) -> float:
    """PLAN-027 B2 (BUG-3728): the Linear Pattern's opening spacing. *nominal* when copies that far apart clear a
    seed *extent* long along the axis; else the extent and a fifth more, rounded up to two significant digits, so
    the copies sit apart instead of overlapping the seed."""
    import math  # noqa: PLC0415

    try:
        extent = float(extent)
    except (TypeError, ValueError):
        return nominal
    if not math.isfinite(extent) or extent <= 0 or nominal > extent:
        return nominal
    want = extent * 1.2
    step = 10.0 ** (math.floor(math.log10(want)) - 1)
    return round(math.ceil(want / step - 1e-9) * step, 10)


def pattern_seed_spacing(base, faces, axis, feature):  # pragma: no cover - GUI
    """BUG-3728: `clear_spacing` for the seed the pattern opens on: the picked faces' feature when "Pattern picked
    faces" starts ticked, else the whole body, measured along the default axis (X/Y/Z or a straight edge)."""
    try:
        shape = FoamApp.ActiveDocument.getObject(base).Shape
        if feature and faces:
            box = shape.Faces[faces[0] - 1].BoundBox
            for index in faces[1:]:
                box.add(shape.Faces[index - 1].BoundBox)
        else:
            box = shape.BoundBox
        if axis in ("X", "Y", "Z"):
            direction = tuple(1.0 if axis == name else 0.0 for name in "XYZ")
        else:
            name, _, sub = axis.partition(".")
            edge = FoamApp.ActiveDocument.getObject(name).Shape.getElement(sub)
            direction = tuple(edge.Vertexes[-1].Point - edge.Vertexes[0].Point)
        return clear_spacing(extent_along(box, direction))
    except Exception:  # noqa: BLE001 - a seed that cannot be measured opens at the nominal spacing
        return clear_spacing(None)


def pattern_spacings(text, label="Variable spacing"):
    """FT-11: "15; 30" in mm as the `spacings` list; blank gives none."""
    from foamcad.cad.number_text import read_list
    try:
        return [Quantity(value, "mm") for value in read_list(str(text))]
    except ValueError:
        raise ValueError(tr("%s: write the distances between instances as numbers, e.g. 15; 30 (got %r)")
                         % (label, str(text).strip())) from None


#: BUG-3418: what the picked faces make, as the patterns' `feature` key (Auto lets the op decide)
PATTERN_FEATURES = ("Auto", "Boss", "Pocket")


def pattern_feature_field(group="Faces"):
    from .options_host import OptionField

    return OptionField("feature", "Faces make", "choice", "Auto", PATTERN_FEATURES, group=group,
                       help="With Pattern picked faces: Auto decides boss (fused) or pocket (cut) from the volume; "
                            "Boss or Pocket states it")


def pattern_feature(values, faces_sent):
    """Pops `feature`; puts back `boss`/`pocket` only when faces are patterned and it is not Auto."""
    feature = str(values.pop("feature", "Auto") or "Auto")
    if faces_sent and feature != "Auto":
        values["feature"] = feature.lower()
    return values


def pattern_table(text):
    """FT-11: "dx,dy,dz[,rotation]; ..." (mm, degrees) as the `table` rows of a table-driven pattern."""
    from foamcad.cad.number_text import read_list
    rows = []
    for item in str(text).split(";"):
        if not item.strip():
            continue
        try:
            nums = read_list(item)
        except ValueError:
            raise ValueError(tr("Table: write each row as dx,dy,dz or dx,dy,dz,rotation, e.g. 30,0,0; 60,0,0,45 "
                             "(got %r)") % item.strip()) from None
        if len(nums) not in (3, 4):
            raise ValueError(tr("Table: each row needs 3 offsets (mm), plus an optional rotation about Z in degrees "
                             "(got %r)") % item.strip())
        rows.append([Quantity(n, "mm") for n in nums[:3]] + ([Quantity(nums[3], "deg")] if len(nums) == 4 else []))
    return rows


def pattern_points(text):
    """FT-11: "x,y,z; x,y,z" (mm) as the `points` list of a points-driven pattern."""
    from foamcad.cad.number_text import read_list
    points = []
    for item in str(text).split(";"):
        if not item.strip():
            continue
        try:
            x, y, z = read_list(item, 3)
        except ValueError:
            raise ValueError(tr("Points: write each as x,y,z in mm, e.g. 10,5,0; 20,5,0 (got %r)")
                             % item.strip()) from None
        points.append((Quantity(x, "mm"), Quantity(y, "mm"), Quantity(z, "mm")))
    return points


class PatternLinear(_SelectionCommand):
    operation_id = "CAD.PATTERN.LINEAR"
    menu_text = "Linear Pattern"
    tool_tip = (
        "Repeat the selected solid, or the picked faces' feature, along an axis: a second direction, "
        "variable spacing, skipped instances, or up to a reference face"
    )
    #: the solid first; a face of a second object patterns that object too (Q-A1 (b)); Up to is the panel's pick
    required_selection = None

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if selection:
            from .options_host import OptionField, show_options

            base = selection[0].Name
            edges = straight_refs(_picked_refs("Edge"))  # BUG-3942: a curved edge picks the body
            faces = _base_face_picks(base)
            grown = feature_face_picks(base, faces)  # BUG-4292: a hole's tip cone patterns the hole
            feature, faces = bool(grown), grown or faces
            fields = (
                # BUG-3718: the copies follow the panel; a count or pitch recalled from an earlier use was committed
                # unseen (the tool applies at once from an armed Enter), so these open at their defaults
                OptionField("count", "Count", "int", 3, minimum=1, maximum=10000, remember=False),
                # BUG-3728: the copies clear the seed along the axis instead of overlapping it
                OptionField("spacing", "Spacing", default=pattern_seed_spacing(base, faces, edges[0] if edges
                                                                               else "X", feature), remember=False),
                OptionField("axis", "Axis", "choice", edges[0] if edges else "X",
                            edges + ("X", "Y", "Z"),
                            help="X/Y/Z, or a straight edge picked with the solid", remember=False),
                # Q-A1 (b), BUG-3940: a face picked on another body patterns that body; Up to is picked here only
                OptionField("up_to", "Up to", "pick", "", kinds=("Face", "Vertex"),
                            limit=1, group="Up to / variable",
                            help="A planar face or a vertex, picked in the view: as many instances as fit "
                                 "before it. Empty uses Count"),
                OptionField("spacings", "Variable spacing", "text", "", group="Up to / variable",
                            help="Distances between successive instances, e.g. 15; 30 (mm). Blank is uniform"),
                OptionField("axis2", "Second direction", "choice", "None", edges + ("None", "X", "Y", "Z"),
                            group="Second direction", help="A second direction makes a grid", remember=False),
                OptionField("count2", "Count 2", "int", 2, minimum=1, maximum=10000, group="Second direction",
                            remember=False),
                OptionField("spacing2", "Spacing 2", default=20.0, group="Second direction", remember=False),
                # BUG-3418: variable spacing in the second direction
                OptionField("spacings2", "Variable spacing 2", "text", "", group="Second direction",
                            help="Distances between successive rows in the second direction, e.g. 15; 30 (mm). "
                                 "Blank is uniform"),
                OptionField("skip", "Skip instances", "text", "", group="Second direction",
                            help="Instance numbers to leave out, counted row by row from the seed (0), e.g. 2, 5-7"),
                OptionField("pattern_faces", "Pattern picked faces", "bool", feature, group="Faces",
                            help="Pattern the boss or pocket the picked faces of the solid make, instead of the "
                                 "whole solid"),
                pattern_feature_field(),
                OptionField("name", "Name", "text", "LinearPattern"),
            )

            def params(values):
                values = _named(values)
                if values.pop("pattern_faces", False) and faces:
                    values["faces"] = list(faces)
                pattern_feature(values, "faces" in values)
                spacings2 = values.pop("spacings2", "")
                if values["axis2"] == "None":
                    for key in ("axis2", "count2", "spacing2"):
                        values.pop(key, None)
                else:
                    spacings2 = pattern_spacings(spacings2, tr("Variable spacing 2"))
                    if spacings2:
                        values["spacings2"] = spacings2
                spacings = pattern_spacings(values.pop("spacings", ""))
                if spacings:
                    values["spacings"] = spacings
                if not str(values.get("up_to", "")).strip():
                    values.pop("up_to", None)
                if not str(values.get("skip", "")).strip():
                    values.pop("skip", None)
                return values

            dock = show_many_patterns(self, "Linear Pattern", fields, base, params)  # i18n-ok: translated title
            if not dock:
                dock = show_options(
                    "Pattern", "Linear Pattern", fields,
                    lambda values: invoke(self.operation_id, base=base, **params(values)),
                    preview=lambda values: preview(self.operation_id, base=base, **params(values)),
                    prompt=tr("Set the direction, count and spacing."),
                )
            if dock is not None and dock is not True:
                axis2 = dock._foamcad_fields["axis2"][0]

                def update_second_direction(*_):  # BUG-4786: the second direction's fields only when there is one
                    for key in ("count2", "spacing2", "spacings2"):
                        dock._foamcad_show_field(key, axis2.currentText() != "None")

                axis2.currentIndexChanged.connect(update_second_direction)
                update_second_direction()


class PatternCircular(_SelectionCommand):
    operation_id = "CAD.PATTERN.CIRCULAR"
    menu_text = "Circular Pattern"
    tool_tip = "Repeat the selected solid, or the picked faces' feature, about an axis, skipping instances"
    #: the solid first; a face of a second object patterns that object too (Q-A1 (b)), a cylinder gives the axis
    required_selection = None

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if selection:
            from .options_host import OptionField, show_options

            base = selection[0].Name
            base_obj = selection[0]
            in_body = in_part_body(base_obj)
            # BUG-3936 (D25): a picked straight or circular edge or cylindrical face gives the axis; else an
            # axis through the solid's centroid (never the world origin), or a Body's own origin axis.
            picks = _picked_refs("Edge") + _picked_refs("Face", skip=(base,))
            if not in_body:  # BUG-3883 (D16): an edge or face picked on an assembly component, named through it
                component = component_pick_refs(FoamGui.Selection.getSelectionEx("", 0), FoamApp.ActiveDocument)
                picks = component + [ref for ref in picks if not any(c.endswith("." + ref) for c in component)]
            axes = circular_axis_refs(picks, base, in_body)
            late = None if in_body else LateCentroid(  # BUG-4475: the centroid lands after the card opens
                [FoamApp.ActiveDocument.getObject(name).Shape for name in pattern_bases(_pick_set(), base, axes)])
            centre = late.first if late else (0.0, 0.0, 0.0)
            faces = _base_face_picks(base)
            grown = feature_face_picks(base, faces)  # BUG-4292: a hole's tip cone patterns the hole
            faces = grown or faces
            fields = (
                OptionField("count", "Count", "int", 6, minimum=2, maximum=10000, remember=False),  # BUG-3718
                OptionField("angle", "Total angle", "angle", 360.0, minimum=-3600.0, maximum=3600.0, remember=False),
                OptionField("axis", "Axis", "choice", axes[0] if axes else "Z",
                            axes + tuple(CIRCULAR_WORLD_AXES),
                            help="X/Y/Z through the Centre, or a straight or circular edge or a cylindrical face "
                                 "picked with the solid to turn about", remember=False),
                # BUG-050: an X/Y/Z axis passes through this centre (an edge
                # carries its own position). BUG-3936: it starts at the solid's centroid.
                OptionField("centre_x", "Centre X", "length", centre[0], remember=False),
                OptionField("centre_y", "Centre Y", "length", centre[1], remember=False),
                OptionField("centre_z", "Centre Z", "length", centre[2], remember=False),
                OptionField("skip", "Skip instances", "text", "", group="Instances",
                            help="Instance numbers to leave out, counted from the seed (0), e.g. 2, 4"),
                OptionField("pattern_faces", "Pattern picked faces", "bool", bool(grown), group="Instances",
                            help="Pattern the boss or pocket the picked faces of the solid make, instead of the "
                                 "whole solid"),
                pattern_feature_field("Instances"),  # BUG-3418
                # Q-A1 (b), BUG-4243: a face picked on another body patterns that body; Up to is picked here only
                OptionField("up_to", "Up to", "pick", "",
                            kinds=("Face", "Vertex", "Body"), limit=1, group="Up to",
                            help="A face, vertex or object, picked in the view: as many instances Angle "
                                 "spacing apart as fit before it, turning about the axis. Empty uses Count"),
                OptionField("angle_spacing", "Angle spacing", "angle", 30.0, minimum=0.001, maximum=359.999,
                            group="Up to", help="Angle between instances when Up to sets the count"),
                # BUG-3023: blank, as MCP: the op names the result (CircularPattern), the same object either way
                OptionField("name", "Name", "text", ""),
            )

            def params(values, wait=True):
                values = _named(values)
                if wait and late:
                    late.settle(values)
                if str(values.get("up_to", "")).strip():
                    values.pop("count", None)
                    values.pop("angle", None)
                else:
                    values.pop("up_to", None)
                    values.pop("angle_spacing", None)
                circular_centre_param(values, in_body)
                if values.pop("pattern_faces", False) and faces:
                    values["faces"] = list(faces)
                pattern_feature(values, "faces" in values)
                if not str(values.get("skip", "")).strip():
                    values.pop("skip", None)
                return values

            def apply(values):
                start = lambda: invoke(self.operation_id, base=base, **params(values))  # noqa: E731
                return late.commit(self.operation_id, start) if late else start()  # BUG-2349: never waits here

            if show_many_patterns(self, "Circular Pattern", fields, base, params, axes):  # i18n-ok: translated title
                return
            dock = show_options(
                "Pattern", "Circular Pattern", fields,
                apply,
                preview=lambda values: preview(self.operation_id, base=base, **params(values, wait=False)),
                prompt=tr("Choose the axis, then set the count and angle."),
            )
            if dock is not None:
                axis_box = dock._foamcad_fields["axis"][0]
                axis_overlay = _circular_axis_overlay(dock, base_obj, in_body)
                if late:
                    late.fill(dock, axis_overlay, dock.request_preview)

                def show_centre(*_):
                    for name in ("centre_x", "centre_y", "centre_z"):
                        dock._foamcad_show_field(name, axis_box.currentText() in CIRCULAR_WORLD_AXES)
                    axis_overlay()

                axis_box.currentIndexChanged.connect(show_centre)
                for name in ("centre_x", "centre_y", "centre_z"):
                    dock._foamcad_fields[name][0].valueChanged.connect(axis_overlay)
                show_centre()


#: BUG-3936 (D25): the X/Y/Z choices of Circular Pattern, which turn about a line through the Centre fields
CIRCULAR_WORLD_AXES = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}


def in_part_body(obj) -> bool:
    """BUG-3936 (D25): whether *obj* is a PartDesign Body or one of its features (it turns about the Body's own
    origin axes)."""
    if getattr(obj, "TypeId", "") == "PartDesign::Body":
        return True
    try:
        parent = obj.getParentGeoFeatureGroup()
    except Exception:  # noqa: BLE001 - an object outside any group
        parent = None
    return getattr(parent, "TypeId", "") == "PartDesign::Body"


def circular_axis_refs(refs, base, in_body) -> tuple:
    """BUG-3936 (D25): the picks Circular Pattern can turn about, in pick order: straight or circular edges and,
    outside a Body, cylindrical or conical faces of another object (a face of the patterned solid is the feature
    the pattern repeats; a PartDesign PolarPattern takes no face)."""
    out = []
    for ref in refs:
        name, _, sub = ref.partition(".")
        try:
            obj = FoamApp.ActiveDocument.getObject(name)
            if obj is None:
                continue
            from foamcad.cad.picked_element import picked_element  # BUG-3883 (D16): also "Hinge.Pad.Edge5"

            element = picked_element(obj, sub)
            if sub.rpartition(".")[2].startswith("Edge"):
                usable = element.Curve.TypeId in ("Part::GeomLine", "Part::GeomCircle")
            else:
                usable = (not in_body and name != base
                          and type(element.Surface).__name__ in ("Cylinder", "Cone"))
        except Exception:  # noqa: BLE001 - a pick that cannot be read is not offered
            continue
        if usable:
            out.append(ref)
    return tuple(out)


def component_pick_refs(entries, document, prefixes=("Edge", "Face")) -> list:
    """BUG-3883 (D16): edges/faces picked on an assembly component, as "<component>.<path in its part>.EdgeN".

    The resolved selection names the part's own body, in the part's file, which this document cannot find (or finds
    as another object of the same name), so Circular Pattern never offered such an edge as its axis. Read from the
    unresolved picks (``getSelectionEx("", 0)``): the innermost component of this document the pick passes through.
    """
    from .open_part import chain, is_occurrence

    refs = []
    for entry in entries:
        for sub in getattr(entry, "SubElementNames", None) or ():
            parts = str(sub).split(".")
            if not any(parts[-1].startswith(p) and parts[-1][len(p):].isdigit() for p in prefixes):
                continue
            path = chain(entry.Object, sub)
            at = [i for i, obj in enumerate(path) if obj.Document is document and is_occurrence(obj)]
            if at:
                ref = "%s.%s" % (path[at[-1]].Name, ".".join(parts[at[-1]:]))
                if ref not in refs:
                    refs.append(ref)
    return refs


def shapes_centroid(shapes) -> tuple:
    """BUG-3936 (D25): the volume-weighted centre of mass of *shapes* in mm (a shape without volume counts by
    its bounding-box centre), the point a loose solid's default pattern axis runs through."""
    total, weighted = 0.0, [0.0, 0.0, 0.0]
    for shape in shapes:
        try:
            volume, point = abs(float(shape.Volume)), shape.CenterOfMass
        except Exception:  # noqa: BLE001 - no solid: its box centre
            volume, point = 0.0, None
        if volume <= 1e-12 or point is None:
            volume, point = 1e-12, shape.BoundBox.Center
        total += volume
        for i, c in enumerate((point.x, point.y, point.z)):
            weighted[i] += volume * c
    return tuple(round(c / total, 6) + 0.0 for c in weighted) if total else (0.0, 0.0, 0.0)


class LateCentroid:
    """BUG-4475: `shapes_centroid` of the 2172-face pavilion took 3.0-3.2 s on the GUI thread before Circular
    Pattern's and Link Circular Array's cards opened. It now runs on a thread (the volume integrals release the
    GIL, BUG-4131); a card that would wait more than `wait` s opens on the shapes' box centre, `fill` writes the
    centroid into the Centre fields still showing it when it lands, and `settle` gives a commit made before then
    the centroid for those fields."""

    NAMES = ("centre_x", "centre_y", "centre_z")

    def __init__(self, shapes, wait=0.03):
        import threading  # noqa: PLC0415

        shapes = list(shapes)
        centres = [shape.BoundBox.Center for shape in shapes]  # read here, before the thread shares the shapes
        self.box = tuple(round(sum(float(getattr(c, axis)) for c in centres) / len(centres), 6) + 0.0
                         for axis in "xyz") if centres else (0.0, 0.0, 0.0)
        self._found = []
        self._thread = threading.Thread(target=self._run, args=(shapes,), name="FoamCAD-centroid", daemon=True)
        self._thread.start()
        self._thread.join(wait)
        self.first = self._found[0] if self._found else self.box

    def _run(self, shapes):
        try:
            self._found.append(shapes_centroid(shapes))
        except Exception:  # noqa: BLE001 - the box centre stays
            pass

    def _untouched(self, index, value, unit) -> bool:
        """Whether `value` in `unit` is still the box centre's coordinate `index` as the card shows it (4+
        decimals)."""
        from . import unit_override  # noqa: PLC0415

        per = unit_override.convert(1.0, "length", unit or "mm", "mm")
        return abs(float(value) * per - self.box[index]) <= 1e-4 * per

    def settle(self, values):
        """At commit: Centre values still showing the box centre take the centroid, waited for."""
        if self._found and self.first is self._found[0]:
            return values
        self._thread.join()
        for index, name in enumerate(self.NAMES):
            value = values.get(name)
            if self._found and value is not None and self._untouched(
                    index, getattr(value, "value", value), getattr(value, "unit", "mm")):
                values[name] = Quantity(self._found[0][index], "mm")
        return values

    def commit(self, command_id, start, timer=None):
        """BUG-2349: a commit made before the centroid landed (Enter right after the card opened) waited for it in
        `settle` on the GUI thread: 2.6 s on the pavilion. It now returns a pending Receipt at once; `start()` (the
        apply, which settles) runs when the centroid is in, and the Receipt follows what it returned. `timer` is a
        QTimer-like object (tests); Esc before the start cancels it."""
        if not self._thread.is_alive():
            return start()
        from foamcad.sched.tasks import CANCELLED, FAILED, Receipt  # noqa: PLC0415

        outer = Receipt(None)
        outer.command_id = command_id
        if timer is None:  # pragma: no cover - GUI
            from PySide import QtCore  # noqa: PLC0415

            timer = QtCore.QTimer()
            timer.setInterval(50)
        self._commit_timer = timer  # held while it runs

        def cancelled(receipt):
            timer.stop()
            receipt._finish(CANCELLED, None, "cancelled before it started")

        def tick():
            if self._thread.is_alive() or outer.done:
                return
            timer.stop()
            try:
                inner = start()
            except Exception as exc:  # noqa: BLE001 - the panel shows why, as for a refused command
                outer._finish(FAILED, None, str(exc))
                return
            if hasattr(inner, "add_done_callback"):
                outer.cancel_hook = lambda _receipt: inner.cancel()
                inner.add_done_callback(lambda done: outer._finish(done.outcome, done.result, done.detail))
            else:
                outer._finish(inner.status.value if inner is not None else FAILED, inner, "inline")

        outer.cancel_hook = cancelled
        timer.timeout.connect(tick)
        timer.start()
        return outer

    def fill(self, dock, *after):  # pragma: no cover - GUI
        """Writes the centroid into `dock`'s Centre fields still showing the box centre when it lands (not a typed
        edit: Esc's revert re-bases), then calls `after` (overlay, preview)."""
        if self._found and self.first is self._found[0]:
            return
        from PySide import QtCore  # noqa: PLC0415

        timer = QtCore.QTimer(dock)
        timer.timeout.connect(lambda: self._land(dock, timer, after))
        timer.start(50)

    def _land(self, dock, timer, after):
        """One tick of `fill`'s timer. BUG-4479: the timer is the dock's child, so it outlives the card until the
        retired dock's deleteLater runs (late when the card closes inside a nested event loop, as a scripted run
        does), and `_retire` has already dropped the dock's `_foamcad_*` fields by then: a retired card stops."""
        if getattr(dock, "_foamcad_retired", False):  # the card closed before the centroid landed
            timer.stop()
            return
        if self._thread.is_alive():
            return
        timer.stop()
        if not self._found:
            return
        from .options_host import decimals_for  # noqa: PLC0415
        from . import unit_override  # noqa: PLC0415

        try:
            for index, name in enumerate(self.NAMES):
                widget, units = dock._foamcad_fields[name]
                unit = str(units.currentText()) if units is not None else "mm"
                if not self._untouched(index, widget.value(), unit):
                    continue
                value = unit_override.convert(self._found[0][index], "length", "mm", unit)
                blocked = widget.blockSignals(True)
                try:
                    widget.setDecimals(max(widget.decimals(), decimals_for(value)))
                    widget.setValue(value)
                finally:
                    widget.blockSignals(blocked)
                dock._foamcad_rebase_field(widget)
            for call in after:
                call()
        except RuntimeError:  # a field's C++ widget was deleted first
            pass


def circular_centre_param(values, in_body) -> dict:
    """BUG-3936 (D25): pops Centre X/Y/Z from the form values and writes the axis position explicitly: an X/Y/Z
    axis of a loose solid always passes `centre`; in a Body only a typed non-zero centre does (the Body's origin
    axes are the default, and the op refuses a centre there); an edge or face carries its own line."""
    centre = [values.pop("centre_x"), values.pop("centre_y"), values.pop("centre_z")]
    if values.get("axis") in CIRCULAR_WORLD_AXES and (
            not in_body or any(float(getattr(c, "value", c)) for c in centre)):
        values["centre"] = centre
    return values


def circular_axis_line(values, base_obj, in_body):  # pragma: no cover - GUI
    """BUG-3936 (D25): the Circular Pattern form's axis as (point, unit direction) in world mm."""
    from foamcad.cad.units import to_mm

    V = FoamApp.Vector
    axis = values.get("axis")
    if axis in CIRCULAR_WORLD_AXES:
        body = base_obj if getattr(base_obj, "TypeId", "") == "PartDesign::Body" else (
            base_obj.getParentGeoFeatureGroup() if in_body else None)
        if body is not None:
            frame = body.getGlobalPlacement()
            point = V(0, 0, 0)
        else:
            frame = base_obj.getGlobalPlacement().multiply(base_obj.Placement.inverse())
            point = V(*(to_mm(values[key]) for key in ("centre_x", "centre_y", "centre_z")))
        return frame.multVec(point), frame.Rotation.multVec(V(*CIRCULAR_WORLD_AXES[axis])).normalize()
    name, _, sub = str(axis).partition(".")
    obj = FoamApp.ActiveDocument.getObject(name)
    element = obj.Shape.getElement(sub)
    if sub.startswith("Face"):
        point, direction = V(element.Surface.Center), V(element.Surface.Axis)
    elif element.Curve.TypeId == "Part::GeomCircle":
        point, direction = V(element.Curve.Center), V(element.Curve.Axis)
    else:
        point = element.Vertexes[0].Point
        direction = element.Vertexes[-1].Point - point
    from foamcad.cad.partdesign import container_frame  # noqa: PLC0415 - a component (App::Link) has no getGlobalPlacement
    frame = container_frame(obj)
    return frame.multVec(point), frame.Rotation.multVec(direction).normalize()


def _circular_axis_overlay(dock, base_obj, in_body):  # pragma: no cover - GUI
    """BUG-3936 (D25): draw the Circular Pattern axis in the view (dashed, unpickable, across the solid), redrawn
    on every axis or centre edit and removed when the form closes. Returns the redraw callable."""
    from .analysis_overlay import Overlay

    overlay = Overlay()

    def redraw(*_):
        overlay.remove()
        document = FoamApp.ActiveDocument
        if not dock.isVisible() or document is None:
            return
        try:
            point, direction = circular_axis_line(dock._foamcad_values(), base_obj, in_body)
            box = base_obj.Shape.BoundBox  # in the solid's container's coordinates
            centre = base_obj.getGlobalPlacement().multiply(base_obj.Placement.inverse()).multVec(box.Center)
        except Exception:  # noqa: BLE001 - a half-typed form or a stale pick draws no axis yet
            return
        middle = point + direction * (centre - point).dot(direction)
        half = 0.75 * box.DiagonalLength + 1.0
        overlay.add_segment(document.Name, middle - direction * half, middle + direction * half)

    dock.visibilityChanged.connect(lambda shown: redraw() if shown else overlay.remove())
    dock.destroyed.connect(lambda *_: overlay.remove())
    dock._foamcad_axis_overlay = overlay  # the live check reads it
    return redraw


class PatternDriven(_SelectionCommand):
    operation_id = "CAD.PATTERN.DRIVEN"
    menu_text = "Driven Pattern"
    tool_tip = (
        "Repeat the selected solid along a curve, at sketch or object points, at table offsets, or "
        "filling a planar face"
    )

    DRIVERS = {"Along curve": "curve", "At points": "points", "Table of offsets": "table", "Fill face": "fill"}
    _DRIVER_FIELDS = {
        "Along curve": ("reference", "count", "align"),
        "At points": ("reference", "points"),
        "Table of offsets": ("table",),
        "Fill face": ("reference", "spacing", "layout", "margin", "axis"),
    }
    #: 3-B (BUG-2764): what the picked faces enclose, as CAD.PATTERN.DRIVEN ``feature``
    FEATURES = ("Auto", "Boss", "Pocket")

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if selection:
            from .options_host import OptionField, show_options

            base = selection[0].Name
            faces = _base_face_picks(base)
            grown = feature_face_picks(base, faces)  # BUG-4292: a hole's tip cone patterns the hole
            faces = grown or faces
            edges = _picked_refs("Edge", skip=(base,))
            planes = _picked_refs("Face", skip=(base,))
            objects = [o.Name for o in selection[1:]]
            first = (edges or planes or objects or [""])[0]
            fields = (
                OptionField("driver", "Driver", "choice", "Along curve" if edges else ("Fill face" if planes else "Along curve"),
                            tuple(self.DRIVERS),
                            help="What places the copies: a curve, points, a table of offsets from the seed, or a "
                                 "grid filling a planar face"),
                # A2-03: the driver is picked while the form is open.
                OptionField("reference", "Driver reference", "pick", first, kinds=("Edge", "Face", "Body"), limit=1,
                            help="The curve or its edge, the sketch or object whose points are used, or the planar "
                                 "face to fill"),
                OptionField("count", "Count", "int", 5, minimum=2, maximum=10000),
                OptionField("align", "Follow the curve", "bool", False,
                            help="Turn each copy to the curve tangent"),
                OptionField("points", "Points", "text", "",
                            help="x,y,z; x,y,z (mm): where the solid's centre goes, when no reference is given"),
                OptionField("table", "Offsets", "text", "30,0,0; 60,0,0,45",
                            help="dx,dy,dz[,rotation about Z in degrees]; ... from the seed (mm)"),
                OptionField("spacing", "Spacing", default=20.0, minimum=0.0001),
                OptionField("layout", "Grid layout", "choice", "Square", ("Square", "Hex"),
                            help="Hex staggers alternate rows by half a step"),
                OptionField("margin", "Margin", default=0.0, minimum=0.0,
                            help="Keep the copies this far inside the face outline"),
                # 3-B (BUG-2764): the in-plane direction of the grid rows (Fill face)
                OptionField("axis", "Row direction", "choice", "X", ("X", "Y", "Z"), remember=False,
                            help="The direction of the grid rows on the face, projected into its plane"),
                OptionField("skip", "Skip instances", "text", "", group="More", help="Numbers to leave out, e.g. 2, 5-7"),
                OptionField("pattern_faces", "Pattern picked faces", "bool", bool(grown), group="More",
                            help="Pattern the boss or pocket the picked faces of the solid make"),
                # 3-B (BUG-2764): with Pattern picked faces, a boss (fused) or a pocket (cut); Auto reads the volume
                OptionField("feature", "Faces make", "choice", "Auto", self.FEATURES, group="More",
                            remember=False,
                            help="With Pattern picked faces: Auto decides boss or pocket from the volume"),
                OptionField("name", "Name", "text", "DrivenPattern", group="More"),
            )

            def params(values):
                values = _named(values)
                driver = values.pop("driver")
                payload = {"base": base, "driver": self.DRIVERS[driver]}
                for name in self._DRIVER_FIELDS[driver]:
                    value = values[name]
                    if name == "layout":
                        value = str(value).lower()
                    if name == "axis" and value == "X":
                        continue  # the operation's default
                    if name in ("reference", "points") and not str(value).strip():
                        continue
                    payload[name] = value
                if "points" in payload:
                    payload["points"] = pattern_points(payload["points"])
                if "table" in payload:
                    payload["table"] = pattern_table(payload["table"])
                if str(values.get("skip", "")).strip():
                    payload["skip"] = values["skip"]
                if values.get("pattern_faces") and faces:
                    payload["faces"] = list(faces)
                    if values.get("feature", "Auto") != "Auto":
                        payload["feature"] = str(values["feature"]).lower()
                if values.get("name"):
                    payload["name"] = values["name"]
                if payload.get("align") is False:
                    payload.pop("align")
                return payload

            dock = show_options(
                "Pattern", "Driven Pattern", fields,
                lambda values: invoke(self.operation_id, **params(values)),
                preview=lambda values: preview(self.operation_id, **params(values)),
                prompt=tr("Choose what drives the pattern, then set its values."),
            )
            if dock is not None:
                driver_widget = dock._foamcad_fields["driver"][0]

                def update_driver_fields(*_):
                    shown = set(self._DRIVER_FIELDS.get(driver_widget.currentText(), ()))
                    for names in self._DRIVER_FIELDS.values():
                        for name in names:
                            dock._foamcad_show_field(name, name in shown)

                driver_widget.currentIndexChanged.connect(update_driver_fields)
                update_driver_fields()


class SurfaceSew(_SelectionCommand):
    operation_id = "CAD.SURFACE.SEW"
    menu_text = "Sew"
    tool_tip = "Stitch the selected faces into a shell"
    required_selection = None

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        sources = [o.Name for o in selection]
        fields = (
            # 0.0001 mm is the finest step the length box shows (4 decimals).
            OptionField("tolerance", "Tolerance", default=0.0001, minimum=0.0001,
                        help="Gap below which edges are sewn together"),
            OptionField("solid", "Make solid", "bool", False,
                        help="Close the sewn shell into a solid"),
            OptionField("heal", "Heal", "bool", False,
                        help="Remove faces and edges smaller than the tolerance"),
        )
        from . import surface_keys_params as kp  # BUG-2777: the op's other keys (Advanced)
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)

        def params(values):
            values = dict(values)
            return kp.with_advanced(self.operation_id, {"sources": sources, "tolerance": values["tolerance"],
                                    "solid": bool(values["solid"]), "heal": bool(values["heal"])}, values, own)

        try:
            from . import surface_readout as ro
        except ImportError:  # pragma: no cover - flat import path
            import surface_readout as ro  # type: ignore[no-redef]
        document = FoamApp.ActiveDocument.Name

        def show_free_edges(result):
            """D5 (R2-B10): the free (orange) and non-manifold (red) edges a sew would leave."""
            art = next((a for a in getattr(result, "artifacts", ()) if a.kind == "sew_report"), None)
            report = art.payload if art is not None else {}
            ro.show(document, ro.CHANNEL_FREE, ro.free_edge_lines({"free_edges": report.get("free_edges")}),
                    ro.FREE_RGB, 4.0)

        def sew_preview(values):
            result = preview(self.operation_id, **params(values))
            show_free_edges(result)
            return result

        dock = show_options(
            "Sew", "Sew", fields,
            lambda values: invoke_scheduled(self.operation_id, **params(values)),
            preview=sew_preview,
            instructions=tr("Sewing %s into a shell. Orange lines are the free edges left at this tolerance.")
                         % ", ".join(sources),
            prompt=tr("Set the tolerance; orange lines are the free edges left."),
        )
        if dock is not None:
            dock._foamcad_preview_done = show_free_edges  # BUG-1211: a background preview's result too
            dock.destroyed.connect(lambda *_: ro.clear(document, ro.CHANNEL_FREE))
            request = getattr(dock, "_foamcad_request_preview", None)
            if request is not None:
                request()  # D5: show the free edges as soon as the panel opens


#: Datum plane modes (label, CAD.DATUM.CREATE ``mode`` value), in panel order.
DATUM_MODES = (
    ("Auto", "auto"), ("Offset", "offset"), ("Angle", "angle"),
    ("Three points", "three_points"), ("Normal to curve", "normal_to_curve"),
    ("Midplane", "midplane"), ("Tangent", "tangent"),
)

#: Objects that count as a reference when picked whole (no sub-element): the
#: origin planes and axes, and every datum. A Body or Part is not a reference.
DATUM_WHOLE_TYPES = frozenset({
    "App::Plane", "App::Line",
    "Part::DatumPlane", "Part::DatumLine", "Part::DatumPoint",
    "PartDesign::Plane", "PartDesign::Line", "PartDesign::Point",
})

DATUM_LINE_TYPES = frozenset({"App::Line", "Part::DatumLine", "PartDesign::Line"})

_DATUM_SUB_PREFIXES = ("Face", "Edge", "Vertex")


def _is_element_name(sub):
    """True for "Face3", "Edge12", "Vertex1"."""
    for prefix in _DATUM_SUB_PREFIXES:
        if sub.startswith(prefix) and sub[len(prefix):].isdigit():
            return True
    return False


def datum_pick_refs(entries):
    """References in pick order from ``(name, type_id, sub_names, is_datum)`` entries.

    A face, edge or vertex gives "Obj.SubN". An origin plane/axis or a datum
    picked as a whole object gives "Obj" (D2: it used to be dropped, so a
    picked XY plane silently fell back to World). Any other whole object (a
    Body, a Part) is not a reference.
    """
    refs = []
    for name, type_id, subs, is_datum in entries:
        if type_id in DATUM_WHOLE_TYPES or is_datum:
            found = [name]
        else:
            found = ["%s.%s" % (name, sub) for sub in subs if _is_element_name(sub)]
        for ref in found:
            if ref not in refs:
                refs.append(ref)
    return refs


#: A2-02: the Attach to choice that takes the References pick box.
DATUM_PICKED = "Picked references"


def datum_picked(values):
    """A2-02: (values, references) for ``datum_create_params`` from the References box; ValueError when empty."""
    values = dict(values)
    picks = values.pop("references", ())
    picks = [picks] if isinstance(picks, str) and picks else [str(ref) for ref in picks or ()]
    if values.get("reference") != DATUM_PICKED:
        return values, {}
    if not picks:
        raise _field_error("references",
                           tr("Datum: pick the faces, edges, vertices or planes to attach to, or choose World"))
    return values, {DATUM_PICKED: picks}


def datum_mode_value(label):
    return dict(DATUM_MODES).get(label, "auto")


def datum_mode_label(value):
    return {v: k for k, v in DATUM_MODES}.get(value, "Auto")


def datum_inferred_mode(refs, document):
    """Panel label of the plane mode ``datum_ops`` infers from *refs* ("Auto" if unknown)."""
    if not refs:
        return "Auto"
    try:
        from foamcad.cad import datum_ops  # noqa: PLC0415 - kernel module, may be absent
        kinds = [datum_ops.classify_reference(document, ref) for ref in refs]
        return datum_mode_label(datum_ops.infer_plane_mode(kinds))
    except Exception:  # noqa: BLE001 - the mode stays Auto and the kernel infers it
        return "Auto"


def datum_field_visibility(kind_label, placed, mode_label):
    """Which Datum fields apply (single source for the panel and ``datum_create_params``)."""
    plane = kind_label == "Plane"
    mode = datum_mode_value(mode_label)
    rotation = plane and (placed or mode != "three_points")
    return {
        "mode": plane and not placed,
        "plane": placed,
        "axis": (not plane and placed) or rotation,
        "offset": not placed or plane,  # BUG-3440: a World plane shifts along its normal too, as over MCP
        "angle": plane and not placed and mode == "angle",
        "rotation": rotation,
        "flip": plane,
        "parameter": plane and not placed and mode == "normal_to_curve",
        "position_x": placed, "position_y": placed, "position_z": placed,
        "size": plane,
    }


def _nonzero(quantity):
    return abs(float(getattr(quantity, "value", quantity) or 0.0)) > 1e-12


def datum_create_params(values, references=None, body_name=None):
    """CAD.DATUM.CREATE params from the Datum panel values; hidden fields are omitted.

    ``references`` maps a reference choice to its list of references (from
    ``datum_picked``). "World" places the datum on ``plane`` at the
    position; any other choice is attached. ``body_name`` is the Body the pick
    lives in: Body ticked sends that Body's name, never a bare True that would
    make the facade create a second Body (BUG-322).
    """
    values = dict(values)
    kind_label = values["kind"]
    choice = values["reference"]
    refs = None if choice == "World" else list((references or {}).get(choice) or [choice])
    placed = refs is None
    mode_label = values.get("mode", "Auto")
    show = datum_field_visibility(kind_label, placed, mode_label)
    params = {"kind": CreateDatum.KINDS[kind_label]}
    if placed:
        params["plane"] = values["plane"]
        params["position"] = [values["position_x"], values["position_y"], values["position_z"]]
        if show["offset"] and _nonzero(values.get("offset")):
            params["offset"] = values["offset"]  # BUG-3440: along the plane's normal from the position
    else:
        params["reference"] = refs[0] if len(refs) == 1 else refs
        params["offset"] = values["offset"]
    if show["mode"] and datum_mode_value(mode_label) != "auto":
        params["mode"] = datum_mode_value(mode_label)
    if show["angle"] and _nonzero(values.get("angle")):
        params["angle"] = values["angle"]
    if show["rotation"] and _nonzero(values.get("rotation")):
        params["rotation"] = values["rotation"]
        params["axis"] = values["axis"]
    elif show["axis"] and kind_label != "Plane":
        params["axis"] = values["axis"]
    if show["flip"] and values.get("flip"):
        params["flip"] = True
    if show["parameter"] and _nonzero(values.get("parameter")):
        params["parameter"] = float(values["parameter"])
    if show["size"] and _nonzero(values.get("size")):  # BUG-4707: 0 = fit the picked geometry
        params["size"] = values["size"]
    if values.get("body"):
        params["body"] = body_name or True
    if str(values.get("name") or "").strip():  # 3-B (BUG-2764): blank keeps Datum<Kind>, as over MCP
        params["name"] = str(values["name"]).strip()
    return params


def datum_hinge_choices(picked_edges, line_names, line_datum=False):
    """(choices, {choice: hinge}, default) for the Datum Edit hinge.

    The datum's own X/Y axis first (Z too for an axis datum), then straight
    edges picked with the datum, then datum lines and origin axes, then world axes.
    """
    pairs = [("Datum X axis", "X"), ("Datum Y axis", "Y")]
    if line_datum:
        pairs.append(("Datum Z axis", "Z"))
    pairs += [(edge, edge) for edge in picked_edges]
    pairs += [(name, name) for name in line_names if name not in picked_edges]
    pairs += [("World " + axis, "World " + axis) for axis in "XYZ"]
    mapping = dict(pairs)
    if picked_edges:
        default = picked_edges[0]
    else:
        default = "Datum Z axis" if line_datum else "Datum X axis"
    return tuple(mapping), mapping, default


def datum_edit_params(target, values, hinges=None):
    """CAD.DATUM.EDIT params from the Datum Edit values; only non-zero edits."""
    params = {"target": target}
    if _nonzero(values.get("distance")):
        params["distance"] = values["distance"]
    if _nonzero(values.get("angle")):
        params["angle"] = values["angle"]
        choice = values.get("hinge", "Datum X axis")
        params["hinge"] = (hinges or {}).get(choice, choice)
    if values.get("flip"):
        params["flip"] = True
    return params


def pick_edit_datum(entries, is_datum):
    """The one datum among ``(object, sub_names)`` entries, or None.

    Exactly one whole-object pick may be present and it must be a datum;
    sub-element picks (a hinge edge) may accompany it.
    """
    whole = [obj for obj, subs in entries if not any(_is_element_name(str(n)) for n in subs)]
    return whole[0] if len(whole) == 1 and is_datum(whole[0]) else None


def _is_datum(obj):  # pragma: no cover - requires a GUI session
    try:
        from foamcad.cad import datum_ops  # noqa: PLC0415 - kernel module, may be absent
        return bool(datum_ops.is_datum(obj))
    except Exception:  # noqa: BLE001 - fall back to the type table
        return getattr(obj, "TypeId", "") in DATUM_WHOLE_TYPES


def _picked_datum_refs():  # pragma: no cover - requires a GUI session
    entries = [(entry.ObjectName, entry.Object.TypeId,
                tuple(str(n) for n in entry.SubElementNames), _is_datum(entry.Object))
               for entry in FoamGui.Selection.getSelectionEx()]
    return datum_pick_refs(entries), FoamApp.ActiveDocument


def selected_datum():  # pragma: no cover - requires a GUI session
    """The datum Move/Rotate Datum acts on (see ``pick_edit_datum``), or None."""
    return pick_edit_datum(
        [(entry.Object, entry.SubElementNames) for entry in FoamGui.Selection.getSelectionEx()],
        _is_datum)


class CreateDatum(_FoamCADCommand):
    operation_id = "CAD.DATUM.CREATE"
    menu_text = "Datum"
    tool_tip = ("Create a construction datum plane, axis, point or coordinate system, "
                "attached to the picked faces, edges, vertices, planes or datums, or "
                "placed on a world plane")
    KINDS = {"Plane": "plane", "Axis": "axis", "Point": "point", "Coordinate system": "lcs"}

    def Activated(self):  # pragma: no cover
        from .options_host import OptionField, show_options
        refs, document = _picked_datum_refs()
        choices = (DATUM_PICKED, "World")
        mode_labels = tuple(label for label, _ in DATUM_MODES)
        body_name = None
        for entry in FoamGui.Selection.getSelectionEx():
            parent = entry.Object.getParentGeoFeatureGroup()
            if entry.Object.TypeId == "PartDesign::Body":
                body_name = body_name or entry.Object.Name
            elif parent is not None and parent.TypeId == "PartDesign::Body":
                body_name = body_name or parent.Name
        in_body = body_name is not None
        fields = (
            OptionField("kind", "Datum", "choice", "Plane", tuple(self.KINDS)),
            OptionField("reference", "Attach to", "choice", DATUM_PICKED if refs else "World", choices,
                        help="The references below, or World: placed on the plane below", remember=False),
            # A2-02: the references are picked while Datum is open, in order.
            OptionField("references", "References", "pick", tuple(refs), kinds=("Face", "Edge", "Vertex", "Body"),
                        help="Faces, edges, vertices, origin planes or datums the datum attaches to"),
            OptionField("mode", "Mode", "choice",
                        datum_inferred_mode(list(refs), document), mode_labels,
                        help="How the plane is built from the picks; Auto infers it", remember=False),
            OptionField("plane", "Plane", "choice", "XY", ("XY", "XZ", "YZ"), remember=False),
            OptionField("axis", "Axis", "choice", "Z", ("X", "Y", "Z"),
                        help="Direction of a placed axis, or the local axis Rotation turns a plane about",
                        remember=False),
            # W7-X35 (BUG-2446): the placement values describe one datum on its picks, like Mode; remembered, the
            # last Offset shifted the next Midplane or Three-points plane off the picks it was inferred from.
            OptionField("offset", "Offset", "length", 0.0,
                        help="Shift along the attached reference's normal, or a World plane's normal",
                        remember=False),
            OptionField("angle", "Angle", "angle", 0.0,
                        help="Angle from the first plane, about the picked edge or axis", remember=False),
            OptionField("rotation", "Rotation", "angle", 0.0,
                        help="Turn the plane about its local Axis", remember=False),
            OptionField("flip", "Flip", "bool", False, help="Reverse the plane's normal", remember=False),
            OptionField("parameter", "Position along curve", "number", 0.0,
                        minimum=0.0, maximum=1.0,
                        help="0 at the start of the curve, 1 at its end", remember=False),
            # BUG-026: a World datum is placed at a position; offset is for an
            # attached one (the plane handler refuses both together).
            OptionField("position_x", "Position X", "length", 0.0, remember=False),
            OptionField("position_y", "Position Y", "length", 0.0, remember=False),
            OptionField("position_z", "Position Z", "length", 0.0, remember=False),
            OptionField("body", "In PartDesign Body", "bool", in_body,
                        help="Create a PartDesign datum in the picked solid's Body "
                             "(adopting a Part solid); untick for a Part datum"),
            OptionField("size", "Display size", "length", 0.0, minimum=0.0, group="Display",
                        help="Side of the drawn plane; 0 fits it to the picked face or geometry"),
            OptionField("name", "Name", "text", "", group="Advanced", remember=False,
                        help="Name of the datum; blank: DatumPlane, DatumAxis, ..."),
        )

        def params(values):
            return datum_create_params(*datum_picked(values), body_name)

        def apply(values):
            def select_created(result):
                if result is not None and result.succeeded and result.created:
                    FoamGui.Selection.clearSelection()
                    FoamGui.Selection.addSelection(FoamApp.ActiveDocument.Name,
                                                      result.created[-1].identifier)

            return invoke_then(self.operation_id, select_created, **params(values))
        dock = show_options(
            "Datum", "Construction datum", fields, apply,
            preview=lambda values: preview(self.operation_id, **params(values)),
            instructions=(
                tr("Pick faces, edges, vertices, origin planes or datums first, then choose "
                "Datum: Mode infers the plane from the picks (override it to choose). "
                "Offset and Angle can be typed or dragged; Done creates it.")),
                prompt=tr("Pick the references, then choose the datum type."))
        if dock is not None:
            kind_widget = dock._foamcad_fields["kind"][0]
            reference_widget = dock._foamcad_fields["reference"][0]
            references_widget = dock._foamcad_fields["references"][0]
            mode_widget = dock._foamcad_fields["mode"][0]
            mode_touched = [False]

            def update_datum_fields(*_):
                placed = reference_widget.currentText() == "World"
                visible = datum_field_visibility(kind_widget.currentText(), placed,
                                                 mode_widget.currentText())
                for name, shown in visible.items():
                    dock._foamcad_show_field(name, shown)
                dock._foamcad_show_field("references", not placed)

            def reinfer_mode(*_):
                if not mode_touched[0]:
                    picks = [ref for ref in references_widget.text().split(", ") if ref.strip()]
                    mode_widget.setCurrentText(datum_inferred_mode(picks, document))

            def follow_references(text):
                # A picked reference attaches the datum; clearing every one places it on World.
                reference_widget.setCurrentText(DATUM_PICKED if text.strip() else "World")
                reinfer_mode()

            mode_widget.activated.connect(lambda *_: mode_touched.__setitem__(0, True))
            reference_widget.currentIndexChanged.connect(reinfer_mode)
            references_widget.textChanged.connect(follow_references)
            kind_widget.currentIndexChanged.connect(update_datum_fields)
            reference_widget.currentIndexChanged.connect(update_datum_fields)
            mode_widget.currentIndexChanged.connect(update_datum_fields)
            update_datum_fields()
        return dock


class EditDatum(_FoamCADCommand):
    operation_id = "CAD.DATUM.EDIT"
    menu_text = "Move/Rotate Datum"
    tool_tip = ("Move the selected datum along its normal and/or rotate it about a hinge: "
                "its own X or Y axis, a picked edge, a datum line or a world axis")

    def Activated(self):  # pragma: no cover
        from .options_host import OptionField, show_options
        target = selected_datum()
        if target is None:
            user_error(tr("[FoamCAD] %s: select one datum (plane, axis, point or coordinate "
                       "system); pick a hinge edge together with it\n") % tr(self.menu_text))
            return None
        document = FoamApp.ActiveDocument
        straight = list(straight_refs(_picked_refs("Edge", skip=(target.Name,))))
        lines = [o.Name for o in document.Objects
                 if o is not target and o.TypeId in DATUM_LINE_TYPES]
        choices, hinges, default = datum_hinge_choices(
            straight, lines, line_datum=target.TypeId in DATUM_LINE_TYPES)
        # W7-X35 (BUG-2446): one edit of one datum; remembered, the last move's Distance was applied again with the
        # next turn about an edge
        fields = (
            OptionField("distance", "Distance", "length", 0.0,
                        help="Move along the datum's normal (an axis moves along its direction)", remember=False),
            OptionField("angle", "Rotate by", "angle", 0.0, help="Turn about the Hinge", remember=False),
            OptionField("hinge", "Hinge", "choice", default, choices,
                        help="Rotation axis: the datum's own axis, an edge picked with the datum, "
                             "a datum line or origin axis, or a world axis", remember=False),
            OptionField("flip", "Flip", "bool", False, help="Turn the datum over (reverse its normal)",
                        remember=False),
        )

        def params(values):
            return datum_edit_params(target.Name, values, hinges)

        def apply(values):
            def reselect(result):
                if result is not None and result.succeeded:
                    FoamGui.Selection.clearSelection()
                    FoamGui.Selection.addSelection(document.Name, target.Name)

            return invoke_then(self.operation_id, reselect, **params(values))
        return show_options(
            "Datum Edit", tr("Move/Rotate datum {Label}").format(Label=str(getattr(target, "Label", target.Name))),
            fields, apply,
            preview=lambda values: preview(self.operation_id, **params(values)),
            instructions=(
                tr("Distance moves the datum along its normal; Rotate by turns it about the Hinge. "
                "To hinge on an edge, pick the edge together with the datum before opening this "
                "tool. Done is one undo step; Cancel leaves the datum unchanged.")),
                prompt=tr("Type a distance to move the datum, or an angle to turn it."))


class FeatureBrowser(_FoamCADCommand):
    """Open the Facade-backed parametric feature browser (7.7, GP0)."""

    #: Read-only, and gated on the same GUI availability as any query.
    operation_id = "CAD.MEASURE"
    menu_text = "Feature Browser"
    tool_tip = ("List the document's features and their editable parameters. The arrow opens Model "
                "Workflow (saved model steps), Edit Stack, Suppress and the roll-back commands.")

    def Activated(self):  # pragma: no cover
        from .panel import show_feature_browser_panel

        show_feature_browser_panel()


class WorkflowHistory(_FoamCADCommand):
    operation_id = "CAD.MEASURE"
    menu_text = "Model Workflow"
    tool_tip = "Edit, replay or restore saved model steps (recorded history and agent recipes)."

    def Activated(self):
        from .workflow_panel import show
        return show(session(FoamApp.ActiveDocument))


class CreationPanel(_FoamCADCommand):
    """Open exact-entry primitive creation without silently creating a box."""

    operation_id = "CAD.PRIMITIVE.CREATE"
    menu_text = "Exact..."
    tool_tip = "Open exact-entry primitive creation options"
    icon_key = "primitives"

    def Activated(self):  # pragma: no cover
        from .panel import show_creation_panel

        show_creation_panel("box")  # i18n-ok: primitive kind


class SectionPanel(_FoamCADCommand):
    """Open the section view/edit surface already backed by the Facade."""

    operation_id = "DIRECT.SECTION_EDIT"
    menu_text = "Section"
    tool_tip = "Open section view and section-edit options"
    icon_key = "sectionmode"

    def Activated(self):  # pragma: no cover
        from .panel import show_section_panel

        show_section_panel()




# ---------------------------------------------------------- direct editing
#
# 5.2's Direct Edit workspace. 2.4: SpaceClaim is an interaction benchmark, not
# a parity claim, and it must not appear in a user-visible string -- so these
# tooltips describe what the tool does, not what it resembles.
#
# Selection is read from the GUI here because that is interaction, not business
# logic. What a face *means* is still decided behind the Facade.


def _selected_faces():
    """Face indices the user has picked, as 1-based ints.

    Returns (object, [indices]) or (None, []). FoamCAD reports a sub-element as
    "FaceN"; the handlers take the index.
    """
    selection = FoamGui.Selection.getSelectionEx()
    if not selection:
        return None, []

    first = selection[0]
    indices = [
        int(name[4:])
        for name in first.SubElementNames
        if name.startswith("Face")
    ]
    return first.Object, indices


def _by_object(entries, prefix):
    """``[(object, [1-based indices])...]`` for the sub-elements named ``<prefix>N``, one entry per object.

    ``entries`` are selection entries (``.Object``, ``.SubElementNames``). An object with no such
    sub-element is left out; the callers that must refuse it compare the count themselves.
    """
    groups = []
    for entry in entries:
        indices = [int(name[len(prefix):]) for name in entry.SubElementNames if name.startswith(prefix)]
        if not indices:
            continue
        for obj, found in groups:
            if obj.Name == entry.Object.Name:
                found.extend(index for index in indices if index not in found)
                break
        else:
            groups.append((entry.Object, indices))
    return groups


def _pick_set():  # pragma: no cover - GUI
    """PLAN-027 B (systemic item 1): the one pick set of the current selection (`pick_set.PickSet`)."""
    from .pick_set import PickSet

    return PickSet.from_selection(FoamGui.Selection.getSelectionEx())


def refuse_unused(tool, picks, refs, reason, hint=""):
    """Refuse in plain words, naming the picks *refs* a tool will not use; the text is noted for an open form
    that re-ran this command on a Ctrl+click (options_host shows it on its target line). Returns the text."""
    from .pick_set import not_used_text, note_refusal

    text = note_refusal(not_used_text(tool, picks.shown(refs), reason, hint))
    user_error("[FoamCAD] %s\n" % text)
    return text


def _selected_faces_by_object():
    """Picked faces grouped by object, in selection order: ``[(object, [faces])...]``.

    ``_selected_faces`` reads the first object only, which is right for the tools that act on one
    body; Offset Face and Fill act on every object that has picked faces (PLAN-016 4.2.1).
    """
    return _by_object(FoamGui.Selection.getSelectionEx(), "Face")


def _selected_edges_by_object():
    """Picked edges grouped by object, in selection order: ``[(object, [edges])...]``."""
    return _by_object(FoamGui.Selection.getSelectionEx(), "Edge")


def _solid_edges_by_object(command):
    """Edges picked on two or more solids: ``(targets, refused)``.

    ``targets`` is ``[(object, [edges])...]``, or [] when this is not a several-body pick (one
    object, or a curve beside the solid as the Fillet hold line). ``refused`` is True when a
    message was shown because some selected object has no picked edge.
    """
    entries = FoamGui.Selection.getSelectionEx()
    groups = _selected_edges_by_object()
    if len(groups) < 2 or not all(
            getattr(getattr(obj, "Shape", None), "Solids", None) for obj, _edges in groups):
        return [], False
    if len(entries) > len(groups):
        user_error(
            tr("[FoamCAD] %s: every selected body needs picked edges; %d of %d selected objects have none\n")
            % (command.menu_text, len(entries) - len(groups), len(entries))
        )
        return [], True
    return groups, False


def batch_steps(items):
    """CAD.BATCH steps for ``[(operation, params), ...]``: one step per item, ids ``s1``, ``s2`` ..."""
    return [{"id": "s%d" % number, "operation": operation, "params": params}
            for number, (operation, params) in enumerate(items, 1)]


def invoke_each(items, dispatcher=None):
    """Run one operation per target: the operation itself for one target, else one CAD.BATCH.

    A batch is one facade transaction, so several objects change in one undo step and a failing
    step rolls every one back. ``dispatcher`` is ``invoke`` (the default) or ``preview``.
    """
    dispatcher = dispatcher or invoke
    items = list(items)
    if len(items) == 1:
        operation, params = items[0]
        return dispatcher(operation, **params)
    return dispatcher("CAD.BATCH", steps=batch_steps(items))


def _remap_after(operation, **params):
    """`invoke` that runs Remap Names once the command has committed (it may end later, in a worker; 2D.2)."""
    def remap(result):
        if result is not None and result.succeeded:
            FoamGui.runCommand("FoamCAD_RemapNames")

    return invoke(operation, then=remap, **params)


def _object_count_word(groups, noun):
    return tr("%d %s on %d bodies") % (sum(len(found) for _obj, found in groups), noun, len(groups))


class _FaceCommand(_FoamCADCommand):
    """A direct tool driven by picked faces."""

    def _require_faces_by_object(self):
        """``[(object, [faces])...]`` for the faces picked on one or several bodies, or [].

        Refuses (and says so) when some selected object has no picked face, so a body selected
        whole beside a face is never silently skipped.
        """
        groups = _selected_faces_by_object()
        if not groups:
            obj, faces = self._require_faces()
            return [(obj, faces)] if obj is not None else []
        entries = [entry for entry in FoamGui.Selection.getSelectionEx()]
        if len(entries) > len(groups):
            user_error(
                tr("[FoamCAD] %s: every selected body needs picked faces; %d of %d selected objects have none\n")
                % (tr(self.menu_text), len(entries) - len(groups), len(entries))
            )
            return []
        return groups

    default_distance = Quantity(5.0, "mm")
    #: PLAN-027 B (BUG-3869 family): how many picks on objects other than the edited body the tool takes for a
    #: role of its own (Replace Face's target face: 1); None: the command reads them itself (Sweep Pull's path).
    #: Any further pick is refused by name, never dropped in silence.
    other_picks = 0

    def _many_bodies(self):
        """PLAN-027 B (BUG-3781, BUG-3963): ``[(object, [faces])...]`` when faces are picked on two or more
        bodies, None when they are on one; [] after a refusal (a body selected whole beside the faces)."""
        if len(_selected_faces_by_object()) < 2:
            return None
        return self._require_faces_by_object()

    def _open_many(self, targets, tool_id, field, request):  # pragma: no cover - GUI
        """One form for faces on several bodies: ``request(obj, faces, values)`` per body, run as one CAD.BATCH
        (one undo step), as Offset Face does; preview is for one body."""
        from .options_host import show_options

        show_options(
            tool_id, self.menu_text, (field,),
            lambda values: invoke_each(many_requests(targets, values, request)),
            instructions=tr("%s change together, one undo step. Preview is available for one body.") %
                         _object_count_word(targets, "faces").capitalize(),
            prompt=tr("%s change together. Type the value.") % _object_count_word(targets, "faces").capitalize(),
        )

    def _require_faces(self):
        obj, faces = _selected_faces()
        if obj is None:
            if _arm_tool(self):  # P2: arm and wait for a pick
                return None, []
            user_error(
                tr("[FoamCAD] %s: select one or more faces\n") % tr(self.menu_text)
            )
            return None, []
        if not faces:
            names = FoamGui.Selection.getSelectionEx()[0].SubElementNames
            user_error(tr("[FoamCAD] %s: %s\n") % (tr(self.menu_text), tr(no_face_reason(names))))
            return None, []
        picks = _pick_set()
        unused = one_body_unused(picks, obj.Name, self.other_picks)
        if unused:
            refuse_unused(self.menu_text, picks, unused, one_body_reason(self.menu_text),
                          "Run it on each body in turn")
            return None, []
        return obj, faces


def one_body_unused(picks, edited, allowed=0) -> list:
    """PLAN-027 B: the picks a one-body tool on *edited* will not use: every pick on another object beyond the
    *allowed* ones its own roles take (None: no check). ``picks`` is a `pick_set.PickSet`."""
    if allowed is None:
        return []
    return picks.others(edited)[int(allowed):]


def pull_unused(picks, edited, has_faces) -> list:
    """PLAN-027 B: the picks Pull on *edited* will not use. With faces picked, a straight edge picked first on
    another object is the pull direction (SpaceClaim's Alt-click); every other pick off *edited* is unused."""
    others = picks.others(edited)
    if has_faces and others and others[0].rpartition(".")[2].startswith("Edge"):
        others = others[1:]
    return others


def pull_unused_hint(picks, unused) -> str:
    """What to use instead: Offset Face / Fill take faces on several bodies, Fillet / Chamfer edges."""
    leaves = [str(ref).rpartition(".")[2] for ref in unused]
    if leaves and all(leaf.startswith("Edge") for leaf in leaves):
        return tr("Pull each body in turn, or use Fillet or Chamfer for edges on several bodies")
    if len(leaves) == 1 and leaves[0].startswith("Face"):
        # BUG-3916: a second face picked first is most often the face to pull up to; say how the tool takes it
        return tr("To pull up to {face}, select only the face to pull, open Pull, click in Up to and pick {face}; "
                  "to pull both bodies, pull each in turn, or use Offset Face or Fill"
                  ).format(face=picks.shown(unused)[0])
    if leaves and all(leaf.startswith("Face") for leaf in leaves):
        return tr("Pull each body in turn, or use Offset Face or Fill for several bodies")
    return tr("Pull each body or sketch in turn")


def pull_many_faces(entries) -> list:
    """BUG-3951: ``[(object, [faces])...]`` when only faces are picked and they lie on two or more bodies, else [].
    Pull then moves every picked face by the distance, one undo step, as SpaceClaim's Pull does with faces of
    several bodies; pre-selected and armed first (the Ctrl+click re-runs the command) reach the same form."""
    order, faces = [], {}
    for entry in entries or ():
        obj, subs = entry.Object, [str(name) for name in (entry.SubElementNames or ())]
        if not subs or not all(name.startswith("Face") and name[4:].isdigit() for name in subs):
            return []
        if "Sketch" in str(getattr(obj, "TypeId", "")):
            return []
        if obj.Name not in faces:
            order.append(obj)
            faces[obj.Name] = []
        faces[obj.Name] += [int(name[4:]) for name in subs if int(name[4:]) not in faces[obj.Name]]
    return [(obj, faces[obj.Name]) for obj in order] if len(order) > 1 else []


def pull_many_requests(targets, distance) -> list:
    """BUG-3951: one request per ``(name, faces, surface kinds)``: flat faces pull, cylinders change radius, any
    other face is offset; each moves by *distance* along its own normal, as one Pull of that body would."""
    requests = []
    for name, faces, kinds in targets:
        operation = ("DIRECT.PULL.PLANAR" if kinds and all(kind == "Plane" for kind in kinds)
                     else "DIRECT.PULL.CYLINDRICAL" if kinds and all(kind == "Cylinder" for kind in kinds)
                     else "DIRECT.OFFSET.FACE")
        requests.append((operation, {"base": name, "faces": list(faces), "distance": distance}))
    return requests


def many_requests(targets, values, request) -> list:
    """PLAN-027 B: ``[(operation, params)...]``, one per ``(object, faces)`` target; pure."""
    return [request(obj, faces, values) for obj, faces in targets]


def one_body_reason(tool) -> str:
    return tr("%s acts on one body at a time") % tr(tool)
def whole_object_pick(entries) -> bool:
    """BUG-3707: whether the selection is whole objects only (no face, edge or vertex picked), each with a
    placement: Move then moves them as bodies (Move Body) instead of refusing "select faces"."""
    entries = list(entries or ())
    return bool(entries) and all(not tuple(getattr(e, "SubElementNames", ()) or ())
                                 and hasattr(getattr(e, "Object", None), "Placement") for e in entries)


def no_face_reason(sub_element_names) -> str:
    """BUG-2838: why a pick with no face does not run a face tool: edges or vertices, else the whole object."""
    leaves = [str(name).split(".")[-1] for name in sub_element_names or ()]
    if any(leaf.startswith(("Edge", "Vertex")) for leaf in leaves):
        return "pick faces, not edges or vertices"
    return "select faces, not the whole object"


def reference_choices(obj) -> tuple:
    """BUG-3783: the Reference object choices of Move: an empty first entry, then every other placed object.

    The field defaults to "" (no reference); without "" among the choices the combo showed its first item, an
    unrelated body (K01_box, or K02_cyl when K01_box is the target), as if it were the reference. BUG-3563: hidden
    objects (a fuse's inputs, helper curves, origin axes) are not offered (`commands_direct.shown_names`)."""
    from .commands_direct import shown_names  # noqa: PLC0415 - commands_direct imports this module

    return ("",) + shown_names(obj.Document, obj, "Placement")


class Select(_FoamCADCommand):
    operation_id = "DIRECT.SELECT"
    menu_text = "Select"
    tool_tip = "Report the current selection and expand it by intent"

    def Activated(self):  # pragma: no cover
        obj, faces = _selected_faces()
        if obj is None:
            user_error(tr("[FoamCAD] select a face\n"))
            return
        from .options_host import OptionField, show_options

        seed = faces[0] if faces else 1
        fields = (
            OptionField("intent", "Power intent", "choice", "Single", (
                "Single", "Tangent chain", "Coplanar", "Same radius", "Holes",
            )),
            OptionField("selection_rules", "Open Selection Rules dock", "bool", False),
            OptionField("save_selection", "Save selection as set", "bool", False),
        )

        def run(values):
            intent = {
                "Single": "single", "Tangent chain": "tangent_chain",
                "Coplanar": "coplanar", "Same radius": "same_radius",
                "Holes": "all_holes",
            }[values["intent"]]
            selection_rules = bool(values.get("selection_rules"))
            save_selection = bool(values.get("save_selection"))

            def reflect(result):
                _reflect_selection(obj, result)
                show_result_in_inspect("Select", result, "Selection intent result")
                if selection_rules:
                    FoamGui.runCommand("FoamCAD_DirectSelectByRule")
                if save_selection:
                    FoamGui.runCommand("FoamCAD_SaveSelection")

            return invoke_then(self.operation_id, reflect, target=obj.Name, seed=seed, intent=intent)

        show_options(
            "Select", "Select", fields, run,
            instructions=tr("Choose a governed power intent; results reflect into the 3D selection."),
            prompt=tr("Choose what to select, then Done."),
        )


def _selection_stamp():  # pragma: no cover - GUI
    """What is picked now, so a finished power selection can tell the user has picked something else (BUG-2424)."""
    return frozenset((entry.Object.Document.Name, entry.Object.Name, name)
                     for entry in FoamGui.Selection.getSelectionEx()
                     for name in (tuple(getattr(entry, "SubElementNames", ()) or ()) or ("",)))


def _reflect_selection(obj, result):  # pragma: no cover - GUI
    if not result or not result.artifacts:
        return
    payload = result.artifacts[0].payload
    FoamGui.Selection.clearSelection()
    for reference in payload.get("faces", ()):
        FoamGui.Selection.addSelection(obj.Document.Name, obj.Name, reference)


def selection_intent_summary(payload) -> str:
    """What a power selection found, in words (BUG-356).

    The facade always returns the seed, so "only the seed" is the no-match case
    for every intent but a hole seed that is itself the one hole.
    """
    faces = list(payload.get("faces") or ())
    intent = payload.get("intent", "")
    seed = payload.get("seed", "")
    kinds = [str(kind) for kind in (payload.get("surface_types") or ())]
    if intent in ("same_radius", "all_holes") and "cylinder" not in [k.lower() for k in kinds]:
        what = ("a cylindrical seed face" if intent == "same_radius"
                else "an internal cylindrical face (hole)")
        return ("No match: %s needs %s; the seed %s is %s."
                % ("Same Radius" if intent == "same_radius" else "Holes", what, seed,
                   "/".join(kinds) or "not cylindrical"))
    if len(faces) <= 1 and intent in ("tangent_chain", "coplanar"):
        return ("No match: no other face is %s %s; only the seed is selected."
                % ("tangent to" if intent == "tangent_chain" else "coplanar with", seed))
    word = "face" if len(faces) == 1 else "faces"
    shown = ", ".join(faces[:12]) + (", ..." if len(faces) > 12 else "")
    return "%d %s selected: %s\nReflected into the 3D selection." % (len(faces), word, shown)


class _SelectByIntent(_FoamCADCommand):
    """Power selection (6.1, 7.1): pick one face, get the set that shares an
    engineering meaning with it."""

    operation_id = "DIRECT.SELECT"
    intent = "single"

    def Activated(self):  # pragma: no cover
        obj, faces = _selected_faces()
        if obj is None or not faces:
            user_error(
                tr("[FoamCAD] %s: select a seed face\n") % tr(self.menu_text)
            )
            return
        stamp = _selection_stamp()

        def show(result):
            if _selection_stamp() != stamp:  # BUG-2424: picked something else while it ran: theirs wins
                user_message(tr("[FoamCAD] %s: the selection changed while it ran; its result was not applied\n")
                             % tr(self.menu_text))
                return
            if result and result.artifacts:
                # Reflect the expansion back into the GUI so the user can act on it.
                _reflect_selection(obj, result)
                summary = selection_intent_summary(result.artifacts[0].payload)
                show_result_in_inspect(self.menu_text, result, summary)
                user_message("[FoamCAD] %s: %s\n" % (tr(self.menu_text), summary.splitlines()[0]))
            elif result is not None:
                show_result_in_inspect(self.menu_text, result, "No selection: the operation did not run")

        invoke_then(self.operation_id, show, target=obj.Name, seed=faces[0], intent=self.intent)


def tangent_seed_kind(faces, edges) -> str:
    """P24-W4CELLS-004: what Select Tangent grows from: picked faces win, else picked edges, else nothing."""
    return "face" if faces else ("edge" if edges else "")


def _select_tangent_edges(obj, edges, title):  # pragma: no cover - GUI
    """The edge form of Select Tangent: the selection becomes the tangent-continuous edge chain through the
    picked edges (the chain a fillet blends along). Selection only: no document edit, no undo step."""
    from foamcad.cad.fillet_suite import tangent_chain

    chain = sorted(tangent_chain(obj.Shape, edges))
    FoamGui.Selection.clearSelection()
    for index in chain:
        FoamGui.Selection.addSelection(obj.Document.Name, obj.Name, "Edge%d" % index)
    user_message(tr("[FoamCAD] %s: %d edges selected\n") % (tr(title), len(chain)))  # Edge Loop's words


class SelectTangent(_SelectByIntent):
    menu_text = "Select Tangent Chain"
    tool_tip = "Grow the selection through tangent-continuous faces"
    intent = "tangent_chain"

    def Activated(self):  # pragma: no cover - GUI
        # P24-W4CELLS-004: the mini toolbar and the edge menu offer Tangent for an edge; it refused
        # "select a seed face".
        _obj, faces = _selected_faces()
        groups = _selected_edges_by_object()
        if tangent_seed_kind(faces, groups) == "edge":
            obj, edges = groups[0]
            _select_tangent_edges(obj, edges, self.menu_text)
            return
        super().Activated()


class SelectCoplanar(_SelectByIntent):
    menu_text = "Select Coplanar"
    tool_tip = "Select every face lying in the same plane as the seed"
    intent = "coplanar"


class SelectSameRadius(_SelectByIntent):
    menu_text = "Select Same Radius"
    tool_tip = "Select every cylindrical face of the same radius as the seed"
    intent = "same_radius"


class SelectHoles(_SelectByIntent):
    menu_text = "Select Holes"
    tool_tip = "Select every internal cylindrical face"
    intent = "all_holes"


def _support_object(value):
    if not value:
        return None
    if isinstance(value, tuple) and len(value) == 2 and not isinstance(value[0], (list, tuple)):
        return value[0]
    if isinstance(value, list) and len(value) >= 1:
        candidates = []
        for item in value:
            cand = item[0] if isinstance(item, tuple) and len(item) >= 1 else item
            if cand is not None and not any(cand is c or (getattr(cand, "Name", None) is not None and getattr(cand, "Name", None) == getattr(c, "Name", None)) for c in candidates):
                candidates.append(cand)
        if len(candidates) == 1:
            return candidates[0]
    return None


def _picked_round(shape, index):
    """The radius of face `index` when it is a round (a blend in the prep recogniser's sense), else None.

    A blend chain holds blends only, so testing the picked face alone gives what `_blend_chains(shape)` would say
    about it, without classifying every face of the body at Pull open (90-98 ms of GUI-thread time on the
    2172-face pavilion, PLAN-021 2A.4).
    """
    import math  # noqa: PLC0415

    from foamcad.prep.handlers import _blend_radius, _full_turn, _tangent_neighbours  # noqa: PLC0415

    face = shape.Faces[index - 1]
    if type(face.Surface).__name__ == "Cone":  # BUG-3630: a drafted corner round, between two planar walls
        from foamcad.direct.drafted_round import drafted_round_radius  # noqa: PLC0415

        return drafted_round_radius(shape, index)
    radius = _blend_radius(face)
    if radius is None:
        return None
    if type(face.Surface).__name__ == "Cylinder":
        u0, u1, _v0, _v1 = face.ParameterRange
        if u1 - u0 >= math.pi - 1e-6 or _full_turn(shape, face):
            return None
    face_index = {other.hashCode(): i for i, other in enumerate(shape.Faces, start=1)}
    return radius if len(_tangent_neighbours(shape, index, face_index)) >= 2 else None


def pull_targets(document):
    """BUG-3675: the bodies Pull's Join/Cut "Target body" offers: shown objects of one solid that are not a feature
    inside a PartDesign Body (the Body stands for its features). The list held every Pad, Pocket and Chamfer of a
    Body and every hidden boolean operand, by internal name."""
    from foamcad.cad.history import body_of

    return tuple(o.Name for o in document.Objects
                 if hasattr(o, "Shape") and len(o.Shape.Solids) == 1 and body_of(o) is None
                 and getattr(getattr(o, "ViewObject", None), "Visibility", True))


def _default_pull_target(obj, targets):
    """Infer one safe target from sketch attachment or an unambiguous model."""
    from foamcad.cad.history import body_of

    support_obj = _support_object(getattr(obj, "Support", None))
    if support_obj is None:
        support_obj = _support_object(getattr(obj, "AttachmentSupport", None))
    for candidate in (support_obj, obj):  # BUG-3675: a feature inside a Body is offered as its Body
        for named in (candidate, body_of(candidate) if candidate is not None else None):
            if getattr(named, "Name", "") in targets:
                return named.Name
    return targets[0] if len(targets) == 1 else ""


PULL_DIRECTIONS = ("Face normal", "X", "Y", "Z", "Reference")


def _pull_option_params(values):
    """Map the Pull dock's option fields to facade parameters (TI-A-23).

    Only options that differ from a blind pull along the face normal are
    passed, so a plain Pull stays a Direct Edit Stack offset.
    """
    extra = {}
    if values.get("symmetric"):
        extra["symmetric"] = True
    if values.get("through_all"):
        extra["through_all"] = True
    thickness = values.get("thickness")
    if thickness is not None and float(getattr(thickness, "value", thickness)) > 1e-12:
        extra["thickness"] = thickness
    direction = values.get("direction") or "Face normal"
    if direction == "Reference":
        # PLAN-021 3A: a cleared Direction reference pick returns the pull to the face normal.
        reference = str(values.get("direction_ref") or "").strip()
        if reference:
            extra["direction"] = reference
    elif direction != "Face normal":
        extra["direction"] = direction
    return extra


def pull_flipped(values):
    """PLAN-021 3A: "Reverse direction" next to the Direction box pulls the other way along it (the sign of the
    distance), so a picked reference stays associative while the side flips. A copy of ``values``. PLAN-037: the box
    is hidden for Face normal, where the sign of the distance says the side, so it is not used there."""
    values = dict(values)
    if (values.get("direction_flip") and values.get("direction") != "Face normal"
            and values.get("distance") is not None):
        distance = values["distance"]
        values["distance"] = (type(distance)(-distance.value, distance.unit) if hasattr(distance, "unit")
                              else -float(distance))
    values.pop("direction_flip", None)
    return values


def _face_ref(ref, label):
    """("Obj", N) of an "Obj.FaceN" pick; ValueError naming the box otherwise."""
    name, _, sub = str(ref or "").strip().partition(".")
    if not name or not sub.startswith("Face") or not sub[4:].isdigit():
        raise ValueError(tr("%s needs a face: pick it in the %s box") % (label, label))
    return name, int(sub[4:])


def pull_up_to_params(values, base, faces, mode="Planar"):
    """Pull with its Up to box filled (BUG-2339, PLAN-021 3A): the request, or ValueError naming the clash.

    A face pull becomes `DIRECT.PULL.UP_TO` (any target face, offset, Result); a sketch-region pull ends at the
    face (`end_condition='up_to_face'`). ``values['result_policy']`` is already the facade token.
    """
    target, target_face = _face_ref(values.get("up_to"), tr("Up to"))
    clashes = [tr(label) for key, label in (("symmetric", "Both sides (distance each way)"), ("through_all", "Through all"))
               if values.get(key)]
    for key, label in (("thickness", "Wall thickness"), ("draft", "Draft angle")):
        number = values.get(key)
        if number is not None and abs(float(getattr(number, "value", number))) > 1e-12:
            clashes.append(tr(label))
    if (values.get("direction") or "Face normal") != "Face normal":
        clashes.append(tr("Direction"))
    if clashes:
        raise ValueError(tr("Up to does not combine with %s: clear it, or clear the Up to box") % ", ".join(clashes))
    policy = values.get("result_policy") or "modify"
    if policy == "copy_face":
        raise ValueError(tr("Up to does not copy a face: choose another Result, or clear the Up to box"))
    offset = values.get("up_to_offset")
    has_offset = offset is not None and abs(float(getattr(offset, "value", offset))) > 1e-12
    if mode == "Sketch region":
        if has_offset:
            raise ValueError(tr("a sketch-region Pull ends on the face itself: set Offset from face to 0"))
        payload = {"base": base, "end_condition": "up_to_face", "up_to_face": "%s.Face%d" % (target, target_face),
                   "result_policy": policy}
        operation = "DIRECT.PULL.SKETCH_REGION"
    else:
        # BUG-3916: a target face that was also pre-selected is the Up to face, not a face to pull
        faces = [face for face in faces if (base, face) != (target, target_face)] or list(faces)
        payload = {"base": base, "faces": list(faces), "target": target, "target_face": target_face,
                   "result_policy": policy}
        if has_offset:
            payload["offset"] = offset
        operation = "DIRECT.PULL.UP_TO"
    if policy in ("join", "cut") and values.get("target_body"):
        payload["target_body"] = values["target_body"]
    if policy == "new_component":
        payload["component_name"] = values.get("component_name") or "Component"
    return operation, payload


def _sketch_start_length():
    """BUG-3214: the distance a Pull on a sketch region opens at (`PullSketchRegion.default_length`, mm)."""
    from .commands_direct import PullSketchRegion
    return float(PullSketchRegion.default_length.value)


def pull_direction_edge(entries, base, faces):
    """The edge picked with Pull's faces that sets its direction (SpaceClaim's Alt-click), as "Obj.EdgeN", or "".

    BUG-3702: a straight edge lying in the plane of the first face (a pick left over from a chamfer) cannot pull
    it ("The pull direction lies in the face plane"); it is passed over, so the face pulls along its normal."""
    for entry in entries:
        for name in entry.SubElementNames:
            if not name.startswith("Edge"):
                continue
            try:
                edge = entry.Object.Shape.getElement(name)
                normal = base.Shape.Faces[faces[0] - 1].normalAt(0, 0)
                along = edge.Vertexes[-1].Point - edge.Vertexes[0].Point
                if (type(edge.Curve).__name__ in ("Line", "LineSegment") and along.Length > 1e-9
                        and abs(along.normalize().dot(normal)) < 1e-6):
                    continue
            except Exception:  # noqa: BLE001 - the facade judges an edge this cannot read
                pass
            return "%s.%s" % (entry.Object.Name, name)
    return ""


def pull_edge_mode(edges, faces, is_sketch):
    """Whether a Pull pick rounds or chamfers edges: edges alone on a solid. A face picked with a straight edge
    pulls along that edge (SpaceClaim's Alt-click direction); BUG-3775: a sketch's line pulls its region."""
    return bool(edges) and not faces and not is_sketch


def pull_open_curve(shape, edges, is_sketch) -> bool:
    """M7 O1: whether a Pull pick is an open curve to sweep into a surface (SpaceClaim/Discovery pull a line into a
    surface). A body with no faces (a 3D curve, a line, a polyline) picked whole or by its edges; a sketch whose
    picked lines (all of them when it is picked whole) lie on no closed loop. A closed sketch loop still pulls its
    region (BUG-3775) and an edge of a solid still rounds."""
    if shape is None or shape.isNull() or not shape.Edges or shape.Faces:
        return False
    if not is_sketch:
        return True
    picked = [shape.Edges[i - 1] for i in edges if 0 < i <= len(shape.Edges)] or list(shape.Edges)
    closed = [wire for wire in shape.Wires if wire.isClosed()]
    return not any(edge.isSame(other) for edge in picked for wire in closed for other in wire.Edges)


#: M7 O1: Pull's directions for an open curve; "Curve normal" is the sketch's plane (or the curve's own plane).
CURVE_PULL_DIRECTIONS = ("Curve normal", "X", "Y", "Z")


def curve_pull_vector(obj, shape, choice, flip=False):
    """M7 O1: the unit world direction an open curve is pulled along for the Direction ``choice``.

    Curve normal: a sketch's plane normal; else the plane of a planar curve; a straight line (no plane of its own)
    or a non-planar curve goes up Z, or along X when it lies along Z. ``flip`` turns it round."""
    import FoamApp

    axes = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
    if choice in axes:
        vector = FoamApp.Vector(*axes[choice])
    elif "Sketch" in str(getattr(obj, "TypeId", "")):
        vector = obj.getGlobalPlacement().Rotation.multVec(FoamApp.Vector(0, 0, 1))
    else:
        from foamcad.cad.surface_create import plane_normal
        ends = [v.Point for v in shape.Vertexes]
        along = max((b - a for a in ends for b in ends), key=lambda d: d.Length)
        straight = along.Length > 1e-9 and all(
            (e.valueAt(e.FirstParameter + (e.LastParameter - e.FirstParameter) * t / 4) - ends[0])
            .cross(along).Length <= 1e-6 * along.Length ** 2 for e in shape.Edges for t in range(5))
        try:  # a straight line lies in every plane through it: plane_normal would pick one at random
            vector = FoamApp.Vector(0, 0, 1) if straight else FoamApp.Vector(*plane_normal(shape))
        except Exception:  # noqa: BLE001 - a 3D curve has no plane: the world up
            vector = FoamApp.Vector(0, 0, 1)
        if straight and abs(FoamApp.Vector(along).normalize().dot(vector)) > 1 - 1e-6:
            vector = FoamApp.Vector(1, 0, 0)  # a line up Z sweeps along X
        if max(vector, key=abs) < 0:  # a fitted plane's normal has either sign: up, or toward +X/+Y
            vector = vector * -1
    vector.normalize()
    return vector * -1 if flip else vector


def curve_pull_request(obj, edges, values, vector):
    """M7 O1: ``(operation, params)`` of Pull on an open curve: CAD.SURFACE.PROFILE extruded along ``vector``
    (a unit tuple) by Distance, or Distance each way with Both sides. A negative distance pulls the other way."""
    distance = values["distance"]
    length = float(getattr(distance, "value", distance))
    unit = None if isinstance(vector, str) else [c * (-1 if length < 0 else 1) for c in vector]
    reverse = isinstance(vector, str) and (length < 0) != bool(values.get("direction_flip"))
    length = abs(length)
    profile = ["%s.Edge%d" % (obj.Name, i) for i in edges] if edges else obj.Name
    if isinstance(vector, str):  # BUG-5136: a reference keeps its name, so the surface follows it
        unit = vector
    params = {"profile": profile[0] if isinstance(profile, list) and len(profile) == 1 else profile,
              "kind": "extrude", "direction": unit,
              "length": type(distance)(2 * length if values.get("symmetric") else length, distance.unit)
              if hasattr(distance, "unit") else (2 * length if values.get("symmetric") else length)}
    if values.get("symmetric"):
        params["symmetric"] = True
    if reverse:
        params["reversed"] = True
    name = str(values.get("name") or "").strip()
    if name:
        params["name"] = name
    return "CAD.SURFACE.PROFILE", params


def curve_pull_fields(directions, best, size="distance"):  # pragma: no cover - GUI
    """M7 O1, PLAN-037: the height (field ``size``), sides and direction of a Pull into a surface: the card of an open
    curve, and Action Surface of an edge."""
    from .options_host import OptionField

    return (
        OptionField(size, "Distance", default=_sketch_start_length(), minimum=-1e6,
                    help="Height of the surface swept from the curve; negative pulls the other way"),
        OptionField("symmetric", "Both sides (distance each way)", "bool", False,
                    help="Sweep the distance to both sides of the curve"),
        OptionField("direction", "Direction", "choice", best, tuple(directions) + ("Reference",), remember=False,
                    help="Curve normal: the sketch's plane (or the curve's own plane); or a world axis"
                    if size == "distance" else
                    "The way the surface leaves the edge: square to a face beside it or to the plane of a curved "
                    "edge, or a world axis"),
        # BUG-5136: another edge (or a line, or a planar face) gives the direction, and the surface follows it
        OptionField("direction_ref", "Direction reference", "pick", "", kinds=("Edge", "Face"), limit=1,
                    takes_unarmed_pick=False,
                    help="Pick a straight edge or a planar face (its normal) in the view; the surface follows it"),
        OptionField("direction_flip", "Reverse direction", "bool", False,
                    help="Sweep the other way along the direction"),
    )


def reference_way(text):
    """BUG-5136: the world direction of a picked Direction reference, or None while it names none."""
    from foamcad.direct.pull_result import resolve_direction

    try:
        return resolve_direction(FoamApp.ActiveDocument, str(text or "").strip())
    except Exception:  # noqa: BLE001 - nothing picked, or a curved pick: the operation says why
        return None


def run_curve_pull(obj, edges, values, vector, dispatcher, size="distance"):
    """M7 O1: sweep ``obj``'s ``edges`` along the world ``vector`` by the field ``size`` through ``dispatcher``."""
    from foamcad.cad.partdesign import container_frame
    from foamcad.facade import CommandResult, LifecycleState

    if abs(float(getattr(values[size], "value", values[size]))) < 1e-12:
        from .preview import clear
        clear()
        state = LifecycleState.COMMITTED if dispatcher is invoke else LifecycleState.PLANNED
        return CommandResult(state, "CAD.SURFACE.PROFILE", message=tr("No change"))
    if values.get("direction") == "Reference":
        unit = str(values.get("direction_ref") or "").strip()
        if not unit:
            raise ValueError(tr("Pick a straight edge or a planar face as the Direction reference"))
    else:
        # PLAN-037: the operation reads its direction in the frame of the profile's shape, a turned part's its own
        unit = tuple(container_frame(obj).Rotation.inverted().multVec(vector))
    operation, payload = curve_pull_request(obj, edges, dict(values, distance=values[size]), unit)
    return dispatcher(operation, **payload)


def wire_curve_pull(dock, vector, size="distance"):  # pragma: no cover - GUI
    """M7 O1: the arrow of the field ``size`` drags along the way the surface is swept, ``vector(direction, flip)``."""
    from .manipulator import choice_box

    boxes = dock._foamcad_fields
    direction = choice_box(boxes["direction"][0])
    reference = boxes["direction_ref"][0]
    start = direction.currentText()

    def way():
        flip = boxes["direction_flip"][0].isChecked()
        picked = reference_way(reference.text()) if direction.currentText() == "Reference" else None
        if picked is not None:
            return picked * -1 if flip else picked
        chosen = direction.currentText()
        return vector(start if chosen == "Reference" else chosen, flip)

    def show_reference(*_):
        # an edge Pull hides Direction with its other Surface fields under Edge round and Chamfer
        action = boxes.get("mode")
        surface = action is None or choice_box(action[0]).currentText() == "Surface"
        dock._foamcad_show_field("direction_ref", surface and direction.currentText() == "Reference")

    def follow_reference(text):
        wanted = "Reference" if text.strip() else start  # a pick selects Reference; clearing goes back
        if (direction.currentText() == "Reference") != (wanted == "Reference"):
            direction.setCurrentIndex(direction.findText(wanted))
        picked_handle = getattr(dock, '_foamcad_handle', None)
        if picked_handle is not None:
            picked_handle.rebuild()  # the arrow follows the picked reference

    dock._foamcad_pull_size = size
    dock._foamcad_pull_vector = way
    direction.currentIndexChanged.connect(show_reference)
    reference.textChanged.connect(follow_reference)
    if "mode" in boxes:
        choice_box(boxes["mode"][0]).currentIndexChanged.connect(show_reference)
    show_reference()
    handle = getattr(dock, '_foamcad_handle', None)
    if handle is not None:
        boxes["direction_flip"][0].toggled.connect(lambda *_: handle.rebuild())
        handle.rebuild()


def edge_surface_source(obj, edges, path=None):
    """PLAN-037: ``(source, shape)`` for a surface pulled out of the picked ``edges`` of ``obj``: the object whose
    edges have the same numbers and are the ones on screen, and its shape in world coordinates; ``(None, None)``
    when there is none. ``path`` is the pick as made: ``(object, "Link.Edge3")``.

    A feature of a Body stands for the Body: the surface then sits outside it, where the edge is, and follows the
    features after it too. A linked copy keeps its own place."""
    from foamcad.cad.assembly_mates import reference_shape
    from foamcad.cad.partdesign import container_frame, to_world
    from .open_part import chain, is_occurrence

    top, sub = path or (obj, "")
    links = [link for link in chain(top, sub) if is_occurrence(link)]
    source = links[-1] if links else view_pick_body(obj, True)
    if source.Document is not top.Document:
        return None, None
    shape = source.Shape if container_frame(source).isIdentity() else to_world(source, source.Shape)
    seen = reference_shape(None, (top, (sub,))) if links else to_world(obj, obj.Shape).Edges[edges[0] - 1]
    if len(shape.Edges) < max(edges) or (shape.Edges[edges[0] - 1].CenterOfMass - seen.CenterOfMass).Length > 1e-6:
        return None, None
    return source, shape


def pull_distance_label(edge_mode, round_radius) -> str:
    """The Pull card's size field label. BUG-4264: an edge pick rounds or chamfers by a size above 0 (since
    23329ab67d); the field said the Hole/Fillet "Radius / setback", so a refused -3.7 read as another tool's."""
    return tr("Pull size") if edge_mode else tr("Radius") if round_radius else tr("Distance")


def pull_open_edge(shape, edges) -> bool:
    """BUG-5134: whether a picked edge is an open one (one face meets it, no seam): it cannot be rounded."""
    for index in edges:
        edge = shape.Edges[index - 1]
        faces = {face.hashCode(): face for face in shape.ancestorsOfType(edge, type(shape.Faces[0]))
                 } if shape.Faces else {}
        if len(faces) == 1 and not edge.isSeam(next(iter(faces.values()))):
            return True
    return False


def pull_default_mode(is_sketch, edge_mode, surfaces, is_round=False, open_edge=False):
    """The Pull card's action for a pick: `surfaces` are the picked faces' surface kinds in pick order, `is_round`
    whether the first is a recognised round. BUG-2442: a face no other Pull action takes (a cone, sphere, torus or
    freeform face, alone or with flat ones) is offset along its own normal, never refused at the click."""
    if is_sketch:
        return "Sketch region"
    if edge_mode:
        return "Surface" if open_edge else "Edge round"
    if surfaces and is_round:
        return "Round radius"
    if surfaces and surfaces[0] == "Cylinder":
        return "Cylindrical radius"
    if any(kind != "Plane" for kind in surfaces):
        return "Offset face"
    return "Planar"


def pull_whole_body(faces, edges, is_sketch) -> bool:
    """PLAN-027 B3 (BUG-3562): a pick with no face, no edge and no sketch (a body picked whole, or the result a
    kept-open Pull re-finds after its commit) has no Pull action: it opened a Planar card that could only refuse,
    "Planar Pull requires selected faces", in red after a successful commit. Pull waits for a pick instead."""
    return not (faces or edges or is_sketch)


def linked_group_copy(obj) -> bool:
    """BUG-3625: a pattern (or mirror) copy in its Symmetry / Pattern group holds one solid per copy, but a pick on
    it is an edit of the group's source (ADR-DM-001, foamcad.cad.linked_edit): Pull must not stop it with the
    one-solid split offer. The facade carries the pick to the source, or says why it cannot."""
    from foamcad.cad import relation_group as rg

    group = rg.group_of(obj)
    source = rg.source_of(obj) if group is not None else None
    return source is not None and source is not obj and rg.group_of(source) is group


def round_edge_fields(shape, edges):  # pragma: no cover - GUI
    """3-B (BUG-2764): the Round Edge options (Advanced group), as on the Fillet panel: round type, chordal
    width, conic distances and rho, vertex setback, hold line, radius rows, keep features, propagate, method,
    name. The Pull card's Radius field is the constant radius."""
    from . import fillet_stations as fs
    from .options_host import OptionField, scaled_default

    radius = scaled_default(1.0, shortest_edge(shape, edges), 0.25)
    least = min(0.0001, radius)
    group = "Advanced"
    return (
        OptionField("radius_mode", "Round type", "choice", "Constant", fs.EDGE_ROUND_MODES, group=group,
                    remember=False,
                    help="Constant: the Radius (radius rows give other edges their own); Chordal width: the "
                         "straight width of the blend; Conic: two distances and a rho; Hold line: the round "
                         "touches a curve picked beside it"),
        OptionField("width", "Chordal width", default=2 * radius, minimum=least, group=group,
                    help="Straight distance between the blend's two contact edges"),
        OptionField("distance1", "Distance 1", default=radius, minimum=least, group=group,
                    help="Setback along the lower-numbered face of each edge"),
        OptionField("distance2", "Distance 2", default=2 * radius, minimum=least, group=group,
                    help="Setback along the other face"),
        OptionField("rho", "Rho", "number", 0.0, minimum=0.0, maximum=0.99, group=group,
                    help="Conic shape: 0 circular, 0.5 parabola, below elliptic, above hyperbolic"),
        OptionField("setback", "Vertex setback", default=0.0, minimum=0.0, group=group,
                    help="Where three picked edges meet at a convex corner the round stops this far short of "
                         "the vertex (0 = the rounds meet at the vertex)"),
        OptionField("hold_line", "Hold line", "pick", "", kinds=("Edge", "Body"), limit=1, group=group,
                    takes_unarmed_pick=False,
                    help="The curve (or one edge of it) on a face beside the edge that the round touches"),
        OptionField("radius_rows", "Radius rows", "text", "", group=group,
                    help="Other radii for some edges, as edges:radius separated by ';', e.g. 1,2:3; 4:5.5"),
        OptionField("keep_features", "Keep features", "pick", (), kinds=("Face",), group=group,
                    takes_unarmed_pick=False,
                    help="Faces of a boss, rib or pad the round must not cut into"),
        OptionField("propagate", "Propagate along tangent edges", "bool", True, group=group,
                    help="Round the edges tangent to the picked ones as well; off refuses a pick that does "
                         "not cover the whole tangent chain"),
        OptionField("method", "Method", "choice", fs.METHODS[0], fs.METHODS, group=group,
                    help="Edge: Part's fillet. Rolling ball: concave edge loops, a constant radius"),
        OptionField("name", "Name", "text", "", group=group, remember=False,
                    help="Name of the new round, chamfer or surface; blank keeps the default"),
    )


#: PLAN-037: the height of the surface pulled out of an edge; the round keeps its own size in "distance".
EDGE_SURFACE_SIZE = "surface_distance"


def _wire_round_edge(dock):  # pragma: no cover - GUI
    """3-B (BUG-2764): Round Edge shows the options of the chosen round type; Chamfer shows only Name. PLAN-037:
    Surface shows its own distance, sides and direction."""
    from . import fillet_stations as fs

    action = dock._foamcad_fields["mode"][0]
    kind = dock._foamcad_fields["radius_mode"][0]

    def update(*_):
        rounding = action.currentText() == "Edge round"
        surface = action.currentText() == "Surface"
        shown = set(fs.EDGE_ROUND_FIELDS.get(kind.currentText(), ())) if rounding else set()
        for name in fs.EDGE_ROUND_ALL:
            dock._foamcad_show_field(name, name in shown)
        for name in ("radius_mode", "keep_features", "propagate", "method"):
            dock._foamcad_show_field(name, rounding)
        for name in ("distance", "promote"):
            dock._foamcad_show_field(name, not surface)
        for name in (EDGE_SURFACE_SIZE, "symmetric", "direction", "direction_flip"):  # wire_curve_pull: its reference
            dock._foamcad_show_field(name, surface)

    action.currentIndexChanged.connect(update)
    kind.currentIndexChanged.connect(update)
    update()


def mark_edge_pull(dock):
    """BUG-4091: an edge Pull opens at its declared Action (Edge round) every time. The edge it rounded or chamfered
    is gone after a commit, so a kept-open edge Pull goes back to targeting (as Fillet and Chamfer do), and a pick
    that applies it and moves on does not carry the Action to the next edge."""
    dock._foamcad_rearm_after_commit = True
    dock._foamcad_per_run = set(getattr(dock, "_foamcad_per_run", None) or ()) | {"mode"}


class Pull(_FaceCommand):
    operation_id = "DIRECT.PULL.PLANAR"
    menu_text = "Pull"
    tool_tip = (
        "Pull the selected faces along their normal (a curved face is offset). Positive adds "
        "material, negative removes it. Faces on several bodies are pulled together by the "
        "distance, one undo step (no live preview for several bodies)."
    )

    def Activated(self):  # pragma: no cover
        selected = FoamGui.Selection.getSelectionEx()
        if not selected:
            if _arm_tool(self):  # P2: arm and wait for a pick
                return
            user_error(tr("[FoamCAD] Pull: select faces, edges, or a closed sketch\n"))
            return
        many = pull_many_faces(selected)
        if many:  # BUG-3951: faces on several bodies, by either route: every body is pulled, one undo step
            self._open_many_pull(many)
            return
        obj = selected[0].Object
        faces = [int(name[4:]) for name in selected[0].SubElementNames if name.startswith("Face")]
        edges = [int(name[4:]) for name in selected[0].SubElementNames if name.startswith("Edge")]
        # PLAN-016 4.2.1: Pull stays one body, and says so. PLAN-027 B (BUG-3951, 3962, 3966): every pick on
        # another body (faces, edges, a second sketch) is named, by either route, never dropped in silence.
        picks = _pick_set()
        unused = pull_unused(picks, obj.Name, bool(faces))
        if unused:
            refuse_unused("Pull", picks, unused, one_body_reason("Pull"), pull_unused_hint(picks, unused))
            return
        is_sketch = "Sketch" in str(getattr(obj, "TypeId", ""))
        if any(obj.Shape.Edges[i - 1].Degenerated for i in edges):  # BUG-5174
            user_error(tr("[FoamCAD] Pull: the picked edge is a single point, the tip of a dome or a cone; "
                          "pick an edge that has a length\n"))
            return
        if pull_open_curve(getattr(obj, "Shape", None), edges, is_sketch):  # M7 O1: a line pulls into a surface
            self._open_curve_pull(obj, edges)
            return
        if pull_whole_body(faces, edges, is_sketch):  # BUG-3562: wait for a face, edge or sketch pick
            if _arm_tool(self):
                return
            user_error(tr("[FoamCAD] Pull: pick faces, edges or a closed sketch, not a whole body\n"))
            return
        from .commands_ux import offer_split_for_multi_solid  # D-10
        if faces and not is_sketch and not linked_group_copy(obj) and offer_split_for_multi_solid(obj):
            return
        # A face picked together with a straight edge pulls along that edge
        # (SpaceClaim's Alt-click direction); edges alone round or chamfer.
        edge_mode = pull_edge_mode(edges, faces, is_sketch)
        direction_ref = pull_direction_edge(selected, obj, faces) if faces else ""
        surfaces = [] if is_sketch else [type(obj.Shape.Faces[i - 1].Surface).__name__ for i in faces]
        # IA-A-09: a picked round (the prep recogniser's blend chain) resizes.
        round_radius = None
        if surfaces and surfaces[0] != "Plane":
            round_radius = _picked_round(obj.Shape, faces[0])
        # BUG-2442: a curved face no other action takes opens this card as an offset along its own normal.
        default_mode = pull_default_mode(is_sketch, edge_mode, surfaces, round_radius is not None,
                                         edge_mode and pull_open_edge(obj.Shape, edges))
        from .options_host import OptionField, show_options

        modes = (("Edge round", "Chamfer", "Surface") if edge_mode
                 else ("Round radius", "Offset face") if round_radius and surfaces[0] == "Cone"  # BUG-3630
                 else ("Round radius", "Cylindrical radius") if round_radius else (default_mode,))
        fields = (
            OptionField("distance", pull_distance_label(edge_mode, round_radius),
                        # BUG-3214: a sketch region opens at the Sketch Region tool's starting length (10 mm)
                        default=1.0 if edge_mode else round_radius or (_sketch_start_length() if is_sketch else 0.0),
                        minimum=0.0001 if edge_mode else -1e6,
                        help="Pull on an edge rounds or chamfers it by this size (above 0); to remove material "
                             "from a face, pull the face" if edge_mode else ""),
            OptionField("mode", "Action", "choice", default_mode, modes,
                        help="Edge round and Chamfer change the body; Surface sweeps the edges into a separate "
                             "surface and leaves the body as it is" if edge_mode else ""),
        )
        if edge_mode:  # 3-B (BUG-2764): Round Edge takes every Fillet option an edge pick can
            surface_of, ways, best = self._edge_surface(obj, edges)
            fields += curve_pull_fields(ways, best, EDGE_SURFACE_SIZE) + round_edge_fields(obj.Shape, edges)

            def way(choice, flip):
                return ways[choice] * -1 if flip else ways[choice]
        if default_mode in ("Planar", "Sketch region"):
            targets = pull_targets(obj.Document)
            default_target = _default_pull_target(obj, targets)
            policies = ("Modify", "New body", "Join", "Cut", "New component")
            if default_mode == "Planar":
                policies += ("Copy face",)
            fields += (
                OptionField("result_policy", "Result", "choice", "Modify", policies,
                            help="Modify adds/removes material in the existing body. New body keeps the "
                            "pulled volume separate (no merge). Copy face (Ctrl-pull) leaves the body and "
                            "places a copy of the face at the distance. Applied only on Done."),
                OptionField("symmetric", "Both sides (distance each way)", "bool", False,  # D27 (BUG-3808)
                            help="Pull the distance to both sides of the face (symmetric)."),
                OptionField("no_merge", "No merge", "bool", False,
                            help="Keep the pulled volume as a separate body (Modify becomes New body)."),
                OptionField("target_body", "Target body", "choice", default_target,
                            ("",) + targets, remember=False),
                # BUG-2339 / A1-16: pull up to any face (planar at any angle, curved, another body), picked here.
                OptionField("up_to", "Up to", "pick", "", kinds=("Face",), limit=1,
                            help="Pick the face to pull up to (any shape, on any body); the distance is then "
                            "set by that face. Clear it to pull by the distance.",
                            takes_unarmed_pick=False),
                OptionField("up_to_offset", "Offset from face", "length", 0.0, minimum=-1e6,
                            help="Stop this far short of the Up to face (negative: past it)."),
                OptionField("component_name", "Component name", "text", "Component", group="Advanced"),
                OptionField("through_all", "Through all", "bool", False, group="Advanced",
                            help="Pull to the far side of every solid; the distance sign picks the side "
                            "(0 goes into the body)."),
                OptionField("thickness", "Wall thickness (thin)", "length", 0.0, minimum=0.0,
                            group="Advanced",
                            help="Non-zero pulls only a wall of this thickness inside the face boundary."),
                OptionField("direction", "Direction", "choice",
                            "Reference" if direction_ref else "Face normal", PULL_DIRECTIONS,
                            group="Advanced",
                            help="Pull along the face normal, a world axis, or a reference.", remember=False),
                # A1-16: the reference is picked in the view while Pull is open (a straight edge, or a planar
                # face for its normal); the facade keeps the reference, so the direction follows it.
                OptionField("direction_ref", "Direction reference", "pick", direction_ref,
                            kinds=("Edge", "Face"), limit=1, group="Advanced",
                            help="Pick a straight edge or a planar face (its normal) in the view; clearing "
                            "it returns to the face normal."),
                OptionField("direction_flip", "Reverse direction", "bool", False, group="Advanced",
                            help="Pull the other way along the chosen direction or reference."),
            )
        if default_mode in ("Planar", "Sketch region"):
            fields += (OptionField("draft", "Draft angle", "angle", 0.0, minimum=-89.0, maximum=89.0,
                                   help="Taper the pulled side walls; positive narrows the pulled end. "
                                   "Combines with every Result except Copy face, and with every "
                                   "option except Wall thickness.", group="Advanced"),)
        if default_mode == "Planar":  # 3-A: BUG-2762 (relations) and the key ledger (intent, seed, name)
            from .commands_direct import grow_fields, name_field, relation_fields
            # BUG-4224: Keep relations sits with the main options, not under the fold in Advanced
            fields += grow_fields(faces) + (name_field(),) + relation_fields(keep_group="")
        if "Cylindrical radius" in modes:  # BUG-3736: the switch the relation refusal names
            from .commands_direct import relation_fields
            fields += relation_fields(keep_group="")
        if default_mode == "Sketch region":  # AFU (BUG-3195): length2 and name of DIRECT.PULL.SKETCH_REGION
            from .commands_direct import name_field, second_side_field
            fields += (second_side_field(), name_field())
        fields += (OptionField("promote", "Promote result to parameter", "bool", False, group='Advanced'),)
        # BUG-4380: a face picked on a component whose part is in another file resolves to the part's feature
        # ('Chamfer' of the hinge's file). invoke maps it back through the selection, but an Up to pick has replaced
        # the selection by Done ("No object named 'Chamfer'"); the component is read now, as Move Face does (BUG-4118)
        from .commands_direct import picked_base
        from .open_part import picked_component
        base = picked_base(obj, picked_component(FoamGui.Selection.getSelectionEx("", 0)))

        def params(values):
            from .commands_direct import direct_extras, grow_params, refuse_extras
            values = pull_flipped(values)
            if 'result_policy' in values:
                values['result_policy'] = values['result_policy'].lower().replace(' ', '_')
                if values.pop('no_merge', False) and values['result_policy'] == 'modify':
                    values['result_policy'] = 'new_body'
                if values['result_policy'] not in ('join', 'cut') and values.get('target_body'):
                    values['target_body'] = ''  # PLAN-037: the box is hidden, so its last choice is not used
            mode = values["mode"]
            if mode in ("Planar", "Sketch region") and str(values.get("up_to") or "").strip():
                if mode == "Planar" and not faces:
                    raise ValueError(tr("Planar Pull requires selected faces"))
                refuse_extras(values, tr("a pull up to a face"))
                return pull_up_to_params(values, base, faces, mode)
            if mode == "Planar":
                if not faces:
                    raise ValueError(tr("Planar Pull requires selected faces"))
                extra = _pull_option_params(values)
                picked, direct = grow_params(values, faces), direct_extras(values)
                draft = values.get("draft")
                if draft is not None and abs(float(getattr(draft, "value", draft))) > 1e-12:
                    if values["result_policy"] == "modify" and not extra and not direct and "faces" in picked:
                        # A plain drafted pull stays a Direct Edit Stack node.
                        return "DIRECT.PULL.CONICAL", {"base": base, "faces": faces,
                                                       "distance": values["distance"], "taper": draft}
                    # With options or another Result it is a drafted PullResult tool.
                    extra["taper"] = draft
                payload = {"base": base, **picked, "distance": values["distance"]}
                payload.update({key: values[key] for key in ('result_policy', 'target_body', 'component_name')})
                payload.update(extra)
                payload.update(direct)
                return self.operation_id, payload
            if mode == "Offset face":
                return "DIRECT.OFFSET.FACE", {"base": base, "faces": faces, "distance": values["distance"]}
            if mode == "Cylindrical radius":
                if not faces:
                    raise ValueError(tr("Cylindrical radius requires selected cylindrical faces"))
                return "DIRECT.PULL.CYLINDRICAL", {"base": base, "faces": faces, "distance": values["distance"],
                                                   **direct_extras(values)}
            if mode == "Round radius":
                refuse_extras(values, tr("Round radius"))
                return "DIRECT.PULL.EDGE_ROUND", {"base": base, "faces": faces, "radius": values["distance"]}
            if mode == "Sketch region":
                from .commands_direct import sketch_region_params
                return "DIRECT.PULL.SKETCH_REGION", sketch_region_params(values, base)
            if not edges:
                raise ValueError(tr("Edge round requires selected edges"))
            from .fillet_stations import edge_round_request
            return edge_round_request(values, base, edges)

        def run(values, dispatcher):
            if values["mode"] == "Surface":
                if surface_of is None:
                    raise ValueError(tr("This edge belongs to a copy shown inside another component. Open the part "
                                        "(Open Part) and pull its edge there"))
                return run_curve_pull(surface_of, edges, values,
                                      None if values["direction"] == "Reference"  # BUG-5136: run_curve_pull reads it
                                      else way(values["direction"], bool(values.get("direction_flip"))), dispatcher,
                                      EDGE_SURFACE_SIZE)
            operation, payload = params(values)
            if (not edge_mode and not values.get('through_all') and not str(values.get('up_to') or '').strip()
                    and abs(float(values['distance'].value)) < 1e-12):
                from .preview import clear
                from foamcad.facade import CommandResult, LifecycleState
                clear()
                if dispatcher is invoke:  # BUG-4186: a commit that changes nothing, as Move body (D20): the host
                    # says "No change", adds no undo step and follows Keep tool open (it closed the tool in silence)
                    return CommandResult(LifecycleState.COMMITTED, operation, message=tr("No change"))
                return CommandResult(LifecycleState.PLANNED, operation,
                                     message=tr("At starting face - no change"))
            if dispatcher is not invoke:
                return dispatcher(operation, **payload)

            def promote(result):  # 2D.2: on the GUI thread once the (possibly routed) command has ended
                if (values.get("promote") and result.succeeded and result.created
                        and obj.Document is FoamApp.ActiveDocument):  # F-17-1: the command below takes the active one
                    created = result.created[-1].identifier
                    FoamGui.Selection.clearSelection()
                    FoamGui.Selection.addSelection(obj.Document.Name, created)
                    FoamGui.runCommand("FoamCAD_ParamBindDirectEdit")

            return invoke(operation, then=promote, **payload)  # a pending Receipt goes to options_host as it is

        dock = show_options(
            "Pull", "Pull", fields,
            lambda values: run(values, invoke),
            preview=lambda values: run(values, preview),
            instructions=tr("Distance is measured from the edge. Preview is uncommitted. Edge round and Chamfer change the body; Surface stays separate. Done accepts; Cancel discards.")
            if edge_mode else tr("Distance is measured from the starting face. Preview is uncommitted. Modify merges; New body stays separate. Done accepts; Cancel discards."),
            prompt=tr("Drag or type a distance from the edge.") if edge_mode else tr("Drag or type a distance from the face."),
        )
        if dock is not None and edge_mode:
            _wire_round_edge(dock)
            mark_edge_pull(dock)
            wire_curve_pull(dock, way, EDGE_SURFACE_SIZE)
        if dock is not None and 'result_policy' in dock._foamcad_fields:
            choice = dock._foamcad_fields['result_policy'][0]
            def update_target(*_):
                enabled = choice.currentText() in ('Join', 'Cut')
                dock._foamcad_show_field('target_body', enabled)
                dock._foamcad_show_field('component_name', choice.currentText() == 'New component')
            choice.currentIndexChanged.connect(update_target)
            update_target()
            direction = dock._foamcad_fields['direction'][0]
            reference = dock._foamcad_fields['direction_ref'][0]
            def update_direction(*_):
                dock._foamcad_show_field('direction_ref', direction.currentText() == 'Reference')
                dock._foamcad_show_field('direction_flip', direction.currentText() != 'Face normal')
            def follow_reference(text):
                # A picked reference selects Reference; clearing it goes back to the face normal.
                wanted = 'Reference' if text.strip() else 'Face normal'
                if (direction.currentText() == 'Reference') != (wanted == 'Reference'):
                    direction.setCurrentIndex(direction.findText(wanted))
            direction.currentIndexChanged.connect(update_direction)
            reference.textChanged.connect(follow_reference)
            update_direction()
            up_to = dock._foamcad_fields['up_to'][0]
            def update_up_to(*_):
                dock._foamcad_show_field('up_to_offset', bool(up_to.text().strip()))
            up_to.textChanged.connect(update_up_to)
            update_up_to()

    @staticmethod
    def _edge_surface(obj, edges):  # pragma: no cover - GUI
        """PLAN-037: ``(source, {direction: world vector}, best direction)`` for Action Surface on ``edges``."""
        from foamcad.cad.pick_anchor import edge_pull_directions

        entry = FoamGui.Selection.getSelectionEx("", 0)[0]
        sub = next(name for name in entry.SubElementNames if name.endswith("Edge%d" % edges[0]))
        source, shape = edge_surface_source(obj, edges, (entry.Object, sub))
        try:
            view = FoamGui.ActiveDocument.ActiveView.getViewDirection()
        except AttributeError:  # no 3D view in front
            view = None
        return (source,) + edge_pull_directions(obj.Shape if shape is None else shape, edges, view)

    def _open_curve_pull(self, obj, edges):  # pragma: no cover - GUI
        """M7 O1: Pull on an open line, curve or sketch sweeps it into a surface of the Distance (SpaceClaim's pull of
        a line): the arrow drags along the chosen direction, live preview, Esc cancels, Done/Enter is one undo step
        (CAD.SURFACE.PROFILE, kind extrude)."""
        from foamcad.cad.partdesign import to_world
        from .commands_direct import name_field
        from .options_host import OptionField, show_options

        shape = to_world(obj, obj.Shape)
        height, *others = curve_pull_fields(CURVE_PULL_DIRECTIONS, CURVE_PULL_DIRECTIONS[0])
        fields = (
            height,
            OptionField("mode", "Action", "choice", "Surface", ("Surface",),
                        help="An open curve becomes a surface (a closed sketch loop pulls into a solid)"),
            *others,
            name_field(noun=tr("surface")),
        )

        def vector(choice, flip):
            return curve_pull_vector(obj, shape, choice, flip)

        def run(values, dispatcher):
            return run_curve_pull(obj, edges, values,
                                  vector(values["direction"], bool(values.get("direction_flip"))), dispatcher)

        dock = show_options(
            "Pull", "Pull", fields,
            lambda values: run(values, invoke),
            preview=lambda values: run(values, preview),
            instructions=tr("An open line, curve or sketch is swept into a surface of the distance. Preview is "
                         "uncommitted. Done accepts; Cancel discards."),
            prompt=tr("Drag or type the height of the surface."),
        )
        if dock is not None:
            dock._foamcad_rearm_after_commit = True  # the next pick is another curve, as an edge Pull (BUG-4091)
            wire_curve_pull(dock, vector)

    def _open_many_pull(self, many):  # pragma: no cover - GUI
        """BUG-3951: one Distance for faces on several bodies, run as one CAD.BATCH (one undo step); 0 commits no
        change, as one body's Pull does (BUG-4186); preview is for one body, as Offset Face and Pull Up To."""
        from foamcad.facade import CommandResult, LifecycleState
        from .options_host import OptionField, show_options

        targets = [(obj.Name, faces, surface_kinds(obj.Shape, faces)) for obj, faces in many]

        def run(values, dispatcher):
            if abs(float(getattr(values["distance"], "value", values["distance"]))) < 1e-12:
                state = LifecycleState.COMMITTED if dispatcher is invoke else LifecycleState.PLANNED
                return CommandResult(state, self.operation_id, message=tr("No change"))
            if dispatcher is not invoke:
                return CommandResult(LifecycleState.PLANNED, self.operation_id, message=tr(
                    "Faces on %d bodies are pulled together on Done, one undo step; preview is for one body")
                    % len(targets))
            return invoke_each(pull_many_requests(targets, values["distance"]))

        show_options(
            "Pull", "Pull", (OptionField("distance", "Distance", default=0.0, minimum=-1e6),),
            lambda values: run(values, invoke),
            preview=lambda values: run(values, preview),
            instructions=tr("%s are pulled together by the distance, one undo step. Preview is available for one "
                         "body.") % _object_count_word(many, "faces").capitalize(),
            prompt=tr("%s are pulled together. Type the distance.") % _object_count_word(many, "faces").capitalize(),
        )


def coaxial_walls(obj, faces) -> list:
    """Face numbers other than `faces` that a Pull Radius of `faces` also resizes under the default relations."""
    try:
        from foamcad.direct import relations as rel

        model = rel.model_of_shape(obj.Shape)
        cyls = [model.cyl(int(f)) for f in faces]
        if model.skipped or not cyls or any(c is None or not c.full for c in cyls):
            return []
        plan = rel.propagate(model, radius_delta={c.id: 1.0 for c in cyls}, enabled=rel.default_enabled(model))
        if plan.conflicts:
            return []
        picked = {int(f) for f in faces}
        return sorted({f for cid in plan.cylinders for f in model.cylinders[cid].faces} - picked)
    except Exception:  # noqa: BLE001 - the disclosure is advisory; the handler stays the authority
        return []


class PullRadius(_FaceCommand):
    operation_id = "DIRECT.PULL.CYLINDRICAL"
    menu_text = "Pull Radius"
    tool_tip = "Change the radius of the selected cylindrical faces"

    def Activated(self):  # pragma: no cover
        obj, faces = self._require_faces()
        if obj is None:
            return
        from .options_host import OptionField, face_type_problem, show_options

        problem = face_type_problem(surface_kinds(obj.Shape, faces), ("Cylinder",), "Pull Radius")
        if problem:
            user_error("[FoamCAD] %s\n" % problem)
            return
        # BUG-1801: the handler keeps the inferred relations (coaxial, equal radius) and so resizes every wall
        # they tie to the picked one. Say which walls those are and let the user opt out.
        also = coaxial_walls(obj, faces)
        help_text = tr("Also resize the walls the model ties to the picked ones (coaxial or equal radius) so "
                       "the relation holds. Untick to resize only the picked faces.")
        if also:
            help_text = tr("Also resizes %s. ") % ", ".join("Face%d" % f for f in also) + help_text
        from .commands_direct import face_params, grow_fields, name_field, relation_fields

        # BUG-3418 / BUG-3329: Grow selection (intent, seed), Name and Relations to keep, as on Pull and Move
        fields = (
            OptionField("distance", "Radius change", default=1.0),
            OptionField("maintain_relations", "Apply to coaxial faces", "bool", True, help=help_text),
        ) + grow_fields(faces) + (name_field(), relation_fields()[1])
        instructions = (tr("Radius change is added to the picked walls. ")
                        + (tr("%s also resize with them (coaxial / equal radius); untick Apply to coaxial faces "
                           "to change only the picked ones.") % ", ".join("Face%d" % f for f in also)
                           if also else tr("No other wall is tied to them.")))
        show_options(
            "Pull", "Pull Radius", fields,
            lambda values: invoke_scheduled(self.operation_id, **face_params(obj.Name, faces, values, "distance")),
            preview=lambda values: preview(self.operation_id, **face_params(obj.Name, faces, values, "distance")),
            instructions=instructions,
            prompt=tr("Type the radius change.") + (" " + tr("%s also resize.") % ", ".join("Face%d" % f for f in also)
                                                 if also else ""),
        )


class MoveFace(_FaceCommand):
    operation_id = "DIRECT.MOVE.FACE"
    menu_text = "Move Face"
    # BUG-3908: what Move takes is said before the pick
    tool_tip = ("Move the selected planar faces, extending or trimming their neighbours, or a hole or boss by its "
                "wall; a curved face is changed with Pull or Offset Face")

    def Activated(self):  # pragma: no cover
        if selected_datum() is not None:  # a datum has no faces: Move edits it
            return FoamGui.runCommand("FoamCAD_EditDatum")
        if whole_object_pick(FoamGui.Selection.getSelectionEx()):
            # BUG-3707 / BUG-3557: a whole body or sketch picked is a request to move it, not a refusal
            return FoamGui.runCommand("FoamCAD_DirectMoveBody")
        from .options_host import OptionField, show_options

        many = self._many_bodies()
        if many is not None:  # BUG-3781: faces on several bodies all move by the distance, one undo step
            if many:
                self._open_many(many, "Move", OptionField("distance", "Distance", default=5.0),
                                lambda o, faces, values: (self.operation_id, {
                                    "base": o.Name, "faces": faces, "distance": values["distance"]}))
            return
        obj, faces = self._require_faces()
        if obj is None:
            return

        placement = obj.Placement
        # TI-A-24: a face can also tilt about X/Y/Z through its centre or a
        # straight edge picked with it; default to the axis most in its plane.
        edges = [str(n) for e in FoamGui.Selection.getSelectionEx() if e.Object is obj
                 for n in e.SubElementNames if str(n).startswith("Edge")]
        shape = obj.Shape
        try:  # BUG-2349: the picked face alone, not the whole Faces list
            normal = shape.getElement("Face%d" % faces[0]).normalAt(0, 0)
            in_plane = min("XYZ", key=lambda k: abs(normal["XYZ".index(k)]))
        except Exception:  # noqa: BLE001 - any face still accepts an explicit axis
            in_plane = "X"
        # IA-A-06: a picked hole or boss wall moves the whole feature.
        from foamcad.direct.handlers import is_feature_wall
        try:
            is_feature = is_feature_wall(shape, faces[0])
        except Exception:  # noqa: BLE001 - a face that cannot be read is no feature wall
            is_feature = False
        # BUG-3671: the face set can move along an axis, not only along each face's own normal
        from foamcad.direct.handlers import move_direction, round_neighbour_axes
        from .commands_direct import move_direction_choices, move_direction_param
        straight = []
        for name in edges:
            try:
                straight.append((name, move_direction(shape, name)))
            except Exception:  # noqa: BLE001 - a curved edge offers no direction
                pass
        try:
            round_axes = round_neighbour_axes(shape, faces)
        except Exception:  # noqa: BLE001 - no neighbour axes: the plain choices remain
            round_axes = []
        directions = move_direction_choices(straight, round_axes)
        # BUG-4094: a face picked on a component resolves to the part's own feature (in another file, its tip
        # 'PolarPattern001'); Target = Component moves the component the pick passed through, found now, as the
        # selection is gone by Done
        from .open_part import picked_component
        component = picked_component(FoamGui.Selection.getSelectionEx("", 0))
        fields = (
            OptionField("target", "Target", "choice", "Feature" if is_feature else "Face",
                        ("Face", "Feature", "Body", "Component") if is_feature
                        else ("Face", "Body", "Component"),
                        help="Feature moves, rotates or copies the picked hole or boss", remember=False),
            OptionField("copy", "Copy (keep original)", "bool", False, remember=False,
                        help="Or hold Ctrl as you start dragging an arrow"),
            OptionField("face_motion", "Face motion", "choice", "Translate", ("Translate", "Rotate")),
            OptionField("distance", "Distance", default=5.0),
            OptionField("direction", "Direction", "choice", "Normal", tuple(directions), remember=False,
                        help="Normal moves each face along its own normal. X/Y/Z, a picked straight edge or the "
                             "axis of a round face beside the picks moves every face that way by Distance, so "
                             "shoulders on a shaft move along it together; a face turned against the direction "
                             "loses material where one facing it gains."),
            OptionField("face_rotation", "Tilt by", "angle", 10.0, minimum=-89.0, maximum=89.0),
            OptionField("face_axis", "Tilt axis", "choice", edges[0] if edges else in_plane,
                        tuple(edges) + ("X", "Y", "Z"),
                        help="World X/Y/Z through the face centre, or a straight edge picked with the face",
                        remember=False),
            OptionField("position_x", "Position X", default=float(placement.Base.x)),
            OptionField("position_y", "Position Y", default=float(placement.Base.y)),
            OptionField("position_z", "Position Z", default=float(placement.Base.z)),
            OptionField("feature_x", "Move X", default=0.0),
            OptionField("feature_y", "Move Y", default=0.0),
            OptionField("feature_z", "Move Z", default=0.0),
            OptionField("rotation", "Rotate by", "angle", 0.0),
            OptionField("axis", "About axis", "choice", "Z", ("X", "Y", "Z"), remember=False),
            OptionField("frame", "Frame", "choice", "Local", ("Local", "World", "Reference"), remember=False),
            OptionField("reference", "Reference object", "choice", "", reference_choices(obj),
                        help="Object origin and axes used by Reference frame", remember=False),
        ) + tuple(OptionField("anchor_" + key, tr("Anchor offset") + " " + key.upper(), default=0.0,
                              help="Target-local pivot offset from its origin")
                  for key in ("x", "y", "z"))
        # 3-A: BUG-2762 (relations) and the key ledger (intent, seed, name) of DIRECT.MOVE.FACE
        from .commands_direct import direct_extras, grow_fields, grow_params, name_field, relation_fields
        fields += grow_fields(faces) + (name_field(),) + relation_fields()
        # ``extend`` is currently a presentation choice: the certified handler
        # always extends/trims adjacent faces and rejects unknown parameters.
        def params(values):
            values = dict(values)
            target = values.pop("target")
            values.pop("extend", None)
            from .commands_direct import picked_base
            base = picked_base(obj, component)  # BUG-4118: a face of a part in another file names its component
            if target == "Face":
                if values["face_motion"] == "Rotate":
                    return self.operation_id, {"base": base, **grow_params(values, faces),
                                               "rotation": values["face_rotation"],
                                               "axis": values["face_axis"], **direct_extras(values)}
                direction = move_direction_param(values.get("direction"))
                return self.operation_id, {"base": base, **grow_params(values, faces),
                                           "distance": values["distance"], **direct_extras(values),
                                           **({"direction": direction} if direction else {})}
            if target == "Feature":
                return self.operation_id, {
                    "base": base, "faces": faces[:1], "feature": True,
                    "translation": [values["feature_" + key] for key in ("x", "y", "z")],
                    "rotation": values["rotation"], "axis": values["axis"],
                    "copy": bool(values["copy"]), **direct_extras(values)}
            from .commands_direct import move_base
            position = [values["position_x"], values["position_y"], values["position_z"]]
            payload = {"base": move_base(target, obj, component), "position": position}
            rotation = values["rotation"]
            if getattr(rotation, "value", rotation):
                payload.update(rotation=rotation, axis=values["axis"], relative_rotation=True)
            payload["frame"] = values["frame"]
            if values["frame"] == "Reference":
                payload["reference"] = values["reference"]
            payload["anchor"] = [values["anchor_" + key] for key in ("x", "y", "z")]
            if values["copy"]:
                payload["copy"] = True
            operation = "DIRECT.MOVE.BODY" if target == "Body" else "DIRECT.MOVE.COMPONENT"
            return operation, payload

        def run(values, dispatcher):
            operation, payload = params(values)
            if payload.get("feature") and not any(
                    float(getattr(v, "value", v)) for v in payload["translation"] + [payload["rotation"]]):
                from foamcad.facade import CommandResult, LifecycleState
                return CommandResult(LifecycleState.PLANNED, operation,
                                     message=tr("Feature not moved yet - no change"))
            return dispatcher(operation, **payload)

        dock = show_options(
            "Move", "Move Face", fields,
            lambda values: run(values, invoke),
            preview=lambda values: run(values, preview),
            instructions=(tr("Face translates by a distance or tilts about an axis (Face motion); "
                          "Body/Component use an exact absolute placement.")),
            prompt=tr("Move or tilt a face; place a body or component."),
        )
        if dock is not None:
            dock._foamcad_move_directions = directions  # BUG-3671: the arrow turns to the chosen direction
            target_widget = dock._foamcad_fields['target'][0]
            motion_widget = dock._foamcad_fields['face_motion'][0]
            def update_move_fields(*_):
                face_mode = target_widget.currentText() == 'Face'
                feature_mode = target_widget.currentText() == 'Feature'
                rotate = motion_widget.currentText() == 'Rotate'
                dock._foamcad_show_field('face_motion', face_mode)
                dock._foamcad_show_field('distance', face_mode and not rotate)
                dock._foamcad_show_field('direction', face_mode and not rotate)
                dock._foamcad_show_field('face_rotation', face_mode and rotate)
                dock._foamcad_show_field('face_axis', face_mode and rotate)
                for key in ('feature_x', 'feature_y', 'feature_z'):
                    dock._foamcad_show_field(key, feature_mode)
                for key in ('rotation', 'axis', 'copy'):
                    dock._foamcad_show_field(key, not face_mode)
                for key in ('position_x', 'position_y', 'position_z',
                            'frame', 'reference', 'anchor_x', 'anchor_y', 'anchor_z'):
                    dock._foamcad_show_field(key, not face_mode and not feature_mode)
                for key in ('intent', 'seed'):
                    dock._foamcad_show_field(key, face_mode)
                for key in ('name', 'maintain_relations', 'relations'):
                    dock._foamcad_show_field(key, face_mode or feature_mode)
            target_widget.currentIndexChanged.connect(update_move_fields)
            motion_widget.currentIndexChanged.connect(update_move_fields)
            update_move_fields()
            from .commands_direct import bind_frame
            # BUG-3987: Position follows Frame / Reference / Anchor, as in Move Body; BUG-4094: of the component
            # when Target is Component
            def moved():
                return component if target_widget.currentText() == 'Component' and component else obj
            resync = bind_frame(dock, moved)
            last_target = [target_widget.currentText()]

            def target_changed(*_):
                if 'Component' in (last_target[0], target_widget.currentText()):
                    resync()
                last_target[0] = target_widget.currentText()
            target_widget.currentIndexChanged.connect(target_changed)


class OffsetFace(_FaceCommand):
    operation_id = "DIRECT.OFFSET.FACE"
    menu_text = "Offset Face"
    tool_tip = (
        "Offset the selected faces. Faces on several bodies are offset together "
        "in one undo step (no live preview for several bodies)"
    )

    def _activate_many(self, targets):  # pragma: no cover
        # BUG-2442: any face type; what the kernel cannot offset is refused by the operation with the reason
        from .options_host import OptionField, show_options

        def requests(values):
            return [(self.operation_id, dict(base=obj.Name, faces=faces, **values)) for obj, faces in targets]

        show_options(
            "Pull", "Offset Face", (OptionField("distance", "Offset", default=2.0),),
            lambda values: invoke_each(requests(values)),
            instructions=tr("%s are offset together, one undo step. Preview is available for one body.") %
                         _object_count_word(targets, "faces").capitalize(),
            prompt=tr("%s are offset together. Type the offset.") % _object_count_word(targets, "faces").capitalize(),
        )

    def Activated(self):  # pragma: no cover
        targets = self._require_faces_by_object()
        if not targets:
            return
        if len(targets) > 1:
            self._activate_many(targets)
            return
        obj, faces = targets[0]
        from .commands_direct import face_params, grow_fields, name_field
        from .options_host import OptionField, show_options

        # BUG-3418: Grow selection (intent, seed) and Name; several bodies keep the plain offset (one name each)
        show_options(
            "Pull", "Offset Face", (OptionField("distance", "Offset", default=2.0),) + grow_fields(faces)
            + (name_field(),),
            lambda values: invoke_scheduled(self.operation_id, **face_params(obj.Name, faces, values, "distance")),
            preview=lambda values: preview(self.operation_id, **face_params(obj.Name, faces, values, "distance")),
            prompt=tr("Type the offset for the picked faces."),
        )


class Fill(_FaceCommand):
    operation_id = "DIRECT.FILL.FACE_SET"
    menu_text = "Fill"
    tool_tip = (
        "Remove the selected faces and heal the solid. Faces on several bodies "
        "are filled together in one undo step (no live preview for several bodies)"
    )

    #: Variants that act on the picked faces of every body; a loop patch takes the body alone.
    MULTI_VARIANTS = ("Face set", "Holes", "Round")

    @classmethod
    def fields(cls, targets):
        """The Fill form's fields for `targets` ((object, faces) per body)."""
        from .commands_direct import grow_fields, name_field
        from .options_host import OptionField

        many = len(targets) > 1
        variants = cls.MULTI_VARIANTS if many else ("Face set", "Holes", "Round", "Loop patch")
        fields = (
            # BUG-3809: a chamfer is filled by Face set; the help says so where the variants are chosen
            OptionField("variant", "Variant", "choice", "Face set", variants,
                        help="Face set: removes the picked faces and extends their neighbours (a chamfer or a "
                             "chain of chamfer faces: Grow selection Chamfer chain takes the chain from one "
                             "face; a boss, a pocket). Holes: fills holes. Round: a fillet and "
                             "its tangent chain. Loop patch: a patch surface across a closed edge loop"),
            OptionField("remap", "Remap named regions after Apply", "bool", False),
        )
        # 3-A (BUG-2759 Fill half): intent, seed and name; grow from one face needs one body. BUG-3836: Grow
        # selection is in view, not under Advanced: a Fill that cannot heal asks for the whole feature
        if not many:
            fields += grow_fields(targets[0][1], group="")
        return fields + (name_field(),)

    def Activated(self):  # pragma: no cover
        targets = self._require_faces_by_object()
        if not targets:
            return
        from .commands_direct import grow_params
        from .options_host import show_options

        many = len(targets) > 1
        fields = self.fields(targets)

        def requests(values):
            selected = values["variant"]
            command_id = {
                "Face set": "DIRECT.FILL.FACE_SET",
                "Holes": "DIRECT.FILL.HOLE",
                "Round": "DIRECT.FILL.ROUND",
                "Loop patch": "DIRECT.FILL.LOOP_PATCH",
            }[selected]
            name = str(values.get("name") or "").strip()
            items = []
            for obj, faces in targets:
                params = {"base": obj.Name}
                if selected != "Loop patch":
                    params.update(grow_params(values, faces))
                elif grow_params(values, faces).get("intent"):
                    raise ValueError(tr("Grow selection: a loop patch takes the whole body"))
                if name:
                    params["name"] = name
                items.append((command_id, params))
            return items

        def run(values, dispatcher):
            if dispatcher is invoke and values.get("remap"):
                dispatcher = _remap_after  # 2D.2: the fill may run in a worker; remap once it has committed
            return invoke_each(requests(values), dispatcher)

        show_options(
            "Fill", "Fill", fields,
            lambda values: run(values, invoke),
            preview=None if many else (lambda values: run(values, preview)),
            instructions=(tr("Choose the certified fill variant. Preview changes no geometry.")
                          if not many else
                          tr("%s are filled together, one undo step. Preview is available for one body.")
                          % _object_count_word(targets, "faces").capitalize()),
            prompt=(tr("Remove the picked faces and close the gap.") if not many else
                    tr("%s are filled together, one undo step.") % _object_count_word(targets, "faces").capitalize()),
        )


class FillHole(_FoamCADCommand):
    operation_id = "DIRECT.FILL.HOLE"
    menu_text = "Fill Holes"
    tool_tip = (
        "Remove holes and heal the solid. With faces selected, fills those; "
        "otherwise fills every internal cylindrical face."
    )

    def Activated(self):  # pragma: no cover
        obj, faces = _selected_faces()
        if obj is None:
            if _arm_tool(self):  # P2: arm and wait for a pick
                return
            user_error(tr("[FoamCAD] select a solid or its holes\n"))
            return
        # 3-A (key ledger): a panel for intent, seed and name; Done (Enter) fills, as the click did before
        from .commands_direct import grow_fields, grow_params, name_field
        from .options_host import show_options

        def params(values):
            out = {"base": obj.Name, **(grow_params(values, faces) if faces else {})}
            name = str(values.get("name") or "").strip()
            return dict(out, name=name) if name else out

        show_options(
            "Fill", self.menu_text, (grow_fields(faces, group="") if faces else ()) + (name_field(),),  # BUG-3836
            lambda values: invoke_scheduled(self.operation_id, **params(values)),
            preview=lambda values: preview(self.operation_id, **params(values)),
            instructions=(tr("Fills the picked holes") if faces else tr("Fills every internal cylindrical hole of %s")
                          % obj.Label) + tr(". Done fills; Grow selection grows a picked face."),
            auto_apply=True,
            prompt=tr("Fill the picked holes.") if faces else tr("Fill every internal cylindrical hole of %s.") % obj.Label,
        )


class FillRound(_FaceCommand):
    operation_id = "DIRECT.FILL.ROUND"
    menu_text = "Fill Round"
    tool_tip = "Remove the selected fillet or its tangent chain"

    def Activated(self):  # pragma: no cover
        obj, faces = self._require_faces()
        if obj is None:
            return
        # 3-A (key ledger): a panel for intent, seed and name; it opens on the tangent chain of the first pick,
        # what the click did before, and Done (Enter) removes it
        from .commands_direct import grow_fields, grow_params, name_field
        from .options_host import show_options

        def params(values):
            out = {"base": obj.Name, **grow_params(values, faces)}
            name = str(values.get("name") or "").strip()
            return dict(out, name=name) if name else out

        show_options(
            "Fill", self.menu_text,
            grow_fields(faces, ("Tangent chain", "Picked faces"), "Tangent chain", group="") + (name_field(),),
            lambda values: invoke_scheduled(self.operation_id, **params(values)),
            preview=lambda values: preview(self.operation_id, **params(values)),
            instructions=tr("Tangent chain removes the whole round the seed face belongs to; Picked faces only "
                         "the faces picked. Done removes it."),
            auto_apply=True,
            prompt=tr("Remove the picked round: its whole chain, or the picked faces only."),
        )


class SuppressEdit(_FoamCADCommand):
    operation_id = "DIRECT.STACK.SUPPRESS"
    menu_text = "Suppress Edit"
    tool_tip = "Skip the selected direct edit without deleting it"

    def Activated(self):  # pragma: no cover
        selection = FoamGui.Selection.getSelection()
        if not selection:
            user_error(tr("[FoamCAD] select a direct edit\n"))
            return
        target = selection[0]
        suppressed = not bool(getattr(target, "Suppressed", False))
        invoke(self.operation_id, target=target.Name, suppressed=suppressed)


class ShowStack(_FoamCADCommand):
    """List a direct edit's lineage (7.7).

    Read-only, and it reads the same data the Facade exposes rather than
    walking the document itself.
    """

    operation_id = "DIRECT.SELECT"
    menu_text = "Show Edit Stack"
    tool_tip = "List the direct edits applied to the selected body, down to its base"

    def Activated(self):  # pragma: no cover
        from foamcad.direct import is_direct_edit, stack_of
        from .panel_query import show_inspect_payload

        selection = FoamGui.Selection.getSelection()
        if not selection:
            user_error(tr("[FoamCAD] select an edited body\n"))
            return

        target = selection[0]
        if not is_direct_edit(target):
            show_inspect_payload(
                "Direct Edit Stack",
                {"target": target.Label, "count": 0, "nodes": []},
                "%s is not a direct edit; it has no stack" % target.Label,
            )
            return

        chain = stack_of(target)
        payload = {
            "target": target.Label,
            "count": len(chain),
            "nodes": [
                {
                    "depth": depth,
                    "label": node.Label,
                    "kind": getattr(node, "EditKind", "base feature"),
                    "suppressed": bool(getattr(node, "Suppressed", False)),
                    "distance": node.Distance.UserString if hasattr(node, "Distance") else "",
                }
                for depth, node in enumerate(chain)
            ],
        }
        show_inspect_payload("Direct Edit Stack", payload, "Read-only stack lineage")


# ------------------------------------------------------------- preparation
#
# 5.3's Prepare workspace (FC5 repair + FC6 domains). Same rule as everywhere
# above: selection is collected here, meaning is decided behind the Facade.
# Dimensional defaults are starting values the user refines through the
# operation record (3.8), not hidden policy.


class _TargetCommand(_SelectionCommand):
    """A prep operation on one selected object, no other parameters."""

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if selection:
            def show(result):
                if self.operation_id == "PREP.ANALYZE":
                    show_result_in_inspect("Geometry Analysis", result, "PREP.ANALYZE findings")

            invoke_then(self.operation_id, show, target=selection[0].Name)


#: PLAN-024 W3-H (BUG-2786/2860): the surface-quality choices of Check Geometry / Surface Quality, each the
#: list of PREP.ANALYZE ``surface_quality`` kinds it asks for ("None": the diagnosis alone).
SURFACE_QUALITY_CHOICES = {  # i18n-ok: choice values compared in code
    "None": (),
    "curvature": ("curvature",),
    "draft": ("draft",),
    "deviation": ("deviation",),
    "curvature + draft": ("curvature", "draft"),
    "all": ("curvature", "draft", "deviation"),
}


def analyze_params(values) -> dict:
    """Check Geometry panel -> PREP.ANALYZE thresholds; 0 means automatic.

    PLAN-024 W3-H: ``min_feature`` (BUG-2786) and the surface-quality group (``surface_quality``, ``samples``,
    ``min_draft``, ``pull_direction``, ``reference``; BUG-2860) are read too. A surface-quality key is sent
    only with the check that uses it, and a check without its input is refused on that field (FieldError)."""
    params = {"interference": bool(values.get("interference", True))}
    for key in ("target_size", "gap", "min_feature"):
        value = values.get(key)
        if value is not None and float(getattr(value, "value", value)) > 0:
            params[key] = value
    kinds = SURFACE_QUALITY_CHOICES.get(str(values.get("surface_quality", "None")), ())
    if kinds:
        params["surface_quality"] = list(kinds)
        params["samples"] = int(values.get("samples", 8))
        if "draft" in kinds:
            pull = values.get("pull_direction")
            if not pull or not any(float(c) for c in pull):
                from .options_host import FieldError  # noqa: PLC0415
                raise FieldError("pull_direction", tr("the draft check needs a pull direction"))
            params["pull_direction"] = [float(c) for c in pull]
            if values.get("min_draft") is not None:
                params["min_draft"] = values["min_draft"]
        if "deviation" in kinds:
            reference = values.get("reference")
            reference = reference[0] if isinstance(reference, (tuple, list)) and reference else reference
            if not reference:
                from .options_host import FieldError  # noqa: PLC0415
                raise FieldError("reference", tr("the deviation check needs a reference body: pick it"))
            params["reference"] = str(reference)
    return params


def surface_quality_fields(group: str, default: str = "None"):
    """The PREP.ANALYZE surface-quality fields (BUG-2786/2860), shared by Check Geometry and Surface Quality."""
    from .options_host import OptionField  # noqa: PLC0415

    return (
        OptionField("surface_quality", "Surface quality", "choice", default, tuple(SURFACE_QUALITY_CHOICES),
                    group=group, help="Also map curvature, draft against a pull direction, or the deviation "
                                      "from a reference body (read-only artifacts)"),
        OptionField("samples", "Samples per face side", "int", 8, minimum=1, maximum=64, group=group,
                    help="UV grid size per face side for the surface-quality samplers"),
        OptionField("min_draft", "Minimum draft", "angle", 1.0, minimum=0.0, maximum=89.0, group=group,
                    help="A face counts as drafted when it reaches this angle to the pull direction"),
        OptionField("pull_direction", "Pull direction", "direction", "+Z", group=group,
                    help="The demolding direction the draft check measures face angles against"),
        OptionField("reference", "Reference body", "pick", (), kinds=("Body",), limit=1, group=group,
                    help="The body the deviation check measures sampled distances to"),
    )


class PrepAnalyze(_TargetCommand):
    operation_id = "PREP.ANALYZE"
    menu_text = "Check Geometry"
    tool_tip = "Diagnose the selected body: validity, open shells, small features"

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        target = selection[0].Name
        fields = (
            OptionField("target_size", "Target cell size (0 = model size)", default=0.0,
                        minimum=0.0, help="Small-feature thresholds scale with this size."),
            OptionField("gap", "Thin-gap threshold (0 = automatic)", default=0.0, minimum=0.0),
            OptionField("interference", "Check self-intersection and overlap", "bool", True),
            # PLAN-024 W3-H (BUG-2786): the smallest feature that matters, in place of the relative thresholds.
            OptionField("min_feature", "Smallest feature (0 = automatic)", default=0.0, minimum=0.0,
                        help="Short edges are those under it and slivers those under its square"),
        ) + surface_quality_fields("Surface quality")
        from . import surface_keys_params as kp  # BUG-2777: the op's other keys (Advanced)
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)

        def run(values):
            return invoke_then(
                self.operation_id,
                lambda result: show_result_in_inspect("Geometry Analysis", result, "PREP.ANALYZE findings"),
                target=target, **kp.with_advanced(self.operation_id, analyze_params(values), values, own))

        show_options(
            "Analyze", self.menu_text, fields, run,
            instructions=tr("Read-only: choose Done to run the checks with these thresholds."),
            prompt=tr("Set the thresholds, then Done runs the checks."),
        )


class PrepHeal(_TargetCommand):
    operation_id = "PREP.HEAL"
    menu_text = "Heal"
    tool_tip = "Repair the selected body within the tolerance policy"

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        target = selection[0].Name
        fields = (
            OptionField("tolerance", "Working tolerance", default=0.01, minimum=0.0),
            OptionField("max_deviation", "Maximum tolerance", default=0.1, minimum=0.0),
        )
        from . import surface_keys_params as kp  # BUG-2777: the op's other keys (Advanced)
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)
        show_options(
            "Heal", self.menu_text, fields,
            lambda values: invoke_scheduled(self.operation_id, target=target, **kp.with_advanced(
                self.operation_id, {name: values[name] for name in own}, values, own)),
            instructions=tr("Working tolerance must remain within the declared maximum deviation."),
            prompt=tr("Set the tolerance, within the declared maximum deviation."),
        )


class PrepSew(_TargetCommand):
    operation_id = "PREP.SEW"
    menu_text = "Stitch"  # D-B050-2: one name with the ribbon, the panel and the undo step
    tool_tip = ("Stitch the selected body's faces along edges closer than the gap: faces that close make a solid, "
                "faces that do not stay an open shell")

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        target = selection[0].Name
        fields = (
            OptionField("close_gaps", "Close gaps up to", default=0.01, minimum=0.0,
                        help="The widest gap Stitch may close; no face moves farther than this."),
            OptionField("solid", "Require a closed solid", "bool", False,
                        help="A closed result always becomes a solid; ticked, Stitch fails "
                             "unless the result closes."),
            OptionField("remap", "Remap named regions after Apply", "bool", False),
        )
        from . import surface_keys_params as kp  # BUG-2777: the op's other keys (Advanced)
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)

        def params(values):
            values = dict(values)
            return kp.with_advanced(self.operation_id, {name: values[name] for name in own if name != "remap"},
                                    values, own)

        def run(values, dispatcher):
            if dispatcher is invoke and values.get("remap"):
                dispatcher = _remap_after  # 2D.2: the stitch may run in a worker; remap once it has committed
            return dispatcher(self.operation_id, target=target, **params(values))

        show_options(
            "Stitch", "Stitch", fields,
            lambda values: run(values, invoke),
            preview=lambda values: run(values, preview),
            instructions=tr("Gaps up to the distance are stitched; Preview reports how far anything moves."),
            prompt=tr("Type the largest gap to stitch."),
        )


def remove_small_params(values, area_unit: str = "mm^2") -> dict:
    """Remove Small Features panel -> PREP.REMOVE_SMALL params (a 0 field is off)."""
    def number(key):
        value = values.get(key)
        return float(getattr(value, "value", value) or 0.0)

    params = {"max_deviation": values["max_deviation"]}
    if number("min_feature") > 0:
        params["min_feature"] = values["min_feature"]
        return params
    if number("min_edge") > 0:
        params["min_edge"] = values["min_edge"]
    params["min_area"] = Quantity(number("min_area"), area_unit)
    return params


class PrepRemoveSmall(_TargetCommand):
    operation_id = "PREP.REMOVE_SMALL"
    menu_text = "Remove Small Features"
    tool_tip = "Remove short edges and sliver faces from the selected body"

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        target = selection[0].Name
        from foamcad.prep.handlers import default_small_area_mm2  # BUG-357
        try:
            min_area = float("%.3g" % default_small_area_mm2(selection[0].Shape))
        except Exception:  # noqa: BLE001 - the op applies the same default itself
            min_area = 1e-6
        fields = (
            OptionField("min_feature", "Minimum feature size (0 = use the two below)", default=0.0,
                        minimum=0.0,
                        help="One number for both: edges shorter than it collapse and faces "
                        "smaller than its square are removed."),
            OptionField("min_edge", "Collapse edges shorter than (0 = off)", default=0.0, minimum=0.0),
            OptionField("min_area", "Remove faces smaller than (mm^2, 0 = off)", "number",
                        min_area, minimum=0.0,
                        help="Default: 1e-4 x (bounding-box diagonal)^2 for this body, "
                        "never below 1e-6 mm^2."),
            OptionField("max_deviation", "Maximum deviation", default=1.0, minimum=0.0),
        )
        from . import surface_keys_params as kp  # BUG-2777: the op's other keys (Advanced)
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)

        def run(values):
            return invoke_scheduled(self.operation_id, target=target, **kp.with_advanced(
                self.operation_id, remove_small_params(values, area_unit="mm^2"), values, own))

        show_options(
            "SmallFaces", self.menu_text, fields, run,
            instructions=tr("Faces below the area threshold are removed and their "
            "neighbours extended, within the maximum deviation."),
            prompt=tr("Set the area threshold; smaller faces are removed."),
        )


class PrepCapOpening(_TargetCommand):
    operation_id = "PREP.CAP_OPENING"
    menu_text = "Cap Openings"
    tool_tip = "Close the selected body's open boundary loops with caps"

    def Activated(self):  # pragma: no cover
        # A6-19: a panel that says how many openings there are and which, before anything is capped.
        selection = self._selected()
        if not selection:
            return
        obj = selection[0]
        from PySide import QtWidgets

        from foamcad.prep import diagnose
        from foamcad.prep.policy import RepairPolicy

        from .options_host import OptionField, show_options

        try:
            loops = diagnose.openings(obj.Shape)
        except Exception:  # noqa: BLE001 - the count is informational; the operation reports its own refusal
            loops = None

        def pick_openings():
            FoamGui.Selection.clearSelection()
            for loop in loops or ():
                for edge in loop["edges"]:
                    if edge:
                        FoamGui.Selection.addSelection(obj, "Edge%d" % edge)

        def header(body):
            widget = QtWidgets.QWidget(body)
            layout = QtWidgets.QVBoxLayout(widget)
            layout.setContentsMargins(0, 0, 0, 0)
            label = QtWidgets.QLabel(openings_text(loops), widget)
            label.setObjectName("FoamCADCapOpeningsCount")
            label.setWordWrap(True)
            layout.addWidget(label)
            if loops:
                show = QtWidgets.QPushButton(tr("Pick the openings"), widget)
                show.setObjectName("FoamCADPickOpenings")
                show.setToolTip(tr("Select the free edges of every opening so they show highlighted."))
                show.clicked.connect(pick_openings)
                layout.addWidget(show)
            return widget

        fields = (
            OptionField("name", "Result name", "text", "Capped"),
            OptionField("policy", "Repair policy", "choice", RepairPolicy.DECLARED_TOLERANCE.value,
                        tuple(p.value for p in RepairPolicy),
                        help="How far capping may move geometry; unbounded always lands in review."),
            OptionField("tolerance", "Working tolerance, mm (0 = policy)", "number", 0.0, minimum=0.0,
                        group="Advanced"),
            OptionField("max_deviation", "Maximum deviation, mm (0 = policy)", "number", 0.0, minimum=0.0,
                        group="Advanced"),
        )
        show_options(
            "PREP_CAP_OPENING", self.menu_text, fields,
            lambda values: invoke(self.operation_id, **cap_opening_params(values, obj.Name)),
            preview=lambda values: preview(self.operation_id, **cap_opening_params(values, obj.Name)),
            header=header,
            instructions=tr("Caps every open boundary loop of the body into a new object (the source is "
            "hidden). Enter applies as one undo step; Esc cancels."),
            prompt=tr("Cap every open boundary loop; Enter applies."),
        )


def openings_text(loops) -> str:
    """The Cap Openings panel's count line from `prep.diagnose.openings`."""
    if loops is None:
        return tr("The openings could not be counted; Cap Openings still reports what it capped.")
    if not loops:
        return tr("No opening: the body has no free edges, so there is nothing to cap.")
    unplanar = sum(1 for loop in loops if not (loop["closed"] and loop["planar"]))
    text = trn("%d opening to cap", "%d openings to cap", len(loops)) % len(loops)
    if unplanar:
        text += tr(" (%d not closed and planar)") % unplanar
    return text + "."


def cap_opening_params(values, target) -> dict:
    """PREP.CAP_OPENING parameters from its panel; a zero tolerance or deviation means the policy's own."""
    params = {"target": target, "policy": values.get("policy") or "declared_tolerance"}
    name = str(values.get("name") or "").strip()
    if name:
        params["name"] = name
    for key in ("tolerance", "max_deviation"):
        value = values.get(key)
        if value is not None and float(getattr(value, "value", value)) > 0:
            params[key] = value
    return params


def repair_budget_fields(group="Advanced", tolerance=True):
    """PLAN-024 3-G: the repair-budget fields every prepare operation takes (policy, working tolerance,
    maximum deviation), in the collapsed group ``group``. A 0 tolerance or deviation is the policy's own."""
    from foamcad.prep.policy import RepairPolicy

    from .options_host import OptionField

    fields = [OptionField("policy", "Repair policy", "choice", RepairPolicy.DECLARED_TOLERANCE.value,
                          tuple(p.value for p in RepairPolicy), group=group,
                          help="How far the operation may move geometry; unbounded always lands in review.")]
    if tolerance:
        fields.append(OptionField("tolerance", "Working tolerance, mm (0 = policy)", "number", 0.0, minimum=0.0,
                                  group=group, help="Sewing/fix precision the operation runs at."))
    fields.append(OptionField("max_deviation", "Maximum deviation, mm (0 = policy)", "number", 0.0, minimum=0.0,
                              group=group, help="The most the result may move geometry; overrides the policy budget."))
    return tuple(fields)


def repair_budget_params(values) -> dict:
    """policy / tolerance / max_deviation from `repair_budget_fields`; the defaults are not sent."""
    params = {}
    policy = str(values.get("policy") or "").strip()
    if policy and policy != "declared_tolerance":
        params["policy"] = policy
    for key in ("tolerance", "max_deviation"):
        value = values.get(key)
        if value is not None and float(getattr(value, "value", value)) > 0:
            # the fields are plain mm numbers; the facade takes length Quantities
            params[key] = value if hasattr(value, "value") else Quantity(float(value), "mm")
    return params


#: PREP.DEFEATURE.HOLE / RULE `hole_type` values (prep.handlers.HOLE_TYPES), as the panel shows them.
HOLE_TYPE_CHOICES = ("any", "blind", "through")


class PrepDefeatureHole(_FaceCommand):
    operation_id = "PREP.DEFEATURE.HOLE"
    menu_text = "Remove Holes"
    tool_tip = (
        "Remove the selected hole faces and heal the solid. With no faces "
        "selected, removes every hole on the selected body."
    )

    def Activated(self):  # pragma: no cover
        obj, faces = _selected_faces()
        if obj is None:
            user_error(tr("[FoamCAD] select a body or its hole faces\n"))
            return
        from .options_host import OptionField
        if faces:
            # R4-B4: the picked holes, and optionally every hole like them (same diameter and kind).
            _show_picked_defeature(self, obj.Name, faces, defeature_hole_fields(),
                                   tr("Removes the picked hole faces and heals the solid."), run=invoke_scheduled,
                                   prompt=tr("Remove the picked holes, or every hole like them."))
            return
        _show_size_filter_dock(
            self, obj.Name, "max_diameter", tr("Maximum hole diameter"), 10.0,
            tr("Holes up to this diameter are removed; larger bores are kept."),
            prompt=tr("Type the largest hole diameter to remove."),
            extra=(OptionField("hole_type", "Remove", "choice", "any", HOLE_TYPE_CHOICES,
                               help="Blind holes end inside the body; through holes pass right "
                                    "through it (they can be flow paths)."),
                   OptionField("keep_through", "Keep through holes", "bool", False,
                               help="Leave holes that pass right through the body: "
                                    "they can be flow paths."),) + defeature_output_fields("Defeatured"),
        )


class PrepDefeatureFillet(_FaceCommand):
    operation_id = "PREP.DEFEATURE.FILLET"
    menu_text = "Remove Fillets"
    tool_tip = (
        "Remove the selected fillet faces and heal the solid. With no faces "
        "selected, removes every fillet on the selected body."
    )

    def Activated(self):  # pragma: no cover
        obj, faces = _selected_faces()
        if obj is None:
            user_error(tr("[FoamCAD] select a body or its fillet faces\n"))
            return
        if faces:
            # A6-19: the picked rounds get a panel with a live preview; Enter commits, Esc cancels.
            _show_picked_defeature(
                self, obj.Name, faces, defeature_output_fields("FilletRemoved"),
                trn("Removes the %d picked round face and heals the solid; the preview "
                    "shows the result. Enter applies as one undo step; Esc cancels.",
                    "Removes the %d picked round faces and heals the solid; the preview "
                    "shows the result. Enter applies as one undo step; Esc cancels.",
                    len(faces)) % len(faces),
                prompt=tr("Remove the picked rounds; Enter applies."))
            return
        _show_size_filter_dock(
            self, obj.Name, "max_radius", tr("Maximum fillet radius"), 5.0,
            tr("Cylindrical blends up to this radius are removed."),
            prompt=tr("Type the largest fillet radius to remove."),
            extra=defeature_output_fields("FilletRemoved"),
        )


def defeature_output_fields(name_default):
    """PLAN-024 3-G: the result name and repair budget every defeature panel offers (budget in Advanced)."""
    from .options_host import OptionField

    return (OptionField("name", "Result name", "text", name_default),) + repair_budget_fields()


def defeature_hole_fields():
    """The picked-holes panel of Remove Holes: similar holes, then the result name and budget."""
    from .options_host import OptionField

    return (OptionField("similar", "Also remove similar holes", "bool", False,
                        help="Every hole with the same diameter and the same kind "
                             "(blind or through) as a picked one."),
            OptionField("similar_by", "Similar by", "choice", "size", ("size", "pattern"),
                        help="size: every like hole on the part; pattern: only the holes of "
                             "the picked hole's bolt circle, row or grid (BUG-1021)."),
            ) + defeature_output_fields("Defeatured")


#: Keys the defeature panels build themselves (name and repair budget), not passed through raw.
_DEFEATURE_OUTPUT_KEYS = ("name", "policy", "tolerance", "max_deviation")


def defeature_params(values, target, faces=None) -> dict:
    """PREP.DEFEATURE.HOLE / FILLET parameters from either panel; blank name and default budget not sent."""
    params = {"target": target}
    if faces:
        params["faces"] = list(faces)
    for key, value in values.items():
        if key in _DEFEATURE_OUTPUT_KEYS or key == "similar_by":
            continue
        params[key] = bool(value) if key == "similar" else value
    if faces and "similar" in values and values.get("similar"):
        params["similar_by"] = values.get("similar_by") or "size"
    name = str(values.get("name") or "").strip()
    if name:
        params["name"] = name
    params.update(repair_budget_params(values))
    return params


def _show_picked_defeature(command, target, faces, fields, instructions, run=None, prompt=""):  # pragma: no cover
    from .options_host import show_options

    run = run or invoke
    show_options(
        command.operation_id.replace(".", "_"), command.menu_text, fields,
        lambda values: run(command.operation_id, **defeature_params(values, target, faces)),
        preview=lambda values: preview(command.operation_id, **defeature_params(values, target, faces)),
        instructions=instructions,
        prompt=prompt,
    )


def _show_size_filter_dock(command, target, key, label, default_mm, instructions,
                           extra=(), prompt=""):  # pragma: no cover
    """Body-only defeature: ask for the size limit instead of removing everything."""
    from .options_host import OptionField, show_options

    fields = (OptionField(key, label, default=default_mm, minimum=0.0),) + tuple(extra)
    show_options(
        command.operation_id.replace(".", "_"), command.menu_text, fields,
        lambda values: invoke(command.operation_id, **defeature_params(values, target)),
        preview=lambda values: preview(command.operation_id, **defeature_params(values, target)),
        instructions=instructions,
        prompt=prompt,
    )


#: Enclosure option fields -> CFD.ENCLOSURE.BOX `padding=` faces (IB-13).
ENCLOSURE_PADDING_FIELDS = {
    "pad_xmin": "-x", "pad_xmax": "+x",
    "pad_ymin": "-y", "pad_ymax": "+y",
    "pad_zmin": "-z", "pad_zmax": "+z",
}


def enclosure_visible_fields(shape, clearance_mode, sphere_size="Clearance", tag_flow_ends=False,
                             subtract=False) -> dict:
    """A6-21: which Enclosure fields the shape uses. A sphere takes one clearance ("side"); a cylinder
    runs along the flow axis with upstream/downstream/radial clearance; a box takes all, or per face.
    BUG-4787: per face keeps Flow axis while the inlet and outlet are named on the flow's ends."""
    box = shape == "Box"
    per_face = box and clearance_mode == "Per face"
    shown = {"clearance_mode": box, "obstacle_surface": subtract}
    shown.update({name: box for name in ENCLOSURE_TAG_FIELDS})
    shown.update({name: per_face for name in ENCLOSURE_PADDING_FIELDS})
    uses = {"Box": ("upstream", "downstream", "side", "top", "bottom", "flow_axis", "up_axis"),
            "Cylinder": ("upstream", "downstream", "side", "flow_axis"),
            "Sphere": ("side",)}.get(shape, ())
    for name in ("upstream", "downstream", "side", "top", "bottom", "flow_axis", "up_axis"):
        shown[name] = name in uses and not per_face
    if per_face and tag_flow_ends:
        shown["flow_axis"] = True
    by_radius = shape == "Sphere" and sphere_size == "Radius"
    shown["sphere_size"] = shape == "Sphere"
    shown["radius"] = by_radius
    if by_radius:
        shown["side"] = False
    return shown


def enclosure_params(values, box_operation="CFD.ENCLOSURE.BOX"):
    """(operation, params) of the Create Enclosure panel: box, cylinder or sphere; `around` and
    `subtract_obstacles` are added by the caller."""
    values = dict(values)
    walls = str(values.pop("obstacle_surface", None) or "").strip()
    walls = {"obstacle_surface": walls} if values.pop("subtract_obstacles", None) and walls else {}
    values.pop("suggest_farfield", None)
    tag_faces = enclosure_tag_faces(values) if values.get("shape") == "Box" else None
    for key in ENCLOSURE_TAG_FIELDS:
        values.pop(key, None)
    template_label = values.pop("template", "Custom")
    name = str(values.get("name") or "").strip()
    named = {"name": name} if name else {}
    shape = values["shape"]
    if shape == "Sphere":
        if values.get("sphere_size") == "Radius":
            return "CFD.ENCLOSURE.SPHERE", {"radius": values["radius"], **named, **walls}
        return "CFD.ENCLOSURE.SPHERE", {"clearance": values["side"], **named, **walls}
    if shape == "Box" and values.get("clearance_mode") == "Per face":
        per_face = {"padding": enclosure_padding(values), **named, **walls}
        if tag_faces:
            per_face["tag_faces"] = tag_faces
        return box_operation, per_face
    margins = {
        "upstream": values["upstream"], "downstream": values["downstream"],
        "side": values["side"], "top": values["top"], "bottom": values["bottom"],
    }
    if shape == "Cylinder":  # a tube has no up axis
        return "CFD.ENCLOSURE.CYLINDER", {"margins": margins, "flow_axis": values["flow_axis"], **named,
                                        **walls}
    up_axis = values.get("up_axis", "Auto")
    if up_axis == "Auto":
        up_axis = "+y" if values["flow_axis"].endswith("z") else "+z"
    box_params = {"margins": margins, "flow_axis": values["flow_axis"], "up_axis": up_axis, **named, **walls}
    template_key = ENCLOSURE_TEMPLATE_KEYS.get(template_label)
    if template_key:
        box_params["template"] = template_key  # recorded; the margins above are what was sized
    if tag_faces:
        box_params["tag_faces"] = tag_faces
    return box_operation, box_params


def enclosure_padding(values) -> dict:
    """The per-face `padding=` mapping from the Enclosure panel's values."""
    return {face: values[name] for name, face in ENCLOSURE_PADDING_FIELDS.items()}


def padding_from_clearances(values) -> dict:
    """M7 D-B029-10: the six Per face fields (``pad_xmin``...) that make the same box as the flow-relative
    clearances in *values* (upstream, downstream, side, top, bottom, flow_axis, up_axis), as CFD.ENCLOSURE.BOX
    places them (`foamcad.cfd.domain.box_enclosure`): switching to Per face starts from the clearances set."""
    flow = str(values.get("flow_axis") or "+x")
    up = str(values.get("up_axis") or "Auto")
    if up == "Auto":
        up = "+y" if flow.endswith("z") else "+z"
    if flow[-1] == up[-1]:
        return {}  # not a box the op makes; keep the fields as they are
    side = ({"x", "y", "z"} - {flow[-1], up[-1]}).pop()
    faces = {("-" if flow[0] == "+" else "+") + flow[-1]: values["upstream"], flow[0] + flow[-1]: values["downstream"],
             up[0] + up[-1]: values["top"], ("-" if up[0] == "+" else "+") + up[-1]: values["bottom"],
             "-" + side: values["side"], "+" + side: values["side"]}
    return {name: faces[face] for name, face in ENCLOSURE_PADDING_FIELDS.items()}


#: CF-6: the Template choice of the Create Enclosure panel -> CFD.ENCLOSURE.BOX `template`.
ENCLOSURE_TEMPLATE_KEYS = {"External": "external", "Wind tunnel": "wind_tunnel", "Ground": "ground", "Custom": None}
ENCLOSURE_TEMPLATE_LABELS = tuple(ENCLOSURE_TEMPLATE_KEYS)


def wire_enclosure_template(dock, flow_length_of):  # pragma: no cover - GUI
    """A template fills the five clearances from the flow length; typing one makes it Custom.

    `flow_length_of(axis)` is the model's extent along `axis`.  Refilling is also done when the flow
    axis changes, because the flow length does.
    """
    from foamcad.cfd import enclosure_templates

    fields = dock._foamcad_fields
    names = ("upstream", "downstream", "side", "top", "bottom")
    template, axis = fields["template"][0], fields["flow_axis"][0]
    busy = [False]

    def refill(*_):
        key = ENCLOSURE_TEMPLATE_KEYS.get(template.currentText())
        if key is None or busy[0]:
            return
        busy[0] = True
        try:
            values = enclosure_templates.margins_for(key, flow_length_of(axis.currentText()))
            for name in names:
                fields[name][0].setValue(values[name])
        finally:
            busy[0] = False

    def edited(*_):
        if not busy[0] and template.currentText() != "Custom":
            busy[0] = True
            try:
                template.setCurrentIndex(template.findText("Custom"))
            finally:
                busy[0] = False

    template.currentIndexChanged.connect(refill)
    axis.currentIndexChanged.connect(refill)
    for name in names:
        fields[name][0].valueChanged.connect(edited)
    dock._foamcad_refill_template = refill


ENCLOSURE_TAG_SIDES = ("None", "-z", "+z", "-y", "+y", "-x", "+x")
ENCLOSURE_TAG_FIELDS = ("tag_ground", "tag_symmetry", "tag_flow_ends", "tag_rest")


def enclosure_tag_faces(values) -> dict | None:
    """The CFD.ENCLOSURE.BOX ``tag_faces`` the Create Enclosure panel asks for, or None when it asks for none.

    Ground and symmetry name a box side; Inlet/outlet takes the two faces the flow axis crosses; the
    remaining faces become one far-field region. The roles say where flow enters, not what the solver does.
    """
    ground = values.get("tag_ground", "None")
    symmetry = values.get("tag_symmetry", "None")
    ends = bool(values.get("tag_flow_ends"))
    rest = values.get("tag_rest", "None")
    if ground == "None" and symmetry == "None" and not ends and rest == "None":
        return None
    from foamcad.cfd import solver_hints

    return solver_hints.enclosure_tags(
        values.get("flow_axis", "+x"),
        ground=None if ground == "None" else ground,
        symmetry=None if symmetry == "None" else symmetry,
        flow_ends=ends,
        rest=None if rest == "None" else rest.lower().replace("-", ""),
    )


class EnclosureBox(_SelectionCommand):
    operation_id = "CFD.ENCLOSURE.BOX"
    menu_text = "Create Enclosure"
    tool_tip = (
        "Build a far-field box around the selection. Clearances are multiples of the "
        "model's length along the flow (External, Wind tunnel or Ground template); "
        "adjust them in the options panel before choosing Done."
    )
    required_selection = None

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if not selection:
            return
        # CF-6: clearances are multiples of the model's flow length (the template's multiples), a
        # starting point disclosed in the artifact, never silently final.  `characteristic` is
        # still the largest extent: it sizes the per-face padding defaults and is the flow length
        # when the model has none along the flow axis.
        box = selection[0].Shape.BoundBox
        for extra in selection[1:]:
            box = box.united(extra.Shape.BoundBox)
        characteristic = max(box.XLength, box.YLength, box.ZLength, 1.0)
        from foamcad.cfd import enclosure_templates

        def flow_length_of(axis):
            extent = {"x": box.XLength, "y": box.YLength, "z": box.ZLength}[axis.lstrip("+-")]
            return extent if extent > 0.0 else characteristic

        template_margins = enclosure_templates.margins_for("external", flow_length_of("+x"))
        from .options_host import OptionField, show_options

        around = [o.Name for o in selection]
        fields = (
            OptionField("shape", "Shape", "choice", "Box", ("Box", "Cylinder", "Sphere")),
            OptionField("template", "Template", "choice", "External", ENCLOSURE_TEMPLATE_LABELS,
                        help="Sets the clearances as multiples of the model length along the flow; "
                        "edit any of them afterwards and the template becomes Custom."),
            OptionField("upstream", "Upstream", default=template_margins["upstream"], minimum=0.0),
            OptionField("downstream", "Downstream", default=template_margins["downstream"], minimum=0.0),
            OptionField("side", "Sides / clearance", default=template_margins["side"], minimum=0.0),
            OptionField("top", "Top", default=template_margins["top"], minimum=0.0),
            OptionField("bottom", "Bottom", default=template_margins["bottom"], minimum=0.0),
            OptionField("flow_axis", "Flow axis", "choice", "+x", ("+x", "-x", "+y", "-y", "+z", "-z"), remember=False),
            # TI-E-009: flow along z needs an up axis other than +z.
            OptionField("up_axis", "Up axis", "choice", "Auto", ("Auto", "+z", "-z", "+y", "-y", "+x", "-x"),
                        help="Auto is +z, or +y when the flow runs along z.", remember=False),
            # IB-13: a box can instead take one clearance per face (a wall
            # beside the model, a symmetry plane at zero).
            OptionField("clearance_mode", "Clearance", "choice", "Flow-relative",
                        ("Flow-relative", "Per face"),
                        help="Per face sets each box face on its own; 0 puts that face on the model."),
            OptionField("pad_xmin", "-X padding", default=characteristic, minimum=0.0),
            OptionField("pad_xmax", "+X padding", default=2.0 * characteristic, minimum=0.0),
            OptionField("pad_ymin", "-Y padding", default=characteristic, minimum=0.0),
            OptionField("pad_ymax", "+Y padding", default=characteristic, minimum=0.0),
            OptionField("pad_zmin", "-Z padding", default=characteristic, minimum=0.0),
            OptionField("pad_zmax", "+Z padding", default=characteristic, minimum=0.0),
            # PLAN-024 3-G: a sphere is sized by its clearance around the model or by an exact radius.
            OptionField("sphere_size", "Sphere size by", "choice", "Clearance", ("Clearance", "Radius"),
                        help="Clearance: Sides / clearance beyond the model's bounding sphere; "
                             "Radius: the sphere's own radius about the model's centre.", remember=False),
            OptionField("radius", "Sphere radius", default=2.0 * characteristic, minimum=0.0),
            OptionField("subtract_obstacles", "Subtract the selected bodies from the enclosure", "bool", False,
                        help="All selected bodies are cut in one step; overlapping bodies are refused."),
            OptionField("obstacle_surface", "Obstacle wall name", "text", "",
                        help="With the subtraction: one wall surface over all faces the bodies left in the fluid. "
                             "Blank leaves them unnamed."),
            OptionField("suggest_farfield", "Suggest farfield names", "bool", False),
            OptionField("name", "Enclosure name", "text", "Enclosure", group="Name faces",
                        help="Name of the new enclosure object; blank keeps Enclosure."),
            # R4-m31 / R4-B10: name the box faces in the same step (box only).
            OptionField("tag_ground", "Ground face", "choice", "None", ENCLOSURE_TAG_SIDES, group="Name faces",
                        help="The box side that is the ground: it becomes a ground region.", remember=False),
            OptionField("tag_symmetry", "Symmetry face", "choice", "None", ENCLOSURE_TAG_SIDES,
                        group="Name faces", help="The box side that is a symmetry plane.", remember=False),
            OptionField("tag_flow_ends", "Inlet / outlet on the flow ends", "bool", False, group="Name faces",
                        help="The face the flow axis enters becomes the inlet, the one it leaves the outlet."),
            OptionField("tag_rest", "Remaining faces", "choice", "None", ("None", "Farfield"), group="Name faces",
                        help="Name every face not named above as one far-field region."),
        )

        def params(values):
            return enclosure_params(values)

        def run(values, dispatcher):
            operation, operation_params = params(values)
            if values.get("subtract_obstacles"):
                # TI-E-010: every selected body is an obstacle, the primary too.
                # IB-13: one cut for all of them, in the same command as the
                # enclosure, so Done is one undo step.
                operation_params["subtract_obstacles"] = True
            if dispatcher is not invoke:
                return dispatcher(operation, around=around, **operation_params)
            suggest_farfield = bool(values.get("suggest_farfield"))

            def suggest_names(result):
                if not suggest_farfield or result is None or not result.succeeded or not result.created:
                    return
                invoke_then(
                    "SEM.SUGGEST_NAMES",
                    lambda suggestions: show_result_in_inspect(
                        "Farfield name suggestions", suggestions,
                        "Advisory names for the enclosure faces; nothing is auto-accepted.",
                    ),
                    target=result.created[-1].identifier, limit=50)

            return invoke_then(operation, suggest_names, around=around, **operation_params)

        dock = show_options(
            "Enclosure", "Create Enclosure", fields,
            lambda values: run(values, invoke),
            preview=lambda values: run(values, preview),
            instructions=tr("Choose the far-field shape and enter exact cushion distances. Sphere uses Sides / clearance; the other shapes use the directional fields. A box can take a clearance per face instead. Defaults are not applied until you choose Done."),
            prompt=tr("Choose the outer shape and its clearances around the model."),
        )
        if dock is not None and "clearance_mode" in dock._foamcad_fields:
            shape_choice = dock._foamcad_fields["shape"][0]
            mode_choice = dock._foamcad_fields["clearance_mode"][0]
            size_choice = dock._foamcad_fields["sphere_size"][0]
            flow_ends = dock._foamcad_fields["tag_flow_ends"][0]
            subtract = dock._foamcad_fields["subtract_obstacles"][0]

            def update_clearance(*_):
                # A6-21: only the fields the chosen shape uses are shown.
                for name, shown in enclosure_visible_fields(shape_choice.currentText(), mode_choice.currentText(),
                                                            size_choice.currentText(), flow_ends.isChecked(),
                                                            subtract.isChecked()).items():
                    dock._foamcad_show_field(name, shown)

            def start_per_face(*_):
                # M7 D-B029-10: Per face starts from the clearances set, not from its own padding defaults
                if mode_choice.currentText() != "Per face":
                    return
                fields = dock._foamcad_fields
                values = {name: fields[name][0].value() for name in ("upstream", "downstream", "side", "top", "bottom")}
                values.update(flow_axis=fields["flow_axis"][0].currentText(), up_axis=fields["up_axis"][0].currentText())
                for name, value in padding_from_clearances(values).items():
                    fields[name][0].setValue(value)

            shape_choice.currentIndexChanged.connect(update_clearance)
            mode_choice.currentIndexChanged.connect(start_per_face)
            mode_choice.currentIndexChanged.connect(update_clearance)
            size_choice.currentIndexChanged.connect(update_clearance)
            flow_ends.toggled.connect(update_clearance)
            subtract.toggled.connect(update_clearance)
            update_clearance()
            wire_enclosure_template(dock, flow_length_of)
        if dock is not None:  # M7 D-B029-8: kept open, it reopened on the model with a new default-size preview
            dock._foamcad_rearm_after_commit = True  # over the enclosure just made; the next pick starts afresh


def subtract_obstacle_fields(enclosure="", obstacles=()):
    """Subtract Obstacle's form: the two roles as pick boxes, then wall naming (BUG-2341, A6-05)."""
    from .options_host import OptionField

    return (
        OptionField("enclosure", "Enclosure", "pick", enclosure, kinds=("Body",), limit=1,
                    help="The fluid enclosure to cut; a face picked in the view stands for its body."),
        OptionField("obstacles", "Obstacles", "pick", tuple(obstacles), kinds=("Body",),
                    help="Every body to cut out of the enclosure, any number."),
        # R4-B11: name the obstacle walls in the same step.
        OptionField("name_walls", "Name the obstacle walls", "choice", "None",
                    ("None", "Combined", "Per obstacle"),
                    help="Create the wall regions with the cut: one wall region, or one per obstacle."),
        OptionField("wall_prefix", "Wall name", "text", "Wall",
                    help="Region name (combined) or name prefix (per obstacle)."),
        # PLAN-024 3-G: the fluid result's object and region names.
        OptionField("name", "Fluid body name", "text", "FluidDomain", group="Names",
                    help="Name of the new fluid body; blank keeps FluidDomain."),
        OptionField("region_name", "Fluid region name", "text", "Fluid", group="Names",
                    help="Name of the fluid cell zone the result carries; blank keeps Fluid."),
    )


def subtract_obstacle_params(values) -> dict:
    """CFD.SUBTRACT_OBSTACLE parameters from the form; each picked body once, never the enclosure (BUG-2341)."""
    enclosure = str(values.get("enclosure") or "").strip()
    obstacles = []
    for ref in values.get("obstacles") or ():
        name = str(ref).strip()
        if name and name != enclosure and name not in obstacles:
            obstacles.append(name)
    if not enclosure:
        raise ValueError(tr("pick the enclosure"))
    if not obstacles:
        raise ValueError(tr("pick at least one obstacle"))
    found = {"enclosure": enclosure}
    found.update({"obstacle": obstacles[0]} if len(obstacles) == 1 else {"obstacles": obstacles})
    mode = {"None": "none", "Combined": "combined", "Per obstacle": "per_obstacle"}[values["name_walls"]]
    if mode != "none":
        found["name_walls"] = mode
        if values.get("wall_prefix"):
            found["wall_prefix"] = values["wall_prefix"]
    for key in ("name", "region_name"):
        text = str(values.get(key) or "").strip()
        if text:
            found[key] = text
    return found


class SubtractObstacle(_SelectionCommand):
    operation_id = "CFD.SUBTRACT_OBSTACLE"
    menu_text = "Subtract Obstacle"
    tool_tip = "Cut one or more obstacles out of the enclosure (pick the enclosure, then the obstacles)"
    # BUG-2341: any number of obstacles; the form opens on any selection and takes the roles by picking.
    required_selection = None

    def Activated(self):  # pragma: no cover
        from .options_host import show_options

        names = [o.Name for o in FoamGui.Selection.getSelection()]
        show_options(
            "Subtract Obstacle", "Subtract Obstacle", subtract_obstacle_fields(names[0] if names else "", names[1:]),
            lambda values: invoke_scheduled(self.operation_id, **subtract_obstacle_params(values)),
            preview=lambda values: preview(self.operation_id, **subtract_obstacle_params(values)),
            instructions=tr("Pick the enclosure, then every obstacle to cut out of it; Enter or Done applies."),
            prompt=tr("Pick the enclosure, then every obstacle to cut out of it."),
        )


def extract_leak_params(values) -> dict:
    """Volume Extract leak options -> CFD.EXTRACT_PREPARED ``seed``/``leak_max_gap``."""
    params = {}
    if values.get("leak_max_gap") is not None:
        params["leak_max_gap"] = values["leak_max_gap"]
    touching = values.get("contact_tolerance")
    if touching is not None and float(getattr(touching, "value", touching)) > 0:
        params["contact_tolerance"] = touching  # 0 keeps the kernel default
    if values.get("use_seed"):
        params["seed"] = [values["seed_x"], values["seed_y"], values["seed_z"]]
    return params


class ExtractInternal(_SelectionCommand):
    operation_id = "CFD.EXTRACT_INTERNAL"
    menu_text = "Extract Internal Volume"
    tool_tip = (
        "Extract fluid enclosed by selected walls; optionally cap planar "
        "openings and name those caps before extraction."
    )
    required_selection = None

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        walls = [o.Name for o in selection]
        # Picked end faces of a closed solid duct are its openings (TI-E-003).
        openings = [
            f"{item.Object.Name}.{sub}"
            for item in FoamGui.Selection.getSelectionEx()
            for sub in item.SubElementNames if sub.startswith("Face")
        ]
        extra = {"openings": openings} if openings else {}
        try:
            centre = selection[0].Shape.BoundBox.Center
            seed = (centre.x, centre.y, centre.z)
        except Exception:  # noqa: BLE001 - a default seed is only a start
            seed = (0.0, 0.0, 0.0)
        fields = (
            OptionField("cap_openings", "Cap openings first", "bool", bool(openings)),
            OptionField("name_caps", "Name caps from openings", "bool", False),
            OptionField("use_seed", "Seed point inside the fluid", "bool", False,
                        group="Leak detection",
                        help="Find leaks by connectivity from a point inside the fluid."),
            OptionField("seed_x", "Seed X", default=seed[0], group="Leak detection"),
            OptionField("seed_y", "Seed Y", default=seed[1], group="Leak detection"),
            OptionField("seed_z", "Seed Z", default=seed[2], group="Leak detection"),
            OptionField("leak_max_gap", "Largest gap to report as a leak", default=10.0,
                        minimum=0.0, group="Leak detection"),
            OptionField("contact_tolerance", "Walls closer than this touch, mm (0 = default)", default=0.0,
                        minimum=0.0, group="Leak detection",
                        help="Distance below which two walls count as touching for leak detection."),
            OptionField(
                "classify_fluid", "Classify result as fluid", "bool", True,
                help="CFD.EXTRACT_INTERNAL always creates governed fluid-volume intent.",
                enabled=False,
            ),
        )

        def _validate(values):
            if values.get("name_caps") and not values.get("cap_openings"):
                raise RuntimeError(
                    tr("Name caps from openings requires Cap openings first")
                )

        def run(values):
            _validate(values)
            return invoke_scheduled(
                "CFD.EXTRACT_PREPARED", walls=list(walls),
                cap_openings=bool(values.get("cap_openings")),
                name_caps=bool(values.get("name_caps")), **extra,
                **extract_leak_params(values),
            )

        def preview_run(values):
            _validate(values)
            return preview(
                "CFD.EXTRACT_PREPARED", walls=list(walls),
                cap_openings=bool(values.get("cap_openings")),
                name_caps=bool(values.get("name_caps")), **extra,
                **extract_leak_params(values),
            )

        show_options(
            "Volume Extract", "Volume Extract", fields, run, preview=preview_run,
            instructions=(
                tr("Open ducts require explicit cap construction: surface walls are "
                "capped at their open loops; for a solid duct, Ctrl+pick the end "
                "face around each opening before starting. Extraction is always "
                "classified as fluid. Preview shows the complete cap, name and "
                "extract result. Done commits it as one undo operation.")
            ),
            prompt=tr("Cap the open ends, then extract the fluid volume."),
        )


#: Zone cylinder axis choices for Rotating/Porous Region (TI-E-019).
_ZONE_AXES = {
    "+z": (0.0, 0.0, 1.0), "-z": (0.0, 0.0, -1.0),
    "+x": (1.0, 0.0, 0.0), "-x": (-1.0, 0.0, 0.0),
    "+y": (0.0, 1.0, 0.0), "-y": (0.0, -1.0, 0.0),
}


def zone_axis_pick(fluid) -> str:
    """The first picked face that is not on the fluid itself: the shaft/hub the zone is sized from."""
    return next((ref for ref in _picked_refs("Face") if not ref.startswith(fluid + ".")), "")


#: CFD.ROTATING_REGION / POROUS_REGION `zone` choices; "solid" sends the picked body's name.
ZONE_SHAPES = ("cylinder", "box", "solid")
_ZONE_CYLINDER_FIELDS = ("radius", "height", "base_x", "base_y", "base_z", "axis", "axis_from", "zone_margin")
_ZONE_BOX_FIELDS = ("lengths_x", "lengths_y", "lengths_z", "position_x", "position_y", "position_z")


def zone_visible_fields(zone) -> dict:
    """Which Rotating/Porous Region fields the zone shape uses."""
    shown = {name: zone == "cylinder" for name in _ZONE_CYLINDER_FIELDS}
    shown.update({name: zone == "box" for name in _ZONE_BOX_FIELDS})
    shown["zone_body"] = zone == "solid"
    return shown


def zone_params(values) -> dict:
    """CFD.ROTATING_REGION / POROUS_REGION parameters (without `fluid`) from the panel's values."""
    values = _named(values, "name", "region_name", "outside_name", "outside_region_name")
    zone = values.pop("zone", "cylinder") or "cylinder"
    body = str(values.pop("zone_body", "") or "").strip()
    lengths = [values.pop("lengths_" + c, None) for c in "xyz"]
    position = [values.pop("position_" + c, None) for c in "xyz"]
    base = [values.pop("base_x"), values.pop("base_y"), values.pop("base_z")]
    axis_from = str(values.pop("axis_from", "") or "").strip()
    margin = values.pop("zone_margin", None)
    names = {k: v for k, v in values.items() if k in ("name", "region_name", "outside_name", "outside_region_name")}
    if zone == "box":
        return {"zone": "box", "lengths": lengths, "position": position, **names}
    if zone == "solid":
        if not body:
            raise ValueError(tr("pick the zone solid"))
        return {"zone": body.split(".")[0], **names}
    values["axis"] = _ZONE_AXES[values.get("axis") or "+z"]
    if axis_from:
        for key in ("radius", "height", "axis"):
            values.pop(key, None)
        values["axis_from"] = axis_from
        if margin is not None and float(getattr(margin, "value", margin)) > 0.0:
            values["zone_margin"] = margin
        return values
    return {"zone": "cylinder", "base": base, **values}


class RotatingRegion(_SelectionCommand):
    operation_id = "CFD.ROTATING_REGION"
    menu_text = "Rotating Region"
    label = "Rotating"  # i18n-ok: the handler's default zone body/region name (model data)
    tool_tip = (
        "Carve a rotating zone out of the selected fluid volume. The default "
        "cylinder is a placeholder to refine; both halves become named volumes."
    )

    def _selected(self):
        # the fluid is the whole-object pick; an object picked only by faces is the shaft the zone follows
        whole = [e.Object for e in FoamGui.Selection.getSelectionEx() if not any(e.SubElementNames)]
        if len(whole) == 1 and without_geometry(whole) is None:
            return whole
        return super()._selected()

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if not selection:
            return
        box = selection[0].Shape.BoundBox
        from .options_host import OptionField, show_options

        fluid = selection[0].Name
        fields = (
            # PLAN-024 3-G: the zone is a cylinder, a box, or an existing solid body.
            OptionField("zone", "Zone shape", "choice", "cylinder", ZONE_SHAPES, remember=False,
                        help="cylinder and box are built from the values below; solid uses a body you pick."),
            OptionField("zone_body", "Zone solid", "pick", "", kinds=("Body",), limit=1, takes_unarmed_pick=False,
                        help="The existing solid body that is the zone."),
            OptionField("lengths_x", "Box length X", default=max(box.XLength / 2.0, 1.0), minimum=0.0001),
            OptionField("lengths_y", "Box length Y", default=max(box.YLength / 2.0, 1.0), minimum=0.0001),
            OptionField("lengths_z", "Box length Z", default=max(box.ZLength / 2.0, 1.0), minimum=0.0001),
            OptionField("position_x", "Box corner X", default=box.XMin + box.XLength / 4.0),
            OptionField("position_y", "Box corner Y", default=box.YMin + box.YLength / 4.0),
            OptionField("position_z", "Box corner Z", default=box.ZMin + box.ZLength / 4.0),
            OptionField("radius", "Radius", default=max(box.XLength, box.YLength) / 4.0, minimum=0.0001),
            OptionField("height", "Height", default=max(box.ZLength / 2.0, 1.0), minimum=0.0001),
            OptionField("base_x", "Base X", default=box.Center.x),
            OptionField("base_y", "Base Y", default=box.Center.y),
            OptionField("base_z", "Base Z", default=box.Center.z - box.ZLength / 4.0),
            # TI-E-019: the zone axis was fixed at +z.
            OptionField("axis", "Axis", "choice", "+z", tuple(_ZONE_AXES), remember=False),
            # R4-B12: size the zone from a shaft / hub / bore instead of typing it.
            OptionField("axis_from", "Axis from face", "pick", zone_axis_pick(fluid), group="Zone from a face",
                        kinds=("Face",), limit=1,
                        help="Pick a cylindrical face (a shaft, hub or bore): the zone takes its axis, "
                             "base, radius and length from it. Empty uses the values above."),
            OptionField("zone_margin", "Clearance around the face", default=0.0, minimum=0.0,
                        group="Zone from a face", help="Added around the face on every side."),
            # BUG-029: the halves and their regions were always default-named.
            OptionField("name", "Zone body name", "text", self.label, group="Names"),
            OptionField("region_name", "Zone region name", "text", self.label, group="Names"),
            OptionField("outside_name", "Surrounding body name", "text", "Stationary",
                        group="Names"),
            OptionField("outside_region_name", "Surrounding region name", "text", "",
                        group="Names",
                        help="Blank keeps the fluid's existing region name "
                             "(or 'Stationary fluid' if it has none)."),
        )

        def params(values):
            return zone_params(values)

        dock = show_options(
            "Rotating Region" if self.operation_id == "CFD.ROTATING_REGION" else "Porous Region",
            self.menu_text,
            fields,
            lambda values: invoke(self.operation_id, fluid=fluid, **params(values)),
            preview=lambda values: preview(self.operation_id, fluid=fluid, **params(values)),
            instructions=tr("The model-derived values are pre-filled only; inspect and apply the exact zone geometry."),
            prompt=tr("Check the pre-filled zone size and position, then apply."),
        )
        if dock is not None and "zone" in dock._foamcad_fields:
            zone_choice = dock._foamcad_fields["zone"][0]

            def update_zone(*_):
                for name, shown in zone_visible_fields(zone_choice.currentText()).items():
                    dock._foamcad_show_field(name, shown)

            zone_choice.currentIndexChanged.connect(update_zone)
            update_zone()
            _follow_zone_face(dock)


def _follow_zone_face(dock):  # pragma: no cover - GUI
    """BUG-5184: with Axis from face set, the size, base and axis boxes show the zone taken from that face, greyed
    (`zone_params` does not send them), and have no arrow; without it they are the user's again."""
    from foamcad.cfd.solver_prep import face_zone  # noqa: PLC0415
    from foamcad.cad.units import to_mm  # noqa: PLC0415

    from .manipulator import SCALES  # noqa: PLC0415

    taken = ("radius", "height", "base_x", "base_y", "base_z", "axis")

    def follow(*_):
        try:
            values = dock._foamcad_values()
            ref, zone = str(values.get("axis_from") or "").strip(), None
            name, _, sub = ref.rpartition(".")
            if name:
                shape = FoamApp.ActiveDocument.getObject(name).Shape
                zone = face_zone(shape.getElement(sub), float(to_mm(values.get("zone_margin") or 0.0)))
        except Exception:  # noqa: BLE001 - not a cylindrical face: the preview says so
            zone = None
        dock._foamcad_taken = () if zone is None else taken  # these have no arrow
        handle = getattr(dock, "_foamcad_handle", None)
        for field in taken:
            widget, units = dock._foamcad_fields[field]
            widget.setEnabled(zone is None)
            if units is not None:
                units.setEnabled(zone is None)
        if hasattr(handle, "refresh_available"):
            handle.refresh_available()
        if zone is None:  # nothing picked, or a face the preview refuses
            return
        base, axis, radius, height = zone
        for field, number in zip(taken, (radius, height, base.x, base.y, base.z)):
            widget, units = dock._foamcad_fields[field]
            widget.setValue(number / SCALES.get(units.currentText() if units else "mm", 1.0))
        for label, direction in _ZONE_AXES.items():
            if (FoamApp.Vector(*direction) - axis).Length < 1e-6:
                dock._foamcad_fields["axis"][0].setCurrentText(label)

    dock._foamcad_fields["axis_from"][0].textChanged.connect(follow)
    dock._foamcad_fields["zone_margin"][0].valueChanged.connect(follow)
    follow()


class PorousRegion(RotatingRegion):
    operation_id = "CFD.POROUS_REGION"
    menu_text = "Porous Region"
    label = "Porous"  # i18n-ok: the default zone body/region name (model data)
    tool_tip = (
        "Carve a porous zone out of the selected fluid volume. The default "
        "cylinder is a placeholder to refine; both halves become named volumes."
    )


REFINEMENT_MARGIN_FIELDS = {
    "margin_xmin": "-x", "margin_xmax": "+x",
    "margin_ymin": "-y", "margin_ymax": "+y",
    "margin_zmin": "-z", "margin_zmax": "+z",
}
REFINEMENT_FLOW_CHOICES = ("None", "+x", "-x", "+y", "-y", "+z", "-z", "Reference")
REFINEMENT_PRESET_CHOICES = ("None", "body_of_influence", "near_wall", "wake", "far_wake")


def refinement_preset_level(preset):
    """BUG-2544: the intent level a refinement preset sets (the Refinement level field shows it)."""
    from foamcad.cfd.solver_hints import REFINEMENT_PRESETS

    return int(REFINEMENT_PRESETS[preset]["level"])


def refinement_params(values) -> dict:
    """CFD.REFINEMENT_VOLUME params from the Refinement Volume panel's values.

    Uniform sends one ``margin``; otherwise a ``padding`` per face. A flow
    (an axis, or a picked face/edge, optionally reversed) adds the
    upstream/downstream ``extend``.
    """
    if values.get("margins"):
        return _refinement_flow_named(values)
    preset = values.get("preset", "None")
    preset = None if preset in ("None", "", None) else preset
    params = {"level": values["level"], "margin": values["margin"]}
    if preset:  # R4-B16: the preset sizes the box, the wake extension and the level
        params = {"preset": preset}
        level = values.get("level")
        if level is not None and int(level) != refinement_preset_level(preset):
            params["level"] = level  # BUG-2544: a level typed over the preset's wins (the facade's rule)
    if not values.get("uniform", True):
        params["padding"] = {face: values[name] for name, face in REFINEMENT_MARGIN_FIELDS.items()}
    flow = values.get("flow_axis", "None")
    if flow != "None":
        reverse = bool(values.get("reverse_flow"))
        if flow == "Reference":
            params["flow_ref"] = ("-" if reverse else "") + str(values.get("flow_ref", "")).strip()
        else:
            params["flow_axis"] = (("+" if flow.startswith("-") else "-") + flow[1:]) if reverse else flow
        if not preset:
            params["extend"] = {"upstream": values["extend_upstream"],
                                "downstream": values["extend_downstream"]}
    if values.get("name"):
        params["name"] = values["name"]
    return params


#: PLAN-024 3-G: the flow-named margins of Refinement Volume (field -> `margins` key).
REFINEMENT_FLOW_MARGIN_FIELDS = {
    "margin_upstream": "upstream", "margin_downstream": "downstream", "margin_side": "side",
    "margin_top": "top", "margin_bottom": "bottom",
}
REFINEMENT_UP_CHOICES = ("+z", "-z", "+y", "-y", "+x", "-x")


def _refinement_flow_named(values) -> dict:
    """Flow-named `margins` with flow_axis/up_axis: the handler takes no margin/padding/extend/preset with them."""
    from .options_host import FieldError

    params = {"level": values["level"],
              "margins": {key: values[name] for name, key in REFINEMENT_FLOW_MARGIN_FIELDS.items()}}
    flow = values.get("flow_axis", "None")
    if flow == "Reference":
        raise FieldError("flow_axis", tr("flow-named margins take an axis, not a picked reference"))
    if flow == "None":
        flow = "+x"
    elif values.get("reverse_flow"):  # PLAN-037: the box is hidden for None
        flow = ("+" if flow.startswith("-") else "-") + flow[1:]
    up = values.get("up_axis") or "+z"
    if up[1:] == flow[1:]:
        raise FieldError("up_axis", tr("the up axis must differ from the flow axis"))
    params.update(flow_axis=flow, up_axis=up)
    if values.get("name"):
        params["name"] = values["name"]
    return params


def refinement_visible_fields(uniform, flow, preset, flow_named) -> dict:
    """Which Refinement Volume fields the chosen sizing uses."""
    shown = {"margins": True, "level": True, "name": True, "flow_axis": True, "reverse_flow": flow != "None"}
    shown.update({name: flow_named for name in REFINEMENT_FLOW_MARGIN_FIELDS})
    shown["up_axis"] = flow_named
    per_side = not flow_named
    shown["preset"] = per_side
    shown["uniform"] = per_side
    shown["margin"] = per_side and uniform and not preset
    shown.update({name: per_side and not uniform for name in REFINEMENT_MARGIN_FIELDS})
    shown["flow_ref"] = per_side and flow == "Reference"
    for name in ("extend_upstream", "extend_downstream"):
        shown[name] = per_side and flow != "None" and not preset
    return shown


class RefinementVolume(_SelectionCommand):
    operation_id = "CFD.REFINEMENT_VOLUME"
    menu_text = "Refinement Volume"
    tool_tip = "Create a mesh-refinement box around the selection"
    required_selection = None

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        # TI-E-019: margin and refinement level were fixed (margins={}).
        box = selection[0].Shape.BoundBox
        for extra in selection[1:]:
            box = box.united(extra.Shape.BoundBox)
        characteristic = max(box.XLength, box.YLength, box.ZLength, 1.0)
        around = [o.Name for o in selection]
        # A picked planar face or straight edge can set the flow direction.
        picked = next((f"{item.Object.Name}.{sub}"
                       for item in FoamGui.Selection.getSelectionEx()
                       for sub in item.SubElementNames
                       if sub.startswith(("Face", "Edge"))), "")
        margin = 0.1 * characteristic
        fields = (
            OptionField("preset", "Preset", "choice", "None", REFINEMENT_PRESET_CHOICES,
                        help="Body of influence, near wall, wake or far wake: sizes the margin, the wake "
                             "extension and the level from the model length. None enters them by hand. "
                             "Wake and far wake need a flow direction."),
            OptionField("margin", "Margin", default=margin, minimum=0.0,
                        help="Clearance added on every side of the selection."),
            OptionField("uniform", "Uniform", "bool", True,
                        help="Off sets each side of the box on its own."),
            OptionField("margin_xmin", "-X margin", default=margin, minimum=0.0),
            OptionField("margin_xmax", "+X margin", default=margin, minimum=0.0),
            OptionField("margin_ymin", "-Y margin", default=margin, minimum=0.0),
            OptionField("margin_ymax", "+Y margin", default=margin, minimum=0.0),
            OptionField("margin_zmin", "-Z margin", default=margin, minimum=0.0),
            OptionField("margin_zmax", "+Z margin", default=margin, minimum=0.0),
            OptionField("flow_axis", "Flow direction", "choice", "None", REFINEMENT_FLOW_CHOICES,
                        help="Extends the box upstream and downstream (wake) along the flow. "
                             "Reference uses a picked planar face normal or straight edge, "
                             "snapped to the nearest axis.", remember=False),
            OptionField("flow_ref", "Flow reference", "pick", picked, kinds=("Face", "Edge"), limit=1,
                        help="Pick a planar face (its normal) or a straight edge in the view."),
            OptionField("reverse_flow", "Reverse flow", "bool", False),
            OptionField("extend_upstream", "Upstream extension", default=0.0, minimum=0.0),
            OptionField("extend_downstream", "Downstream (wake) extension",
                        default=characteristic, minimum=0.0),
            OptionField("level", "Refinement level", "int", 1, minimum=1, maximum=20,
                        help="Published as intent for the mesher (the mesher owns the cell size)."),
            OptionField("name", "Name", "text", "Refinement"),
            # PLAN-024 3-G: flow-named margins (upstream/downstream/sides/top/bottom) with an up axis.
            OptionField("margins", "Flow-named margins", "bool", False, group="Flow-named margins",
                        help="Size the box by upstream, downstream, side, top and bottom clearances along the "
                             "flow direction, with an up axis, instead of per-side margins."),
            OptionField("margin_upstream", "Upstream", default=margin, minimum=0.0, group="Flow-named margins"),
            OptionField("margin_downstream", "Downstream", default=margin, minimum=0.0, group="Flow-named margins"),
            OptionField("margin_side", "Sides", default=margin, minimum=0.0, group="Flow-named margins"),
            OptionField("margin_top", "Top", default=margin, minimum=0.0, group="Flow-named margins"),
            OptionField("margin_bottom", "Bottom", default=margin, minimum=0.0, group="Flow-named margins"),
            OptionField("up_axis", "Up axis", "choice", "+z", REFINEMENT_UP_CHOICES, group="Flow-named margins",
                        remember=False),
        )

        dock = show_options(
            "Refinement Volume", "Refinement Volume", fields,
            lambda values: invoke(self.operation_id, around=around, **refinement_params(values)),
            # ISSUE-26: a live box and an in-canvas margin handle, as Overset has.
            preview=lambda values: preview(self.operation_id, around=around, **refinement_params(values)),
            instructions=tr("A box around the selection, grown by the margin on every side, or "
                         "per side with Uniform off. A flow direction adds an upstream and a "
                         "downstream (wake) extension. Drag any side's handle in the view."),
            prompt=tr("Set the margin around the selection, or drag a side's handle."),
        )
        if dock is not None and "uniform" in dock._foamcad_fields:
            controls = {name: pair[0] for name, pair in dock._foamcad_fields.items()}

            def update_fields(*_):
                shown = refinement_visible_fields(controls["uniform"].isChecked(), controls["flow_axis"].currentText(),
                                                  controls["preset"].currentText() != "None",
                                                  controls["margins"].isChecked())
                # Show before hiding, so the drag chooser leaves a hidden field.
                for name in sorted(shown, key=lambda n: not shown[n]):
                    dock._foamcad_show_field(name, shown[name])

            def preset_level(*_):
                preset = controls["preset"].currentText()
                if preset != "None":
                    controls["level"].setValue(refinement_preset_level(preset))

            def split_margin(uniform):
                if not uniform:  # every side starts from the uniform margin
                    margin_widget, margin_units = dock._foamcad_fields["margin"]
                    for name in REFINEMENT_MARGIN_FIELDS:
                        widget, units = dock._foamcad_fields[name]
                        if units is not None and margin_units is not None:
                            units.setCurrentIndex(margin_units.currentIndex())
                        widget.setValue(margin_widget.value())
                update_fields()

            controls["uniform"].toggled.connect(split_margin)
            controls["flow_axis"].currentIndexChanged.connect(update_fields)
            controls["preset"].currentIndexChanged.connect(preset_level)
            controls["preset"].currentIndexChanged.connect(update_fields)
            controls["margins"].toggled.connect(update_fields)
            preset_level()
            update_fields()


#: Overset Volume fields used only with the flow-relative cushion.
OVERSET_FLOW_FIELDS = ("upstream", "downstream", "side", "top", "bottom", "flow_axis", "up_axis")
_SIGNED_AXES = ("+x", "-x", "+y", "-y", "+z", "-z")


def overset_extra_fields():
    """PLAN-024 3-G: Overset Volume's cushion mode, flow-relative margins, names and meshing intent."""
    from .options_host import OptionField

    return (
        OptionField("cushion", "Cushion", "choice", "Uniform", ("Uniform", "Flow-relative"), remember=False,
                    help="Uniform: one cushion on every side; Flow-relative: upstream, downstream, sides, "
                         "top and bottom along the flow axis."),
        OptionField("upstream", "Upstream", default=1.0, minimum=0.0),
        OptionField("downstream", "Downstream", default=1.0, minimum=0.0),
        OptionField("side", "Sides", default=1.0, minimum=0.0),
        OptionField("top", "Top", default=1.0, minimum=0.0),
        OptionField("bottom", "Bottom", default=1.0, minimum=0.0),
        OptionField("flow_axis", "Flow axis", "choice", "+x", _SIGNED_AXES, remember=False),
        OptionField("up_axis", "Up axis", "choice", "+z", _SIGNED_AXES, remember=False),
        OptionField("refinement_level", "Refinement intent", "int", 1, minimum=1, maximum=20),
        OptionField("target_size", "Target cell size intent (0 = none)", default=0.0, minimum=0.0, group="Advanced",
                    help="Published as meshing intent only; 0 publishes none."),
        OptionField("name", "Object name", "text", "Overset", group="Advanced"),
        OptionField("region_name", "Region name", "text", "Overset Volume"),
    )


def overset_params(values) -> dict:
    """CFD.OVERSET_REGION parameters from the Overset Volume panel."""
    values = dict(values)
    params = {"background": role_body(values.get("background"), tr("background fluid")),
              "around": share_bodies(values.get("around") or ())}
    if not params["around"]:
        raise ValueError(tr("pick the component geometry"))
    if values.get("cushion") == "Flow-relative":
        flow, up = values.get("flow_axis") or "+x", values.get("up_axis") or "+z"
        if flow.lstrip("+-") == up.lstrip("+-"):
            from .options_host import FieldError

            raise FieldError("up_axis", tr("the up axis must differ from the flow axis"))
        params["margins"] = {k: values[k] for k in ("upstream", "downstream", "side", "top", "bottom")}
        params["flow_axis"], params["up_axis"] = flow, up
    else:
        margin = values.get("margin")
        params["margins"] = {k: margin for k in ("upstream", "downstream", "side", "top", "bottom")}
    if values.get("refinement_level") is not None:
        params["refinement_level"] = values["refinement_level"]
    size = values.get("target_size")
    if size is not None and float(getattr(size, "value", size)) > 0.0:
        params["target_size"] = size
    for key in ("name", "region_name"):
        text = str(values.get(key) or "").strip()
        if text:
            params[key] = text
    return params


class OversetRegion(_SelectionCommand):
    operation_id = "CFD.OVERSET_REGION"
    menu_text = "Overset Volume"
    tool_tip = (
        "Create an overlapping component region over the background fluid. "
        "Select the background first, then the component geometry."
    )
    icon_key = "overset"
    required_selection = None

    def Activated(self):  # pragma: no cover
        # A6-05: one pick field per role, so the picks need no order and the form opens on any selection.
        selection = [o.Name for o in FoamGui.Selection.getSelection()]
        from .options_host import OptionField, show_options

        fields = (
            OptionField("background", "Background fluid", "pick", tuple(selection[:1]), kinds=("Body",),
                        limit=1, help="The fluid the component overlaps: pick it, or one of its faces, in the view."),
            OptionField("around", "Component geometry", "pick", tuple(selection[1:]), kinds=("Body",),
                        limit=0, help="The component bodies the overset region surrounds."),
            OptionField("margin", "Envelope cushion", default=1.0, minimum=0.0),
        ) + overset_extra_fields()

        dock = show_options(
            "Overset Volume", "Overset Volume", fields,
            lambda values: invoke(self.operation_id, **overset_params(values)),
            preview=lambda values: preview(self.operation_id, **overset_params(values)),
            instructions=tr("FoamCAD owns the exact region and stable ID. Fringe, donor search, interpolation, and motion remain mesher and solver decisions."),
            prompt=tr("Set the cushion around the selection."),
        )
        if dock is not None and "cushion" in dock._foamcad_fields:
            mode = dock._foamcad_fields["cushion"][0]

            def update_cushion(*_):
                flow = mode.currentText() == "Flow-relative"
                for name in ("margin",):
                    dock._foamcad_show_field(name, not flow)
                for name in OVERSET_FLOW_FIELDS:
                    dock._foamcad_show_field(name, flow)

            mode.currentIndexChanged.connect(update_cushion)
            update_cushion()


class ChtSplit(_SelectionCommand):
    operation_id = "CFD.CHT_SPLIT"
    menu_text = "CHT Contact"
    tool_tip = (
        "Pair the contact faces of a fluid and a solid volume "
        "(pick the fluid and the solid, in either order)"
    )
    required_selection = 2

    def Activated(self):  # pragma: no cover
        # A6-05: a Fluid and a Solid pick field, so the order of the picks no longer decides the roles.
        selection = [o.Name for o in FoamGui.Selection.getSelection()]
        from .options_host import OptionField, show_options

        fields = (
            OptionField("fluid", "Fluid", "pick", tuple(selection[:1]), kinds=("Body",), limit=1,
                        help="The fluid volume: pick it, or one of its faces, in the view."),
            OptionField("solid", "Solid", "pick", tuple(selection[1:2]), kinds=("Body",), limit=1,
                        help="The solid volume in contact with the fluid."),
            OptionField("tolerance", "Contact tolerance", default=0.001, minimum=0.000001,
                        help="How close a fluid and a solid face must be to be called "
                             "touching. Reported in the result; never inferred."),
            # R4-B13: a gap up to this length is closed before the faces are paired, and disclosed.
            OptionField("close_gap", "Close gaps up to", default=0.0, minimum=0.0,
                        help="0 closes nothing. A gap between the fluid and the solid up to this "
                             "length is bridged before pairing; the closed gap is reported."),
        )

        def params(values):
            values = dict(values)
            values["fluid"] = role_body(values.get("fluid"), tr("fluid"))
            values["solid"] = role_body(values.get("solid"), tr("solid"))
            gap = values.pop("close_gap", None)
            if gap is not None and float(getattr(gap, "value", gap)) > 0.0:
                values["close_gap"] = gap
            return values

        show_options(
            "CHT Contact", "CHT Contact", fields,
            lambda values: invoke_scheduled(self.operation_id, **params(values)),
            instructions=tr("Pick the fluid and the solid; their touching faces are paired."),
            prompt=tr("Pick the fluid and the solid; their touching faces are paired."),
        )


class ShareTopology(_SelectionCommand):
    """PREP.SHARE_TOPOLOGY: make touching bodies conformal and name the interfaces."""

    operation_id = "PREP.SHARE_TOPOLOGY"
    menu_text = "Share Topology"
    tool_tip = (
        "Imprint the selected touching bodies on each other so each contact is "
        "one conformal face, and name every interface (select two or more bodies)"
    )
    required_selection = None

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        # BUG-050 / A6-04: the picked bodies prefill a pick list; one body picked opens the form for more.
        fields = (
            OptionField("bodies", "Bodies", "pick", tuple(o.Name for o in selection), kinds=("Body",),
                        limit=0,
                        help="The touching bodies (two or more): pick them, or one of their faces, in the view. "
                             "Empty takes every visible solid that touches another."),
            OptionField("tolerance", "Tolerance", default=0.0, minimum=0.0,
                        help="Fuzzy value for the fuse: faces this close are treated "
                             "as touching. 0 means exact contact."),
            OptionField("auto_tolerance", "Estimate the tolerance", "bool", False,
                        help="Sets the tolerance from the gaps between the bodies instead of the value above; "
                             "the estimate is reported."),
            OptionField("overlap_owner", "Overlaps", "choice", "refuse", ("refuse", "first", "last"),
                        help="refuse stops on an overlap; first / last keeps it in the earlier / later "
                             "listed body and cuts it from the other."),
            OptionField("name_interfaces", "Name interfaces", "bool", True,
                        help="Create a named surface on each side of every contact "
                             "and an interface pairing them."),
        )
        def params(values):
            values = dict(values)
            values["bodies"] = share_bodies(values.get("bodies") or ())
            if not values["bodies"]:
                values.pop("bodies")
            if not values.get("auto_tolerance"):
                values.pop("auto_tolerance", None)
            if values.get("overlap_owner") == "refuse":
                values.pop("overlap_owner")
            return values

        show_options(
            "Share Topology", "Share Topology", fields,
            lambda values: invoke_scheduled(self.operation_id, **params(values)),
            instructions=tr("Overlapping bodies are refused, not merged."),
            prompt=tr("Pick the touching bodies. Overlapping bodies are refused, not merged."),
        )


class BaffleDefine(_SelectionCommand):
    operation_id = "CFD.BAFFLE_DEFINE"
    menu_text = "Baffle/Membrane"  # M7 D-B030-3: the ribbon's name
    tool_tip = "Declare the selected zero-thickness surface an internal baffle"

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        obj = selection[0].Name
        picked = tuple(ref for ref in _picked_refs("Face") if ref.startswith(obj + ".Face"))
        fields = (
            # BUG-025: faces and name were fixed (every face, "Baffle"). A6-04: picked, not typed.
            OptionField("faces", "Faces", "pick", picked, kinds=("Face",), limit=0,
                        help="Faces of the surface: pick them in the view. Empty uses every face."),
            OptionField("name", "Name", "text", "Baffle"),
            # R4-B15: one- or two-sided, and a thickness for a thin conducting baffle.
            OptionField("sides", "Sides", "choice", "Two-sided", ("Two-sided", "One-sided"),
                        help="Two-sided pairs the faces on both sides of the sheet; one-sided is an internal wall."),
            OptionField("thickness", "Thickness", default=0.0, minimum=0.0,
                        help="Above 0 the baffle is a thin solid for conjugate heat transfer (two-sided only)."),
        )

        def params(values):
            values = _named(values, "faces", "name")
            if "faces" in values:
                values["faces"] = baffle_face_numbers(obj, values["faces"])
            values["sides"] = "one" if values.get("sides") == "One-sided" else "two"
            thickness = values.pop("thickness", None)
            if thickness is not None and float(getattr(thickness, "value", thickness)) > 0.0:
                values["thickness"] = thickness
            return values

        show_options(
            "Baffle/Membrane", "Baffle/Membrane", fields,
            lambda values: invoke(self.operation_id, object=obj, **params(values)),
            instructions=tr("Surface: %s.") % obj,
            prompt=tr("Surface: %s.") % obj,
        )


def role_body(ref, role) -> str:
    """A6-05: the body a whole-body role pick field names; a face pick is reduced to it by the field (2B)."""
    name = str(ref or "").strip()
    if not name:
        raise ValueError(tr("pick the %s") % role)
    return name


def share_bodies(refs) -> list:
    """A6-04: Share Topology's picked bodies (whole-body pick field) as a list, once each, in pick order."""
    bodies = []
    for ref in refs:
        name = str(ref).strip()
        if name and name not in bodies:
            bodies.append(name)
    return bodies


def baffle_face_numbers(obj, refs) -> list:
    """A6-04: Define Baffle's picked faces (``Sheet.Face3``) as the face numbers of the surface `obj`."""
    others = [str(ref) for ref in refs if not str(ref).startswith(obj + ".Face")]
    if others:
        raise ValueError(tr("Faces: %s is not a face of %s") % (others[0], obj))
    return baffle_faces(" ".join(str(ref).partition(".")[2] for ref in refs))


def baffle_faces(text):
    """The Define Baffle Faces field ("1, 3 Face5") as face numbers [1, 3, 5]."""
    faces = []
    for token in str(text).replace(",", " ").split():
        token = token[4:] if token.lower().startswith("face") else token
        if not token.isdigit() or int(token) < 1:
            raise ValueError(tr("Faces: %r is not a face number") % token)
        faces.append(int(token))
    return faces


# ------------------------------------------------------------ named regions
#
# 5.4's Named Regions workspace (FC7). Region-addressed operations (rename,
# merge, resolve) live in the Named Regions panel, where the region is picked
# from a table; the toolbar carries the operations whose input is the 3D
# selection or nothing.

_NAME_COUNTER = [0]


def _selected_face_refs():
    """The picked faces as `Object.FaceN` strings, across all selected objects."""
    refs = []
    for selected in FoamGui.Selection.getSelectionEx():
        for sub in selected.SubElementNames:
            if sub.startswith("Face"):
                refs.append("%s.%s" % (selected.Object.Name, sub))
    return refs


class NameSurface(_FoamCADCommand):
    operation_id = "SEM.SURFACE.CREATE"
    menu_text = "Name Surface"
    tool_tip = (
        "Create a named surface from the selected faces. Rename it in the "
        "Named Regions panel; the stable ID never changes (12.2)."
    )

    def Activated(self):  # pragma: no cover
        # A6-03: the tool opens with or without faces picked; with none, the Faces box takes view picks.
        # A loop tool (2B reset=True): after each Enter the form stays open, Faces empties and picks again,
        # the names clear and Display name takes focus; Role and Lock keep their values.
        refs = _selected_face_refs()
        from .options_host import OptionField, show_options
        # TI-E-018: one role vocabulary with Boundary Group, not a subset.
        from .commands_gp7 import _BOUNDARY_ROLES

        fields = (
            OptionField("members", "Faces", "pick", refs, kinds=("Face",), limit=0, reset=True,
                        help="Pick the faces in the view; click a picked face again to drop it."),
            OptionField("name", "Display name", "text", "", reset=True,
                        help="Empty names the region Surface N."),
            OptionField("export_name", "Export name", "text", "", reset=True),
            OptionField("role", "Role", "choice", "wall", _BOUNDARY_ROLES, remember=False),
            OptionField("lock_after_review", "Lock after review", "bool", False,
                        help="Lock the new region as reviewed: its names and role cannot then change "
                             "until it is unlocked deliberately."),
        )
        from . import surface_keys_params as kp  # BUG-2777: the op's other keys (Advanced)
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)

        def params(values):
            values = dict(values)
            if not str(values.get("name") or "").strip():
                _NAME_COUNTER[0] += 1
                values["name"] = "Surface %d" % _NAME_COUNTER[0]
            return kp.with_advanced(self.operation_id, name_surface_params({k: values[k] for k in own}), values, own)

        dock = show_options(
            "Name Surface", "Name Surface", fields,
            lambda values: invoke(self.operation_id, **params(values)),
            # Naming changes no geometry: nothing to preview (TI-E-012).
            instructions=tr("Pick faces, type the name, press Enter; double-click the tool to name one region after another. "
                         "Export names are validated before the semantic region is created."),
            prompt=tr("Pick faces, type the name, press Enter."),
        )
        _install_export_validation(dock)


def name_surface_params(values) -> dict:
    """SEM.SURFACE.CREATE parameters from the Name Surface form; refuses a region with no faces."""
    values = dict(values)
    faces = values.get("members") or ()
    values["members"] = [str(ref).strip() for ref in ([faces] if isinstance(faces, str) else faces) if str(ref).strip()]
    if not values["members"]:
        raise ValueError(tr("pick the faces to name"))
    if not values.get("export_name"):
        values.pop("export_name", None)
    if not values.get("lock_after_review"):
        values.pop("lock_after_review", None)
    return values


class NameVolume(_SelectionCommand):
    operation_id = "SEM.VOLUME.CREATE"
    menu_text = "Name Volume"
    tool_tip = "Name the selected solid as a fluid volume (reclassify in the panel)"

    def Activated(self):  # pragma: no cover
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        member = selection[0].Name
        fields = (
            OptionField("name", "Display name", "text",
                        next_region_name("Volume", session(FoamApp.ActiveDocument).named_regions())),
            OptionField("export_name", "Export name", "text", ""),
            OptionField("role", "Classification", "choice", "fluid_volume", (
                "fluid_volume", "solid_volume", "rotating_volume", "porous_volume",
                "refinement_volume", "overset_volume", "auxiliary_volume",
                "stationary_volume", "exclusion_volume",
            ), remember=False),
            OptionField("publish", "Fluid volume for meshing", "bool", True),
        )
        from . import surface_keys_params as kp  # BUG-2777: the op's other keys (Advanced)
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)

        def params(values):
            values = dict(values)
            extra = kp.params(self.operation_id, values, own)
            values = {name: values[name] for name in own}
            publish = values.pop("publish", True)
            values["intent"] = "fluid_volume" if publish else "authoring_geometry"
            if not values.get("export_name"):
                values.pop("export_name", None)
            return {**values, **extra}

        dock = show_options(
            "Name Volume", "Name Volume", fields,
            lambda values: invoke(self.operation_id, members=[member], **params(values)),
            # Naming changes no geometry: nothing to preview (TI-E-012).
            prompt=tr("Type the name of the volume, press Enter."),
        )
        _install_export_validation(dock)


#: BUG-2415: the export-name rule (Master Plan 12.3, foamcad.semantic.names.FOAM_PROFILE), shown when the
#: Name gives no automatic export name.
EXPORT_NAME_RULE = "starts with a letter; letters, digits and _ only; lower_snake_case"


def next_region_name(prefix, rows) -> str:
    """M7 D-B033-7: "<prefix> N" with the lowest N whose name and automatic export name no region of *rows*
    (``named_regions()``) holds. A per-session counter gave Volume 2, 3... with no volume in the model."""
    names = {str(row.get("display_name") or "").strip().lower() for row in rows}
    exports = {str(row.get("export_name") or "") for row in rows}
    number = 1
    while ("%s %d" % (prefix, number)).lower() in names or export_suggestion("%s %d" % (prefix, number)) in exports:
        number += 1
    return "%s %d" % (prefix, number)


def export_suggestion(display) -> str:
    """BUG-2415: the automatic export name for a Name, or "" when the Name has no usable characters."""
    from foamcad.semantic.names import suggest_export_name

    try:
        return suggest_export_name(str(display or "").strip())
    except ValueError:
        return ""


def _install_export_validation(dock):  # pragma: no cover - GUI
    """Live-check a region export field against the current Facade namespace."""
    if dock is None or "export_name" not in dock._foamcad_fields:
        return
    from .options_host import report_status  # C2-host: refusals go through the shared host

    export = dock._foamcad_fields["export_name"][0]
    display = dock._foamcad_fields.get("name", (None, None))[0]

    def validate(text):
        from foamcad.semantic.names import validate_export_name

        candidate = str(text).strip()
        if not candidate:
            # BUG-2415: a blank Name (or one with no usable characters) has no suggestion; the export box
            # shows the rule and OK waits for a valid typed export name.
            suggestion = export_suggestion(display.text() if display is not None else "")
            export.setPlaceholderText("" if suggestion else tr(EXPORT_NAME_RULE))
            report_status(dock, tr("Export name: automatic → %s") % suggestion if suggestion
                          else tr("Export name: type one (%s)") % tr(EXPORT_NAME_RULE), invalid=not suggestion)
            dock._foamcad_apply_button.setEnabled(bool(suggestion))
            return
        existing = {
            row["export_name"] for row in session(FoamApp.ActiveDocument).named_regions()
            if row.get("export_name")
        }
        violations = validate_export_name(candidate, existing=existing)
        if violations:
            report_status(
                dock, tr("Export name refused: {items}").format(
                          items="; ".join(kernel_words(item.message) for item in violations)), invalid=True
            )
            dock._foamcad_apply_button.setEnabled(False)
        else:
            report_status(dock, tr("Export name is valid and unique"))
            dock._foamcad_apply_button.setEnabled(True)

    export.textChanged.connect(validate)
    if display is not None:
        display.textChanged.connect(lambda _text: validate(export.text()))
    validate(export.text())


def _show_check(title, result):  # pragma: no cover - requires a GUI session
    """A6-06: a named-region check's findings as an issue list; choosing a row frames its faces."""
    try:
        from .panel_checks import show_check
    except ImportError:  # pragma: no cover - flat import path
        from panel_checks import show_check  # type: ignore[no-redef]
    return show_check(title, result)


class DetectOverlap(_FoamCADCommand):
    operation_id = "SEM.DETECT_OVERLAP"
    menu_text = "Detect Overlap"
    tool_tip = "List faces claimed by more than one published patch (12.9)"

    def Activated(self):  # pragma: no cover
        invoke_then(self.operation_id, lambda result: _show_check(tr("Region Overlap"), result))


class FindUnassigned(_FoamCADCommand):
    operation_id = "SEM.FIND_UNASSIGNED"
    menu_text = "Find Unassigned"
    tool_tip = "List external faces that belong to no published patch (12.16)"

    def Activated(self):  # pragma: no cover
        invoke_then(self.operation_id, lambda result: _show_check(tr("Unassigned Faces"), result))


class ValidateNames(_FoamCADCommand):
    operation_id = "SEM.VALIDATE"
    menu_text = "Validate"
    tool_tip = "Run every 12.16 publication gate and report the findings"

    def Activated(self):  # pragma: no cover
        _check_with_options(self, "ValidateNames", lambda result: _show_check(tr("Named Regions Validation"), result),
                            # D-B035-6: the words follow the Gate set field (publication or authoring)
                            tr("Runs the gates of the chosen Gate set on Enter; the findings open as a list."),
                            prompt=tr("Press Enter to run the gates of the chosen Gate set."))


class ReviewQueue(_FoamCADCommand):
    operation_id = "SEM.REVIEW.LIST"
    menu_text = "Review Queue"
    tool_tip = (
        "List regions whose mapping awaits a human decision (12.15). Resolve "
        "them in the Named Regions panel."
    )

    def Activated(self):  # pragma: no cover
        _check_with_options(self, "ReviewQueue", lambda result: _show_check(tr("Review List"), result),
                            tr("Lists the regions in the chosen review state on Enter."),
                            prompt=tr("Choose the review state, then press Enter."))


def _check_with_options(command, tool_id, show, instructions, prompt=""):  # pragma: no cover - GUI
    """BUG-2777: a read-only region check with its operation's options in a panel; Enter runs it."""
    from .options_host import OptionField, show_options
    from . import surface_keys_params as kp

    fields = tuple(OptionField(**dict(kp.field_kwargs(command.operation_id, key), group=""))
                   for key in kp.specs(command.operation_id))
    show_options(tool_id, command.menu_text, fields,
                 lambda values: invoke_then(command.operation_id, show,
                                            **kp.params(command.operation_id, values)),
                 instructions=instructions,
                 prompt=prompt)


class NamedRegionsPanel(_FoamCADCommand):
    operation_id = "SEM.VALIDATE"
    menu_text = "Named Regions Panel"
    tool_tip = "Open the Named Regions panel (12.10)"

    def Activated(self):  # pragma: no cover
        from .panel import show_named_regions_panel

        show_named_regions_panel()


class StartAgentSession:
    """Expose the active document through its local, owner-thread-safe session."""

    menu_text = "Start Agent Session"
    tool_tip = "Allow a local MCP agent to work on this open document"

    def GetResources(self):  # pragma: no cover - FoamCAD GUI metadata
        try:
            from .icon_map import icon_path
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from icon_map import icon_path  # type: ignore[no-redef]
        return {
            "MenuText": self.menu_text,
            "ToolTip": self.tool_tip,
            "Pixmap": icon_path("journal"),
        }

    def IsActive(self):  # pragma: no cover - FoamCAD GUI state
        return FoamApp.ActiveDocument is not None

    def Activated(self):  # pragma: no cover - GUI
        live = start_agent_session()
        # BUG-3413: on the status line too (the Report view alone gave the ribbon click no visible answer)
        user_message(agent_session_text(live.service.document_id, live.session_id))
        return live


def agent_session_text(document_id, session_id) -> str:
    """What Start Agent Session says once the document's session is running."""
    return tr("[FoamCAD] Agent session running for %s (session %s): a local MCP client can attach to it\n") % (
        document_id, session_id)


def _sketch_in_edit():  # pragma: no cover - FoamCAD GUI state
    gui = FoamGui.activeDocument()
    obj = getattr(gui.getInEdit() if gui is not None else None, "Object", None)
    if obj is not None and str(getattr(obj, "TypeId", "")).startswith("Sketcher::"):
        return obj
    return None


class SketchValidate:
    """Validate that also works inside Sketch Mode (TI-C-012).

    Native Sketcher_ValidateSketch is inactive while a sketch is in edit. In
    edit this reads the solver's own verdict (read-only, no facade mutation);
    outside edit it defers to the native validator.
    """

    menu_text = "Validate Sketch"
    tool_tip = ("Report conflicting, redundant and malformed constraints and "
                "the remaining degrees of freedom")

    def GetResources(self):  # pragma: no cover - FoamCAD GUI metadata
        try:
            from .icon_map import icon_path
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from icon_map import icon_path  # type: ignore[no-redef]
        return {
            "MenuText": self.menu_text,
            "ToolTip": self.tool_tip,
            "Pixmap": icon_path("skvalidate"),
            "CmdType": "ForEdit",
        }

    def IsActive(self):  # pragma: no cover - FoamCAD GUI state
        if _sketch_in_edit() is not None:
            return True
        native = FoamGui.Command.get("Sketcher_ValidateSketch")
        return bool(native is not None and native.isActive())

    def Activated(self):  # pragma: no cover - GUI
        sketch = _sketch_in_edit()
        if sketch is None:
            FoamGui.runCommand("Sketcher_ValidateSketch")
            return
        from .draw_session import solver_report
        from .statusbar import user_error, user_message, user_warning

        try:
            sketch.solve()  # refresh the solver's verdict before reading it
        except Exception:  # noqa: BLE001 - the verdict below still stands
            pass
        report = solver_report(sketch)
        if report is None:
            user_message(tr("[FoamCAD] {Label}: no constraint conflicts, redundancies or malformed "
                            "constraints\n").format(Label=sketch.Label))
            return
        level, text, conflicting = report
        (user_error if level == "error" else user_warning)(text + "\n")
        FoamGui.Selection.clearSelection()
        for number in conflicting:
            FoamGui.Selection.addSelection(
                sketch.Document.Name, sketch.Name, f"Constraint{number}")


class SketchFillet(_FoamCADCommand):
    """CAD.SKETCH.FILLET: Sketch Fillet with a typed radius (TI-C-014).

    Replaces the ribbon's native Sketcher_CreateFillet, which guesses the
    radius and has no field for it.  Available only while a sketch is in edit.
    """

    operation_id = "CAD.SKETCH.FILLET"
    menu_text = "Sketch Fillet"
    tool_tip = ("Round sketch corners with an exact radius: type the radius, "
                "pick corners or two lines, press Enter")

    def GetResources(self):
        resources = super().GetResources()
        resources["CmdType"] = "ForEdit"
        return resources

    def IsActive(self):  # pragma: no cover - FoamCAD GUI state
        return _sketch_in_edit() is not None and super().IsActive()

    def Activated(self):  # pragma: no cover - GUI
        from .sketch_fillet import show

        sketch = _sketch_in_edit()
        if sketch is not None:
            show(sketch)


#: GUI command name -> class. Names are FoamCAD-prefixed to avoid colliding
#: with native FoamCAD commands, which remain registered and reachable (3.3).
COMMANDS: dict[str, type] = {
    "FoamCAD_CreateBox": CreateBox,
    "FoamCAD_CreateCylinder": CreateCylinder,
    "FoamCAD_CreateSphere": CreateSphere,
    "FoamCAD_CreateCone": CreateCone,
    "FoamCAD_CreateTorus": CreateTorus,
    "FoamCAD_CreateSketch": CreateSketch,
    "FoamCAD_SketchAtStation": SketchAtStation,
    "FoamCAD_ReferenceImage": ReferenceImage,
    "FoamCAD_EditUnderlay": EditUnderlay,
    "FoamCAD_Camera": CameraPanel,
    "FoamCAD_MatchPhotoCamera": MatchPhotoCamera,
    "FoamCAD_DeleteCamera": DeleteCamera,
    "FoamCAD_RenderCamera": RenderCamera,
    "FoamCAD_Pad": Pad,
    "FoamCAD_Fuse": Fuse,
    "FoamCAD_Cut": Cut,
    "FoamCAD_Common": Common,
    "FoamCAD_Measure": Measure,
    "FoamCAD_Revolve": Revolve,
    "FoamCAD_Pocket": Pocket,
    "FoamCAD_Hole": Hole,
    "FoamCAD_Shell": Shell,
    "FoamCAD_Fillet": Fillet,
    "FoamCAD_Chamfer": Chamfer,
    "FoamCAD_Mirror": Mirror,
    "FoamCAD_PatternLinear": PatternLinear,
    "FoamCAD_PatternCircular": PatternCircular,
    "FoamCAD_PatternDriven": PatternDriven,
    "FoamCAD_SurfaceSew": SurfaceSew,
    "FoamCAD_CreateDatum": CreateDatum,
    "FoamCAD_EditDatum": EditDatum,
    "FoamCAD_CreationPanel": CreationPanel,
    "FoamCAD_SectionPanel": SectionPanel,
    "FoamCAD_FeatureBrowser": FeatureBrowser,
    "FoamCAD_WorkflowHistory": WorkflowHistory,
    "FoamCAD_Select": Select,
    "FoamCAD_SelectTangent": SelectTangent,
    "FoamCAD_SelectCoplanar": SelectCoplanar,
    "FoamCAD_SelectSameRadius": SelectSameRadius,
    "FoamCAD_SelectHoles": SelectHoles,
    "FoamCAD_Pull": Pull,
    "FoamCAD_PullRadius": PullRadius,
    "FoamCAD_MoveFace": MoveFace,
    "FoamCAD_OffsetFace": OffsetFace,
    "FoamCAD_Fill": Fill,
    "FoamCAD_FillHole": FillHole,
    "FoamCAD_FillRound": FillRound,
    "FoamCAD_SuppressEdit": SuppressEdit,
    "FoamCAD_ShowStack": ShowStack,
    "FoamCAD_PrepAnalyze": PrepAnalyze,
    "FoamCAD_PrepHeal": PrepHeal,
    "FoamCAD_PrepSew": PrepSew,
    "FoamCAD_PrepRemoveSmall": PrepRemoveSmall,
    "FoamCAD_PrepCapOpening": PrepCapOpening,
    "FoamCAD_PrepDefeatureHole": PrepDefeatureHole,
    "FoamCAD_PrepDefeatureFillet": PrepDefeatureFillet,
    "FoamCAD_EnclosureBox": EnclosureBox,
    "FoamCAD_SubtractObstacle": SubtractObstacle,
    "FoamCAD_ExtractInternal": ExtractInternal,
    "FoamCAD_RotatingRegion": RotatingRegion,
    "FoamCAD_PorousRegion": PorousRegion,
    "FoamCAD_RefinementVolume": RefinementVolume,
    "FoamCAD_OversetRegion": OversetRegion,
    "FoamCAD_ChtSplit": ChtSplit,
    "FoamCAD_ShareTopology": ShareTopology,
    "FoamCAD_BaffleDefine": BaffleDefine,
    "FoamCAD_NameSurface": NameSurface,
    "FoamCAD_NameVolume": NameVolume,
    "FoamCAD_DetectOverlap": DetectOverlap,
    "FoamCAD_FindUnassigned": FindUnassigned,
    "FoamCAD_ValidateNames": ValidateNames,
    "FoamCAD_ReviewQueue": ReviewQueue,
    "FoamCAD_NamedRegionsPanel": NamedRegionsPanel,
    "FoamCAD_StartAgentSession": StartAgentSession,
    "FoamCAD_SketchValidate": SketchValidate,
    "FoamCAD_SketchFillet": SketchFillet,
}


#: The Direct Edit workspace toolbar (5.2): select, pull, move, fill, combine,
#: and the stack. Combine/Split reuse the Model workspace's boolean commands --
#: 7.5's Combine *is* the boolean tool under a different name, and shipping two
#: buttons that call the same handler would be theatre.
DIRECT_TOOLBAR = (
    "FoamCAD_Select",
    "FoamCAD_SelectTangent",
    "FoamCAD_SelectCoplanar",
    "FoamCAD_SelectSameRadius",
    "FoamCAD_SelectHoles",
    "FoamCAD_Pull",
    "FoamCAD_PullRadius",
    "FoamCAD_MoveFace",
    "FoamCAD_OffsetFace",
    "FoamCAD_Fill",
    "FoamCAD_FillHole",
    "FoamCAD_FillRound",
    "FoamCAD_Fuse",
    "FoamCAD_Cut",
    "FoamCAD_Common",
    "FoamCAD_ShowStack",
    "FoamCAD_SuppressEdit",
)

#: The Prepare workspace toolbar (5.3): inspect, repair, defeature, then the
#: FC6 domain constructions, in the order 5.3 lists the tools.
PREPARE_TOOLBAR = (
    "FoamCAD_PrepAnalyze",
    "FoamCAD_PrepHeal",
    "FoamCAD_PrepSew",
    "FoamCAD_PrepRemoveSmall",
    "FoamCAD_PrepDefeatureHole",
    "FoamCAD_PrepDefeatureFillet",
    "FoamCAD_PrepCapOpening",
    "FoamCAD_ExtractInternal",
    "FoamCAD_EnclosureBox",
    "FoamCAD_SubtractObstacle",
    "FoamCAD_RotatingRegion",
    "FoamCAD_PorousRegion",
    "FoamCAD_RefinementVolume",
    "FoamCAD_OversetRegion",
    "FoamCAD_ChtSplit",
    "FoamCAD_ShareTopology",
    "FoamCAD_BaffleDefine",
)

#: The Named Regions workspace toolbar (5.4). Region-addressed operations
#: (rename, merge, split, resolve) live in the panel, where a region can be
#: picked from the table; the toolbar carries what works from a 3D selection.
REGIONS_TOOLBAR = (
    "FoamCAD_NamedRegionsPanel",
    "FoamCAD_NameSurface",
    "FoamCAD_NameVolume",
    "FoamCAD_DetectOverlap",
    "FoamCAD_FindUnassigned",
    "FoamCAD_ValidateNames",
    "FoamCAD_ReviewQueue",
)

#: The Model workspace toolbar (5.1), grouped the way the master plan lists the
#: groups: create, add/remove material, boolean, dress-up, pattern, datum,
#: inspect.
MODEL_TOOLBAR = (
    "FoamCAD_StartAgentSession",
    "FoamCAD_CreateSketch",
    "FoamCAD_CreateBox",
    "FoamCAD_CreateCylinder",
    "FoamCAD_Pad",
    "FoamCAD_Pocket",
    "FoamCAD_Revolve",
    "FoamCAD_Sweep",
    "FoamCAD_Loft",
    "FoamCAD_Hole",
    "FoamCAD_Fuse",
    "FoamCAD_Cut",
    "FoamCAD_Common",
    "FoamCAD_Fillet",
    "FoamCAD_Chamfer",
    "FoamCAD_Shell",
    "FoamCAD_Mirror",
    "FoamCAD_PatternLinear",
    "FoamCAD_PatternCircular",
    "FoamCAD_PatternDriven",
    "FoamCAD_SurfaceFill",
    "FoamCAD_SurfaceSew",
    "FoamCAD_CreateDatum",
    "FoamCAD_Measure",
    "FoamCAD_FeatureBrowser",
)


def discover_family_commands() -> dict[str, type]:
    """Merge in the per-family command modules that sit beside this one.

    The curated command set is one command per matrix row that declares
    `gui=required`, and there are 118 such rows. Holding them all in this file
    made it the one place every workspace's work had to queue behind, so each
    family now owns `commands_<family>.py` and this discovers them.

    Import failures are reported and skipped rather than raised. `InitGui`
    registers commands before `addWorkbench`, so an exception escaping here
    would take every FoamCAD workspace out of the workbench list -- a missing
    toolbar is recoverable, a missing product is not. That trade is the same
    one `_register_commands` documents, and it is repeated here because this
    is where a third-party or half-finished module would actually break.

    A family that shadows an existing command name is a mistake worth hearing
    about, so the collision is reported rather than silently resolved.
    """
    import importlib  # noqa: PLC0415
    import pkgutil  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    merged: dict[str, type] = {}
    package_dir = Path(__file__).resolve().parent
    for info in pkgutil.iter_modules([str(package_dir)]):
        if not info.name.startswith("commands_"):
            continue
        try:
            module = importlib.import_module(f"Gui.{info.name}")
        except Exception:  # noqa: BLE001 - a broken family must not cost the product
            try:
                module = importlib.import_module(info.name)
            except Exception as exc:  # noqa: BLE001
                user_error(
                    f"[FoamCAD] command family {info.name} did not load: {exc}\n"  # i18n-ok: diagnostic
                )
                continue
        for name, cls in getattr(module, "COMMANDS", {}).items():
            if name in COMMANDS or name in merged:
                user_error(
                    f"[FoamCAD] {info.name} redefines command {name}; keeping the first\n"  # i18n-ok: diagnostic
                )
                continue
            merged[name] = cls
    return merged


_REGISTERED_COMMANDS = {}


#: Form-only commands: with a valid selection, Activated() only opens an
#: options form. An open form may re-run its command on a new pick (P1 #10).
#: Create Sketch is included on purpose (BUG-1560, C2-host): its open Support
#: form is a "waiting for a face" state, so a planar face picked there is the
#: same intent as preselecting it and makes the face sketch (one undo step).
#: Commands that commit on other selections (Remove Holes/Fillets with faces
#: picked) and Measure (it follows the live selection) stay absent.
RETARGET_COMMANDS = frozenset({
    "FoamCAD_Pad", "FoamCAD_Revolve", "FoamCAD_Pocket",
    "FoamCAD_Shell", "FoamCAD_Fillet", "FoamCAD_Chamfer",
    "FoamCAD_Mirror", "FoamCAD_PatternLinear", "FoamCAD_PatternCircular", "FoamCAD_PatternDriven",
    "FoamCAD_PrepAnalyze", "FoamCAD_PrepHeal", "FoamCAD_PrepSew",
    "FoamCAD_PrepRemoveSmall", "FoamCAD_EnclosureBox", "FoamCAD_ExtractInternal",
    "FoamCAD_NameVolume", "FoamCAD_EditDatum", "FoamCAD_CreateSketch",
    # BUG-1573: family commands whose Activated only opens a form whose Done commits
    "FoamCAD_PrepFillHoles", "FoamCAD_PrepFixTopology", "FoamCAD_RepairFixAll", "FoamCAD_VolumeExtract",
    # PLAN-027 B (BUG-3869, BUG-3940): each only opens its form, so a Ctrl+click that adds a body extends the open
    # tool (owner 2026-11-22) instead of "Still targeting ..." and a commit on the first picks only
    "FoamCAD_DirectCombineSubtract", "FoamCAD_DirectCombineIntersect", "FoamCAD_DirectSplitBody",
    "FoamCAD_DirectSplitFace", "FoamCAD_DirectImprint", "FoamCAD_Scale",
})


def _records_opening(name, activated, command=None):
    """Wrap ``Activated`` so the form it opens knows which command to re-run.

    BUG-1551 / BUG-1573: a command with a ``toolmode.TOOL_MODES`` row that was given its *command* arms as a
    persistent tool when it is run with nothing selected, whatever its own selection reader does, so Pad and the
    repair commands (which read the selection themselves) arm exactly like the ``_SelectionCommand`` family.
    """
    from . import options_host

    def run(*args, **kwargs):
        if command is not None and not FoamGui.Selection.getSelection():
            from .toolmode import mode_for

            if mode_for(name) is not None and _arm_tool(command):
                return None
        options_host._OPENING[0] = name
        try:
            return activated(*args, **kwargs)
        finally:
            options_host._OPENING[0] = ""

    return run


def _on_group_members(name, activated):
    """BUG-5177: a picked Symmetry / Pattern group stands for the member it shows."""

    def run(*args, **kwargs):
        from .group_pick import on_members

        on_members(name)
        return activated(*args, **kwargs)

    return run


def _finishes_sketch(name, activated, title):
    """PLAN-032 D2 (BUG-4657): a Design or Surface tool chosen while a sketch is open finishes the sketch first."""

    def run(*args, **kwargs):
        from .sketch_fillet import sketch_in_edit

        if sketch_in_edit() is None:
            return activated(*args, **kwargs)
        from .draw_session import finish_then
        from .i18n import tr
        from .native_tasks import run_command
        from .ribbon_spec import SKETCH_STARTERS

        def start():
            if name in SKETCH_STARTERS:  # F-13-2: a new sketch, not one on the surfaces the finished one selected
                FoamGui.Selection.clearSelection()
            run_command(name)

        return finish_then(tr(title), start)

    return run


def _live_in_edit(resources):
    """D2: without ForEdit the core greys a command that has a toolbar action (Pad, Revolve, Hole, Fillet, ...) while
    a sketch is open, so it could not be chosen; the tools without one (Box, Pull, Spline) stayed on."""

    def run():
        return {**resources(), "CmdType": "AlterDoc|Alter3DView|AlterSelection|ForEdit"}  # i18n-ok: command flags

    return run


def register() -> list[str]:
    """Register every FoamCAD GUI command with FoamCAD."""
    import sys  # noqa: PLC0415
    # D-B089-1: FoamCAD names a Python command's module after the file that registers it, so a recorded macro
    # starts with `import commands`; that name is this module, which is not importable as a top-level name.
    sys.modules.setdefault("commands", sys.modules[__name__])
    from .history_observer import install
    from .toolmode import FORM_OPENING_COMMANDS
    install()
    from .commands_layout import install_open_refresh
    install_open_refresh()  # BUG-701: automatic layout links follow their master when a document opens
    from .view_tools import install_clipping_closer
    install_clipping_closer()  # M7 D-B070-3: the Section Planes panel closes with its view
    from foamcad.publish import foammesh_handoff
    foammesh_handoff.SESSION_LOOKUP = _live_session   # FoamMesh hand-off: a save writes from the live regions
    foammesh_handoff.install_observer()
    from foamcad.publish import foammesh_handover
    from .foammesh_handover import start_detached
    foammesh_handover.LAUNCHER = start_detached   # PUB.FOAMMESH_HANDOVER starts FoamMesh through Qt
    from .ribbon_spec import SKETCH_STARTERS, model_tool_commands
    model_tools = model_tool_commands()
    everything = dict(COMMANDS)
    everything.update(discover_family_commands())
    for name, cls in everything.items():
        if name not in _REGISTERED_COMMANDS:
            instance = cls()
            instance._foamcad_command = name  # PLAN-021 2C.2: `_arm_tool` arms this command's own mode
            if name in RETARGET_COMMANDS or name in FORM_OPENING_COMMANDS:
                instance.Activated = _records_opening(name, instance.Activated, instance)
            if name in model_tools or name in SKETCH_STARTERS:
                instance.Activated = _finishes_sketch(name, instance.Activated, instance.menu_text)
                instance.GetResources = _live_in_edit(instance.GetResources)
            if name in model_tools:
                instance.Activated = _on_group_members(name, instance.Activated)
            FoamGui.addCommand(name, instance)
            _REGISTERED_COMMANDS[name] = instance
    return sorted(everything)
