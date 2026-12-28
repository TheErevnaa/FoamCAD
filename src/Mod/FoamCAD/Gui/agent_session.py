"""Owner-thread bridge for a live FoamCAD agent session.

The IPC server deliberately runs on background threads.  FoamCAD document
objects do not: every read and mutation of the live document must return to
the Qt GUI thread.  This adapter is the narrow boundary between those facts.
It owns no CAD logic; SessionService still validates, journals, and invokes the
shared Facade.
"""

from __future__ import annotations

import contextlib
import os
import threading
from typing import Any, Callable
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


class LiveAgentSession:
    """A discoverable, owner-thread-safe session for one open document."""

    def __init__(self, facade: Any, *, session_id: str | None = None) -> None:
        from foamcad.agent.session import SessionServer, SessionService

        self.facade = facade
        self._dispatcher = _QtOwnerDispatcher()
        self.service = SessionService(
            facade, session_id=session_id, owner_mode="live_gui"
        )
        self.service.set_owner_dispatcher(self._dispatch)
        self.service.view_capturer = lambda args: _keeping_active_document(  # BUG-2922
            capture_view, self.facade.document, args)
        self.service.view_preparer = lambda args: prepare_capture(self.facade.document, args)  # BUG-2657
        self.service.view_controller = self._view_tool
        self.service.gui_bridge = self._gui_bridge  # PLAN-028: GUI-only actions of contributed MCP tools
        self.service.query_providers = _query_providers  # BUG-2825: QUERY.CURRENT_SELECTION reads this window
        self.service.pending_work = lambda: _pending_work(self.facade.document)  # BUG-3600
        from foamcad.agent.input_tools import enabled as input_enabled

        self.service.input_controller = self._input_tool  # PLAN-023A: off unless FOAMCAD_MCP_INPUT=1
        self.service.input_enabled = input_enabled()
        self.service.proposals.listener = self._proposal_changed
        self.service.native_reconciler = self._reconcile_native
        self.service.offload_submitter = self._offload_submit
        self.service.offload_canceller = self._offload_cancel
        self.service.keep_modified = _keeping_modified  # BUG-4466: the base checkpoint is not an edit
        self.service.refuse_beside_dialog = refuse_beside_dialog  # F-29-1
        from .agent_show_steps import Follow, StepView

        self.follow = Follow(self._live_document)
        self.service.step_landed = self.follow.landed  # BUG-5243
        self.service.step_view = StepView(self._live_document, self._dispatcher.call)  # BUG-5244
        self.service.refuse_between_steps = refuse_between_steps
        self._execute_unguarded = self.service._execute_internal
        self.service._execute_internal = self._execute_guarded
        self.server = SessionServer(self.service)
        self.started = False

    @property
    def session_id(self) -> str:
        return self.service.session_id

    def start(self) -> "LiveAgentSession":
        if not self.started:
            self.server.start()
            self.started = True
        return self

    def stop(self) -> None:
        if self.started:
            self.server.stop()
            self.started = False
            from .input_tools import end_hold

            end_hold()  # BUG-5065
        self.service.close()

    def _live_document(self) -> Any:
        """BUG-4358: this session's document, or a refusal naming what to do when its window closed it (R12-C1b,
        R13-C1: Ctrl+F4 on an unsaved document left the session answering, and every ui_state was INTERNAL_FAILURE
        "Cannot access attribute 'Name' of deleted object" until session_attach)."""
        document = self.facade.document
        if document_gone(document):
            from foamcad.agent.errors import CadApiError, ErrorCode

            raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                              "the document of this session was closed; call session_list, then session_attach "
                              "to a window that is open")  # i18n-ok: MCP client error, not GUI text
        return document

    def _view_tool(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """A `view_*` MCP tool on this document's 3D view (ADR-MCP-001)."""
        from .view_tools import apply

        with self.follow.agent_view():  # BUG-5243
            return _keeping_active_document(apply, self._live_document(), tool, args)  # BUG-2922

    def _gui_bridge(self, target: str, args: dict[str, Any]) -> dict[str, Any]:
        """PLAN-028: a contributed MCP tool's GUI-only action (`foamcad.agent.tool_hooks`, ``ctx.gui``).

        `target` is ``"agent_<module>:<function>"`` of this package; the function runs on this document as the
        GUI's own control runs it, the user's active document put back after (BUG-2922)."""
        import importlib

        module_name, _sep, function = target.partition(":")
        if not module_name.startswith("agent_") or not function or function.startswith("_"):
            raise ValueError(f"not a GUI bridge target: {target!r}")  # i18n-ok: MCP client error, not GUI text
        try:
            module = importlib.import_module(f"{__package__}.{module_name}" if __package__ else module_name)
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            module = importlib.import_module(module_name)
        return _keeping_active_document(getattr(module, function), self.facade.document, args)

    def _input_tool(self, tool: str, args: dict[str, Any]) -> Any:
        """An `input_*` / `ui_state` MCP tool on this window: simulated Qt input (PLAN-023A)."""
        from .input_tools import apply

        return apply(self._live_document(), tool, args)  # BUG-4358

    def _proposal_changed(self, proposal: Any) -> None:
        """List a submitted or decided proposal in the Agent Proposals dock (P7)."""
        from .agent_proposals import notify

        notify(self, proposal)

    def confirm_proposal(self, proposal_id: str) -> dict[str, Any]:
        """The dock's Confirm: run the proposal once as the user, like a GUI command.

        Native edits are journaled first (so a moved model makes the proposal
        stale) and the run is suspended, so it is journaled once, as the
        user's step, not again as a native change.
        """
        from .history_observer import install as install_history, suspend

        document = self.facade.document
        install_history().reconcile(document, "Native changes before modeling command")
        with suspend(document):
            result = self.service.confirm_proposal(proposal_id, decided_by="gui")
            if result.get("new_revision"):
                from foamcad.agent.persistence import save_to_document

                save_to_document(self.facade)
        return result

    def _execute_guarded(self, request: Any) -> Any:
        """BUG-296: a mutation never lands under a tool panel that holds an uncommitted edit.

        The panel previews against the model it captured; committing under it would discard the
        user's edit (the panel retires when the model changes). Refused with BUSY_DOCUMENT
        (retryable) and ``details.reason == "tool_panel_open"``; document and panel are untouched.
        BUG-3225 (D9 C14): a read (CAD.CAMERA.GET, a measure, an export) is never refused, and a panel kept
        open after its commit with no new edit does not hold the document (`panel_holds_document`).
        """
        tool = panel_in_the_way(request.operation_id) if request.mode == "execute" else ""
        if not tool:
            from foamcad.facade.dispatch import READ_ONLY_OPERATIONS

            # BUG-4407: a read leaves every document's modified mark as it found it (a status solve, the session's
            # base checkpoint copy). A read that did commit a revision (it created or changed something) keeps it.
            # BUG-4466: so does any request that committed nothing (refused, failed, a dry run): the session's base
            # checkpoint writes the workflow property before the facade refuses the request. A request still
            # running in a worker has no revisions yet; its commit marks the document when it lands.
            read = request.operation_id in READ_ONLY_OPERATIONS
            flags = _modified_flags()
            response = self._execute_unguarded(request)
            before = getattr(response, "before_revision", None)
            if flags and before == getattr(response, "after_revision", None) and (read or before):
                _restore_modified(flags)
            self._frame_import(request, response)
            return response
        from foamcad.agent.protocol import ApiResponse

        return ApiResponse.from_error(request.operation_id, tool_panel_error(tool), revision=str(self.service.revision),
                                      request_id=request.request_id)

    def _offload_submit(self, command: Any) -> Any:
        """Milestone C: hand an offloadable command to a worker (owner thread), or None to run it here.

        The same gate as a GUI command (`offload_host.try_submit`: FOAMCAD_OFFLOAD / preference and
        OFFLOAD_COMMANDS); the session then waits for the job on the MCP caller's thread. In the default
        "auto" mode heavy Booleans go to a worker here too, so MCP no longer freezes the GUI on them."""
        from . import offload_host

        return offload_host.try_submit(self.facade.document, self.facade, command)

    def _offload_cancel(self, job_id: str) -> Any:
        """Terminate a job's worker (any thread; OffloadService.cancel is thread safe). The host finds
        the service by job id, so no document is touched off the owner thread."""
        from . import offload_host

        offload_host.host()._cancel(job_id)

    def _reconcile_native(self) -> None:
        """Journal pending native edits before the session's revision is read (BUG-105).

        A native edit outside a transaction only marks the document dirty; it
        became a revision when the next agent request reconciled it, so the
        revision read before that request was already stale and the request
        was refused once. Off the owner thread nothing touches FoamCAD: every
        IPC read is dispatched, and _dispatch reconciles first.
        """
        if self._dispatcher.on_owner_thread() and not open_dialog():
            from .history_observer import install as install_history

            install_history().reconcile(self.facade.document, "Native changes before agent command")

    def _dispatch(self, callback: Callable[[], Any]) -> Any:
        """Run an agent request and initialize any new region view on the owner thread.

        Like a GUI command (commands.invoke), earlier native edits are
        reconciled first and the request runs suspended, so the agent step is
        journaled once, as the agent's, not again as a native change.
        """
        def run():
            from .history_observer import install as install_history, suspend

            # BUG-4358 (R14-C2): every owner-thread request comes here first; the reconcile below read the closed
            # document's Name and answered INTERNAL_FAILURE before any tool reached `_live_document`.
            document = self.facade.document
            if document is not None:
                document = self._live_document()
            if open_dialog():
                # F-29-1: what the user's dialog has changed so far is no step until OK: no revision for it (Cancel
                # would make a second one, and the agent's next request would be stale), nothing written beside it
                return callback()
            install_history().reconcile(document, "Native changes before agent command")
            with suspend(document):
                result = callback()
                try:
                    from foamcad.facade.history import outside_undo
                    from .sketch_surface import ensure_document_region_displays

                    # BUG-4397/4407: giving a region its view provider is display set-up, not an edit: recorded under
                    # an armed tool's transaction name (the sketcher's Dimension) it was a 'Dimension' undo step, and
                    # it marked the document modified.
                    flags = _modified_flags()
                    with outside_undo():
                        ensure_document_region_displays(document)
                    _restore_modified(flags)
                except Exception as exc:  # view failure cannot undo an agent commit
                    import FoamApp
                    FoamApp.Console.PrintWarning(
                        f"[FoamCAD] could not initialize a sketch region view: {exc}\n"
                    )
            return result

        return self._dispatcher.call(run)

    def _frame_import(self, request: Any, response: Any) -> None:
        """BUG-3062: an agent import ends with the model in view, as GUI File > Import does (BUG-2760).

        Owner thread, after the request ran. Into a document that already shows a model neither open_router
        nor the first-feature observer frames, so the import does it here. An import the scheduler runs is
        still pending here (``finished`` / ``response``); a timer on the owner thread looks again until it has
        finished (nothing waits), then frames it.
        """
        if request.mode != "execute" or not str(request.operation_id).startswith("DOC.IMPORT."):
            return
        finished = getattr(response, "finished", None)
        if finished is None:
            _frame_import(self.facade.document, response)
            return

        def when_finished():
            if not finished.is_set():
                _later(_IMPORT_FRAME_POLL_MS, when_finished)
                return
            try:
                _frame_import(self.facade.document, response.response)
            except Exception:  # noqa: BLE001 - the document closed meanwhile: nothing to frame
                pass

        when_finished()


#: Milliseconds between looks at a scheduled agent import that has not finished yet (BUG-3062).
_IMPORT_FRAME_POLL_MS = 100


def _modified_flags() -> list:
    """BUG-4407: ``(Gui document, Modified)`` of every open document, for `_restore_modified`."""
    try:
        import FoamApp
        import FoamGui

        documents = [FoamGui.getDocument(name) for name in FoamApp.listDocuments()]
        return [(document, bool(document.Modified)) for document in documents if document is not None]
    except Exception:  # noqa: BLE001 - no GUI documents: nothing to keep
        return []


def _restore_modified(flags: list) -> None:
    """Put back the modified marks `_modified_flags` read (the tab's '*')."""
    for document, modified in flags:
        try:
            if bool(document.Modified) != modified:
                document.Modified = modified
        except Exception:  # noqa: BLE001 - a document closed meanwhile
            pass


@contextlib.contextmanager
def _keeping_modified():
    """BUG-4466: run the block (the session's base checkpoint), then put back every document's modified mark."""
    flags = _modified_flags()
    try:
        yield
    finally:
        _restore_modified(flags)


def linked_part_file(app: Any, name: str) -> str:
    """BUG-4231: the saved file of document `name` when an App::Link of another open document shows one of its
    objects (an assembly component), else ""."""
    documents = app.listDocuments()
    document = documents.get(name)
    path = getattr(document, "FileName", "") if document is not None else ""
    if not path or not os.path.isfile(path):
        return ""
    for other_name, other in documents.items():
        if other_name == name:
            continue
        for obj in getattr(other, "Objects", ()):
            linked = getattr(obj, "LinkedObject", None) if getattr(obj, "TypeId", "") == "App::Link" else None
            if linked is not None and getattr(linked, "Document", None) is document:
                return path
    return ""


def _later(ms: int, fn: Callable[[], Any]) -> None:  # pragma: no cover - GUI host
    """Run *fn* on the GUI thread after *ms* milliseconds."""
    from PySide6 import QtCore

    QtCore.QTimer.singleShot(ms, fn)


def _frame_import(document: Any, response: Any) -> None:
    """Owner thread: fit *document*'s view once its meshes are drawn, when the import *response* committed."""
    if getattr(response, "status", "") not in ("COMMITTED", "REQUIRES_REVIEW"):
        return
    try:
        from .native_calls import frame

        frame(document.Name, always=True)
    except Exception as exc:  # noqa: BLE001 - a view failure cannot undo the import
        import FoamApp
        FoamApp.Console.PrintWarning(f"[FoamCAD] could not frame the imported model: {exc}\n")


#: Operations that leave the model, and so an open tool panel's captured state, alone.
_PANEL_SAFE_OPERATIONS = frozenset({"DOC.SAVE", "DOC.SAVE_AS"})


def panel_guards(operation_id: str) -> bool:
    """Whether an open tool panel can refuse `operation_id` (BUG-296). BUG-3225: an operation that changes
    nothing (``footprint.classify``: a read, a report, an export) never is."""
    if operation_id in _PANEL_SAFE_OPERATIONS:
        return False
    from foamcad.facade.footprint import classify

    try:
        return bool(classify(str(operation_id)).get("mutating", True))
    except Exception:  # noqa: BLE001 - an operation the tables do not know: guarded, as before
        return True


def panel_holds_document(dock) -> bool:
    """Whether an open, visible tool panel holds the document against an agent's change (BUG-296, BUG-3225).

    It does while it shows a live preview (`_foamcad_preview`), unless the panel says it has no edit pending
    (`_foamcad_pending_edit()` False): D9 C14 keeps every tool open and armed after its commit, and that
    armed form holds nothing a change could discard. A panel that cannot say holds, as before."""
    if (dock is None or not dock.isVisible() or getattr(dock, "_foamcad_context_summary", False)
            or getattr(dock, "_foamcad_preview", None) is None):
        return False
    pending = getattr(dock, "_foamcad_pending_edit", None)
    if callable(pending):
        try:
            return bool(pending())
        except Exception:  # noqa: BLE001 - a panel being torn down: hold, as before
            return True
    return True


def open_tool_panel() -> str:  # pragma: no cover - GUI host
    """The name of the FoamCAD tool panel that holds the document (`panel_holds_document`), else ''."""
    try:
        from .options_host import _find

        dock = _find()
        if not panel_holds_document(dock):
            return ""
        return str(dock.windowTitle() or getattr(dock, "_foamcad_tool_id", "") or "tool")
    except Exception:  # noqa: BLE001 - no GUI: nothing is open
        return ""


def panel_in_the_way(operation_id: str) -> str:
    """The open tool panel that refuses `operation_id` (BUG-296), else ''."""
    return open_tool_panel() if panel_guards(operation_id) else ""


def tool_panel_error(tool: str) -> Any:
    from foamcad.agent.errors import CadApiError, ErrorCode

    return CadApiError(ErrorCode.BUSY_DOCUMENT,
                       f"a tool panel is open in the GUI ({tool}); finish or cancel it, then retry",
                       retryable=True, details={"reason": "tool_panel_open", "tool": tool})


def refuse_between_steps(operation_id: str) -> None:
    """BUG-5244: a shown recipe run leaves the window free between its steps, so its next step is refused under a
    tool panel or a dialog the person opened meanwhile, as a single operation is."""
    refuse_beside_dialog()
    tool = panel_in_the_way(operation_id)
    if tool:
        raise tool_panel_error(tool)


def open_dialog() -> str:
    """F-29-1: the title of the user's dialog that holds an open transaction (`job_host.open_dialog`), else ''."""
    try:
        from . import job_host
    except ImportError:  # no GUI: nothing is open
        return ""
    return job_host.open_dialog()


def refuse_beside_dialog() -> None:
    """F-29-1: refuse an agent's change, undo, redo, save or close while the user's dialog holds a transaction. It is
    one for the whole application, so any of them would commit it: OK would be two steps, Cancel would undo nothing."""
    dialog = open_dialog()
    if dialog:
        from foamcad.agent.errors import CadApiError, ErrorCode

        raise CadApiError(ErrorCode.BUSY_DOCUMENT,
                          f"a dialog is open in the GUI ({dialog}); finish or cancel it, then retry",
                          retryable=True, details={"reason": "dialog_open", "dialog": dialog})


#: The GUI module object, kept so a request can put it back into ``sys.modules`` (BUG-2275).
_GUI_MODULE: list[Any] = [None]


def ensure_gui_module() -> bool:
    """True when ``FoamGui`` is in ``sys.modules``, putting the remembered module back if it left.

    ``DocumentObject.ViewObject`` is None for every object while it is missing, and every view-provider
    operation (CAD.DISPLAY.SET) is refused until a restart (BUG-2275). The module is remembered the first time
    this runs, which is on the first agent request of a GUI session.
    """
    import sys

    name = "FoamGui"
    if name in sys.modules:
        _GUI_MODULE[0] = sys.modules[name]
        return True
    if _GUI_MODULE[0] is None:
        return False
    sys.modules[name] = _GUI_MODULE[0]
    return True


try:  # remembered at import: the GUI imports this module while FoamGui is loaded
    ensure_gui_module()
except Exception:  # noqa: BLE001
    pass


#: Agent requests running on the GUI thread now (more than one only when nested).
_RUNNING = [0]
#: Milliseconds before a request that arrived during another one is tried again.
_NESTED_RETRY_MS = 50


def gui_busy() -> bool:
    """True while an agent request or a recompute runs on the GUI thread.

    Long operations let view navigation through (Gui/ProgressBar.cpp keepAlive), which also
    delivers queued work; that work waits for this to clear instead of running in the middle.
    """
    if _RUNNING[0]:
        return True
    import FoamApp

    return any(getattr(doc, "Recomputing", False) for doc in FoamApp.listDocuments().values())


#: FoamCAD's progress sequencer, held while an agent request runs (BUG-2166).
_INDICATOR: list[Any] = [None]
_STEP_OBSERVER: list[Any] = []


class _StepObserver:
    """Ticks the held sequencer once per recomputed object: Gui's SequencerBar then processes
    events about every 100 ms, so the view keeps moving between features."""

    def slotRecomputedObject(self, obj):  # noqa: N802 - FoamCAD observer API
        indicator = _INDICATOR[0]
        if indicator is not None:
            try:
                indicator.next()
            except Exception:  # noqa: BLE001 - progress display only
                pass


def _hold_sequencer() -> None:
    """Start FoamCAD's progress sequencer for the request. While it runs, Gui's busy filter
    blocks editing input, lets 3D view navigation through, and long OCCT operations keep
    events moving (SequencerBar::keepAlive), whatever the user's CanAbortRecompute is."""
    try:
        import FoamApp

        if not _STEP_OBSERVER:
            _STEP_OBSERVER.append(_StepObserver())
            FoamApp.addDocumentObserver(_STEP_OBSERVER[0])
        indicator = FoamApp.Base.ProgressIndicator()
        indicator.start("FoamCAD agent", 0)
        _INDICATOR[0] = indicator
    except Exception:  # noqa: BLE001 - headless or no GUI: nothing to keep alive
        _INDICATOR[0] = None


def _release_sequencer() -> None:
    indicator, _INDICATOR[0] = _INDICATOR[0], None
    if indicator is not None:
        try:
            indicator.stop()
        except Exception:  # noqa: BLE001
            pass


def _run_envelope(envelope: dict[str, Any]) -> None:
    """Run one queued request on the GUI thread, unless its caller withdrew it.

    A request delivered while another one is running (events pumped so the view stays
    navigable) is put back and runs after it, never in the middle of it.
    """
    if _RUNNING[0]:
        from PySide import QtCore

        QtCore.QTimer.singleShot(_NESTED_RETRY_MS, lambda: _run_envelope(envelope))
        return
    with envelope["lock"]:
        if envelope.get("withdrawn"):  # its caller already gave up
            return
        envelope["started"] = True
    _RUNNING[0] += 1
    ensure_gui_module()
    _hold_sequencer()
    try:
        envelope["value"] = envelope["callback"]()
    except BaseException as exc:  # re-raised by the requesting worker
        envelope["error"] = exc
    finally:
        _release_sequencer()
        _RUNNING[0] -= 1
        envelope["done"].set()


_RUNNER_CLASS: list = []


def _runner_class(QtCore):  # pragma: no cover - requires Qt GUI host
    """The Runner QObject class, defined once (BUG-2533: a PySide class per session is never freed)."""
    if not _RUNNER_CLASS:
        class Runner(QtCore.QObject):
            invoke = QtCore.Signal(object)

            def __init__(self) -> None:
                super().__init__()
                self.invoke.connect(self._run, QtCore.Qt.QueuedConnection)

            def _run(self, envelope: dict[str, Any]) -> None:
                _run_envelope(envelope)

        _RUNNER_CLASS.append(Runner)
    return _RUNNER_CLASS[0]


class _QtOwnerDispatcher:
    """Synchronously run one callable on the Qt GUI thread.

    Background IPC workers block only on their own request.  The GUI thread
    receives a queued signal and remains the sole thread touching FoamCAD.
    Exceptions cross the boundary as values and are re-raised at the caller,
    preserving SessionService's structured error handling.
    """

    #: Seconds a queued request may wait for the GUI thread to pick it up.
    START_TIMEOUT = 300.0
    #: Seconds a started request may run before the caller stops waiting.
    RUN_TIMEOUT = 3600.0

    def __init__(self) -> None:  # pragma: no cover - requires Qt GUI host
        try:
            from PySide import QtCore
        except ImportError:
            from PySide2 import QtCore  # type: ignore[no-redef]
        self._QtCore = QtCore
        self._runner = _runner_class(QtCore)()
        # PYSIDE-3463: QObject.thread() can wrongly transfer ownership of the
        # main QThread to this short-lived Runner on bundled PySide6.8.3.
        # Runner is constructed on its owner thread, so use the static getter.
        self._owner_thread = QtCore.QThread.currentThread()

    def _modal_title(self) -> str:  # pragma: no cover - GUI host
        """Title of the modal dialog holding the GUI thread, or "" (read-only)."""
        try:
            from PySide import QtWidgets
            widget = QtWidgets.QApplication.activeModalWidget()
            return (widget.windowTitle() or widget.objectName() or "untitled") if widget else ""
        except Exception:
            return ""

    def on_owner_thread(self) -> bool:  # pragma: no cover - GUI host
        return self._QtCore.QThread.currentThread() is self._owner_thread

    def call(self, callback: Callable[[], Any]) -> Any:  # pragma: no cover - GUI host
        if self.on_owner_thread():
            return callback()
        done = threading.Event()
        envelope: dict[str, Any] = {"callback": callback, "done": done, "lock": threading.Lock()}
        self._runner.invoke.emit(envelope)
        if not done.wait(self.START_TIMEOUT):
            title = self._modal_title()
            with envelope["lock"]:
                if not envelope.get("started"):
                    # Withdrawn, so it never runs behind the caller's back.
                    envelope["withdrawn"] = True
                    # A hint only: a dialog's nested loop still serves requests (BUG-097).
                    hint = f'; the dialog "{title}" is open in FoamCAD' if title else ""
                    raise TimeoutError(
                        f"GUI owner thread was busy and did not start the agent request within "
                        f"{self.START_TIMEOUT:.0f} seconds{hint}; the request was withdrawn and "
                        f"nothing changed")
            # Started: the GUI is working on it. Reporting a failure now would be
            # a lie the moment it commits (a 445-part STEP export did, BUG-096).
            if not done.wait(self.RUN_TIMEOUT - self.START_TIMEOUT):
                raise TimeoutError(
                    f"the agent request is still running on the GUI thread after "
                    f"{self.RUN_TIMEOUT:.0f} seconds; it may still commit, so read session_status "
                    f"before retrying")
        if "error" in envelope:
            raise envelope["error"]
        return envelope.get("value")


_CAMERAS = {"iso": "viewIsometric", "front": "viewFront", "back": "viewRear", "top": "viewTop",
            "bottom": "viewBottom", "left": "viewLeft", "right": "viewRight", "current": None}

#: Std_DrawStyle's actions in order (StdCmdDrawStyle::createAction) and the
#: override mode each sets.
_DRAW_STYLES = ("As Is", "Point", "Wireframe", "Hidden Line", "No Shading", "Shaded", "Flat Lines")

#: Transparency (%) the "transparent" display gives visible objects that are less see-through.
_CAPTURE_TRANSPARENCY = 60

def _camera_definition(document_name: str, args: dict[str, Any], target: str,
                       _stored_cameras: dict | None = None) -> tuple[dict[str, Any], str | None]:
    """The camera a capture uses, and the saved name it came from (or None).

    A definition has ``view`` (a preset, "current" or None for a custom
    direction), ``direction``/``up`` (custom), ``fit_target`` (names or None),
    ``fit``, and for a stored or given exact camera ``exact``. A name is a
    camera in the document's store (CAD.CAMERA.SET / SOLVE, save_camera, a
    named view: BUG-2779, one store).
    """
    from foamcad.agent.errors import CadApiError, ErrorCode

    name = args.get("camera")
    if isinstance(name, dict):
        # An exact camera (eye, target, fov/scale, ...), applied as given; fit only when asked.
        return {"view": "exact", "direction": None, "up": None, "fit_target": None,
                "fit": bool(args.get("fit", False)), "exact": name}, None
    if name is not None:
        stored = _stored_cameras or {}
        if name not in stored:
            raise CadApiError(ErrorCode.MISSING_REFERENCE,
                              f"No camera {name!r} saved on {document_name!r}; saved: {sorted(stored)}. Save one "
                              "with save_camera, view_named save or CAD.CAMERA.SET")
        return {"view": "exact", "direction": None, "up": None, "fit_target": None,
                "fit": bool(args.get("fit", False)), "exact": stored[name]["camera"]}, name
    fit_target = args.get("fit_target")
    if isinstance(fit_target, str):
        fit_target = [fit_target]
    direction = args.get("direction")
    view = None if direction is not None else args.get("view", "iso" if target == "view" else "current")
    if view is not None and view not in _CAMERAS:
        raise CadApiError(ErrorCode.INVALID_INPUT, f"view must be one of {sorted(_CAMERAS)}")
    return {"view": view, "direction": direction, "up": args.get("up"), "fit_target": fit_target,
            "fit": bool(fit_target) or bool(args.get("fit", target == "view"))}, None


def _camera_axes(direction: Any, up: Any = None) -> tuple[tuple[float, ...], ...]:
    """Camera right, up and back (the camera looks along -back) for a view `direction`.

    `up` defaults to +Z, or +Y when looking along Z; it is made square to the direction.
    """
    import math

    def unit(v):
        length = math.sqrt(sum(c * c for c in v))
        return tuple(c / length for c in v)

    def cross(a, b):
        return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])

    back = unit([-c for c in direction])
    if up is None:
        up = (0.0, 0.0, 1.0) if abs(back[2]) < 0.999 else (0.0, 1.0, 0.0)
    right = unit(cross(up, back))
    return right, cross(back, right), back


