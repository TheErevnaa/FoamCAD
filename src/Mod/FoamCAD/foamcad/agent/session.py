# SPDX-License-Identifier: LGPL-2.1-or-later
"""Unified Session Service and Windows Named Pipe local IPC (Master Plan §3, §4, §6).

Features:
- Single document owner: GUI main thread owns the live document; headless uses isolated worker.
- Monotonic event sequence, process-local receipts, and opt-in durable receipt replay.
- Local Windows Named Pipe IPC (\\.\\pipe\\foamcad-session-<id>) with session discovery.
- Thread-safe dispatch onto the CAD owner thread.
- Standardized error mapping to ErrorCode (§4).

Durable replay is conservative rather than an exactly-once claim. A prepared
record is fsynced before a CAD call. A complete valid commit records the result
of the CAD call that already completed and is replayable after restart, even if
the original fsync acknowledgement failed. A missing or torn commit leaves an
unresolved request ID that is refused until a human reconciles the document.
"""

from __future__ import annotations

import collections
import contextlib
import copy
import hashlib
import hmac
import json
import os
import queue
import secrets
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from .errors import CadApiError, ErrorCode
from .inspection import finish_inspection, inspect_document
from .protocol import API_VERSION, ApiRequest, ApiResponse
from .job import landed_names
from .receipt_journal import ReceiptJournal
from .references import resolve_reference
from .show_steps import Showing, cards as step_cards, checked_seconds


# Connection.send_bytes/recv_bytes carry one complete JSON message.  Keep this
# bounded so a malformed local client cannot make the server allocate an
# unbounded buffer while decoding a frame.
MAX_FRAME_BYTES = 1024 * 1024
#: Server replies come from the trusted local server and can legitimately be
#: large (document_inspect of a real model is several MiB, BUG-041).
MAX_REPLY_BYTES = 64 * 1024 * 1024

#: BUG-202: a session keeps only the newest events and process-local receipts,
#: so a long-lived MCP session does not grow by one event and one receipt per
#: request. A replayed request_id older than MAX_RECEIPTS requests runs again
#: (unless the durable journal holds it); an events caller further behind than
#: MAX_EVENTS sees ``gap`` set in the ``events`` reply.
MAX_EVENTS = 4096
MAX_RECEIPTS = 1024

#: WorkflowService methods the ``workflow`` message runs on the session's document.
WORKFLOW_METHODS = ("state", "put", "run", "checkpoint", "restore_checkpoint", "edit",
                    "suppress", "export_bundle", "open_bundle", "rebuild")
#: Methods that may open a branch document; they never run on the session's own service.
BRANCH_METHODS = ("restore_checkpoint", "edit", "suppress", "open_bundle")

#: BUG-4083, BUG-4131: read models whose shape measurements a live session takes on its own thread.
DEFERRED_MEASURE_QUERIES = frozenset({"QUERY.DOCUMENT_INVENTORY", "QUERY.GEOMETRY_PROPERTIES"})


class FrameError(ValueError):
    """A transport frame is malformed or exceeds the protocol limit."""


class IdleTimeout(FrameError):
    """The client sent nothing within the server's idle timeout."""


