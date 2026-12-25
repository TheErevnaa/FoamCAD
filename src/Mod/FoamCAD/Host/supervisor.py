# SPDX-License-Identifier: LGPL-2.1-or-later
"""Out-of-process worker supervisor with containment and immutable outputs.

This is host code by design: the FoamCAD App layer forbids subprocess access
(§21.1, enforced by ``Test/test_security.py``). The supervisor accepts argv
arrays only -- never a shell command -- stages declared inputs into a private
per-job workspace inside an approved root, hands the process to an OS-level
container (:mod:`Host.limits`) before it executes its first instruction,
enforces a wall clock from outside that container, captures bounded logs, and
inventories outputs only after a successful exit.

Crash containment is the property worth naming explicitly, because it is the
one §15.7 buys with process isolation and cannot be had any other way: a
worker that segfaults inside OCCT, calls ``TerminateProcess`` on itself, or
exhausts its address space produces a *return code* here. There is no path
from a worker fault to a supervisor fault -- every interaction with the child
is through pipes and exit status, and every failure mode below turns into a
:class:`WorkerResult` rather than an exception.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping

from .limits import NullGuard, ResourceGuard, ResourceUsage, create_guard
from .paths import (
    ApprovedRoots,
    PathPolicyError,
    _is_reparse_point,
    validate_relative,
)
from .protocol import (
    OutputArtifact,
    ProtocolError,
    WorkerEvent,
    WorkerRequest,
    WorkerResult,
    WorkerState,
    _CODE_INJECTING_PREFIXES,
)
from .resource_scheduler import AdmissionError, QueueCancelled, ResourceScheduler


class SupervisorError(RuntimeError):
    """A request cannot be admitted or contained."""


def _digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


@dataclass
class Cancellation:
    _event: threading.Event

    def __init__(self):
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def requested(self) -> bool:
        return self._event.is_set()

    def wait(self, seconds: float) -> None:
        """BUG-2483: sleep up to `seconds`, ending at once when `cancel` is called (the supervisor's idle step)."""
        self._event.wait(seconds)


class DurableCancellation(Cancellation):
    """A cancellation whose source of truth is a file, not this process.

    §15.7 wants "safe cancellation", and a cancellation held only in the
    manager's memory is lost by the crash it most needs to survive. The
    predicate is re-read every poll so a request written by *any* process --
    a CLI, a second manager, a restarted supervisor -- is honoured.
    """

    def __init__(self, predicate: Callable[[], bool]):
        super().__init__()
        self._predicate = predicate

    @property
    def requested(self) -> bool:
        if super().requested:
            return True
        try:
            return bool(self._predicate())
        except Exception:  # noqa: BLE001 - an unreadable flag must not wedge a job
            return False


class _BoundedCapture:
    def __init__(self, limit: int):
        self.limit = limit
        self.data = bytearray()
        self.digest = hashlib.sha256()
        self.truncated = False
        self.total = 0
        self._lock = threading.Lock()

    def consume(self, stream) -> None:
        while True:
            try:
                block = stream.read(65536)
            except (OSError, ValueError):
                break
            if not block:
                break
            with self._lock:
                self.digest.update(block)
                self.total += len(block)
                remaining = self.limit - len(self.data)
                if remaining > 0:
                    self.data.extend(block[:remaining])
                if len(block) > remaining:
                    self.truncated = True

    @property
    def text(self) -> str:
        return bytes(self.data).decode("utf-8", errors="replace")


#: The file a worker writes to say how far along it is. It lives in the
#: worker's own workspace because that is the one directory both sides already
#: agree on, and it is a *file* rather than a pipe because stdout is captured
#: as an opaque bounded log: interleaving a control channel into it would mean
#: parsing worker output, and a worker that printed something resembling a
#: progress record could then lie about its own state.
PROGRESS_FILE = "progress.json"

#: Progress messages are worker-authored text that ends up in a durable store
#: and an operator console. Bounded here, at the boundary, rather than trusted.
MAXIMUM_PROGRESS_MESSAGE = 512


def read_progress(workspace: Path) -> tuple[float, str] | None:
    """Read a worker's progress report, or ``None`` if there is nothing valid.

    Everything about this function is fail-quiet by design. The file is written
    by the contained process, so it is untrusted input on every axis: it may be
    absent, half-written, malformed, enormous, a symlink to something else, or
    a fraction outside ``0..1``. None of those is a job failure -- a worker
    that miscounts its own progress has still done its work -- so every one of
    them returns ``None`` and the last good value stands.
    """
    path = workspace / PROGRESS_FILE
    try:
        if _is_reparse_point(path) or not path.is_file():
            return None
        if path.stat().st_size > 64 * 1024:
            return None
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    if not isinstance(body, dict):
        return None
    try:
        fraction = float(body.get("fraction", 0.0))
    except (TypeError, ValueError):
        return None
    if not 0.0 <= fraction <= 1.0 or fraction != fraction:  # NaN fails both
        return None
    message = str(body.get("message", ""))[:MAXIMUM_PROGRESS_MESSAGE]
    return fraction, message


#: BUG-2525: an idle worker (no progress, CPU under ``QUIET_CPU_S`` a poll, memory and process count unchanged) for
#: ``IDLE_AFTER_POLLS`` polls in a row is polled every ``idle_poll_seconds`` instead (when the owner sets it). Its
#: memory cap is the job object's own; a kill still wakes the loop at once; a crash is seen within the idle step.
IDLE_AFTER_POLLS = 8
QUIET_CPU_S = 0.02


def next_poll_seconds(base: float, idle: float | None, quiet_polls: int) -> float:
    """How long the supervisor waits before its next look at the worker."""
    if idle is None or quiet_polls < IDLE_AFTER_POLLS:
        return base
    return max(base, idle)


class WorkerSupervisor:
    def __init__(
        self,
        workspace_root: Path,
        *,
        allowed_executables: Iterable[Path],
        base_environment: Mapping[str, str] | None = None,
        poll_seconds: float = 0.05,
        approved: ApprovedRoots | None = None,
        enforce_os_limits: bool = True,
        require_os_limits: bool = False,
        resource_scheduler: ResourceScheduler | None = None,
        admission_priority: int = 10,
        low_priority: bool = False,
        idle_poll_seconds: float | None = None,
    ):
        self.low_priority = low_priority
        self.idle_poll_seconds = idle_poll_seconds
        self.workspace_root = workspace_root.resolve()
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self.allowed_executables = {path.resolve() for path in allowed_executables}
        if not self.allowed_executables:
            raise SupervisorError("at least one executable must be approved")
        self.base_environment = dict(base_environment or {})
        self.poll_seconds = poll_seconds
        # §21.1: workers are restricted to the project and approved temporary
        # directories. Absent an explicit policy the workspace root is the
        # only approved root, which is the strictest reading.
        self.approved = approved or ApprovedRoots((self.workspace_root,))
        self.enforce_os_limits = enforce_os_limits
        self.require_os_limits = require_os_limits
        self.resource_scheduler = resource_scheduler or ResourceScheduler()
        self.admission_priority = admission_priority
        self.last_usage = ResourceUsage()
        self.last_guard: ResourceGuard | None = None
        self.last_admission: dict = {}

    # -- admission ------------------------------------------------------

    def _workspace(self, request: WorkerRequest) -> Path:
        relative = validate_relative(request.workspace, field_name="workspace")
        target = self.approved.resolve_within(
            self.workspace_root, relative, field_name="workspace"
        )
        if target.exists():
            if _is_reparse_point(target):
                raise SupervisorError("workspace is a symlink or junction")
            if not target.is_dir():
                raise SupervisorError("workspace exists and is not a directory")
            if any(target.iterdir()):
                raise SupervisorError("workspace must be absent or empty")
        target.mkdir(parents=True, exist_ok=True)
        return target

    def _stage_input(self, item, source_root: Path, workspace: Path) -> None:
        relative = validate_relative(item.path, field_name="input path")
        source = self.approved.resolve_within(
            source_root, relative, field_name="input path", must_exist=True,
        ) if self.approved.contains(source_root) else (source_root / relative)
        if _is_reparse_point(source):
            raise SupervisorError(f"input is a symlink or junction: {item.path}")
        if not _inside(source, source_root) or not source.is_file():
            raise SupervisorError(f"input is absent or outside source root: {item.path}")
        if source.stat().st_size != item.size or _digest(source) != item.sha256:
            raise SupervisorError(f"input bytes do not match request: {item.path}")
        destination = workspace / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        if _digest(destination) != item.sha256:
            raise SupervisorError(f"copied input verification failed: {item.path}")
        # The digest recorded in the job's provenance is a statement about the
        # bytes the worker read. A worker that rewrites its own input in place
        # makes that statement false without anything noticing, because the
        # input is never re-hashed after the run. Dropping write permission is
        # the cheap structural fix; the manager's cleanup restores it before
        # removing the workspace.
        try:
            destination.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        except OSError:  # pragma: no cover - exotic filesystems
            pass

    def _admit(self, request: WorkerRequest, source_root: Path) -> tuple[Path, Path]:
        executable = Path(request.command[0]).resolve()
        if executable not in self.allowed_executables:
            raise SupervisorError(f"executable is not approved: {executable}")
        for argument in request.command[1:]:
            if "\x00" in argument:
                raise SupervisorError("command argument contains NUL")
        workspace = self._workspace(request)
        source_root = source_root.resolve()
        for item in request.inputs:
            self._stage_input(item, source_root, workspace)
        for relative in request.expected_outputs:
            # Prove now, not after the run, that every declared output is a
            # name the worker is allowed to write.
            self.approved.resolve_within(
                workspace, relative, field_name="expected output"
            )
        return executable, workspace

    def _environment(self, request: WorkerRequest, workspace: Path) -> dict[str, str]:
        allowed = {
            "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL",
            "PYTHONHOME", "PYTHONPATH", "COMSPEC", "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE",
            # BUG-2996: where DRAWING.EXPORT.DWG looks for a converter (dxf_import.find_dwg_converter); folder names
            # only, nothing that loads code
            "PROGRAMFILES", "PROGRAMFILES(X86)", "FOAMCAD_DWG_CONVERTER",
            "FOAMCAD_OCCT_THREADS",  # BUG-4774: the documented override of the kernel's thread count (a number)
            # BUG-4766: a custom profile (folder names): the worker starts with the session's preferences, not with
            # those of the default profile
            "FOAMCAD_USER_HOME", "FOAMCAD_USER_DATA",
        }
        environment = {
            key: value for key, value in self.base_environment.items()
            if key.upper() in allowed
        }
        # BUG-3762: every worker shares the host's legacy-body repair cache (a folder name; nothing that loads code).
        # The worker has no LOCALAPPDATA and a private TEMP, so each kept its own: a repair warmed on one worker
        # never reached the commit on another, and none outlived its worker.
        from foamcad.cad.tolerance_health import CACHE_ENV, cache_dir  # noqa: PLC0415

        environment[CACHE_ENV] = cache_dir(self.base_environment)
        # BUG-4717: and the host's user material folder (a folder of JSON data files; nothing that loads code).
        # Without APPDATA and FOAMCAD_USER_HOME a worker's own user data folder is not the session's, so
        # CAD.MATERIAL.SET did not find a user material the GUI had just saved.
        from foamcad.cad.material_library import USER_FOLDER_ENV, default_user_folder  # noqa: PLC0415

        materials = default_user_folder()
        if materials is not None:
            environment[USER_FOLDER_ENV] = str(materials)
        # :class:`WorkerRequest` already refuses loader/interpreter variables,
        # so this is defence in depth rather than the primary check -- but it
        # is the line where a request's values actually reach the child, and a
        # second fail-closed test here costs nothing.
        for key, value in request.environment.items():
            if key.startswith(_CODE_INJECTING_PREFIXES):
                raise SupervisorError(
                    f"request environment key {key!r} can load code into the worker (§21.1)"
                )
            environment[key] = value
        temp = workspace / "tmp"
        temp.mkdir(exist_ok=True)
        environment.update({
            "TEMP": str(temp), "TMP": str(temp), "FOAMCAD_WORKSPACE": str(workspace),
        })
        if "FOAMCAD_USER_HOME" in environment:   # BUG-4766: else a custom profile's own temp folder is the worker's
            environment["FOAMCAD_USER_TEMP"] = str(temp)
        # Two interpreter settings that are containment, not tidiness, and are
        # therefore set by the host rather than left to the ambient environment:
        #
        #   PYTHONNOUSERSITE -- without it CPython prepends the *user* site
        #     directory (``%APPDATA%\Python\...``) to ``sys.path`` at startup.
        #     That directory is writable by anything running as the user, sits
        #     outside every approved root, and is imported before the shipped
        #     distribution. §21.1 forbids unrestricted Python in production
        #     automation; a per-user directory that silently shadows a shipped
        #     module is exactly that, arriving through a side door.
        #   PYTHONDONTWRITEBYTECODE -- a worker importing the distribution
        #     otherwise writes ``__pycache__`` beside the shipped sources,
        #     which is a write outside its workspace and mutates the tree whose
        #     digests the release evidence is about.
        #
        # They are set last so a request cannot weaken them; :class:`WorkerRequest`
        # already refuses ``PYTHON*`` keys, and this is the second lock.
        environment["PYTHONNOUSERSITE"] = "1"
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        return environment

    # -- containment ----------------------------------------------------

    def _terminate_tree(self, process: subprocess.Popen, guard: ResourceGuard) -> None:
        if process.poll() is not None:
            return
        # The container kills the whole tree in one call; only fall back to
        # signals when there is no container.
        if guard.supported:
            guard.terminate()
            try:
                process.wait(timeout=5)
                return
            except subprocess.TimeoutExpired:
                pass
        try:
            if os.name == "nt":
                process.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=2)
        except Exception:  # noqa: BLE001 - forceful fallback is containment
            try:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        timeout=5,
                    )
                else:
                    os.killpg(process.pid, signal.SIGKILL)
            except Exception:  # noqa: BLE001
                try:
                    process.kill()
                except OSError:
                    pass

    def _resource_usage(self, process: subprocess.Popen) -> tuple[float, int, int]:
        """Fallback accounting when no OS container is available."""
        try:
            import psutil  # noqa: PLC0415
            root = psutil.Process(process.pid)
            family = [root, *root.children(recursive=True)]
            cpu = sum(sum(item.cpu_times()[:2]) for item in family)
            memory = sum(item.memory_info().rss for item in family)
            return cpu, memory, len(family)
        except Exception:  # noqa: BLE001 - wall timeout remains enforced
            return 0.0, 0, 1

    # -- execution ------------------------------------------------------

    def run(
        self,
        request: WorkerRequest,
        *,
        source_root: Path,
        cancellation: Cancellation | None = None,
        on_event: Callable[[WorkerEvent], None] | None = None,
        capture: dict | None = None,
    ) -> WorkerResult:
        queued_at = time.time_ns()
        try:
            reservation = self.resource_scheduler.acquire(
                memory_bytes=request.limits.memory_bytes,
                priority=self.admission_priority, cancellation=cancellation)
        except QueueCancelled as exc:
            return self._failure(request, WorkerState.CANCELLED, queued_at, [], str(exc))
        except AdmissionError as exc:
            return self._failure(request, WorkerState.PROTOCOL_ERROR, queued_at, [], str(exc))
        except Exception as exc:  # state-store failure must not launch unbudgeted
            return self._failure(request, WorkerState.PROTOCOL_ERROR, queued_at, [],
                                 f"shared resource admission unavailable: {exc}")
        try:
            self.last_admission = {"wait_ms": round(reservation.waited_seconds * 1000, 3),
                                   "scheduler": self.resource_scheduler.diagnostics()}
            if capture is not None:
                capture["admission"] = self.last_admission
            return self._run_admitted(request, source_root=source_root,
                                      cancellation=cancellation, on_event=on_event,
                                      capture=capture)
        finally:
            reservation.release()

    def _run_admitted(
        self,
        request: WorkerRequest,
        *,
        source_root: Path,
        cancellation: Cancellation | None = None,
        on_event: Callable[[WorkerEvent], None] | None = None,
        capture: dict | None = None,
    ) -> WorkerResult:
        started_ns = time.time_ns()
        events: list[WorkerEvent] = []

        def event(name: str, **payload) -> None:
            item = WorkerEvent(len(events) + 1, name, time.time_ns(), payload)
            events.append(item)
            if on_event:
                on_event(item)

        try:
            executable, workspace = self._admit(request, source_root)
            # Built here rather than at the ``Popen`` call so that a refused
            # environment is an *admission* failure. Constructing it inside the
            # launch try-block made a request carrying ``PYTHONPATH`` come back
            # as WorkerState.FAILED -- indistinguishable from a worker that ran
            # and exited non-zero -- when it is a rejected request that never
            # ran at all, and §21.1 wants those told apart.
            environment = self._environment(request, workspace)
        except (SupervisorError, PathPolicyError, ProtocolError, OSError) as exc:
            return self._failure(request, WorkerState.PROTOCOL_ERROR, started_ns, events, str(exc))
        event("admitted", workspace=str(workspace))

        guard: ResourceGuard = NullGuard("OS limits disabled by the caller")
        if self.enforce_os_limits:
            try:
                guard = create_guard(request.limits, allow_null=not self.require_os_limits)
            except Exception as exc:  # noqa: BLE001
                return self._failure(
                    request, WorkerState.PROTOCOL_ERROR, started_ns, events,
                    f"resource containment unavailable: {exc}",
                )
        self.last_guard = guard
        if self.require_os_limits and not guard.supported:
            guard.close()
            return self._failure(
                request, WorkerState.PROTOCOL_ERROR, started_ns, events,
                f"OS-level resource limits are required but unavailable: "
                f"{getattr(guard, 'reason', 'unknown')}",
            )

        stdout = _BoundedCapture(request.limits.output_bytes)
        stderr = _BoundedCapture(request.limits.output_bytes)
        popen_kwargs = dict(guard.popen_kwargs())
        if os.name == "nt":
            popen_kwargs.setdefault("creationflags", subprocess.CREATE_NEW_PROCESS_GROUP)
            if self.low_priority:
                # A long geometry job must not starve the GUI of CPU (plan 4.4).
                popen_kwargs["creationflags"] |= subprocess.BELOW_NORMAL_PRIORITY_CLASS
        else:
            popen_kwargs.setdefault("start_new_session", True)
        try:
            process = subprocess.Popen(
                [str(executable), *request.command[1:]], cwd=workspace,
                env=environment, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False,
                **popen_kwargs,
            )
        except Exception as exc:  # noqa: BLE001 - a launch failure is a job failure
            guard.close()
            return self._failure(request, WorkerState.FAILED, started_ns, events, str(exc))
        try:
            guard.attach(process)
        except Exception as exc:  # noqa: BLE001
            self._terminate_tree(process, guard)
            guard.close()
            return self._failure(
                request, WorkerState.PROTOCOL_ERROR, started_ns, events,
                f"could not contain the worker: {exc}",
            )
        event("started", pid=process.pid)

        threads = [
            threading.Thread(target=stdout.consume, args=(process.stdout,), daemon=True),
            threading.Thread(target=stderr.consume, args=(process.stderr,), daemon=True),
        ]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + request.limits.wall_seconds
        state = WorkerState.RUNNING
        detail = ""
        usage = ResourceUsage()
        reported_progress = -1.0
        quiet_polls, seen = 0, None   # BUG-2525: polls in a row with the worker idle, and what the last one saw
        try:
            while process.poll() is None:
                # §15.7 "Progress". Read before the exit checks so a worker
                # that reports 100% and then dies still has that recorded, and
                # emit only on change so a job polled a thousand times does not
                # write a thousand identical events.
                progress = read_progress(workspace)
                if progress is not None and progress[0] > reported_progress:
                    reported_progress = progress[0]
                    event("progress", fraction=progress[0], message=progress[1])
                if cancellation and cancellation.requested:
                    state, detail = WorkerState.CANCELLED, "cancellation requested"
                    event("cancelling")
                    self._terminate_tree(process, guard)
                    break
                if time.monotonic() >= deadline:
                    state, detail = WorkerState.TIMED_OUT, "wall-time limit exceeded"
                    event("wall-limit", seconds=request.limits.wall_seconds)
                    self._terminate_tree(process, guard)
                    break
                if guard.supported:
                    usage = guard.usage()
                    violation = guard.violation()
                    cpu, memory, count = (
                        usage.cpu_seconds, usage.peak_memory_bytes, usage.active_processes
                    )
                else:
                    violation = ""
                    cpu, memory, count = self._resource_usage(process)
                if violation:
                    state, detail = WorkerState.RESOURCE_EXCEEDED, violation
                elif cpu > request.limits.cpu_seconds:
                    state, detail = WorkerState.RESOURCE_EXCEEDED, "CPU-time limit exceeded"
                elif memory > request.limits.memory_bytes:
                    state, detail = WorkerState.RESOURCE_EXCEEDED, (
                        f"memory limit exceeded ({memory / 1024**3:.1f} GiB peak, "
                        f"{request.limits.memory_bytes / 1024**3:.1f} GiB cap)")
                elif count > request.limits.process_count:
                    state, detail = WorkerState.RESOURCE_EXCEEDED, "process-count limit exceeded"
                if state is WorkerState.RESOURCE_EXCEEDED:
                    event(
                        "resource-limit", cpu_seconds=cpu, memory_bytes=memory,
                        process_count=count, detail=detail,
                    )
                    self._terminate_tree(process, guard)
                    break
                now = (reported_progress, cpu, memory, count)
                quiet = seen is not None and now[0] == seen[0] and now[1] - seen[1] < QUIET_CPU_S and now[2:] == seen[2:]
                quiet_polls, seen = (quiet_polls + 1 if quiet else 0), now
                wait = next_poll_seconds(self.poll_seconds, self.idle_poll_seconds, quiet_polls)
                if cancellation is not None:   # BUG-2483: a cancel (kill) wakes the loop at once
                    cancellation.wait(wait)
                else:
                    time.sleep(wait)
            returncode = process.poll()
            if guard.supported:
                final = guard.usage()
                if final.total_processes or final.peak_memory_bytes:
                    usage = final
        finally:
            for thread in threads:
                thread.join(timeout=5)
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            guard.close()
        self.last_usage = usage
        if capture is not None:
            capture.update({
                "stdout_text": stdout.text, "stderr_text": stderr.text,
                "stdout_total_bytes": stdout.total, "stderr_total_bytes": stderr.total,
                "workspace": str(workspace), "usage": usage.to_dict(),
                "containment": guard.to_dict(),
            })

        if state is WorkerState.RUNNING:
            state = WorkerState.SUCCEEDED if returncode == 0 else WorkerState.FAILED
            if state is WorkerState.FAILED and not detail:
                detail = f"worker exited with code {returncode}"

        outputs: list[OutputArtifact] = []
        if state is WorkerState.SUCCEEDED:
            state, detail, outputs = self._inventory(request, workspace)
        event(
            "finished", state=state.value, returncode=returncode,
            cpu_seconds=round(usage.cpu_seconds, 3),
            peak_memory_bytes=usage.peak_memory_bytes,
        )
        return WorkerResult(
            request.request_id, request.job_id, state, returncode,
            started_ns, time.time_ns(), tuple(outputs), tuple(events),
            stdout.digest.hexdigest(), stderr.digest.hexdigest(),
            stdout.truncated, stderr.truncated, detail,
        )

    def _inventory(self, request: WorkerRequest, workspace: Path):
        expected = set(request.expected_outputs)
        outputs: list[OutputArtifact] = []
        for relative in sorted(expected):
            try:
                path = self.approved.resolve_within(
                    workspace, relative, field_name="expected output", must_exist=True,
                )
            except PathPolicyError as exc:
                return WorkerState.FAILED, f"expected output rejected: {exc}", []
            if not path.is_file():
                return WorkerState.FAILED, f"expected output missing: {relative}", []
            outputs.append(OutputArtifact(relative, _digest(path), path.stat().st_size))
        declared = {item.path for item in request.inputs}
        actual = set()
        produced_bytes = 0
        for path in workspace.rglob("*"):
            if _is_reparse_point(path):
                return WorkerState.FAILED, f"worker created a link: {path}", []
            if not path.is_file():
                continue
            relative = path.relative_to(workspace).as_posix()
            # Scratch, staged inputs, and the progress channel are workspace
            # furniture rather than results: none of them is declared, none is
            # published, and none makes the run an undeclared-output failure.
            # ...including a staging file caught mid-rename. `worker_entry`
            # writes `.<name>.tmp` and then `os.replace`s it, which is the
            # correct way to publish a file atomically -- but this walk can
            # observe the workspace between those two calls, and did.
            #
            # The result was an intermittent, load-dependent job failure with
            # `undeclared outputs: ['.progress.json.tmp']`, from a worker that
            # had done nothing wrong: progress is reported repeatedly, so every
            # report reopens the window. The skip list already named
            # PROGRESS_FILE and the comment above already called the progress
            # channel furniture -- it just described the settled name and not
            # the one the write passes through.
            #
            # Matched on the writer's own convention (leading dot, `.tmp`
            # suffix) rather than on a literal, because `.worker-report.json.tmp`
            # stages the same way into a path that IS declared, and races
            # identically.
            name = path.name
            staging = name.startswith(".") and name.endswith(".tmp")
            if (
                relative.startswith("tmp/")
                or relative == PROGRESS_FILE
                or staging
                or relative in declared
            ):
                continue
            actual.add(relative)
            try:
                produced_bytes += path.lstat().st_size
            except OSError:  # pragma: no cover - vanished between walk and stat
                continue
        extras = actual - expected
        if extras:
            return WorkerState.FAILED, f"undeclared outputs: {sorted(extras)}", []
        # §15.7/§21.1: the disk-shaped resource limit. A wall clock and a
        # memory ceiling both hold while a worker fills the volume, so the
        # bytes it wrote are checked before they can become a revision.
        if produced_bytes > request.limits.output_bytes:
            return (
                WorkerState.RESOURCE_EXCEEDED,
                f"output quota exceeded: {produced_bytes} bytes written, "
                f"limit is {request.limits.output_bytes}",
                [],
            )
        return WorkerState.SUCCEEDED, "", outputs

    def _failure(self, request, state, started_ns, events, detail) -> WorkerResult:
        empty = hashlib.sha256(b"").hexdigest()
        events.append(WorkerEvent(len(events) + 1, "rejected", time.time_ns(), {"detail": detail}))
        return WorkerResult(
            request.request_id, request.job_id, state, None, started_ns, time.time_ns(),
            (), tuple(events), empty, empty, False, False, detail,
        )