def _fit_camera(box: tuple[float, ...], axes: tuple[tuple[float, ...], ...], aspect: float,
                orthographic: bool, height_angle: float = 0.785398, margin: float = 1.05
                ) -> tuple[tuple[float, ...], float, float | None]:
    """Position, focal distance and (orthographic) height that frame `box`.

    `box` is (xmin, ymin, zmin, xmax, ymax, zmax) in world mm; `axes` the
    camera's right/up/back; `aspect` the image width/height. Coin's
    ADJUST_CAMERA mapping puts `height` (or `heightAngle`) on the narrower
    image side.
    """
    import itertools
    import math

    low, high = box[:3], box[3:]
    center = tuple((a + b) / 2 for a, b in zip(low, high))
    corners = list(itertools.product(*zip(low, high)))
    half = [max(abs(sum((c[i] - center[i]) * axis[i] for i in range(3))) for c in corners) for axis in axes]
    radius = max(math.dist(low, high) / 2, 0.5)
    if orthographic:
        across, tall = 2 * half[0], 2 * half[1]
        height = max(tall, across / aspect) if aspect >= 1 else max(tall * aspect, across)
        height = max(height * margin, 1.0)
        distance = half[2] + radius
    else:
        height = None
        distance = radius * margin / math.sin(height_angle / 2)
    back = axes[2]
    return tuple(center[i] + back[i] * distance for i in range(3)), distance, height