def write_discovery(path: Path, meta: dict[str, Any], attempts: int = 5) -> None:
    """Write a discovery record (it holds the session token) atomically,
    created owner-only (ISSUE-28). On Windows the file also inherits the
    per-user ACL of %LOCALAPPDATA%; readers never see a half-written file.
    BUG-5111: Windows refuses to replace a record that someone reads just then,
    so that is tried *attempts* times, 0.1 s apart."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(meta, indent=2))
    for left in reversed(range(attempts)):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if not left:
                raise
            time.sleep(0.1)


def _encode_frame(message: Any, limit: int = MAX_FRAME_BYTES) -> bytes:
    try:
        data = json.dumps(
            message, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise FrameError(f"Message is not valid JSON: {exc}") from exc
    if len(data) > limit:
        raise FrameError(f"Message exceeds {limit} byte limit")
    return data


def _send_json(conn: Any, message: Any) -> None:
    """Send one bounded JSON frame over a multiprocessing connection."""
    conn.send_bytes(_encode_frame(message))


def _reply(conn: Any, message: Any) -> None:
    """Send one server reply, bounded by MAX_REPLY_BYTES."""
    conn.send_bytes(_encode_frame(message, MAX_REPLY_BYTES))


def _recv_json(conn: Any, limit: int = MAX_FRAME_BYTES) -> dict[str, Any]:
    """Receive and validate one bounded JSON object frame."""
    try:
        raw = conn.recv_bytes(limit + 1)
    except (EOFError, ConnectionError):
        raise
    except (OSError, ValueError) as exc:
        raise FrameError("Unable to receive a valid frame") from exc
    if len(raw) > limit:
        raise FrameError(f"Message exceeds {limit} byte limit")
    try:
        message = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FrameError(f"Malformed JSON frame: {exc}") from exc
    if not isinstance(message, dict):
        raise FrameError("Message must be a JSON object")
    return message


def _get_discovery_dir() -> Path:
    base = Path(os.getenv("LOCALAPPDATA") or tempfile.gettempdir()) / "FoamCAD" / "sessions"
    base.mkdir(parents=True, exist_ok=True)
    return base


def write_start_failure(session_id: str, message: str) -> None:
    """BUG-2347: say why a launcher-requested session did not start (read by the waiting MCP host)."""
    try:
        (_get_discovery_dir() / f"{session_id}.failed").write_text(message, encoding="utf-8")
    except OSError:
        pass


def _reused_message(req: ApiRequest, earlier_operation: Any) -> str:
    """BUG-2905: a reused request_id names what differs: the operation, or its parameters/revision/mode."""
    if earlier_operation and earlier_operation != req.operation_id:
        return (f"Request ID {req.request_id!r} reused: it was already used for {earlier_operation}, "
                f"not {req.operation_id}; use a new request_id for a new request")
    return (f"Request ID {req.request_id!r} reused with different parameters, expected_revision or mode; "
            "use a new request_id for a new request")


def _request_fingerprint(req: ApiRequest) -> str:
    """Return the identity of the complete request envelope.

    A request ID is a receipt key, so replaying it is only valid when the
    request still targets the same operation context.  In particular, a
    changed revision or execution mode must not silently return an old
    response.
    """
    identity = {
        "api_version": req.api_version,
        "session_id": req.session_id,
        "document_id": req.document_id,
        "operation_id": req.operation_id,
        "expected_revision": req.expected_revision,
        "mode": req.mode,
        "params": req.params,
    }
    return hashlib.sha256(
        json.dumps(identity, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _owner_report(held: list) -> Any:
    """``held[0].report()`` on the owner thread, its failure raised with no traceback (W7-X34, BUG-3079 class).

    The traceback's frames hold the input Sequence, and the caller frees the error off the owner thread; the last
    reference to the Sequence would then go there, which P24-W1B2-001 keeps on the owner thread.
    """
    try:
        return held[0].report()
    except BaseException as exc:
        seen, error = set(), exc
        while error is not None and id(error) not in seen:
            seen.add(id(error))
            error.__traceback__ = None
            error = error.__cause__ or error.__context__
        raise


class SessionEvent:
    def __init__(
        self,
        seq: int,
        session_id: str,
        document_id: str,
        revision: str,
        event_type: str,
        request_id: str = "",
        data: dict[str, Any] | None = None,
    ) -> None:
        self.seq = seq
        self.session_id = session_id
        self.document_id = document_id
        self.revision = revision
        self.event_type = event_type
        self.request_id = request_id
        self.timestamp = time.time()
        self.data = data or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "session_id": self.session_id,
            "document_id": self.document_id,
            "revision": self.revision,
            "event_type": self.event_type,
            "request_id": self.request_id,
            "timestamp": self.timestamp,
            "data": self.data,
        }


class _Execution:
    """What one request carries from preparation to its response (receipt, recorder, timings)."""

    def __init__(self, req: ApiRequest, exec_mode: Any, before_rev: str, fingerprint: str,
                 recorder: Any, record_warning: str, history_s: float) -> None:
        self.req, self.exec_mode, self.before_rev, self.fingerprint = req, exec_mode, before_rev, fingerprint
        self.recorder, self.record_warning, self.history_s = recorder, record_warning, history_s


class _AsyncJob(_Execution):
    """A request whose operation runs in an offload worker (Plan milestone C).

    The owner thread submits it and returns at once; the response is built on the owner thread
    when the job finishes (`SessionService._finish_async`), whoever is waiting or not.
    """

    def __init__(self, execution: _Execution, job: Any) -> None:
        super().__init__(execution.req, execution.exec_mode, execution.before_rev, execution.fingerprint,
                         execution.recorder, execution.record_warning, execution.history_s)
        self.job = job
        self.submitted = time.perf_counter()
        self.finished = threading.Event()
        self.response: ApiResponse | None = None


class _ReceiptJob:
    """A scheduler `Receipt` (PLAN-019 P3) presented as the job record `_AsyncJob` and `job_status` expect.

    Built on the owner thread; ``done`` is set from the receipt's done callback, which also runs there.
    ``outcome`` follows the `CommandResult` the command produced (BUG-2906): committed for COMMITTED and
    REQUIRES_REVIEW, computed for a PLANNED dry run, cancelled, else command_refused; `_complete` builds the
    response from that result in every case.
    """

    _MAP = {"cancelled": "cancelled", "superseded": "cancelled", "stale": "stale_revision",
            "crashed": "crashed", "refused": "failed"}

    #: Command status of a produced result -> job outcome (BUG-2906). PLANNED (a dry run) applied nothing and is
    #: "computed"; ROLLED_BACK / FAILED are "command_refused".
    _RESULT = {"COMMITTED": "committed", "REQUIRES_REVIEW": "committed", "PLANNED": "computed",
               "CANCELLED": "cancelled"}

    def __init__(self, receipt: Any) -> None:
        self.receipt = receipt
        self.job_id = receipt.task_id
        self.command_id = receipt.command_id
        self.done = threading.Event()
        receipt.add_done_callback(lambda _r: self.done.set())

    @property
    def result(self) -> Any:
        return self.receipt.result

    @property
    def detail(self) -> str:
        return self.receipt.detail or ""

    @property
    def state(self) -> Any:
        from ..offload.states import JobState  # noqa: PLC0415

        return {"queued": JobState.QUEUED, "running": JobState.RUNNING, "cancelling": JobState.CANCELLING,
                "done": JobState.FINISHED}.get(self.receipt.state, JobState.RUNNING)

    @property
    def outcome(self) -> Any:
        from ..offload.states import JobOutcome  # noqa: PLC0415

        if not self.receipt.done:
            return None
        if self.receipt.result is not None:
            # BUG-2906: the outcome follows the command's own status; only an applied result is "committed".
            status = getattr(getattr(self.receipt.result, "status", None), "value", "")
            return JobOutcome(self._RESULT.get(status, "command_refused"))
        return JobOutcome(self._MAP.get(self.receipt.outcome or "", "failed"))

    def to_dict(self) -> dict[str, Any]:
        outcome = self.outcome
        return {"job_id": self.job_id, "command_id": self.command_id, "state": self.state.value,
                "outcome": outcome.value if outcome else None, "detail": self.detail,
                "command_status": self.receipt.outcome if self.receipt.done else None,
                "timings": {k: round(v, 4) for k, v in dict(self.receipt.timings).items()
                            if isinstance(v, (int, float))},
                "rebases": self.receipt.rebases}


#: Finished offload requests kept for ``job_status`` (the receipt cache keeps the response itself).
MAX_FINISHED_JOBS = 64

#: Longest ``cancel_job`` waits for the worker to be gone before answering with the state it has.
CANCEL_WAIT_SECONDS = 5.0


class SessionService:
    """The shared application interface orchestrating CAD operations (§3)."""

    def __init__(
        self,
        facade: Any,
        session_id: str | None = None,
        owner_mode: str = "headless",  # "live_gui" | "headless"
        checkpoints_dir: Path | str | None = None,
        receipt_journal_path: Path | str | None = None,
    ) -> None:
        """Create a document session.

        Durable receipts are enabled automatically when ``checkpoints_dir`` is
        supplied, or explicitly with ``receipt_journal_path``. The session ID
        and journal location must both be reused after restart. Call ``close``
        before a replacement process opens that journal. Without either path,
        receipts intentionally remain process-local.

        The journal prevents automatic duplicate mutation after a crash. It
        cannot promise exactly-once execution because a CAD commit and the
        journal commit are not one atomic transaction; that crash window is
        persisted as unresolved and must be reconciled by a human.
        """
        self.facade = facade
        self.session_id = session_id or str(uuid.uuid4())
        self.owner_mode = owner_mode
        self.document_id = getattr(facade.document, "Name", "Doc") if facade else "Doc"
        self.checkpoints_dir = (
            Path(checkpoints_dir).resolve() if checkpoints_dir else None
        )
        if receipt_journal_path is not None:
            journal_path = Path(receipt_journal_path).resolve()
        elif self.checkpoints_dir is not None:
            journal_path = self.checkpoints_dir / f"{self.session_id}.receipts.jsonl"
        else:
            journal_path = None
        self._receipt_journal = (
            ReceiptJournal(journal_path, max_receipts=MAX_RECEIPTS) if journal_path else None
        )

        self._lock = threading.Lock()
        self._busy = False
        self._events: collections.deque[SessionEvent] = collections.deque(maxlen=MAX_EVENTS)
        self._seq = 0
        self._receipts: dict[str, dict[str, Any]] = {}
        # Plan 4.1: the in-flight request's cancellation token, set from another
        # IPC connection while the owner thread runs the command.
        self._inflight: tuple[str, Any] | None = None
        self._dispatch_fn: Callable[[Callable[[], Any]], Any] | None = None
        self._workflow: Any = None
        # Plan 2.1: records committed agent steps as a recipe. Created lazily
        # for live GUI sessions; a host or test may set its own.
        self.recorder: Any = None
        # Set by the host: start a live session for a branch document and
        # return its session ID (or None). Without it, branches get none.
        self.branch_session_starter: Callable[[Any], str | None] | None = None
        # Set by the GUI host: save a PNG of this document's 3D view (BUG-006).
        # Headless there is no view, so capture is refused.
        self.view_capturer: Callable[[dict[str, Any]], dict[str, Any]] | None = None
        # Set by the GUI host (BUG-2657): called on the owner thread before a capture; starts what the capture
        # must read in a worker first (a curvature map's curvatures) and returns a waiter, or None when nothing
        # is to be read. The waiter's ``wait(timeout)`` returns "" once read, else why not; ``cancel()`` drops
        # the read; ``owner_thread`` is the thread id it was made on. Unset, capture is as before.
        self.view_preparer: Callable[[dict[str, Any]], Any] | None = None
        # Set by the GUI host: apply one `view_*` tool (ADR-MCP-001) to this
        # document's 3D view. Headless there is no view, so they are refused.
        self.view_controller: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None
        # Set by the GUI host (BUG-2825): the out-of-App services a query may read in this window ({"selection":
        # the GUI selection}). Headless nothing is bound and QUERY.CURRENT_SELECTION is refused NO_PROVIDER.
        self.query_providers: Callable[[], dict[str, Any] | None] | None = None
        # Set by the GUI host (BUG-3600): how many commands the window itself has running or queued on this
        # document (a tool panel's Done applies in the background). A query waits for them, up to
        # `query_settle_s`, so it reads the model they leave and not the revision before. Called off the owner
        # thread only; unset (headless), a query never waits.
        self.pending_work: Callable[[], int] | None = None
        self.query_settle_s = 30.0
        # Set by the GUI host (PLAN-023A): run one GUI input tool (`input_tools`). It returns the result, or for
        # pointer and key input a sequence still running in the Qt event loop (``wait``, ``report``,
        # ``owner_thread``). `input_enabled` is the opt-in the host read (FOAMCAD_MCP_INPUT=1); off, refused.
        self.input_controller: Callable[[str, dict[str, Any]], Any] | None = None
        self.input_enabled = False
        # Set by the GUI host (PLAN-028): run one GUI-only action of a contributed MCP tool (`tool_hooks`,
        # ``ctx.gui``) as ``gui_bridge("module:function", args)`` on the owner thread. Unset (headless), refused.
        self.gui_bridge: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None
        # Set by the GUI host: journal native edits not yet reconciled, so the
        # revision read is the one the next request is checked against (BUG-105).
        self.native_reconciler: Callable[[], None] | None = None
        # Set by the GUI host (milestone C): hand a Command to an offload worker. Called on the owner
        # thread; returns the JobRecord, or None to run the command in-process as before.
        self.offload_submitter: Callable[[Any], Any] | None = None
        # Set with the submitter: request cancellation of a job id (thread safe), returns the JobRecord.
        self.offload_canceller: Callable[[str], Any] | None = None
        # Set by the GUI host (BUG-4466): a context manager around the session's base checkpoint that leaves every
        # document's modified mark as it found it. The checkpoint is bookkeeping: before it, a refused request (the
        # worker refusing unitless parameters long after this thread returned) left a clean document marked
        # modified. A request that commits marks the document through its own commit.
        self.keep_modified: Callable[[], Any] = contextlib.nullcontext
        # Set by the GUI host (F-29-1): raises BUSY_DOCUMENT while a dialog of the user holds an open transaction. That
        # is one for the whole application: whatever this session changes, saves or tries out would commit it.
        self.refuse_beside_dialog: Callable[[], None] | None = None
        #: BUG-5244: draws a connected program's steps (Gui/agent_show_steps.StepView); None shows nothing.
        self.step_view: Any = None
        #: BUG-5243: ``(created, modified)`` names of each landed step, on the owner thread (the view follows them).
        self.step_landed: Callable[[list[str], list[str]], None] | None = None
        #: BUG-5244: refuses a step of a shown recipe run (operation id) that would land under what the person opened
        #: between two steps.
        self.refuse_between_steps: Callable[[str], None] | None = None
        self._showing: dict[str, threading.Event] = {}  # request id -> set by `cancel` while its step is shown
        self._async: dict[str, _AsyncJob] = {}              # job id -> request still running
        self._async_by_request: dict[str, _AsyncJob] = {}   # request id -> the same
        self._async_done: collections.OrderedDict[str, _AsyncJob] = collections.OrderedDict()
        # MCP plan P7 (D4): agent proposals of human_review_required ops; the
        # GUI's proposals panel confirms or rejects them.
        from .proposals import ProposalQueue

        self.proposals = ProposalQueue()

        self._record_event("SESSION_OPEN", data={"owner_mode": self.owner_mode})

    @property
    def revision(self) -> str:
        if self.native_reconciler is not None:
            self.native_reconciler()
        return str(self.facade.head) if self.facade and hasattr(self.facade, "head") else ""

    def set_owner_dispatcher(self, dispatcher: Callable[[Callable[[], Any]], Any]) -> None:
        """Register a dispatcher (e.g. Qt main thread runner) for live GUI sessions."""
        self._dispatch_fn = dispatcher

    def _refuse_if_restoring(self) -> None:
        """BUG-086: nothing reads, saves or mutates a document still being read from file.

        Runs on the owner thread. A load pumps GUI events, so a queued request can
        arrive with half the shapes read; answering it would describe, checkpoint
        and edit that half model.
        """
        from ..facade.dispatch import document_restoring

        document = getattr(self.facade, "document", None)
        if document_restoring(document):
            raise CadApiError(
                ErrorCode.BUSY_DOCUMENT,
                f"Document {getattr(document, 'Name', '?')!r} is still opening (restoring from "
                "file); retry when session_status reports restoring false",
                retryable=True,
            )

    def _on_owner(self, callback: Callable[[], Any]) -> Any:
        """Run *callback* on the owner thread once the document is fully loaded."""
        def guarded() -> Any:
            self._refuse_if_restoring()
            return callback()

        return self._dispatch_fn(guarded) if self._dispatch_fn is not None else guarded()

    def close(self) -> None:
        """Release resources owned by this session, including its journal lease."""
        if self._receipt_journal is not None:
            self._receipt_journal.close()

    def __enter__(self) -> SessionService:
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def _record_event(
        self, event_type: str, request_id: str = "", data: dict[str, Any] | None = None
    ) -> SessionEvent:
        with self._lock:
            self._seq += 1
            evt = SessionEvent(
                seq=self._seq,
                session_id=self.session_id,
                document_id=self.document_id,
                revision=self.revision,
                event_type=event_type,
                request_id=request_id,
                data=data,
            )
            self._events.append(evt)
            return evt

    def get_events(self, since_seq: int = 0) -> list[dict[str, Any]]:
        return self.events_since(since_seq)["events"]

    def events_since(self, since_seq: int = 0) -> dict[str, Any]:
        """Events after *since_seq*; ``gap`` is true when some were already dropped."""
        with self._lock:
            oldest = self._events[0].seq if self._events else self._seq + 1
            return {
                "events": [e.to_dict() for e in self._events if e.seq > since_seq],
                "gap": since_seq < oldest - 1,
                "oldest_seq": oldest,
            }

    def execute_command(self, request: ApiRequest, wait: bool = True) -> ApiResponse:
        """Serialized execution on the CAD owner thread (§3, §6).

        An operation the host offloads (``offload_submitter``) is submitted on the owner thread and then
        waited for on *this* thread, so the GUI stays live while a worker computes. ``wait=False``
        answers at once with a PENDING response naming the job (see ``job_status`` / ``cancel_job``).
        BUG-3528: called on the owner thread itself, a request still running answers PENDING as well: the job
        finishes on that thread, so waiting there would block it for good.
        """
        if self.owner_mode == "live_gui" and self._dispatch_fn is None:
            err = CadApiError(
                ErrorCode.INTERNAL_FAILURE,
                "Live GUI session has no owner-thread dispatcher; refusing CAD mutation",
                retryable=True,
            )
            return ApiResponse.from_error(
                request.operation_id, err, revision="", request_id=request.request_id
            )
        on_owner = False
        if self._dispatch_fn is not None:
            # Route to owner thread (e.g. Qt event loop)
            caller = threading.get_ident()

            def run() -> Any:
                nonlocal on_owner
                on_owner = threading.get_ident() == caller
                return self._execute_internal(request)

            outcome = self._dispatch_fn(run)
        else:
            outcome = self._execute_internal(request)
        if not isinstance(outcome, _AsyncJob):
            return outcome
        if not wait or on_owner:
            return self._pending_response(outcome)
        outcome.finished.wait()
        return outcome.response

    def _show_seconds(self, given: Any) -> float:
        """The hold of one call: its own, else the person's setting; 0 without a window."""
        if given is not None:
            given = checked_seconds(given)
        if self.step_view is None:
            return 0.0
        return self.step_view.seconds() if given is None else given

    def execute_shown(self, request: ApiRequest, wait: bool = True) -> ApiResponse:
        """`execute_command` for a connected program, its step shown in the window (BUG-5244)."""
        from ..facade.footprint import classify  # noqa: PLC0415

        seconds = self._show_seconds(request.show_steps_seconds)
        with self._lock:
            repeated = bool(request.request_id) and (request.request_id in self._receipts
                                                     or request.request_id in self._async_by_request
                                                     or request.request_id in self._showing)
        try:
            changes = bool(classify(request.operation_id).get("mutating", True))
        except Exception:  # noqa: BLE001 - an operation the tables do not know is refused by the command itself
            changes = False
        if not seconds or request.mode != "execute" or repeated or not changes:
            return self.execute_command(request, wait)
        stop = threading.Event()
        if request.request_id:
            with self._lock:
                self._showing[request.request_id] = stop
        try:
            with Showing(self.step_view, seconds, stop) as showing:
                rows = step_cards(request.operation_id, request.params)
                for index, (operation_id, values) in enumerate(rows, 1):
                    showing.before(operation_id, values, index, len(rows))
                if stop.is_set():
                    response = ApiResponse.from_error(
                        request.operation_id, CadApiError(ErrorCode.CANCELLATION_COMPLETE,
                                                          "cancelled before it ran; nothing was applied"),
                        revision="", request_id=request.request_id)
                    response.status = "CANCELLED"
                    return response
                response = self.execute_command(request, wait)
                if response.status != "PENDING" and response.after_revision != response.before_revision:
                    showing.after([str(row["identifier"]) for row in (*response.created, *response.modified)])
                return response
        finally:
            if request.request_id:
                with self._lock:
                    self._showing.pop(request.request_id, None)

    def workflow_shown(self, method: str, args: dict[str, Any]) -> Any:
        """`workflow_call` for a connected program: the steps of a recipe run are shown one after another.

        Each step runs in its own turn on the owner thread, so the window is free between them. A run that is one
        undo step holds one transaction from its first step to its last: its steps are announced first, then it runs
        in one turn, as a rebuild does.
        """
        if not isinstance(args, dict):
            return self.workflow_call(method, args)
        args = dict(args)
        seconds = self._show_seconds(args.pop("show_steps_seconds", None))
        if not seconds or method not in ("run", "rebuild") or args.get("preview") or args.get("dry_run"):
            return self.workflow_call(method, args)
        with Showing(self.step_view, seconds) as showing:
            if method == "rebuild":
                showing.before("PARAM.REBUILD", step_cards("", args.get("values"))[0][1])
                value = self.workflow_call(method, args)
                showing.after([str(row.get("name")) for row in value.get("per_object") or ()])
                return value
            if args.pop("undo_group", False):
                rows = self._on_owner(lambda: self.workflow.recipe(args.get("name"))["steps"])
                for index, row in enumerate(rows, 1):
                    showing.before(row["command_id"], step_cards("", row.get("params"))[0][1], index, len(rows))
                value = self.workflow_call(method, {**args, "undo_group": True})
                showing.after(landed_names(value))
                return value
            return self._run_shown(args, showing)

    def _run_shown(self, args: dict[str, Any], showing: Any) -> Any:
        steps: list[Any] = []
        ended = object()

        def turn() -> Any:
            if not steps:
                if self.refuse_beside_dialog is not None:
                    self.refuse_beside_dialog()
                steps.append(self.workflow.run_stepwise(**args, before_step=self.refuse_between_steps))
            try:
                event = next(steps[0])
            except StopIteration as done:
                return ended, done.value
            if event[0] == "after":
                self._tell_landed(event[1].created, event[1].modified)
            return event

        while True:
            event = self._on_owner(lambda: self._workflow_internal("run", {}, call=turn))
            if event[0] is ended:
                return event[1]
            if event[0] == "before":
                _kind, index, total, command_id, params = event
                showing.before(command_id, step_cards("", params)[0][1], index, total)
            elif event[1].revision:
                showing.after([str(ref.identifier) for ref in (*event[1].created, *event[1].modified)])

    def _tell_landed(self, created: Any, modified: Any) -> None:
        """BUG-5243: name what a landed step made to the window; a view failure cannot undo the step."""
        if self.step_landed is None:
            return
        names = [[str(row["identifier"] if isinstance(row, dict) else row.identifier) for row in rows or ()]
                 for rows in (created, modified)]
        try:
            self.step_landed(*names)
        except Exception:  # noqa: BLE001 - the step is committed whatever the view does
            pass

    def _pending_response(self, ctx: _AsyncJob) -> ApiResponse:
        if ctx.finished.is_set():
            return ctx.response
        job = ctx.job
        return ApiResponse(
            status="PENDING", operation_id=ctx.req.operation_id, ok=True,
            before_revision=ctx.before_rev, after_revision=ctx.before_rev,
            artifacts=[{"kind": "offload_job", "path": "",
                        "payload": {"job_id": job.job_id, "state": job.state.value}}],
            receipt_id=ctx.req.request_id,
            message=f"running in a background worker as job {job.job_id}; poll session_job_status, "
                    "or stop it with session_cancel")

    def _find_job(self, job_id: str = "", request_id: str = "") -> _AsyncJob | None:
        with self._lock:
            for table in (self._async, self._async_done):
                if job_id and job_id in table:
                    return table[job_id]
            if request_id:
                if request_id in self._async_by_request:
                    return self._async_by_request[request_id]
                for ctx in reversed(self._async_done.values()):
                    if ctx.req.request_id == request_id:
                        return ctx
        return None

    def job_status(self, job_id: str = "", request_id: str = "") -> dict[str, Any]:
        """State, outcome and timings of an offloaded request (any thread; reads no document).

        With neither id, lists the running and recently finished ones. A finished job carries the
        request's final response."""
        def describe(ctx: _AsyncJob) -> dict[str, Any]:
            value = {"ok": True, "job": ctx.job.to_dict(), "operation_id": ctx.req.operation_id,
                     "request_id": ctx.req.request_id, "finalized": ctx.finished.is_set()}
            if ctx.finished.is_set() and ctx.response is not None:
                value["response"] = ctx.response.to_dict()
            return value

        if not job_id and not request_id:
            with self._lock:
                contexts = [*self._async_done.values(), *self._async.values()]
            return {"ok": True, "jobs": [{k: v for k, v in describe(c).items() if k != "response"}
                                         for c in contexts]}
        ctx = self._find_job(job_id, request_id)
        if ctx is None:
            raise CadApiError(ErrorCode.MISSING_REFERENCE,
                              f"No offloaded job {job_id or request_id!r} in this session")
        return describe(ctx)

    def cancel_job(self, job_id: str = "", request_id: str = "") -> dict[str, Any]:
        """Terminate the worker of a running offloaded request (any thread).

        Nothing is applied; the request answers CANCELLATION_COMPLETE. A request already finished
        (committed or not) is reported unchanged -- undo is a separate action."""
        ctx = self._find_job(job_id, request_id)
        if ctx is None:
            raise CadApiError(ErrorCode.MISSING_REFERENCE,
                              f"No offloaded job {job_id or request_id!r} in this session")
        job = ctx.job
        requested = False
        if not job.done.is_set():
            if isinstance(job, _ReceiptJob):
                # BUG-2540: the command's token first (a flag, safe from any thread): a cancel that lands while the
                # owner thread adopts the worker's finished result is seen there, before that result commits.
                token = getattr(getattr(job.receipt, "command", None), "cancellation_token", None)
                if token is not None:
                    token.cancel()
                # Scheduler.cancel is an owner-thread call; this one may come from an IPC thread.
                if self._dispatch_fn is not None:
                    self._dispatch_fn(job.receipt.cancel)
                else:
                    job.receipt.cancel()
                requested = True
            elif self.offload_canceller is not None:
                self.offload_canceller(job.job_id)
                requested = True
            if requested:
                job.done.wait(CANCEL_WAIT_SECONDS)
        return {"job_id": job.job_id, "request_id": ctx.req.request_id, "cancel_requested": requested,
                "state": job.state.value, "outcome": job.outcome.value if job.outcome else None,
                "finalized": ctx.finished.is_set()}

    def cancel(self, request_id: str) -> dict[str, Any]:
        """Ask the running request to stop at its next checkpoint (between batch children).

        Answers at once, on the caller's thread: the command itself reports
        CANCELLED and rolls back when control returns, or completes if the
        request had passed its last checkpoint. Its receipt says which. An offloaded request's
        worker is terminated (``cancel_job``).
        """
        with self._lock:
            offloaded = self._async_by_request.get(request_id) if request_id else None
            inflight = self._inflight
            showing = self._showing.get(request_id) if request_id else None
        if showing is not None:
            showing.set()  # BUG-5244: still being announced, it does not run; running, it is stopped below as ever
        if offloaded is not None:
            return {"request_id": request_id, "in_flight": True, **self.cancel_job(request_id=request_id)}
        if not request_id or inflight is None or inflight[0] != request_id:
            return {"request_id": request_id, "in_flight": showing is not None,
                    "cancel_requested": showing is not None}
        inflight[1].cancel()  # no event here: recording reads the revision, an owner-thread call
        return {"request_id": request_id, "in_flight": True, "cancel_requested": True}

    def _execute_internal(self, req: ApiRequest) -> ApiResponse:
        # 1. Check idempotency cache
        if req.request_id:
            with self._lock:
                joined = self._async_by_request.get(req.request_id)
                if joined is not None:
                    # A retry (say after the client dropped) of a request still in a worker joins it.
                    if joined.fingerprint != _request_fingerprint(req):
                        raise CadApiError(
                            ErrorCode.INVALID_INPUT,
                            _reused_message(req, joined.req.operation_id),
                        )
                    return joined
                old = self._receipts.get(req.request_id)
                if old is None and self._receipt_journal is not None:
                    old = self._receipt_journal.receipts.get(req.request_id)
                if old:
                    fingerprint = _request_fingerprint(req)
                    if old["fingerprint"] != fingerprint:
                        raise CadApiError(
                            ErrorCode.INVALID_INPUT,
                            _reused_message(req, (old.get("response") or {}).get("operation_id")),
                        )
                    return ApiResponse(**old["response"])
                pending = (
                    self._receipt_journal.inflight.get(req.request_id)
                    if self._receipt_journal is not None
                    else None
                )
                if pending:
                    fingerprint = _request_fingerprint(req)
                    if pending["fingerprint"] != fingerprint:
                        raise CadApiError(
                            ErrorCode.INVALID_INPUT,
                            _reused_message(req, pending.get("operation_id") or pending.get("operation")),
                        )
                    raise CadApiError(
                        ErrorCode.INTERNAL_FAILURE,
                        f"Request ID {req.request_id!r} has unresolved in-flight work; refusing retry",
                        details={"request_id": req.request_id, "state": "in_flight"},
                    )

        # 2. Check busy state
        with self._lock:
            if self._busy:
                raise CadApiError(
                    ErrorCode.BUSY_DOCUMENT,
                    "Another mutation is actively running on this document",
                    retryable=True,
                )
            self._busy = True

        self._record_event("OPERATION_START", request_id=req.request_id, data={"op": req.operation_id})

        before_rev = self.revision
        handed_off = False  # an offloaded request keeps the document busy until its job is finished
        try:
            # Before the receipt journal and the recorder's base checkpoint (BUG-086).
            self._refuse_if_restoring()
            if req.api_version != API_VERSION:
                raise CadApiError(ErrorCode.INVALID_INPUT, 'Unsupported API version')
            if req.session_id and req.session_id != self.session_id:
                raise CadApiError(ErrorCode.INVALID_INPUT, 'Request targets another session')
            if req.document_id and req.document_id != self.document_id:
                raise CadApiError(ErrorCode.INVALID_INPUT, 'Request targets another document')
            if req.mode not in ('execute', 'dry_run', 'preview_only'):
                raise CadApiError(ErrorCode.INVALID_INPUT, 'Unsupported execution mode')
            # 3. Check expected revision
            if req.expected_revision and req.expected_revision != before_rev:
                raise CadApiError(
                    ErrorCode.STALE_REVISION,
                    f"Expected revision {req.expected_revision} does not match current revision {before_rev}. "
                    "Document was modified; replan operation against current state.",
                )

            # 4. Check CAD-only scope
            if req.operation_id.startswith(("MESH.", "SOLVER.", "CFD.MESH.", "PHYSICS.")):
                raise CadApiError(
                    ErrorCode.UNSUPPORTED_OPERATION,
                    f"Unsupported operation {req.operation_id!r}: FoamCAD is a CAD modeling and assembly application. "
                    "Simulation meshing and solvers are excluded (§1).",
                )

            # 5. Convert to facade Command
            from ..facade.envelope import Actor, CancellationToken, Command, ExecutionMode, Source

            mode_map = {
                "execute": ExecutionMode.EXECUTE,
                "dry_run": ExecutionMode.DRY_RUN,
                "preview_only": ExecutionMode.PREVIEW_ONLY,
            }
            exec_mode = mode_map[req.mode]
            token = CancellationToken()
            if req.request_id:
                with self._lock:
                    self._inflight = (req.request_id, token)

            cmd = Command(
                command_id=req.operation_id,
                actor=Actor.AGENT,
                source=Source.API,
                expected_revision=self.facade.head,
                idempotency_key=req.request_id or str(uuid.uuid4()),
                params=req.params,
                mode=exec_mode,
                cancellation_token=token,
            )

            if self.refuse_beside_dialog is not None and self._runs_here(cmd):
                self.refuse_beside_dialog()

            fingerprint = _request_fingerprint(req)
            if req.request_id and self._receipt_journal is not None:
                # Persist intent before entering the CAD call. A crash after
                # this point leaves an explicit unresolved state rather than
                # risking a duplicate mutation on restart.
                self._receipt_journal.prepare(req.request_id, fingerprint, req.operation_id)

            recorder, record_warning = None, ""
            started = time.perf_counter()
            from ..facade.history import UNRECORDED  # noqa: PLC0415
            # A read makes no step, so it takes no base checkpoint either (F-29-1: the checkpoint made a revision of
            # what the user's open dialog had changed so far).
            if (exec_mode is ExecutionMode.EXECUTE and req.operation_id not in UNRECORDED
                    and not self._is_read(req.operation_id)):
                try:
                    if self.refuse_beside_dialog is not None:
                        self.refuse_beside_dialog()  # a command that waits for the dialog: its step is not recorded
                    recorder = self._session_recorder()
                    if recorder is not None:
                        with self.keep_modified():  # BUG-4466
                            recorder.before(before_rev)
                except Exception as exc:  # recording never blocks the command
                    record_warning = f"Step not recorded: {exc}"
            history_s = time.perf_counter() - started
            execution = _Execution(req, exec_mode, before_rev, fingerprint, recorder, record_warning, history_s)
            if self._scheduled():
                started = time.perf_counter()
                receipt = self.facade.submit(cmd)
                if receipt.done and receipt.result is not None:  # instant op or inline: nothing to wait for
                    return self._complete(execution, receipt.result, time.perf_counter() - started)
                job = _ReceiptJob(receipt)
                if receipt.done:  # cancelled / refused before it ran
                    return self._offload_failure(_AsyncJob(execution, job), job.outcome.value)
                pending = self._register_async(execution, job)
                handed_off = True
                return pending
            if exec_mode is ExecutionMode.EXECUTE and self.offload_submitter is not None:
                job = self._submit_offload(cmd)
                if job is not None:
                    pending = self._register_async(execution, job)
                    handed_off = True
                    return pending
            started = time.perf_counter()
            result = self.facade.execute(cmd)
            return self._complete(execution, result, time.perf_counter() - started)

        except CadApiError as err:
            self._record_event("OPERATION_FAIL", request_id=req.request_id, data={"error": err.to_dict()})
            return ApiResponse.from_error(req.operation_id, err, revision=before_rev, request_id=req.request_id,
                                          request=req)
        except Exception as exc:
            cad_err = CadApiError(ErrorCode.INTERNAL_FAILURE, str(exc))
            self._record_event("OPERATION_FAIL", request_id=req.request_id, data={"error": cad_err.to_dict()})
            return ApiResponse.from_error(req.operation_id, cad_err, revision=before_rev, request_id=req.request_id,
                                          request=req)
        finally:
            if not handed_off:
                with self._lock:
                    self._busy = False
                    self._inflight = None

    def _scheduled(self) -> bool:
        """True when requests go through ``facade.submit`` receipts (a scheduler is attached and the debug
        flag ``FOAMCAD_EXECUTION=inline`` is off); otherwise the request runs on this thread as before."""
        import os  # noqa: PLC0415

        return (getattr(self.facade, "scheduler", None) is not None
                and os.environ.get("FOAMCAD_EXECUTION", "") != "inline" and hasattr(self.facade, "submit"))

    @staticmethod
    def _is_read(operation_id: str) -> bool:
        from ..facade.dispatch import NO_UNDO_OPERATIONS, READ_ONLY_OPERATIONS  # noqa: PLC0415

        return operation_id in READ_ONLY_OPERATIONS and operation_id not in NO_UNDO_OPERATIONS

    def _runs_here(self, command: Any) -> bool:
        """F-29-1: whether *command* is carried out on this document at once. Not a read; and one that goes to the
        queue waits for a dialog of the user there (F-17-4)."""
        from ..facade.envelope import ExecutionMode  # noqa: PLC0415
        from ..facade.history import FACADE_LEVEL  # noqa: PLC0415

        if self._is_read(command.command_id):
            return False
        if not self._scheduled() or command.command_id in FACADE_LEVEL:
            return True
        return command.mode is ExecutionMode.EXECUTE and self.facade.scheduler.classify(command) == "instant"

    def _submit_offload(self, command: Any) -> Any:
        """Owner thread: the host's job for *command*, or None to run it in-process.

        A host that cannot offload (a refusal, a launcher that will not start) never fails the
        request: the command simply runs as it always did."""
        try:
            return self.offload_submitter(command)
        except Exception:  # noqa: BLE001
            return None

    def _register_async(self, execution: _Execution, job: Any) -> _AsyncJob:
        ctx = _AsyncJob(execution, job)
        with self._lock:
            self._async[job.job_id] = ctx
            if execution.req.request_id:
                self._async_by_request[execution.req.request_id] = ctx
        self._record_event("OPERATION_OFFLOAD", request_id=execution.req.request_id,
                           data={"op": execution.req.operation_id, "job_id": job.job_id})
        threading.Thread(target=self._watch_async, args=(ctx,), daemon=True,
                         name=f"FoamCAD-session-job-{job.job_id}").start()
        return ctx

    def _watch_async(self, ctx: _AsyncJob) -> None:
        """Wait for the job off the owner thread, then finish the request on it -- exactly once,
        whether or not a caller is still waiting."""
        ctx.job.done.wait()
        try:
            if self._dispatch_fn is not None:
                self._dispatch_fn(lambda: self._finish_async(ctx))
            else:
                self._finish_async(ctx)
        except Exception as exc:  # noqa: BLE001 - a dispatcher that is gone must not strand the caller
            if not ctx.finished.is_set():
                error = CadApiError(ErrorCode.INTERNAL_FAILURE, f"offloaded request could not finish: {exc}")
                self._release_async(ctx, ApiResponse.from_error(
                    ctx.req.operation_id, error, revision=ctx.before_rev, request_id=ctx.req.request_id))

    def _release_async(self, ctx: _AsyncJob, response: ApiResponse) -> None:
        with self._lock:
            ctx.response = response
            self._async.pop(ctx.job.job_id, None)
            if self._async_by_request.get(ctx.req.request_id) is ctx:
                del self._async_by_request[ctx.req.request_id]
            self._async_done[ctx.job.job_id] = ctx
            while len(self._async_done) > MAX_FINISHED_JOBS:
                self._async_done.popitem(last=False)
            self._busy = False
            self._inflight = None
        ctx.finished.set()

    def _finish_async(self, ctx: _AsyncJob) -> None:
        """Owner thread: turn the finished job into the request's response, receipt and event."""
        if ctx.finished.is_set():
            return
        job, req = ctx.job, ctx.req
        elapsed = time.perf_counter() - ctx.submitted
        try:
            outcome = job.outcome.value if job.outcome else ""
            # A scheduler receipt with a result always answers through it, whatever its status (BUG-2906).
            if job.result is not None and (isinstance(job, _ReceiptJob)
                                           or outcome in ("committed", "fell_back", "command_refused")):
                response = self._complete(ctx, job.result, elapsed)
            else:
                response = self._offload_failure(ctx, outcome)
        except CadApiError as err:
            self._record_event("OPERATION_FAIL", request_id=req.request_id, data={"error": err.to_dict()})
            response = ApiResponse.from_error(req.operation_id, err, revision=ctx.before_rev, request_id=req.request_id,
                                              request=req)
        except Exception as exc:  # noqa: BLE001
            err = CadApiError(ErrorCode.INTERNAL_FAILURE, str(exc))
            self._record_event("OPERATION_FAIL", request_id=req.request_id, data={"error": err.to_dict()})
            response = ApiResponse.from_error(req.operation_id, err, revision=ctx.before_rev, request_id=req.request_id,
                                              request=req)
        response.timings["offload_s"] = round(elapsed, 4)
        self._release_async(ctx, response)

    def _offload_failure(self, ctx: _AsyncJob, outcome: str) -> ApiResponse:
        """A job that applied nothing: stale -> STALE_REVISION, cancelled -> CANCELLATION_COMPLETE,
        crashed/failed/timed out -> a retryable INTERNAL_FAILURE (retry with a new request_id: this
        one's failure is its receipt, like any refused command)."""
        job, req = ctx.job, ctx.req
        detail = {"job_id": job.job_id, "outcome": outcome}
        if outcome in ("stale_revision", "stale_input"):
            error = CadApiError(ErrorCode.STALE_REVISION,
                                f"{job.detail or outcome}; the offloaded result was discarded. "
                                "Replan the operation against the current state.", details=detail)
        elif outcome == "cancelled":
            error = CadApiError(ErrorCode.CANCELLATION_COMPLETE,
                                job.detail or "cancelled; nothing was applied", details=detail)
        elif outcome in ("crashed", "failed", "timed_out"):
            error = CadApiError(ErrorCode.INTERNAL_FAILURE, f"offloaded {outcome.replace('_', ' ')}: "
                                f"{job.detail or 'the worker did not produce a result'}", retryable=True, details=detail)
        else:  # document_gone, a refused commit with no result, or anything unforeseen
            error = CadApiError(ErrorCode.INTERNAL_FAILURE, job.detail or f"offloaded job ended {outcome or 'unknown'}",
                                details=detail)
        response = ApiResponse.from_error(req.operation_id, error, revision=ctx.before_rev, request_id=req.request_id,
                                          request=req)
        if outcome == "cancelled":
            response.status = "CANCELLED"
        return self._publish(ctx, response, ok=False)

    def _complete(self, ex: _Execution, result: Any, execute_s: float) -> ApiResponse:
        """The response for a finished facade result: journal record, receipt and event."""
        from ..facade.envelope import ExecutionMode  # noqa: PLC0415

        req, exec_mode, before_rev = ex.req, ex.exec_mode, ex.before_rev
        recorder, record_warning, history_s = ex.recorder, ex.record_warning, ex.history_s
        after_rev = self.revision

        created = [{"identifier": str(e.identifier), "kind": e.kind} for e in result.created]
        modified = [{"identifier": str(e.identifier), "kind": e.kind} for e in result.modified]
        deleted = [{"identifier": str(e.identifier), "kind": e.kind} for e in result.deleted]

        # NEW-12: a dry run that produced its plan succeeded; it is PLANNED, not COMMITTED.
        ok = (result.succeeded or (exec_mode is ExecutionMode.PREVIEW_ONLY and result.status.value == "CANCELLED")
              or (exec_mode is ExecutionMode.DRY_RUN and result.status.value == "PLANNED"))

        response = ApiResponse(
            status=result.status.value,
            operation_id=req.operation_id,
            ok=ok,
            before_revision=before_rev,
            after_revision=after_rev,
            created=created,
            modified=modified,
            deleted=deleted,
            warnings=result.warnings,
            receipt_id=req.request_id,
            message=result.message,
        )
        response.timings = {k: round(v, 4) for k, v in getattr(result, "timings", {}).items()}

        # BUG-023: the artifacts are the result of a read-only op (CAD.MEASURE)
        # and the evidence of a review; the findings are why a revision
        # needs review. Dropping them left "1 blocking finding(s)" unexplained.
        from .job import _receipt_value  # noqa: PLC0415
        response.artifacts = [
            _receipt_value({"kind": a.kind, "path": a.path, "payload": a.payload})
            for a in getattr(result, "artifacts", ())
        ]
        if not ok:
            # BUG-020: a revision in review is not invalid geometry. BUG-055:
            # nor is a name that does not resolve, or a parameter the op refuses.
            # BUG-230: the Facade's own code (INVALID_INPUT for a refused
            # parameter) wins over the message heuristics below.
            message = result.message or ""
            facade_code = getattr(result, "error_code", "")
            code = (ErrorCode.SEMANTIC_REVIEW_PENDING if result.status.value == "REQUIRES_REVIEW"
                    else ErrorCode.CANCELLATION_COMPLETE if result.status.value == "CANCELLED"
            else ErrorCode.MISSING_REFERENCE if "no object named" in message
                    else ErrorCode(facade_code) if facade_code in ErrorCode.__members__
                    else ErrorCode.INVALID_INPUT if "does not accept parameter" in message
                    else ErrorCode.INVALID_GEOMETRY)
            response.errors = [{"code": code.value, "message": result.message, "retryable": False}]
            from .step_errors import error_block  # noqa: PLC0415 - PLAN-022 R4
            try:
                response.error = error_block(
                    step_id=req.request_id or req.operation_id, step_index=None, command_id=req.operation_id,
                    message=message, error_code=code.value if code is not ErrorCode.INVALID_GEOMETRY else facade_code,
                    artifacts=response.artifacts, params=req.params if isinstance(req.params, dict) else {},
                    facade=self.facade)
            except Exception:  # noqa: BLE001 - the plain errors above still say what failed
                response.error = None
            response.errors += [
                {"code": "FINDING", "severity": f.severity.value, "entity": f.entity,
                 "message": f.explanation, "suggested_action": f.suggested_action,
                 "retryable": False}
                for f in getattr(result, "findings", ())
                if getattr(getattr(f, "severity", None), "value", "") == "blocking_error"
            ]

        # Record a committed step (a query leaves the revision unchanged). BUG-4767: one that asks for review landed too.
        landed = ok or result.status.value == "REQUIRES_REVIEW"
        started = time.perf_counter()
        if recorder is not None and landed and after_rev != before_rev and not record_warning:
            try:
                recorder.record(req.operation_id, req.params, created=[c["identifier"] for c in created],
                                before_revision=before_rev, after_revision=after_rev,
                                status=result.status.value, note=req.note, group=req.group)
            except Exception as exc:  # recording never fails a committed command
                record_warning = f"Step not recorded: {exc}"
        response.timings["history_s"] = round(history_s + time.perf_counter() - started, 4)
        response.timings["execute_s"] = round(execute_s, 4)
        if record_warning and landed:
            response.warnings = [*response.warnings, record_warning]
        if landed and after_rev != before_rev:
            self._tell_landed(created, modified)

        return self._publish(ex, response, ok)

    def _publish(self, ex: _Execution, response: ApiResponse, ok: bool) -> ApiResponse:
        req, fingerprint = ex.req, ex.fingerprint
        after_rev = self.revision
        # Cache receipt
        if req.request_id:
            # Publish to this live process only after commit fsync returns.
            # If fsync fails, this instance remains poisoned/in-flight. A
            # restart may recover a complete commit already written to the
            # journal; an absent or torn commit remains unresolved.
            if self._receipt_journal is not None:
                self._receipt_journal.commit(
                    req.request_id, fingerprint, response.to_dict()
                )
            with self._lock:
                self._receipts[req.request_id] = {
                    "fingerprint": fingerprint,
                    "response": response.to_dict(),
                }
                if len(self._receipts) > MAX_RECEIPTS:
                    del self._receipts[next(iter(self._receipts))]

        self._record_event(
            "OPERATION_COMMIT" if ok else "OPERATION_FAIL",
            request_id=req.request_id,
            data={"op": req.operation_id, "ok": ok, "revision": after_rev},
        )
        return response

    def inspect(self) -> dict[str, Any]:
        if self.owner_mode == "live_gui" and self._dispatch_fn is None:
            raise CadApiError(
                ErrorCode.INTERNAL_FAILURE,
                "Live GUI session has no owner-thread dispatcher; refusing document inspection",
                retryable=True,
            )
        if self._dispatch_fn is None:
            return self._on_owner(lambda: inspect_document(self.facade.document, self.facade))
        # BUG-4270: the owner thread only reads the document; the shapes (tight box, adaptive volume, BRepCheck)
        # are measured here, on this session thread, with the window given its turns (as QUERY inventories, BUG-4131).
        deferred: list = []

        def callback() -> dict[str, Any]:
            deferred.clear()  # a dispatcher that runs the callback again starts from no job
            return inspect_document(self.facade.document, self.facade, deferred=deferred)

        answer = self._on_owner(callback)
        for job in deferred:
            finish_inspection(job, pace=lambda: self._dispatch_fn(lambda: None))
        return answer

    def resolve(self, query: dict[str, Any], expected_revision: str | None = None) -> dict[str, Any]:
        if self.owner_mode == "live_gui" and self._dispatch_fn is None:
            raise CadApiError(
                ErrorCode.INTERNAL_FAILURE,
                "Live GUI session has no owner-thread dispatcher; refusing reference resolution",
                retryable=True,
            )
        def callback() -> dict[str, Any]:
            answer = resolve_reference(
                self.facade.document,
                query,
                facade=self.facade,
                expected_revision=expected_revision,
            )
            try:
                recorder = self._session_recorder()
                if recorder is not None:  # a later step naming this face records the query
                    recorder.remember(query, answer)
            except Exception:  # unremembered: that face records as a fixed reference
                pass
            return answer

        return self._on_owner(callback)

    def _settle_pending_work(self) -> int:
        """BUG-3600: wait (up to `query_settle_s`) until the window's own running and queued commands on this
        document have been applied; returns how many are still pending (0 when settled or nothing to wait for)."""
        if self.pending_work is None:
            return 0
        deadline = time.monotonic() + self.query_settle_s
        while True:
            try:
                pending = int(self.pending_work() or 0)
            except Exception:  # noqa: BLE001 - a lane being changed under the read: look again
                pending = 1
            if pending <= 0 or time.monotonic() >= deadline:
                return max(0, pending)
            time.sleep(0.05)

    def query(self, args: dict[str, Any]) -> dict[str, Any]:
        """Answer a read-only QUERY.* read model on this document, on the owner thread."""
        if self.owner_mode == "live_gui" and self._dispatch_fn is None:
            raise CadApiError(
                ErrorCode.INTERNAL_FAILURE,
                "Live GUI session has no owner-thread dispatcher; refusing the query",
                retryable=True,
            )
        pending = self._settle_pending_work()
        # BUG-4083, BUG-4131: on a live owner thread (the GUI), the inventory's measurements run here, on this session
        # thread, after the owner has built the rows; they release the GIL, so the window is not held by them.
        deferred = [] if self._dispatch_fn is not None and args.get("query_id") in DEFERRED_MEASURE_QUERIES             else None

        def callback() -> dict[str, Any]:
            from ..facade import Actor, Source
            from ..query import Query, query_facade
            from ..semantic.ids import SemanticId
            if deferred is not None:
                deferred.clear()  # a dispatcher that runs the callback again starts from no rows
            as_of = SemanticId.parse(args["as_of"]) if args.get("as_of") else None
            providers = self.query_providers() if self.query_providers is not None else None
            query = Query(args["query_id"], Actor.AGENT, Source.API, params=args.get("params", {}), as_of=as_of)
            extra = {} if deferred is None else {"deferred_validity": deferred}
            answer = query_facade(self.facade, providers=providers, **extra).execute(query).to_dict()
            if pending:
                answer["pending_jobs"] = pending  # still running after query_settle_s: this read is the model before
            return answer

        answer = self._on_owner(callback)
        if deferred:
            from ..query.read_models import check_deferred_validity
            check_deferred_validity(answer, deferred, getattr(self.facade, "document", None),
                                    pace=lambda: self._dispatch_fn(lambda: None))  # the window's turns (BUG-4131)
        return answer

    def capture(self, args: dict[str, Any]) -> dict[str, Any]:
        """Save a PNG of the live document's 3D view, on the owner thread.

        A ``setup`` {view tool: arguments} is applied first, as those
        `view_*` calls (it stays applied); with a ``view_set`` in it the
        capture keeps that camera unless it names its own.
        """
        if self.view_capturer is None or self._dispatch_fn is None:
            raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                              "View capture needs a live GUI session; this session has no 3D view")
        if not isinstance(args, dict) or not isinstance(args.get("path"), str) \
                or not os.path.isabs(args["path"]) or not args["path"].lower().endswith(".png"):
            raise CadApiError(ErrorCode.INVALID_INPUT, "capture needs an absolute .png path")
        setup = args.get("setup")
        if setup is None:
            return self._stored_capture(args, self._capture_on_owner(args))
        from .view_tools import ordered_setup, validate_setup

        validate_setup(setup)
        args = {k: v for k, v in args.items() if k != "setup"}
        if "view_set" in setup and not {"view", "direction", "camera"} & set(args):
            args = {**args, "view": "current", "fit": args.get("fit", False)}
        applied = [self.view(tool, tool_args) for tool, tool_args in ordered_setup(setup)]
        return {**self._stored_capture(args, self._capture_on_owner(args)), "setup": applied}

    def _stored_capture(self, args: dict[str, Any], value: dict[str, Any]) -> dict[str, Any]:
        """A capture's `save_camera`: its exact camera stored on the document (BUG-2779: one store with the
        named views and CAD.CAMERA.*), as one CAD.CAMERA.SET command and undo step."""
        value = dict(value)
        camera = value.pop("camera_to_save", None)
        if args.get("save_camera") and camera is not None:
            stored = self._store_command("CAD.CAMERA.SET", {"name": args["save_camera"], **camera})
            value.update(saved_camera=args["save_camera"], cameras=stored.get("names") or value.get("cameras"),
                         revision=stored["revision"])
        return value

    def _store_command(self, operation_id: str, params: dict[str, Any]) -> dict[str, Any]:
        """One camera-store command as the agent (save / delete / rename a named view); a refusal is an error."""
        response = self.execute_command(ApiRequest(operation_id, params, expected_revision=str(self.facade.head),
                                                   session_id=self.session_id))
        if not response.ok:
            raise CadApiError(ErrorCode.INVALID_INPUT, response.message or f"{operation_id} {response.status}")
        payload = next((a.get("payload") or {} for a in getattr(response, "artifacts", None) or ()
                        if isinstance(a, dict) and a.get("kind") in ("camera", "camera_deleted")), {})
        return {"committed": True, "operation": operation_id, "revision": response.after_revision,
                "names": payload.get("names")}

    #: Seconds a capture waits for its worker reads (`view_preparer`); well inside the owner dispatcher's own
    #: limit for a running request.
    VIEW_PREPARE_TIMEOUT = 600.0

    def _capture_on_owner(self, args: dict[str, Any]) -> dict[str, Any]:
        """`view_capturer` on the owner thread, after `view_preparer`'s worker reads have landed (BUG-2657).

        The wait happens here, on the caller's thread, never on the owner thread: the reads land there. A
        capture already on the owner thread cannot wait for them, so it is refused (and the read dropped).
        """
        if self.view_preparer is not None:
            waiter = self._on_owner(lambda: self.view_preparer(args))
            if waiter is not None:
                if threading.get_ident() == getattr(waiter, "owner_thread", None):
                    waiter.cancel()
                    raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                                      "This capture has to read curvatures in a worker first, which a capture "
                                      "run on the GUI thread cannot wait for; send it from an MCP client")
                failure = waiter.wait(self.VIEW_PREPARE_TIMEOUT)
                if failure:
                    waiter.cancel()
                    raise CadApiError(ErrorCode.INTERNAL_FAILURE,
                                      f"The capture's worker read did not finish: {failure}")
        return self._on_owner(lambda: self.view_capturer(args))

    def view(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """Apply one `view_*` tool to the live 3D view (ADR-MCP-001), on the owner thread.

        Display only: the revision must not move. The call is a VIEW session
        event, never a revision or an undo step.
        """
        from .view_tools import SCENE_EFFECTS, validate

        if self.view_controller is None or self._dispatch_fn is None:
            raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                              f"{tool} changes the live 3D view and needs a FoamCAD GUI session; "
                              "this session is headless and has no view")
        validate(tool, args)
        if tool == "view_named" and args["action"] in ("save", "delete", "rename"):
            return self._named_view_command(args)
        if tool in ("scene_set", "scene_light"):
            return self._scene_command(tool, args)
        if tool == "view_style" and set(args) & set(SCENE_EFFECTS):
            return self._scene_effects(args)

        def callback() -> dict[str, Any]:
            before = str(self.facade.head)
            value = self.view_controller(tool, args)
            if str(self.facade.head) != before:  # pragma: no cover - a view tool never commits
                raise CadApiError(ErrorCode.INTERNAL_FAILURE,
                                  f"{tool} moved the revision from {before} to {self.facade.head}")
            return {**value, "tool": tool, "revision": before}

        value = self._on_owner(callback)
        self._record_event("VIEW", data={"tool": tool, "args": args})
        return value

    def extension_tool(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """PLAN-028: one MCP tool a module contributes (`tool_hooks`). Its commands run on the owner thread as the
        agent (each its own revision and undo step, as `execute_command`), its GUI actions through `gui_bridge`;
        the call itself is one TOOL session event."""
        from . import tool_hooks

        value = tool_hooks.run(tool_hooks.LiveContext(self), tool, args)
        self._record_event("TOOL", data={"tool": tool, "args": args})
        return value

    def _scene_effects(self, args: dict[str, Any]) -> dict[str, Any]:
        """PLAN-028 A3: view_style shadows / shadow_catcher / ambient_occlusion are document scene settings, set
        by one CAD.SCENE.SET as the agent (one undo step, the Display › Scene buttons' operation); the display
        part of the call (style, translucent, random_color) then runs as any view_style does."""
        from .view_tools import SCENE_EFFECTS

        effects = {key: args[key] for key in SCENE_EFFECTS if key in args}
        response = self.execute_command(ApiRequest("CAD.SCENE.SET", effects, expected_revision=str(self.facade.head),
                                                   session_id=self.session_id))
        if not response.ok:
            raise CadApiError(ErrorCode.INVALID_INPUT, response.message or f"CAD.SCENE.SET {response.status}")
        rest = {key: value for key, value in args.items() if key not in SCENE_EFFECTS}
        display = rest if {"style", "translucent", "random_color"} & set(rest) else {}
        value = self._on_owner(lambda: self.view_controller("view_style", display))
        self._record_event("VIEW", data={"tool": "view_style", "args": args})
        return {**value, "tool": "view_style", "committed": True, "operation": "CAD.SCENE.SET",
                "revision": response.after_revision, "warnings": list(response.warnings or ())}

    def _named_view_command(self, args: dict[str, Any]) -> dict[str, Any]:
        """BUG-2779 / BUG-2855: view_named save / delete / rename, each one camera-store command (one undo step).

        save reads the live view's exact camera, draw style and shown objects on the owner thread, then stores
        them with CAD.CAMERA.SET, as the GUI's Save View does."""
        name = " ".join(args["name"].split())
        action = args["action"]
        if action == "save":
            read = self._on_owner(lambda: self.view_controller("view_named", {"action": "read"}))
            value = self._store_command("CAD.CAMERA.SET", {"name": name, **read["camera"], "view": read["view"]})
        elif action == "delete":
            value = self._store_command("CAD.CAMERA.DELETE", {"name": name})
        else:
            value = self._store_command("CAD.CAMERA.SET", {"name": " ".join(args["new_name"].split()),
                                                           "rename_from": name})
        self._record_event("VIEW", data={"tool": "view_named", "args": args})
        return {**value, "tool": "view_named", "action": action, "name": name}

    def _scene_command(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """PLAN-028: scene_set / scene_light, each one CAD.SCENE.* command (one undo step), as the Scene buttons.

        add, rig and from_view read the live view first on the owner thread (view direction, camera, the GUI's
        cached scene box), so the lights are placed for what the user sees and nothing walks the scene here."""
        from .view_tools import scene_command

        view = None
        if tool == "scene_light" and (args["action"] in ("add", "rig") or args.get("from_view")):
            read = {"action": "read", **({"light": args["light"]} if "light" in args else {})}
            view = self._on_owner(lambda: self.view_controller(tool, read))
        operation_id, params = scene_command(tool, args, view)
        response = self.execute_command(ApiRequest(operation_id, params, expected_revision=str(self.facade.head),
                                                   session_id=self.session_id))
        if not response.ok:
            raise CadApiError(ErrorCode.INVALID_INPUT, response.message or f"{operation_id} {response.status}")
        payload = next((a.get("payload") or {} for a in getattr(response, "artifacts", None) or ()
                        if isinstance(a, dict) and a.get("kind") == "scene"), {})
        self._record_event("VIEW", data={"tool": tool, "args": args})
        return {"committed": True, "tool": tool, "operation": operation_id, "revision": response.after_revision,
                "warnings": list(getattr(response, "warnings", None) or ()), "scene": payload}

    def input(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """Run one GUI input tool (`input_tools`, PLAN-023A) on the live window, on the owner thread.

        Pointer and key events are delivered from the Qt event loop after this
        request has left the GUI thread (inside it, input is held off); the
        wait for them happens here, on the caller's thread, so an event that
        opens a menu or a dialog does not hold the reply. The tool commits
        nothing itself; what a driven GUI tool commits is the GUI's own step.
        """
        from .input_tools import DEFAULT_WAIT_MS, disabled_error, validate

        if self.input_controller is None or self._dispatch_fn is None:
            raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                              f"{tool} drives a FoamCAD window and needs a GUI session; this session is headless")
        if not self.input_enabled:
            raise disabled_error("this FoamCAD window")
        validate(tool, args)
        value = self._on_owner(lambda: self.input_controller(tool, args))
        if hasattr(value, "wait"):
            if threading.get_ident() == value.owner_thread:
                value.cancel()
                raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                                  f"{tool} cannot wait for its events on the GUI thread; send it from an MCP client")
            value.wait(args.get("wait_ms", DEFAULT_WAIT_MS) / 1000.0)
            # P24-W1B2-001: the Sequence is freed on the owner thread. Freed here, PySide's auto-disconnect of its
            # single-shot timer runs off that thread and races the timer's deleteLater (heap corruption).
            held, value = [value], None
            try:
                value = self._on_owner(lambda: _owner_report(held))
            finally:
                self._on_owner(held.clear)
        self._record_event("INPUT", data={"tool": tool, "args": args})
        return {**value, "tool": tool}

    def propose(self, request: ApiRequest, rationale: str = "") -> dict[str, Any]:
        """Dry-run a human_review_required op as the agent and queue it for a GUI user (P7, D4).

        The existing propose-then-confirm protocol (`job.JobManager`): the
        proposal is a real Facade dry run. Nothing commits here; the op runs
        only when a FoamCAD user confirms it (`confirm_proposal`), against the
        revision the dry run saw.
        """
        from ..facade.envelope import Actor, Source
        from .job import JobManager, JobStep
        from .proposals import new_proposal_id

        if self.owner_mode != "live_gui" or self._dispatch_fn is None:
            raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                              "proposal_submit needs a FoamCAD GUI session: a proposal commits only when a "
                              "FoamCAD user confirms it there, and this session is headless")
        operation_id = request.operation_id
        try:
            capability = self.facade._capabilities.get(operation_id)
        except Exception:  # noqa: BLE001 - RegistryError: not a matrix operation
            raise CadApiError(ErrorCode.MISSING_REFERENCE, f"unknown operation {operation_id!r}") from None
        if not capability.may_propose:
            raise CadApiError(ErrorCode.INVALID_INPUT,
                              f"{operation_id} is {capability.automation_safety.value}; only human_review_required "
                              "operations are proposed (a human decision is never proposed; anything else runs "
                              "with session_execute)")
        proposal_id = new_proposal_id()

        def dry_run() -> Any:
            if self.refuse_beside_dialog is not None:
                self.refuse_beside_dialog()
            head = str(self.facade.head)
            if request.expected_revision and request.expected_revision != head:
                raise CadApiError(ErrorCode.STALE_REVISION,
                                  f"Expected revision {request.expected_revision} does not match current revision "
                                  f"{head}. Document was modified; replan operation against current state.")
            job = JobManager(self.facade, actor=Actor.AGENT, source=Source.API).propose(
                [JobStep(operation_id, dict(request.params))], job_id=proposal_id)
            step = job.steps[0]
            if step.status != "PLANNED":
                raise CadApiError(ErrorCode.INVALID_INPUT,
                                  f"proposal refused: the dry run of {operation_id} failed: {step.message}")
            preview = {"status": step.status, "message": step.message, "warnings": list(step.warnings),
                       **{key: [{"identifier": str(e.identifier), "kind": e.kind} for e in getattr(step, key)]
                          for key in ("created", "modified", "deleted")}}
            return self.proposals.add(operation_id, request.params, head, str(rationale or ""), preview,
                                      proposal_id=proposal_id)

        proposal = self._on_owner(dry_run)
        self._record_event("PROPOSAL", data={"proposal_id": proposal.proposal_id, "op": operation_id,
                                             "status": proposal.status})
        return proposal.to_dict()

    def proposal_status(self, proposal_id: str = "") -> dict[str, Any]:
        # BUG-3007: a model that moved (native edits reconciled first) makes a pending proposal stale now. On the
        # owner thread: the revision read reconciles there, and the proposals dock repaints from the notification.
        with contextlib.suppress(CadApiError):  # a document still restoring: report the queue as it stands
            self._on_owner(lambda: self.proposals.expire(self.revision))
        if proposal_id:
            return self.proposals.get(proposal_id).to_dict()
        return {"proposals": [p.to_dict() for p in self.proposals.list()]}

    def confirm_proposal(self, proposal_id: str, decided_by: str = "gui") -> dict[str, Any]:
        """Run a pending proposal once, as the FoamCAD user (P7). GUI only: no IPC message reaches it.

        Called on the owner thread by the proposals panel; the GUI host
        reconciles native edits first, so a model that moved makes it stale.
        The run carries the user's `Confirmation` (§15.5).
        """
        from ..facade.envelope import Actor, Confirmation, Source
        from .job import JobManager, JobStep

        proposal = self.proposals.begin(proposal_id, str(self.facade.head))
        step = JobStep(proposal.operation_id, dict(proposal.params), confirmation=Confirmation(
            granted_by=decided_by, reason=f"agent proposal {proposal_id} confirmed in the FoamCAD GUI"))
        try:
            job = JobManager(self.facade, actor=Actor.USER, source=Source.GUI).run(
                [step], job_id=proposal_id, expected_revision=proposal.revision)
        except Exception as exc:
            self.proposals.finish(proposal, {"status": "FAILED", "message": str(exc), "new_revision": ""},
                                  committed=False, decided_by=decided_by)
            raise
        outcome = job.steps[0]
        payload = {"status": outcome.status, "message": outcome.message, "new_revision": outcome.revision}
        self.proposals.finish(proposal, payload, committed=bool(outcome.revision), decided_by=decided_by)
        self._record_event("PROPOSAL", data={"proposal_id": proposal_id, "op": proposal.operation_id,
                                             "status": proposal.status, "revision": payload["new_revision"]})
        return payload

    def reject_proposal(self, proposal_id: str, decided_by: str = "gui", reason: str = "") -> dict[str, Any]:
        """Decline a pending proposal (GUI only)."""
        proposal = self.proposals.reject(proposal_id, decided_by=decided_by, reason=reason)
        self._record_event("PROPOSAL", data={"proposal_id": proposal_id, "op": proposal.operation_id,
                                             "status": proposal.status})
        return proposal.to_dict()

    def export_step(self, args: dict[str, Any]) -> dict[str, Any]:
        """Export this document's solids to STEP (geometry_export_step), on the owner thread."""
        if not isinstance(args, dict) or not isinstance(args.get("directory"), str)                 or not os.path.isabs(args["directory"]):
            raise CadApiError(ErrorCode.INVALID_INPUT, "export_step needs an absolute directory")
        from .handoff import export_document_step

        extra = {k: args[j] for k, j in (("names", "objects"), ("filename", "filename")) if args.get(j)}  # BUG-2308
        callback = lambda: export_document_step(self.facade.document, args["directory"], str(self.facade.head), **extra)
        return self._on_owner(callback)

    def render_outline(self, args: dict[str, Any]) -> dict[str, Any]:
        """geometry_render_outline on this document, read-only, on the owner thread."""
        from .render_outline import render_outline

        def callback() -> dict[str, Any]:
            if self.refuse_beside_dialog is not None and isinstance(args, dict) and args.get("values"):
                self.refuse_beside_dialog()  # the values are built on a copy: a command, with a transaction
            return render_outline(self.facade, args)

        return self._on_owner(callback)

    def _session_recorder(self) -> Any:
        if self.recorder is None and self.owner_mode == "live_gui" and self.facade.document is not None:
            from .recording import SessionRecorder

            self.recorder = SessionRecorder(self.workflow.store, self.workflow.checkpoint)
        return self.recorder

    @property
    def workflow(self) -> Any:
        """The WorkflowService bound to this session's own document; never rebound."""
        if self._workflow is None:
            from .workflow import WorkflowService

            self._workflow = WorkflowService(self.facade, follow_document=True)
        return self._workflow

    def workflow_call(self, method: str, args: dict[str, Any]) -> Any:
        """Run one recipe-store call (plan 2.3) on the owner thread."""
        if method not in WORKFLOW_METHODS or not isinstance(args, dict):
            raise CadApiError(ErrorCode.INVALID_INPUT, f"Unknown workflow method {method!r}")
        if self.owner_mode == "live_gui" and self._dispatch_fn is None:
            raise CadApiError(
                ErrorCode.INTERNAL_FAILURE,
                "Live GUI session has no owner-thread dispatcher; refusing workflow call",
                retryable=True,
            )
        callback = lambda: self._workflow_internal(method, args)
        return self._on_owner(callback)

    def _workflow_internal(self, method: str, args: dict[str, Any], call: Callable[[], Any] | None = None) -> Any:
        """*method* of the recipe store, or *call* (one turn of a shown run) with its errors told the same way."""
        from .workflow import WorkflowConflict, WorkflowService

        if method != "state" and call is None and self.refuse_beside_dialog is not None:
            self.refuse_beside_dialog()  # a dry run too: its commands run on a copy, each with a transaction
        service = self.workflow
        if method in BRANCH_METHODS:
            # Branches rebind the service that opens them; use a short-lived one.
            service = WorkflowService(self.facade, service.checkpoint_directory)
        try:
            value = getattr(service, method)(**args) if call is None else call()
            if method == "run" and call is None and not (args.get("preview") or args.get("dry_run")):
                self._tell_landed([{"identifier": name} for name in landed_names(value)], [])
            if method == "checkpoint":
                value = service.located(value)
        except CadApiError:
            raise  # PLAN-022 R4: STALE_REVISION (a ValueError too) keeps its code
        except WorkflowConflict as exc:
            raise CadApiError(ErrorCode.STALE_REVISION, str(exc)) from exc
        except (ValueError, KeyError, TypeError) as exc:
            step = {key: getattr(exc, key) for key in ("step_id", "step_index", "kind", "object")
                    if getattr(exc, key, None) is not None}  # PLAN-022 R4: the recipe step it was about
            raise CadApiError(ErrorCode.INVALID_INPUT, str(exc), details=step or None) from exc
        if service.facade is not self.facade:
            starter = self.branch_session_starter
            value = {**value, "document": service.facade.document.Name,
                     "session_id": starter(service.facade) if starter is not None else None}
        return value

    def status(self) -> dict[str, Any]:
        """Return session status, reading the live document on its owner thread."""
        if self.owner_mode == "live_gui" and self._dispatch_fn is None:
            raise CadApiError(
                ErrorCode.INTERNAL_FAILURE,
                "Live GUI session has no owner-thread dispatcher; refusing session status read",
                retryable=True,
            )

        def read_status() -> dict[str, Any]:
            with self._lock:
                busy = self._busy
                offloaded = sorted(self._async)
            return {
                **({"offload_jobs": offloaded} if offloaded else {}),
                "ok": True,
                "session_id": self.session_id,
                "document_id": self.document_id,
                "revision": self.revision,
                "busy": busy,
                # BUG-086: requests are refused (retryable) while this is true.
                "restoring": document_restoring(getattr(self.facade, "document", None)),
                "input_enabled": bool(self.input_enabled and self.input_controller is not None),
            }

        from ..facade.dispatch import document_restoring
        return self._dispatch_fn(read_status) if self._dispatch_fn is not None else read_status()