def _clip_planes(box: tuple[float, ...], position: tuple[float, ...], back: tuple[float, ...]
                 ) -> tuple[float, float]:
    """Near and far distances from `position`, looking along -`back`, that hold all of `box` (BUG-126).

    ``saveImage`` renders the live camera node as it is, without Coin's
    auto-clipping, so a camera moved by hand keeps the planes of the last
    on-screen frame and can clip the whole target away.
    """
    import itertools

    depths = [sum((corner[i] - position[i]) * -back[i] for i in range(3))
              for corner in itertools.product(*zip(box[:3], box[3:]))]
    far = max(max(depths) * 1.01, 1e-3)
    return max(min(depths) * 0.99, far * 1e-4), far


def _draw_style() -> str | None:  # pragma: no cover - GUI host
    """The active 3D view's override mode, from Std_DrawStyle's checked action.

    The core viewer has `setOverrideMode` but no Python getter; the command's
    action group follows the active view (`StdCmdDrawStyle::updateIcon` on view
    activation) and the user's picks. None when it cannot be read.
    """
    import FoamGui

    try:
        actions = FoamGui.Command.get("Std_DrawStyle").getAction()
    except Exception:  # noqa: BLE001 - no command, no action yet
        return None
    checked = [index for index, action in enumerate(actions) if action.isChecked()]
    return _DRAW_STYLES[checked[0]] if len(checked) == 1 and checked[0] < len(_DRAW_STYLES) else None


#: BUG-3552: reference geometry a fit-all never frames: the origin's axes and planes and every datum report a
#: shape of +-1e100 (an infinite line or plane), which made the camera position unsettable.
_FIT_SKIPPED_TYPES = ("App::DatumElement", "App::LocalCoordinateSystem", "Part::Datum")
_FIT_LIMIT = 1e50  # a bounding-box coordinate beyond this is an unbounded shape, not model geometry


def _finite_box(shape: Any) -> bool:
    box = getattr(shape, "BoundBox", None)
    if box is None or not box.isValid():
        return False
    return all(abs(value) < _FIT_LIMIT for value in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax))


def _hidden_group(obj: Any, seen: set[int]) -> bool:
    """True when a group holding *obj*, at any depth (a Part holding the Body holding a feature), is hidden."""
    for parent in getattr(obj, "InList", ()):
        if id(parent) in seen or obj not in (getattr(parent, "Group", None) or ()):
            continue
        seen.add(id(parent))
        if not getattr(parent, "Visibility", True) or _hidden_group(parent, seen):
            return True
    return False


def _visible_fit_names(document: Any) -> list[str] | None:
    """BUG-3552: the objects a fit-all frames: every shown object with geometry, or None for the stock fit.

    The stock fit (``fitAll``) frames the bounding sphere of the whole scene graph, overlays and covered bodies
    included, so a model filled a third of the image. An object counts when it and every group holding it are
    visible and its shape is not null and has a finite bounding box; origins and datums never count. A shown
    mesh or point cloud has no shape to measure: None, stock fit.
    """
    names = []
    for obj in getattr(document, "Objects", ()):
        if not getattr(obj, "Visibility", False) or getattr(obj, "ViewObject", None) is None:
            continue
        if any(obj.isDerivedFrom(kind) for kind in _FIT_SKIPPED_TYPES):
            continue
        if str(getattr(obj, "TypeId", "")).startswith(("Mesh::", "Points::")):
            return None
        if _hidden_group(obj, set()):
            continue
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull() or not _finite_box(shape):
            continue
        names.append(obj.Name)
    return names or None


def _apply_camera(view: Any, document: Any, definition: dict[str, Any], aspect: float) -> None:  # pragma: no cover
    """Set `view`'s camera to `definition` (see `_camera_definition`)."""
    import FoamApp
    from foamcad.cad.handlers import world_bounds

    if definition.get("exact"):
        from foamcad.cad import camera as exact

        from . import camera_view

        camera_view.apply_exact(view, exact.Camera.from_dict(definition["exact"]), aspect)
        if definition.get("fit"):
            _apply_camera(view, document, {"view": "current", "fit": True}, aspect)  # BUG-3552: shown geometry
        return
    from .native_calls import _without_animation

    # BUG-3570: a view preset animates the camera (NavigationStyle::setCameraOrientation); the fit below read the
    # camera's old orientation and the running animation then moved the framed camera. Turned without animation.
    with _without_animation(view):
        if definition.get("direction") is not None:
            right, up, back = _camera_axes(definition["direction"], definition.get("up"))
            view.setCameraOrientation(FoamApp.Rotation(FoamApp.Vector(*right), FoamApp.Vector(*up),
                                                       FoamApp.Vector(*back), "ZYX"))
        elif _CAMERAS.get(definition.get("view")):
            getattr(view, _CAMERAS[definition["view"]])()
    if definition.get("fit_target") or definition.get("fit_bounds"):
        rotation = view.getCameraOrientation()
        axes = tuple(tuple(rotation.multVec(FoamApp.Vector(*axis))) for axis in ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
        camera = view.getCameraNode()
        orthographic = view.getCameraType() == "Orthographic"
        angle = 0.785398 if orthographic else camera.heightAngle.getValue()
        bounds = definition.get("fit_bounds") or world_bounds(document, definition["fit_target"])
        position, distance, height = _fit_camera(bounds, axes, aspect, orthographic, angle)
        camera.position.setValue(*position)
        camera.focalDistance.setValue(distance)
        if height is not None:
            camera.height.setValue(height)
        from pivy import coin

        action = coin.SoGetBoundingBoxAction(coin.SbViewportRegion())
        action.apply(view.getSceneGraph())
        scene = action.getBoundingBox()
        near, far = _clip_planes((*scene.getMin().getValue(), *scene.getMax().getValue()), position, axes[2])
        camera.nearDistance.setValue(near)
        camera.farDistance.setValue(far)
    elif definition.get("fit"):
        names = _visible_fit_names(document)
        if names:
            _apply_camera(view, document, {**definition, "view": "current", "direction": None,
                                           "fit_target": names}, aspect)
        else:
            view.fitAll()


def _see_through(document: Any) -> list[tuple[Any, int, Any]]:  # pragma: no cover - GUI host
    """Make the visible objects see-through; returns what `_restore_transparency` puts back."""
    saved = []
    for obj in getattr(document, "Objects", ()):
        vo = getattr(obj, "ViewObject", None)
        if vo is None or not getattr(vo, "Visibility", False) or "Transparency" not in vo.PropertiesList:
            continue
        if vo.Transparency >= _CAPTURE_TRANSPARENCY:
            continue
        appearance = vo.ShapeAppearance if "ShapeAppearance" in vo.PropertiesList else None
        saved.append((vo, vo.Transparency, appearance))
        vo.Transparency = _CAPTURE_TRANSPARENCY
    return saved


def _restore_transparency(saved: list[tuple[Any, int, Any]]) -> None:  # pragma: no cover - GUI host
    for vo, transparency, appearance in saved:
        try:
            vo.Transparency = transparency
            if appearance is not None:
                vo.ShapeAppearance = appearance  # per-face materials, which Transparency flattens
        except Exception:  # noqa: BLE001 - the object was deleted meanwhile
            pass


def _shown_views(root: Any) -> list[tuple[Any, Any, Any]]:  # pragma: no cover - GUI host
    """BUG-5073: ``(view, its GL widget, the part of it that is seen)`` of every 3D view of every document inside the
    widget *root*, the part in *root*'s coordinates: a view behind another tab or window has none and is left out."""
    import FoamApp
    import FoamGui
    from PySide import QtCore, QtGui, QtWidgets

    def region(widget):
        return QtGui.QRegion(QtCore.QRect(widget.mapTo(root, QtCore.QPoint(0, 0)), widget.size()))

    area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
    order = area.subWindowList(QtWidgets.QMdiArea.StackingOrder) if area is not None else []  # the top one last
    found = []
    for name in FoamApp.listDocuments():
        document = FoamGui.getDocument(name)
        for view in document.mdiViewsOfType("Gui::View3DInventor") if document is not None else ():
            gl = view.graphicsView().viewport()
            if not gl.isVisible() or not (gl is root or root.isAncestorOf(gl)):
                continue
            seen = region(gl) & QtGui.QRegion(root.rect())
            sub = next((s for s in order if s.isAncestorOf(gl)), None)
            if sub is not None and root.isAncestorOf(sub):
                seen &= region(sub.parentWidget())  # the tabbed area cuts off what sticks out of it
                for above in order[order.index(sub) + 1:]:
                    if above.isVisible():
                        seen -= region(above)
            if not seen.isEmpty():
                found.append((view, gl, seen))
    return found


def grab_widget(widget: Any, effects: list[dict[str, Any]] | None = None) -> Any:  # pragma: no cover - GUI host
    """A picture of *widget* (the main window, a dialog, a panel) with each 3D view in it as its own render.

    ``QWidget.grab()`` reads a QOpenGLWidget back as garbage on this stack, so every 3D view that is seen
    (BUG-5073: not only the one in front) is drawn from ``saveImage`` (the path target="view" uses). Refused while
    the window is minimised or not shown: nothing is drawn then, and the read-back is garbage. *effects* gets the
    ``scene_fx.capture.plan`` of each view.
    """
    import os
    import tempfile
    from PySide import QtCore, QtGui, QtWidgets

    from foamcad.agent.errors import CadApiError, ErrorCode

    views = _shown_views(widget)
    if widget.isMinimized() or (views and widget.window().isMinimized()):
        raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                          "The FoamCAD window is minimised, so no picture of it can be taken; restore the window "
                          "and take it again", retryable=True)  # i18n-ok: MCP client error, not GUI text
    if widget.isWindow() and not widget.isVisible():
        raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                          "The FoamCAD window is not shown, so no picture of it can be taken; show the window and "
                          "take it again, or capture target=view", retryable=True)  # i18n-ok: MCP client error
    image = widget.grab()
    ratio = image.devicePixelRatio()
    for view, gl, seen in views:
        from .commands_views import ensure_safe_save_picture, scene_capture
        ensure_safe_save_picture()  # BUG-1471: an unsafe renderer breaks rubber-band selection
        handle, temp = tempfile.mkstemp(suffix=".png")
        os.close(handle)
        try:
            how = scene_capture().grab(view, temp, round(gl.width() * ratio), round(gl.height() * ratio), "Current")
            if effects is not None:
                effects.append(how)
            render = QtGui.QImage(temp)
        finally:
            os.remove(temp)
        if render.isNull():
            raise CadApiError(ErrorCode.INTERNAL_FAILURE,
                              "A 3D view could not be drawn, so there is no picture of the window")
        painter = QtGui.QPainter(image)
        painter.setClipRegion(seen)
        painter.drawImage(QtCore.QRect(gl.mapTo(widget, QtCore.QPoint(0, 0)), gl.size()), render)
        for child in view_overlays(gl):  # BUG-3544: the render covered the tool's pill and labels over the view
            # D-B063-6: rendered onto the picture, so a see-through overlay (the Match Photo picture) blends with the
            # render as it does on screen; a grab() of it came out over black
            child.render(painter, child.mapTo(widget, QtCore.QPoint(0, 0)), QtGui.QRegion(),
                         QtWidgets.QWidget.RenderFlag.DrawChildren)
        painter.end()
    return image