class SessionServer:
    """Windows Named Pipe IPC server for a live FoamCAD document session (§3)."""

    #: What a kind of server adds to its discovery record.
    record_extra: dict[str, Any] = {}

    def __init__(
        self,
        service: SessionService,
        auth_token: str | None = None,
        *,
        max_clients: int = 16,
        idle_timeout: float = 30.0,
    ) -> None:
        if max_clients < 1:
            raise ValueError("max_clients must be positive")
        if idle_timeout <= 0:
            raise ValueError("idle_timeout must be positive")
        self.service = service
        self.pipe_name = rf"\\.\pipe\foamcad-session-{service.session_id}"
        self.discovery_file = _get_discovery_dir() / f"{service.session_id}.json"
        self.auth_token = auth_token or secrets.token_urlsafe(32)
        self.max_clients = max_clients
        self.idle_timeout = idle_timeout
        self._client_slots = threading.BoundedSemaphore(max_clients)
        self._running = False
        self._listener: Any = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        from multiprocessing.connection import Listener

        self._running = True
        self._listener = Listener(self.pipe_name, family="AF_PIPE")

        self.publish()

        self._thread = threading.Thread(target=self._serve, daemon=True, name="FoamCAD-SessionIPC")
        self._thread.start()

    def publish(self, attempts: int = 5) -> None:
        """Write the record that clients find this server by."""
        meta = {
            "session_id": self.service.session_id,
            "document_id": self.service.document_id,
            "pipe_name": self.pipe_name,
            "owner_mode": self.service.owner_mode,
            "revision": self.service.revision,
            "auth_token": self.auth_token,
            "started_at": time.time(),
            "pid": os.getpid(),  # BUG-072: which FoamCAD window owns the session
            **self.record_extra,
        }
        write_discovery(self.discovery_file, meta, attempts)

    def _serve(self) -> None:
        while self._running:
            try:
                conn = self._listener.accept()
            except Exception:
                break
            if not self._running:
                try:
                    conn.close()
                except Exception:
                    pass
                break
            if not self._client_slots.acquire(blocking=False):
                try:
                    conn.close()
                except Exception:
                    pass
                continue
            client_thread = threading.Thread(target=self._client_entry, args=(conn,), daemon=True)
            client_thread.start()

    def _client_entry(self, conn: Any) -> None:
        try:
            self._handle_client(conn)
        finally:
            self._client_slots.release()

    def _handle_client(self, conn: Any) -> None:
        def send_error(msg, error):
            if msg.get('type', 'execute') == 'execute':
                request = msg.get('request', {})
                request = request if isinstance(request, dict) else {}
                _reply(conn, ApiResponse.from_error(
                    str(request.get('operation_id', '')), error,
                    request_id=str(request.get('request_id', ''))).to_dict())
            else:
                detail = error.to_dict() if isinstance(error, CadApiError) else {
                    'code': ErrorCode.INTERNAL_FAILURE.value, 'message': str(error)}
                _reply(conn, {'ok': False, 'error': detail})
        try:
            def receive_frame() -> dict[str, Any]:
                # multiprocessing Connection.poll is available for real pipe
                # connections. Small test doubles may omit it and retain the
                # direct blocking behavior.
                poll = getattr(conn, "poll", None)
                if callable(poll) and not poll(self.idle_timeout):
                    raise IdleTimeout("Client idle timeout")
                return _recv_json(conn)

            try:
                auth = receive_frame()
            except (EOFError, ConnectionError, FrameError):
                return
            token = auth.get("token") if auth.get("type") == "auth" else None
            if not isinstance(token, str) or not hmac.compare_digest(token, self.auth_token):
                _reply(conn, {"ok": False, "error": {
                    "code": ErrorCode.INVALID_INPUT.value,
                    "message": "Session authentication failed",
                    "retryable": False,
                }})
                return
            _reply(conn, {"ok": True, "authenticated": True})
            while self._running:
                try:
                    msg = receive_frame()
                except (EOFError, ConnectionError):
                    break
                except FrameError as exc:
                    try:
                        reply = {"ok": False, "error": {
                            "code": ErrorCode.INVALID_INPUT.value, "message": str(exc),
                            "retryable": False}}
                        if isinstance(exc, IdleTimeout):
                            # ISSUE-28: a client that sent just as this was
                            # written reads it as the reply to that message;
                            # the flag says nothing was read, so it resends.
                            reply["idle_closed"] = True
                        _reply(conn, reply)
                    except Exception:
                        pass
                    break
                if not isinstance(msg, dict):
                    continue
                cmd_type = msg.get("type", "execute")
                # A service that answers whole messages (the app endpoint) takes every frame.
                handle_message = getattr(self.service, "handle_message", None)
                try:
                    if handle_message is not None:
                        _reply(conn, handle_message(msg))
                    elif cmd_type == "execute":
                        req = ApiRequest.from_dict(msg.get("request", {}))
                        if msg.get("wait") is False:  # milestone C: answer PENDING with the job id
                            resp = self.service.execute_shown(req, wait=False)
                        else:
                            resp = self.service.execute_shown(req)
                        _reply(conn, resp.to_dict())
                    elif cmd_type == "job_status":
                        value = self.service.job_status(str(msg.get("job_id", "")), str(msg.get("request_id", "")))
                        _reply(conn, {"ok": True, "result": value})
                    elif cmd_type == "job_cancel":
                        value = self.service.cancel_job(str(msg.get("job_id", "")), str(msg.get("request_id", "")))
                        _reply(conn, {"ok": True, "result": value})
                    elif cmd_type == "cancel":
                        _reply(conn, {"ok": True, "result": self.service.cancel(str(msg.get("request_id", "")))})
                    elif cmd_type == "inspect":
                        data = self.service.inspect()
                        _reply(conn, {"ok": True, "result": data})
                    elif cmd_type == "resolve":
                        query = msg.get("query", {})
                        expected_rev = msg.get("expected_revision")
                        ref = self.service.resolve(query, expected_rev)
                        _reply(conn, {"ok": True, "result": ref})
                    elif cmd_type == "capture":
                        _reply(conn, {"ok": True, "result": self.service.capture(msg.get("args", {}))})
                    elif cmd_type == "view":
                        value = self.service.view(str(msg.get("tool", "")), msg.get("args", {}))
                        _reply(conn, {"ok": True, "result": value})
                    elif cmd_type == "input":
                        value = self.service.input(str(msg.get("tool", "")), msg.get("args", {}))
                        _reply(conn, {"ok": True, "result": value})
                    elif cmd_type == "tool":
                        value = self.service.extension_tool(str(msg.get("tool", "")), msg.get("args", {}))
                        _reply(conn, {"ok": True, "result": value})
                    elif cmd_type == "propose":
                        req = ApiRequest.from_dict(msg.get("request", {}))
                        value = self.service.propose(req, str(msg.get("rationale", "")))
                        _reply(conn, {"ok": True, "result": value})
                    elif cmd_type == "proposals":
                        value = self.service.proposal_status(str(msg.get("proposal_id", "")))
                        _reply(conn, {"ok": True, "result": value})
                    elif cmd_type == "query":
                        _reply(conn, {"ok": True, "result": self.service.query(msg.get("args", {}))})
                    elif cmd_type == "export_step":
                        _reply(conn, {"ok": True, "result": self.service.export_step(msg.get("args", {}))})
                    elif cmd_type == "render_outline":
                        _reply(conn, {"ok": True, "result": self.service.render_outline(msg.get("args", {}))})
                    elif cmd_type == "workflow":
                        value = self.service.workflow_shown(msg.get("method"), msg.get("args", {}))
                        _reply(conn, {"ok": True, "result": value})
                    elif cmd_type == "events":
                        since = msg.get("since_seq", 0)
                        _reply(conn, {"ok": True, **self.service.events_since(since)})
                    elif cmd_type == "status":
                        _reply(conn, self.service.status())
                    else:
                        _reply(conn, {"ok": False, "error": {
                            "code": ErrorCode.INVALID_INPUT.value,
                            "message": f"Unknown command type {cmd_type!r}",
                            "retryable": False}})
                except CadApiError as err:
                    send_error(msg, err)
                except Exception as exc:
                    send_error(msg, exc)
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def stop(self) -> None:
        self._running = False
        # BUG-1590: closing a named-pipe Listener does not wake a thread blocked in accept(); that thread
        # kept this server, its service, the Facade and the revision graph alive after the document closed.
        # A throw-away connection wakes it, it sees _running is False and ends.
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            try:
                from multiprocessing.connection import Client
                Client(self.pipe_name, family="AF_PIPE").close()
            except Exception:
                pass
        if self._listener:
            try:
                self._listener.close()
            except Exception:
                pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        if self.discovery_file.is_file():
            try:
                self.discovery_file.unlink()
            except Exception:
                pass