def view_overlays(gl: Any) -> list[Any]:
    """The Qt widgets shown over the 3D view *gl* (the floating value pill, the canvas labels and leaders), bottom
    first: what the user sees on top of the scene render."""
    from PySide import QtWidgets

    return [child for child in gl.children()  # children() is in stacking order
            if isinstance(child, QtWidgets.QWidget) and child.isVisible() and child.width() > 0 and child.height() > 0]


class CaptureWaiter:
    """A capture's worker reads (BUG-2657): `SessionService` waits on it on the MCP caller's thread while the
    reads land on the owner thread, so the GUI thread neither reads nor waits."""

    def __init__(self, request: Any) -> None:
        self.owner_thread = threading.get_ident()
        self._request = request
        self._done = threading.Event()
        request.add_done_callback(lambda _request: self._done.set())

    def wait(self, timeout: float) -> str:
        """"" once everything is read; otherwise why not (a failed read, or the time ran out)."""
        if not self._done.wait(timeout):
            return tr("no answer after %d s") % int(timeout)
        if self._request.outcome == "cancelled":
            return tr("cancelled")
        return self._request.failure

    def cancel(self) -> None:
        self._request.cancel()


def prepare_capture(document: Any, args: dict[str, Any]) -> CaptureWaiter | None:
    """`SessionService.view_preparer`: start the worker reads a ``display="curvature"`` capture needs (the
    curvatures of each body's view mesh, the comb teeth), or None when they are kept (or another display).

    `capture_view` then draws only kept values (`curvature_map.CurvatureDisplay`), never reading on the owner
    thread (BUG-2657: the agent's render read every view-mesh vertex there).
    """
    if args.get("display") != "curvature":
        return None
    from foamcad.agent.mcp import validate_view_capture

    from . import curvature_map

    validate_view_capture(args)  # a bad option is refused as the capture refuses it, before anything is read

    missing = curvature_map.reads(curvature_map.shape_objects(document), args.get("curvature"))
    if not missing:
        return None
    return CaptureWaiter(curvature_map.MapRequest(missing, lambda _request: None))


def require_folder(path: str) -> None:
    """F-15-5: a picture for a folder that does not exist is a wrong argument, not a failed write."""
    import os
    from foamcad.agent.errors import CadApiError, ErrorCode

    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        raise CadApiError(ErrorCode.INVALID_INPUT, f"directory {folder!r} is not an existing folder")


def capture_view(document: Any, args: dict[str, Any]) -> dict[str, Any]:  # pragma: no cover - GUI host
    """Save a PNG of *document*'s 3D view (BUG-006); runs on the GUI thread.

    Sets the camera preset and fits the visible bodies, like the View menu.
    A ``clip`` {point, normal} adds a temporary section plane, removed again
    after the image is saved. ``target="window"`` (ISSUE-31) instead grabs the
    whole main window -- tree, panels, ribbon -- with Qt's ``grab()`` (no
    desktop control), with this document's view in front; there the camera
    defaults to ``current`` with no fit, so it shows what the user sees, and
    ``width``/``height`` are the window's own.

    SM-34: ``display`` sets a stock Std_DrawStyle mode (``transparent`` also
    makes the visible objects see-through); ``direction``/``up`` aim a custom
    camera; ``fit_target`` frames named objects; ``camera`` recalls a camera
    stored on the document and ``save_camera`` hands this capture's exact
    camera back (``camera_to_save``) for `SessionService.capture` to store
    with CAD.CAMERA.SET (BUG-2779). ``background`` is Capture Image's
    (BUG-2784). The user's camera, draw style, transparency, active view and
    the document's modified flag are put back afterwards.
    """
    import FoamApp
    import FoamGui
    from foamcad.agent.errors import CadApiError, ErrorCode
    from foamcad.agent.mcp import DISPLAY_MODES, validate_view_capture

    target = args.get("target", "view")
    if target not in ("view", "window"):
        raise CadApiError(ErrorCode.INVALID_INPUT, "target must be 'view' or 'window'")
    validate_view_capture(args)
    require_folder(args["path"])
    from foamcad.cad import camera_ops

    definition, recalled = _camera_definition(document.Name, args, target,
                                              camera_ops.load_store(document))
    display = args.get("display", "current")
    width, height = int(args.get("width", 1280)), int(args.get("height", 960))
    gui_document = FoamGui.getDocument(document.Name)
    views = [gui_document.activeView(), *gui_document.mdiViewsOfType("Gui::View3DInventor")]
    view = next((v for v in views if v is not None and hasattr(v, "saveImage")), None)
    if view is None:
        raise CadApiError(ErrorCode.MISSING_REFERENCE, f"Document {document.Name!r} has no 3D view")
    clip = args.get("clip")
    if clip is not None:
        point, normal = FoamApp.Vector(*clip["point"]), FoamApp.Vector(*clip["normal"])
    from PySide import QtCore, QtWidgets

    from foamcad.agent.view_tools import pick_space

    area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
    previous_window = area.activeSubWindow() if area is not None else None
    if target == "window" or DISPLAY_MODES[display]:
        # The draw style is read from Std_DrawStyle, which follows the active view.
        FoamGui.setActiveDocument(document.Name)
        FoamGui.activateView("Gui::View3DInventor", False)
    style = _draw_style() if DISPLAY_MODES[display] else None
    if DISPLAY_MODES[display] and style is None:
        raise CadApiError(ErrorCode.INTERNAL_FAILURE, "Cannot read the current draw style to restore it; "
                          "capture with display=current")
    modified = gui_document.Modified
    camera = view.getCamera()
    viewer = view.getViewer()
    see_through = []
    effects = {"effects": [], "note": None}  # PLAN-028 A3: which viewport effects the image kept
    stripes = kept_stripes = None
    curvature = kept_curvature = None
    # A preset otherwise animates, and the image catches the camera mid-turn (BUG-007).
    animated = view.isAnimationEnabled()
    view.setAnimationEnabled(False)
    try:
        if target == "window":
            size = view.getSize()
            aspect = size[0] / max(size[1], 1)
        else:
            aspect = width / height
        _apply_camera(view, document, definition, aspect)
        shot = bar = None
        if target == "view":
            from foamcad.cad import camera as exact

            from . import camera_view

            shot = camera_view.read_exact(view, width, height)
            if args.get("scale") is not None:
                shot = shot.with_scale(float(args["scale"]))
                camera_view.apply_exact(view, shot, aspect)
            if args.get("scale_bar"):
                try:
                    bar = exact.scale_bar(shot, None if args["scale_bar"] is True else float(args["scale_bar"]))
                except exact.CameraError as exc:
                    raise CadApiError(ErrorCode.INVALID_INPUT, f"scale_bar: {exc}") from None
        elif args.get("scale") is not None or args.get("scale_bar"):
            raise CadApiError(ErrorCode.INVALID_INPUT, "scale and scale_bar need target='view' (a window grab "
                              "has no model-to-pixel scale)")
        if DISPLAY_MODES[display]:
            viewer.setOverrideMode(DISPLAY_MODES[display])
        if display == "transparent":
            see_through = _see_through(document)
        if display == "zebra":
            from . import zebra
            kept_stripes = zebra.kept(document.Name)
            if kept_stripes is not None:
                kept_stripes.detach()
            stripes = zebra.ZebraDisplay(view, zebra.shape_objects(document), args.get("zebra"))
        if display == "curvature":
            from . import curvature_map
            kept_curvature = curvature_map.kept(document.Name)
            if kept_curvature is not None:
                kept_curvature.detach()
            curvature = curvature_map.CurvatureDisplay(curvature_map.shape_objects(document),
                                                       args.get("curvature"))
        if clip is not None:
            rotation = FoamApp.Rotation(FoamApp.Vector(0, 0, 1), normal)
            view.toggleClippingPlane(1, False, True, FoamApp.Placement(point, rotation))
        viewport = view.graphicsView().viewport()  # BUG-3623: the pixels input_pointer takes
        if target == "window":
            FoamGui.updateGui()
            drawn = []
            image = grab_widget(FoamGui.getMainWindow(), drawn)
            effects = next((how for how in drawn if how["effects"]), effects)
            from .input_tools import paint_overlays
            paint_overlays(image, FoamGui.getMainWindow())  # BUG-4442: open menus, popups and dialogs too
            left_out = []
            width, height = image.width(), image.height()
            ratio = image.devicePixelRatio()
            at = viewport.mapTo(FoamGui.getMainWindow(), QtCore.QPoint(0, 0))
            space = pick_space((viewport.width(), viewport.height()), (width, height),
                               (round(at.x() * ratio), round(at.y() * ratio)), ratio)
            if not image.save(args["path"], "PNG"):
                raise CadApiError(ErrorCode.INTERNAL_FAILURE, f"Could not write {args['path']}")
        else:
            FoamGui.updateGui()
            from foamcad.agent.view_tools import BACKGROUNDS

            from .commands_views import ensure_safe_save_picture
            background = BACKGROUNDS[args.get("background", "current")]
            ensure_safe_save_picture(background == "Transparent")  # BUG-1471; an alpha channel needs an FBO
            from .commands_views import scene_capture
            effects = scene_capture().grab(view, args["path"], width, height, background)  # PLAN-028 A3
            space = pick_space((viewport.width(), viewport.height()), (width, height))
            from .input_tools import popups_left_out
            left_out = popups_left_out(FoamGui.getMainWindow())  # BUG-4442: the scene render shows none of them
            if bar is not None:
                camera_view.stamp_scale_bar(args["path"], bar)
        if args.get("save_camera"):
            from . import camera_view

            kept = shot if shot is not None else camera_view.read_exact(view, *view.getSize())
            to_save = camera_ops.stored_form(kept)
    finally:
        if clip is not None:
            view.toggleClippingPlane(0)
        _restore_transparency(see_through)
        if stripes is not None:
            stripes.remove()
        if kept_stripes is not None:
            kept_stripes.attach()
        if curvature is not None:
            curvature.remove()
        if kept_curvature is not None:
            kept_curvature.attach()
        if style is not None:
            viewer.setOverrideMode(style)
        view.setCamera(camera)
        view.setAnimationEnabled(animated)
        gui_document.Modified = modified
        if DISPLAY_MODES[display] and target == "view" and previous_window is not None:
            area.setActiveSubWindow(previous_window)
        FoamGui.updateGui()
    return {"path": args["path"], "document": document.Name,
            "effects": effects["effects"], "effects_note": effects["note"],
            "view": definition["view"] if definition["view"] is not None else "custom",
            "width": width, "height": height, "clip": clip, "target": target, "display": display,
            "zebra": stripes.options if stripes is not None else None,
            "curvature": None if curvature is None else {
                **curvature.options, "range": curvature.range, "legend": curvature.legend(),
                "comb_scale": curvature.comb_scale},
            "camera": recalled, "saved_camera": None,
            "camera_exact": shot.to_dict() if shot is not None else None, "pick_space": space,
            "pixels_per_mm": shot.scale_at_target if shot is not None else None, "scale_bar": bar,
            "background": args.get("background", "current"),
            "popups_left_out": left_out,
            "popups_note": ("target=view renders the 3D scene alone; the visible popups listed in popups_left_out "
                            "are not in it: target=window or ui_state screenshot shows them") if left_out else None,
            "cameras": sorted(camera_ops.load_store(document)),
            **({"camera_to_save": to_save} if args.get("save_camera") else {})}


def _query_providers() -> dict | None:  # pragma: no cover - GUI host
    """BUG-2825: the GUI services a query may read in this window (the current selection)."""
    try:
        from .commands_query import _providers
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from commands_query import _providers  # type: ignore[no-redef]
    return _providers()


def _pending_work(document) -> int:  # pragma: no cover - GUI host
    """BUG-3600: the window's own commands still running or queued on *document* (a tool panel's Done applies in
    the background). 0 on the GUI thread itself, which must stay free to apply them."""
    import threading

    if threading.current_thread() is threading.main_thread():
        return 0
    try:
        from . import job_host
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        import job_host  # type: ignore[no-redef]
    return len(job_host.in_flight(document.Name))


def _keeping_active_document(function: Callable[..., Any], *args: Any) -> Any:  # pragma: no cover - GUI host
    """Run a view tool, then give the GUI back the active document and 3D window it had (BUG-2922).

    The view tools bring the session document's view to the front to run the stock view commands on it (and
    `view_capture target="window"` to grab it); an agent reading or styling its own document must not switch
    the person, or another session, to it. BUG-4927: the call draws with its own document in front, which serves
    events; counted as a command, so an open tool of the person's document does not take that for a switch and end.
    """
    import FoamApp
    import FoamGui
    from PySide import QtWidgets

    from . import native_tasks
    from .input_context import current_tab

    def name(document: Any) -> str | None:
        return getattr(document, "Name", None) if document is not None else None

    app_before = name(FoamApp.ActiveDocument)
    gui_document = FoamGui.ActiveDocument
    gui_before = name(getattr(gui_document, "Document", None))
    area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
    window = current_tab(area) if area is not None else None  # also while FoamCAD is inactive
    native_tasks._IN_COMMAND[0] += 1
    try:
        return function(*args)
    finally:
        native_tasks._IN_COMMAND[0] -= 1  # nothing below serves events
        try:
            if window is not None and current_tab(area) is not window:
                area.setActiveSubWindow(window)
        except RuntimeError:  # that window closed meanwhile
            pass
        open_names = FoamApp.listDocuments()
        now = FoamGui.ActiveDocument
        if gui_before in open_names and name(getattr(now, "Document", None)) != gui_before:
            FoamGui.setActiveDocument(gui_before)
        if app_before in open_names and name(FoamApp.ActiveDocument) != app_before:
            FoamApp.setActiveDocument(app_before)


_LIVE: dict[str, LiveAgentSession] = {}


def start_live_agent_session(facade: Any, session_id: str | None = None) -> LiveAgentSession:
    """Start (or return) the explicit live session for *facade*'s document.

    A requested *session_id* (the MCP launcher's) replaces a session with another id.
    """
    document_id = getattr(getattr(facade, "document", None), "Name", "")
    if not document_id:
        raise RuntimeError(tr("cannot expose an agent session without an open document"))
    _AUTOMATIC.discard(document_id)
    current = _LIVE.get(document_id)
    if current is not None and current.facade is facade and session_id in (None, current.session_id):
        return current.start()
    if current is not None:
        current.stop()
    current = LiveAgentSession(facade, session_id=session_id).start()
    current.service.branch_session_starter = _branch_session
    _LIVE[document_id] = current
    return current


def _branch_session(facade: Any) -> str | None:
    """Publish a restored branch document on the owner thread (setting on), else None.

    The GUI adopts the branch's facade, so its commands and the agent share one.
    """
    if not automatic_sessions_enabled():
        return None
    from .commands import _SESSIONS
    document = facade.document
    _SESSIONS.setdefault(document.Name, facade)
    live = start_live_agent_session(facade)
    _AUTOMATIC.add(document.Name)
    return live.session_id


def document_gone(document: Any) -> bool:
    """BUG-4358: whether *document* was closed (its Python object outlives it and refuses every attribute)."""
    try:
        return document is None or not getattr(document, "Name", "")
    except Exception:  # noqa: BLE001 - "Cannot access attribute 'Name' of deleted object"
        return True


def stop_live_agent_session(document_id: str) -> None:
    """Stop a session before its document closes or is replaced."""
    if getattr(getattr(_LIVE.get(document_id), "facade", None), "_reverting", False):
        return  # NEW-13: DOC.REVERT reloads the document in place; this session runs it
    _AUTOMATIC.discard(document_id)
    current = _LIVE.pop(document_id, None)
    if current is not None:
        current.stop()


# Automatic agent access (live-agent-recipes plan 2.5, 2.6). With the setting
# on, every document gets its session as it opens and one app endpoint lists,
# creates, opens and activates documents. Off, only Start Agent Session and an
# explicit FOAMCAD_AGENT_SESSION launch publish anything.