class SessionClient:
    """Client for communicating with a live FoamCAD Session via Named Pipe."""

    #: BUG-3063: seconds the client waits for a reply before it gives up, closes the connection and raises.
    #: Each bound is longer than the server's own: the GUI owner dispatcher (Gui/agent_session
    #: _QtOwnerDispatcher: START_TIMEOUT to start a request, RUN_TIMEOUT to finish it), an offloaded job's
    #: wall limit (OffloadService.wall_seconds) and a capture's worker read
    #: (SessionService.VIEW_PREPARE_TIMEOUT), plus a margin. So a FoamCAD that can still answer always
    #: answers first; one whose Python cannot run (or that died without closing the pipe) no longer hangs
    #: the MCP server forever.
    OWNER_START_S = 300.0
    OWNER_RUN_S = 3600.0
    JOB_WALL_S = 3600.0
    MARGIN_S = 30.0

    def __init__(self, session_id: str, auth_token: str | None = None) -> None:
        self.session_id = session_id
        self.pipe_name = rf"\\.\pipe\foamcad-session-{session_id}"
        self._connect(auth_token)

    def _connect(self, auth_token: str | None) -> None:
        from multiprocessing.connection import Client

        self._conn = Client(self.pipe_name, family="AF_PIPE")
        if auth_token is None:
            discovery = _get_discovery_dir() / f"{self.session_id}.json"
            try:
                auth_token = json.loads(discovery.read_text(encoding="utf-8"))["auth_token"]
            except (OSError, KeyError, json.JSONDecodeError) as exc:
                self._conn.close()
                raise RuntimeError("Session discovery has no authentication token") from exc
        self.auth_token = str(auth_token)
        _send_json(self._conn, {"type": "auth", "token": self.auth_token})
        # The server's IPC thread answers this itself, without the owner thread.
        reply = self._await_reply({"type": "auth"}, self.OWNER_START_S + self.MARGIN_S)
        if not reply.get("ok"):
            self.close()
            raise CadApiError(
                reply.get("error", {}).get("code", ErrorCode.INVALID_INPUT.value)
                if isinstance(reply.get("error"), dict) else ErrorCode.INVALID_INPUT,
                reply.get("error", {}).get("message", "Session authentication failed")
                if isinstance(reply.get("error"), dict) else str(reply.get("error")),
            )

    def _request(self, message: dict[str, Any]) -> dict[str, Any]:
        try:
            _send_json(self._conn, message)
        except OSError:
            # The server closes a connection idle past its idle_timeout. The
            # send failed, so nothing reached it: reconnect once and resend.
            self.close()
            self._connect(self.auth_token)
            _send_json(self._conn, message)
        bound = self.reply_bound(message)
        reply = self._await_reply(message, bound)
        if reply.get("idle_closed"):
            # ISSUE-28: the send raced the server's idle close; the server
            # never reads after its idle reply, so the message was not run.
            self.close()
            self._connect(self.auth_token)
            _send_json(self._conn, message)
            reply = self._await_reply(message, bound)
        return reply

    def reply_bound(self, message: dict[str, Any]) -> float:
        """Seconds to wait for the reply to *message* (BUG-3063; see the class bounds)."""
        kind = message.get("type", "execute")
        run, margin = self.OWNER_RUN_S, self.MARGIN_S
        if kind == "input":
            # Two owner-thread calls around the wait for the events (SessionService.input), per lane 0-C.
            from .input_tools import DEFAULT_WAIT_MS

            wait_ms = (message.get("args") or {}).get("wait_ms", DEFAULT_WAIT_MS)
            wait_ms = wait_ms if isinstance(wait_ms, (int, float)) and wait_ms >= 0 else DEFAULT_WAIT_MS
            return wait_ms / 1000.0 + 2 * self.OWNER_START_S + margin
        if kind == "execute" and message.get("wait") is not False:
            # Submitted on the owner thread, the offloaded job runs to its wall limit, then it is
            # finished on the owner thread (SessionService.execute_command / _watch_async).
            return 2 * run + self.JOB_WALL_S + margin
        if kind == "tool":
            # A contributed tool (SessionService.extension_tool): its owner-thread calls, plus what it may wait on
            # the GUI for (a range preview with wait).
            from . import tool_hooks

            extra = tool_hooks.reply_seconds(str(message.get("tool", "")), message.get("args") or {})
            return 2 * run + extra + margin
        if kind == "capture":
            setup = (message.get("args") or {}).get("setup")
            views = len(setup) if isinstance(setup, dict) else 0
            return (2 + views) * run + SessionService.VIEW_PREPARE_TIMEOUT + margin
        return run + margin

    def _await_reply(self, message: dict[str, Any], bound: float) -> dict[str, Any]:
        """The reply to *message*, or CadApiError once *bound* seconds pass without one (BUG-3063).

        On expiry the connection is closed (a late reply must never be read as the answer to the next
        request); the next request reconnects."""
        poll = getattr(self._conn, "poll", None)
        if callable(poll):
            try:
                ready = poll(bound)
            except OSError:
                ready = True  # a broken pipe: the read below reports it as before
            if not ready:
                self.close()
                raise self._no_answer(message, bound)
        return _recv_json(self._conn, MAX_REPLY_BYTES)

    @staticmethod
    def _no_answer(message: dict[str, Any], bound: float) -> CadApiError:
        kind = str(message.get("type", "execute"))
        what = {"input": f"the {message.get('tool') or 'input'} tool", "execute": "session_execute",
                "tool": f"the {message.get('tool') or 'contributed'} tool",
                "auth": "the session sign-in"}.get(kind, f"the {kind} request")
        after = {"input": "; the input may still be delivered, so read ui_state before sending it again",
                 "execute": "; it may still commit, so read session_status before retrying",
                 "tool": "; it may still commit, so read session_status before retrying"}.get(kind, "")
        return CadApiError(
            ErrorCode.INTERNAL_FAILURE,
            f"FoamCAD did not answer {what} within {bound:.0f} s (its Python may be blocked, or the process "
            f"ended without closing the session pipe){after}. The connection was closed; the next call "
            "reconnects.",
            retryable=False, details={"reason": "no_answer", "request": kind, "timeout_s": round(bound, 1)})

    def execute(self, request: ApiRequest, wait: bool = True) -> ApiResponse:
        """Run one request. ``wait=False`` returns at once for an offloaded operation: a PENDING
        response whose artifact ``offload_job`` names the job (see ``job_status``, ``cancel_job``)."""
        message = {"type": "execute", "request": request.to_dict()}
        if not wait:
            message["wait"] = False
        reply = self._request(message)
        if "status" not in reply:
            error = reply.get("error", {})
            if isinstance(error, dict):
                raise CadApiError(error.get("code", ErrorCode.INTERNAL_FAILURE.value), error.get("message", ""))
            raise RuntimeError(str(error))
        return ApiResponse(**reply)

    def job_status(self, job_id: str = "", request_id: str = "") -> dict[str, Any]:
        """State, outcome and timings of an offloaded request (see SessionService.job_status)."""
        return self._result({"type": "job_status", "job_id": job_id, "request_id": request_id})

    def cancel_job(self, job_id: str = "", request_id: str = "") -> dict[str, Any]:
        """Terminate an offloaded request's worker (see SessionService.cancel_job)."""
        return self._result({"type": "job_cancel", "job_id": job_id, "request_id": request_id})

    def cancel(self, request_id: str) -> dict[str, Any]:
        """Ask the session's running request to stop (SessionService.cancel)."""
        return self._result({"type": "cancel", "request_id": request_id})

    def inspect(self) -> dict[str, Any]:
        return self._result({"type": "inspect"})

    def resolve(self, query: dict[str, Any], expected_revision: str = "") -> dict[str, Any]:
        reply = self._request({"type": "resolve", "query": query, "expected_revision": expected_revision})
        if not reply.get("ok"):
            err = reply.get("error", {})
            if isinstance(err, dict) and "code" in err:
                raise CadApiError(err["code"], err.get("message", ""), candidates=err.get("details", {}).get("candidates"))
            raise RuntimeError(err)
        return reply["result"]

    def workflow(self, method: str, args: dict[str, Any] | None = None) -> Any:
        """Run a WorkflowService method on the live document (see WORKFLOW_METHODS)."""
        reply = self._request({"type": "workflow", "method": method, "args": args or {}})
        if not reply.get("ok"):
            err = reply.get("error", {})
            if isinstance(err, dict) and "code" in err:
                # PLAN-022 R4: details keep the recipe step a refusal names
                raise CadApiError(err["code"], err.get("message", ""), details=err.get("details") or None)
            raise RuntimeError(err)
        return reply["result"]

    def capture(self, args: dict[str, Any]) -> dict[str, Any]:
        """Save a PNG of the live document's 3D view (see SessionService.capture)."""
        reply = self._request({"type": "capture", "args": args})
        if not reply.get("ok"):
            err = reply.get("error", {})
            if isinstance(err, dict) and "code" in err:
                raise CadApiError(err["code"], err.get("message", ""))
            raise RuntimeError(err)
        return reply["result"]

    def view(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """Apply a `view_*` tool to the live 3D view (see SessionService.view)."""
        reply = self._request({"type": "view", "tool": tool, "args": args})
        if not reply.get("ok"):
            err = reply.get("error", {})
            if isinstance(err, dict) and "code" in err:
                raise CadApiError(err["code"], err.get("message", ""))
            raise RuntimeError(err)
        return reply["result"]

    def extension_tool(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """Run a contributed MCP tool in the live session (see SessionService.extension_tool)."""
        reply = self._request({"type": "tool", "tool": tool, "args": args})
        if not reply.get("ok"):
            err = reply.get("error", {})
            if isinstance(err, dict) and "code" in err:
                raise CadApiError(err["code"], err.get("message", ""), retryable=err.get("retryable"),
                                  details=err.get("details") or None)
            raise RuntimeError(err)
        return reply["result"]

    def input(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """Run a GUI input tool on the live window (see SessionService.input)."""
        reply = self._request({"type": "input", "tool": tool, "args": args})
        if not reply.get("ok"):
            err = reply.get("error", {})
            if isinstance(err, dict) and "code" in err:
                raise CadApiError(err["code"], err.get("message", ""), retryable=err.get("retryable"),
                                  details=err.get("details") or None)
            raise RuntimeError(err)
        return reply["result"]

    def propose(self, request: ApiRequest, rationale: str = "") -> dict[str, Any]:
        """Propose a human_review_required op for GUI confirmation (see SessionService.propose)."""
        return self._result({"type": "propose", "request": request.to_dict(), "rationale": rationale})

    def proposals(self, proposal_id: str = "") -> dict[str, Any]:
        """One proposal, or all of this session's (see SessionService.proposal_status)."""
        return self._result({"type": "proposals", "proposal_id": proposal_id})

    def _result(self, message: dict[str, Any]) -> Any:
        reply = self._request(message)
        if not reply.get("ok"):
            err = reply.get("error", {})
            if isinstance(err, dict) and "code" in err:  # BUG-4801: the refusal keeps its code, retryable and details
                raise CadApiError(err["code"], err.get("message", ""), retryable=err.get("retryable"),
                                  details=err.get("details") or None)
            raise RuntimeError(err)
        return reply["result"]

    def export_step(self, args: dict[str, Any]) -> dict[str, Any]:
        """Export the live document's solids to STEP (see SessionService.export_step)."""
        reply = self._request({"type": "export_step", "args": args})
        if not reply.get("ok"):
            err = reply.get("error", {})
            if isinstance(err, dict) and "code" in err:
                raise CadApiError(err["code"], err.get("message", ""))
            raise RuntimeError(err)
        return reply["result"]

    def render_outline(self, args: dict[str, Any]) -> dict[str, Any]:
        """geometry_render_outline on the live document (see SessionService.render_outline)."""
        return self._result({"type": "render_outline", "args": args})

    def query(self, args: dict[str, Any]) -> dict[str, Any]:
        """Answer a QUERY.* read model on the live document (see SessionService.query)."""
        reply = self._request({"type": "query", "args": args})
        if not reply.get("ok"):
            err = reply.get("error", {})
            if isinstance(err, dict) and "code" in err:
                raise CadApiError(err["code"], err.get("message", ""))
            raise RuntimeError(err)
        return reply["result"]

    def events(self, since_seq: int = 0) -> list[dict[str, Any]]:
        reply = self._request({"type": "events", "since_seq": since_seq})
        return reply.get("events", [])

    def status(self) -> dict[str, Any]:
        return self._request({"type": "status"})

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass


_PIPE_NAMESPACE = "\\\\.\\pipe\\"


def pipe_alive(pipe: str) -> bool:
    """Whether a named pipe exists, without connecting to it.

    os.path.exists opens a Windows pipe: every probe takes the server's
    listening instance, so a quick second probe finds none and a live session
    reads as stale and loses its discovery record (BUG-010). Listing the pipe
    namespace does not connect.

    BUG-3995: that listing can miss a live pipe while other pipes are created
    and closed (a full test run lost a live app endpoint's record), so a miss
    is confirmed with WaitNamedPipe, which does not connect either: only "no
    such pipe" (ERROR_FILE_NOT_FOUND) reads as gone; busy or timed out is alive.
    """
    if os.name == "nt" and pipe[:len(_PIPE_NAMESPACE)].lower() == _PIPE_NAMESPACE:
        try:
            if pipe[len(_PIPE_NAMESPACE):].lower() in {name.lower() for name in os.listdir("//./pipe/")}:
                return True
        except OSError:
            pass
        import _winapi
        try:
            _winapi.WaitNamedPipe(pipe, 1)
        except OSError as exc:
            return exc.winerror != 2
        return True
    return bool(pipe) and os.path.exists(pipe)


def list_active_sessions() -> list[dict[str, Any]]:
    """Scan and return all discoverable active FoamCAD sessions."""
    directory = _get_discovery_dir()
    active: list[dict[str, Any]] = []
    for file in directory.glob("*.json"):
        try:
            meta = json.loads(file.read_text(encoding="utf-8"))
            # Test if pipe is alive
            pipe = meta.get("pipe_name", "")
            if pipe_alive(pipe):
                active.append(meta)
            else:
                file.unlink(missing_ok=True)
        except Exception:
            pass
    return active