PREFERENCES = "User parameter:BaseApp/Preferences/Mod/FoamCAD"
AUTOMATIC_KEY = "AgentSessionsAutomatic"
_AUTOMATIC: set[str] = set()  # documents whose session the setting started
_ENDPOINT: list = [None]
_OBSERVER: list = [None]


def automatic_sessions_enabled() -> bool:
    import FoamApp
    return FoamApp.ParamGet(PREFERENCES).GetBool(AUTOMATIC_KEY, True)


def _auto_start(name: str, now: bool = True) -> LiveAgentSession | None:
    """The document's session, started now if the setting allows it. Not *now* (a document just opened, or the
    setting just turned on), a session whose history is still restoring starts when it is restored (BUG-4523)."""
    import FoamApp
    document = FoamApp.listDocuments().get(name)
    if document is None or document.Temporary or not automatic_sessions_enabled():
        return None
    current = _LIVE.get(name)
    if current is not None and current.started and current.facade.document is document:
        return current
    from .commands import session, session_if_ready
    try:
        facade = session(document) if now else session_if_ready(document, then=lambda: _auto_start(name, now=False))
        if facade is None:
            return None
        current = start_live_agent_session(facade)
    except Exception as exc:  # one document's session must not break opening it
        FoamApp.Console.PrintWarning(f"[FoamCAD] agent session for {name} could not start: {exc}\n")
        return None
    _AUTOMATIC.add(name)
    return current


def _unsaved_changes(name: str):
    """BUG-1926: whether the open document has changes since its last save (None: not known, so treated as yes)."""
    try:
        import FoamGui
        gui_document = FoamGui.getDocument(name)
        return None if gui_document is None else bool(gui_document.Modified)
    except Exception:  # noqa: BLE001 - no GUI document (a headless host): unknown
        return None


class _GuiAppHost:
    """The app endpoint's view of this window; every call runs on the GUI thread."""

    @property
    def app(self):
        import FoamApp
        return FoamApp

    def documents(self) -> list[dict[str, Any]]:
        import FoamApp
        active = FoamApp.ActiveDocument
        active_name = active.Name if active is not None else ""
        return [{"document": name, "label": document.Label, "file_path": document.FileName,
                 "active": name == active_name, "modified": _unsaved_changes(name),
                 "session_id": _LIVE[name].session_id if name in _LIVE and _LIVE[name].started else ""}
                for name, document in FoamApp.listDocuments().items() if not document.Temporary]

    def untouched_documents(self) -> list[str]:
        """BUG-5241: the start-up documents nobody has changed (Design_00)."""
        import FoamApp
        from .open_session import untouched_start
        return [name for name, document in FoamApp.listDocuments().items() if untouched_start(document)]

    def start_session(self, name: str) -> str:
        live = _auto_start(name)
        if live is None:
            from foamcad.agent.errors import CadApiError, ErrorCode
            raise CadApiError(ErrorCode.INTERNAL_FAILURE, f"No agent session could start for {name!r}")
        return live.session_id

    def project_changed(self) -> None:
        from .file_tab import project_changed
        project_changed()

    def new_document(self, name: str | None = None) -> str:
        import FoamApp
        return (FoamApp.newDocument(name, name) if name else FoamApp.newDocument()).Name

    def save_document(self, name: str, path: str | None) -> str:
        import FoamApp
        from .save_driver import save_retrying  # BUG-3910: a transient lock on a writable file is retried

        document = FoamApp.getDocument(name)
        if path:
            from foamcad.support import open_files

            refused = open_files.refusal(path, document)
            if refused:
                from foamcad.agent.errors import CadApiError, ErrorCode
                raise CadApiError(ErrorCode.INVALID_INPUT, refused)
            previous = (document.FileName, document.Label)
            try:
                save_retrying(lambda: document.saveAs(path), path)  # BUG-4333: Save As over a held file too
            except Exception:
                # BUG-149: saveAs names the document before it writes; a failed
                # Save As must not leave the next Save aimed at the new path.
                document.FileName, document.Label = previous
                raise
            from .save_driver import add_recent_file  # BUG-3860: as the menu Save As does

            add_recent_file(document.FileName)
        else:
            from foamcad.facade.history import _own_name

            refused = _own_name(document)  # F-1-4
            if refused:
                from foamcad.agent.errors import CadApiError, ErrorCode
                raise CadApiError(ErrorCode.INVALID_INPUT, refused)
            save_retrying(document.save, str(document.FileName or ""))
        # BUG-1926: a save through the App document leaves the window's "modified" mark set; clear it so a saved,
        # unchanged document reads as saved (and close needs no flag)
        try:
            import FoamGui
            gui_document = FoamGui.getDocument(name)
            if gui_document is not None:
                gui_document.Modified = False
        except Exception:  # noqa: BLE001 - no GUI document: nothing to clear
            pass
        return document.FileName

    def revision(self, name: str) -> str:
        """The document's agent-session revision ("" without a session)."""
        live = _LIVE.get(name)
        return live.service.revision if live is not None and live.started else ""

    def refuse_beside_dialog(self) -> None:
        refuse_beside_dialog()

    def close_document(self, name: str) -> None:
        """Close with no Save prompt; slotDeletedDocument stops its agent session.

        BUG-3259: inside the lifecycle guard, so a deferred fit of this document waits and then drops out, and a
        close that arrives in another native call's nested event loop waits for that call."""
        from .native_calls import close_document
        import FoamApp
        path = linked_part_file(FoamApp, name)
        if close_document(name) and path:
            # BUG-4231: a part an open assembly links vanished from the assembly with its document. Load the saved
            # file again, hidden (no tab), as closing the part's tab keeps it loaded: the assembly shows the file.
            FoamApp.openDocument(path, True)

    @staticmethod
    def _refuse_elsewhere(path: str) -> None:
        """BUG-4907: a file open in another tab of Erevnaa.AI is not opened here as well."""
        from foamcad.support import open_files
        if not open_files.take(path):
            from foamcad.agent.errors import CadApiError, ErrorCode
            from .open_session import elsewhere_text
            raise CadApiError(ErrorCode.INVALID_INPUT, elsewhere_text(path))

    def open_document(self, path: str) -> str:
        import FoamApp
        self._refuse_elsewhere(path)
        name = FoamApp.openDocument(path).Name
        from .save_driver import add_recent_file  # BUG-3860: an MCP open is on File > Recent as a menu open is

        add_recent_file(path)
        return name

    def begin_open(self, path: str):
        """BUG-4110: start the open in time slices, as File > Open does, so the window keeps drawing while a large
        file loads; None when stepping is off or another stepped open is running (the blocking open is used)."""
        from . import open_session

        self._refuse_elsewhere(path)
        if not open_session.enabled():
            return None
        try:
            return open_session.open_document(path)
        except RuntimeError:  # another document is being opened
            return None

    def open_state(self, opening) -> tuple:
        """(state, document name, reason) of a `begin_open` session; a finished one goes on File > Recent."""
        if opening.state == "done" and opening.name:
            from .save_driver import add_recent_file

            add_recent_file(opening.path)
        return opening.state, opening.name, opening.reason

    def activate(self, name: str) -> None:
        import FoamApp
        import FoamGui
        FoamApp.setActiveDocument(name)
        FoamGui.setActiveDocument(name)
        FoamGui.activateView("Gui::View3DInventor", False)

    def quit(self) -> None:
        """Close every document unsaved (no Save prompt), then the window once the reply is sent."""
        import FoamApp
        import FoamGui
        from PySide import QtCore, QtWidgets
        from .native_calls import close_document
        from .ribbon import stop_sync
        stop_sync()  # BUG-4439: the close begins; the ribbon tick no longer reads documents being deleted
        for name in list(FoamApp.listDocuments()):
            close_document(name)  # BUG-3259: inside the lifecycle guard

        def finish():
            # BUG-2265: closing the window does not end the event loop (the application outlives its last window);
            # end it explicitly so aboutToQuit stops the endpoint, the worker pools and the helper processes
            end_application(FoamGui.getMainWindow(), QtWidgets.QApplication.instance())
        QtCore.QTimer.singleShot(500, finish)


#: BUG-4481: seconds from app_quit ending the event loop to the process being gone at the latest. aboutToQuit's
#: own bounds come first (the offload shutdown waits up to 30 s); past this a step or thread that never ends does
#: not keep a windowless FoamCAD alive.
QUIT_DEADLINE_S = 120.0


def end_application(window, app) -> None:
    """BUG-4481: close the main window and end the event loop, whatever other windows are open.

    ``QApplication.quit()`` is a request in Qt 6: it closes every top-level window and gives up, silently, when
    one is still visible (a window that refuses its close). R29 item 5: the main window was already hidden, so
    FoamCAD.exe lived on for hours with no window and its endpoint still serving. ``exit(0)`` cannot be refused;
    the windows that would have refused are named in the log, and a watchdog ends the process if the shutdown
    after the loop never finishes."""
    import FoamApp
    from .quit_workers import exit_watchdog

    window.close()
    left = [f"{type(top).__name__} {top.objectName() or top.windowTitle()!r}" for top in app.topLevelWidgets()
            if top.isVisible()]
    if left:
        FoamApp.Console.PrintWarning("[FoamCAD] quit: ending with windows still open: %s\n" % ", ".join(left))
    exit_watchdog(QUIT_DEADLINE_S)
    app.exit(0)


class _AgentAccessObserver:
    def slotCreatedDocument(self, document):  # noqa: N802 - FoamCAD API
        from PySide import QtCore
        name = document.Name

        # Not while the file is still restoring: the load pumps events, so a
        # zero timer fires mid-restore and the session would see half a model.
        def start():
            import FoamApp
            restoring = getattr(FoamApp.listDocuments().get(name), "Restoring", False)
            if restoring:
                QtCore.QTimer.singleShot(100, start)
            else:
                _auto_start(name, now=False)
        QtCore.QTimer.singleShot(0, start)

    def slotDeletedDocument(self, document):  # noqa: N802 - FoamCAD API
        stop_live_agent_session(document.Name)


def _publish_later(server) -> None:
    """BUG-5111: write the endpoint's record as soon as Windows lets it; until then no agent finds this window."""
    from PySide import QtCore

    def again():
        if _ENDPOINT[0] is server and not server.publish(attempts=1):
            _publish_later(server)
    QtCore.QTimer.singleShot(5000, again)


def apply_agent_access() -> None:
    """Match what is published to the setting (startup and Preferences save)."""
    import FoamApp
    if automatic_sessions_enabled():
        if _ENDPOINT[0] is None:
            from foamcad.agent.app_endpoint import AppEndpoint, AppEndpointServer
            server = AppEndpointServer(AppEndpoint(_GuiAppHost(), _QtOwnerDispatcher().call))
            server.start()
            _ENDPOINT[0] = server
            if not server.published:
                FoamApp.Console.PrintWarning("[FoamCAD] Windows refuses the record that agents find this window by; "
                                             "it is tried again every 5 s\n")
                _publish_later(server)
        for name in list(FoamApp.listDocuments()):
            _auto_start(name, now=False)
    else:
        if _ENDPOINT[0] is not None:
            _ENDPOINT[0].stop()
            _ENDPOINT[0] = None
        for name in list(_AUTOMATIC):
            stop_live_agent_session(name)


def _start_requested(session_id: str, path: str, attempt: int = 0) -> None:
    """Start the launcher's session on its file (once FoamCAD opened it) or a new document."""
    import FoamApp
    from PySide import QtCore
    from .commands import session
    try:
        document = None
        if path:
            wanted = os.path.normcase(os.path.abspath(path))
            from .onboarding import SAMPLE_OF  # F-1-13: a shipped sample is open without its file name
            files = [(d, d.FileName or SAMPLE_OF.get(d.Name, "")) for d in FoamApp.listDocuments().values()]
            document = next((d for d, file in files
                             if file and os.path.normcase(os.path.abspath(file)) == wanted), None)
            # FoamCAD opens command-line files after startup, in time slices (BUG-2252); a second,
            # blocking open of the same file while that runs is BUG-2347's unpublished session.
            from . import open_session
            if document is None and (attempt < 50 or open_session.request_state(path) == "pending"):
                QtCore.QTimer.singleShot(100, lambda: _start_requested(session_id, path, attempt + 1))
                return
            document = document or FoamApp.openDocument(path)
        else:
            document = FoamApp.newDocument()
        live = start_live_agent_session(session(document), session_id)
        FoamApp.Console.PrintMessage(
            f"[FoamCAD] agent session {live.session_id} started for {document.Name}\n")
    except Exception as exc:
        FoamApp.Console.PrintError(f"[FoamCAD] requested agent session could not start: {exc}\n")
        # BUG-2347: the waiting MCP host reads why, instead of waiting out its deadline
        from foamcad.agent.session import write_start_failure
        write_start_failure(session_id, f"{type(exc).__name__}: {exc}")


RECOVERY_PREFERENCES = "User parameter:BaseApp/Preferences/Document"
RECOVERY_DEFERRED_KEY = "NativeRecoveryDeferredForAgent"


def stale_native_recovery(cache: str, executable: str, pid: int) -> list[str]:
    """Recovery folders of other FoamCAD processes that FoamCAD's startup dialog would offer.

    FoamCAD names them ``<exe>_Doc_<uuid>_<hash>_<pid>`` in the user cache and
    lists one when it holds ``fc_recovery_file.xml`` (DocumentRecovery.cpp).
    """
    try:
        entries = list(os.scandir(cache))
    except OSError:
        return []
    return sorted(entry.path for entry in entries
                  if entry.is_dir() and entry.name.startswith(f"{executable}_Doc_")
                  and entry.name.rsplit("_", 1)[-1] != str(pid)
                  and os.path.isfile(os.path.join(entry.path, "fc_recovery_file.xml")))


def _defer_native_recovery(agent_launch: bool) -> None:  # pragma: no cover - GUI startup
    """BUG-246: a launcher-started window must not open on the modal Document Recovery.

    FoamCAD's delayedStartup runs the dialog with exec(): it blocks the window
    and CloseMainWindow until a human answers. For an agent launch with
    recovery data waiting, startup skips the check once (RecoveryEnabled off
    until delayedStartup has passed) and says so; the data is kept, so the next
    interactive start offers it as before. A marker undoes a deferral that a
    crash left unrestored before any other start reads the setting.
    """
    import FoamApp

    document = FoamApp.ParamGet(RECOVERY_PREFERENCES)
    ours = FoamApp.ParamGet(PREFERENCES)
    if ours.GetBool(RECOVERY_DEFERRED_KEY, False):
        document.SetBool("RecoveryEnabled", True)
        ours.RemBool(RECOVERY_DEFERRED_KEY)
    if not agent_launch or not document.GetBool("RecoveryEnabled", True):
        return
    cache = FoamApp.getUserCachePath()
    stale = stale_native_recovery(cache, FoamApp.ConfigGet("ExeName") or "FoamCAD", os.getpid())
    if not stale:
        return
    document.SetBool("RecoveryEnabled", False)
    ours.SetBool(RECOVERY_DEFERRED_KEY, True)

    def restore():
        document.SetBool("RecoveryEnabled", True)
        ours.RemBool(RECOVERY_DEFERRED_KEY)
    _after_delayed_startup(restore)
    FoamApp.Console.PrintWarning(
        f"[FoamCAD] agent launch: Document Recovery deferred so the session is not blocked; "
        f"{len(stale)} document(s) from an earlier session await recovery in {cache}. "
        f"Start FoamCAD normally to recover them.\n")


def install_agent_access() -> None:  # pragma: no cover - GUI startup
    """Application-lifetime hook: automatic sessions, the app endpoint, the launcher's session."""
    requested = os.environ.pop("FOAMCAD_AGENT_SESSION", "")  # read once, never inherited
    try:
        _install_agent_access(requested)
    except Exception as exc:
        if requested:  # BUG-2347: the waiting MCP host reads why, instead of waiting out its deadline
            from foamcad.agent.session import write_start_failure
            write_start_failure(requested, f"agent access could not start: {type(exc).__name__}: {exc}")
        raise


def _install_agent_access(requested: str) -> None:  # pragma: no cover - GUI startup
    import FoamApp
    from PySide import QtCore, QtWidgets

    _defer_native_recovery(bool(requested))
    from foamcad.agent.workflow import install_checkpoint_migration
    install_checkpoint_migration()  # earlier processes' checkpoints follow Save / Save As
    if _OBSERVER[0] is None:
        _OBSERVER[0] = _AgentAccessObserver()
        FoamApp.addDocumentObserver(_OBSERVER[0])
        QtWidgets.QApplication.instance().aboutToQuit.connect(_shutdown)
    _after_delayed_startup(apply_agent_access)
    from .import_warmup import warm_agent_path
    # BUG-114: on the first event turn, not inside the first agent command. Not
    # behind _after_delayed_startup: a session can serve before the main loop runs.
    # BUG-4908: only a requested session does; otherwise once the window can be used.
    from .startup_turns import when_usable
    if requested:
        QtCore.QTimer.singleShot(0, warm_agent_path)
    else:
        when_usable(warm_agent_path)
    if requested:
        count = int(FoamApp.ConfigGet("OpenFileCount") or 0)
        files = [FoamApp.ConfigGet(f"OpenFile{i}") for i in range(count)]
        path = next((f for f in files if f.lower().endswith((".foamcad", ".fcstd"))), "")
        QtCore.QTimer.singleShot(0, lambda: _start_requested(requested, path))


def _after_delayed_startup(callback) -> None:  # pragma: no cover - GUI startup
    """Run *callback* once FoamCAD's MainWindow.delayedStartup is ahead of it in the queue.

    This hook runs during workbench startup, before FoamCAD posts delayedStartup. An
    endpoint published now could have a document open served first; the restore pumps
    events, delayedStartup fires inside it and its Document Recovery dialog stalls the
    load until a human closes it (BUG-085). delayedStartup is posted before the main
    event loop starts, so anything posted from inside that loop runs after it.
    """
    from PySide import QtCore

    def wait():
        if QtCore.QThread.currentThread().loopLevel() < 1:  # startup's processEvents, not the loop
            QtCore.QTimer.singleShot(50, wait)
        else:
            QtCore.QTimer.singleShot(0, callback)
    QtCore.QTimer.singleShot(0, wait)


def _shutdown() -> None:  # pragma: no cover - GUI shutdown
    import FoamApp
    if _ENDPOINT[0] is not None:
        _ENDPOINT[0].stop()
        _ENDPOINT[0] = None
    for name in list(_LIVE):
        stop_live_agent_session(name)
    from .quit_workers import stop_workers  # BUG-2265: scheduler pools and the Save driver's pool are our children
    for problem in stop_workers():
        FoamApp.Console.PrintWarning("[FoamCAD] quit: %s\n" % problem)


__all__ = ["LiveAgentSession", "apply_agent_access", "automatic_sessions_enabled", "install_agent_access",
           "start_live_agent_session", "stop_live_agent_session"]
