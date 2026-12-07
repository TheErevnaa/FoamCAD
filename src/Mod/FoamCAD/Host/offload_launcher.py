# SPDX-License-Identifier: LGPL-2.1-or-later
"""Host adapter: runs an offloaded shape task in a contained FoamCADCmd child.

Implements `foamcad.offload.service.Launcher` on top of `Host.supervisor`
(Job-Object containment, wall/CPU/memory limits, process-tree kill, bounded
logs, digest-verified inputs, declared-output inventory). All process creation
lives here and in the supervisor, never in `foamcad` (Test/test_security.py).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import sys
import threading
import time
from pathlib import Path

from foamcad.compute import budget
from foamcad.offload.service import LaunchOutcome, LaunchRequest

from .protocol import InputArtifact, ResourceLimits, WorkerRequest, WorkerState
from .supervisor import DurableCancellation, WorkerSupervisor

_STATUS = {
    WorkerState.SUCCEEDED: "succeeded",
    WorkerState.CANCELLED: "cancelled",
    WorkerState.TIMED_OUT: "timed_out",
}


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


#: A worker whose peak memory reached this share of its cap and then failed ran out of memory: OCCT reports a
#: failed allocation as a null shape, not as an error (BUG-371), so the cause is read from the peak.
MEMORY_NEAR_CAP = 0.85


def memory_limit_detail(limit: int, peak: int) -> str:
    """The refusal shown when a worker hits its memory cap (replaces OCCT's "Null shape")."""
    gib = 1024 ** 3
    return (f"Memory limit: the worker reached its {limit / gib:.1f} GiB memory cap "
            f"(peak {peak / gib:.1f} GiB), so the operation was not run and the model is unchanged. "
            f"Raise the core budget in Preferences > FoamCAD > Performance, close other applications, "
            f"or split the operation into smaller parts.")


def hit_memory_cap(limit: int, peak: int, failed: bool) -> bool:
    return bool(failed and limit > 0 and peak >= MEMORY_NEAR_CAP * limit)


def host_build() -> str:
    """Identity of the build that must have produced a worker's result (None-safe outside FoamCAD)."""
    override = os.environ.get("FOAMCAD_OFFLOAD_BUILD")
    if override:
        return override
    # BUG-411/562: version numbers + the module tree digest, not the per-binary git short hash.
    from .build_identity import build_identity  # noqa: PLC0415
    return build_identity()


def _rmtree(path: Path) -> None:
    def writable(function, name, _error):
        os.chmod(name, stat.S_IWRITE | stat.S_IREAD)
        function(name)
    if path.exists():
        # ``onexc`` replaced the deprecated ``onerror`` in 3.12; the handler ignores its third argument.
        shutil.rmtree(path, **{"onexc" if sys.version_info >= (3, 12) else "onerror": writable})


class OffloadLauncher:
    def __init__(self, root, executable, module_path, environment=None, *, enforce_os_limits: bool = True,
                 occt_threads: int | None = None, resource_scheduler=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.executable = Path(executable)
        self.module_path = Path(module_path)
        self.environment = dict(environment if environment is not None else os.environ)
        self.enforce_os_limits = enforce_os_limits
        self.occt_threads = occt_threads
        self.resource_scheduler = resource_scheduler
        self.worker_env: dict = {}  # extra variables for every worker (diagnostics, tests)
        self.pids: dict = {}  # job_id -> worker pid (orphan checks in tests)

    def staging_dir(self, job_id: str) -> str:
        return str(self.root / "staging" / job_id)

    def _workspace(self, job_id: str) -> Path:
        return self.root / "workers" / job_id

    def run(self, request: LaunchRequest, cancel: threading.Event) -> LaunchOutcome:
        staging = Path(request.staging_dir)
        inputs = tuple(InputArtifact(p.name, _digest(p), p.stat().st_size)
                       for p in sorted(staging.iterdir()) if p.is_file())
        env = {"FOAMCAD_JOB_ID": request.job_id, budget.ENV: str(budget.core_budget())}
        env.update(self.worker_env)
        if self.occt_threads:
            env["FOAMCAD_OFFLOAD_OCCT_THREADS"] = str(self.occt_threads)
        cpu_budget = min(86400.0, request.wall_seconds * max(1, os.cpu_count() or 1))
        worker = WorkerRequest(
            request.job_id, request.job_id,
            (str(self.executable), str(self.module_path / "Host" / "offload_entry.py")),
            request.job_id, inputs, tuple(request.expected_outputs),
            ResourceLimits(wall_seconds=request.wall_seconds, cpu_seconds=cpu_budget,
                           memory_bytes=request.memory_bytes, output_bytes=1024 ** 3),
            environment=env)
        supervisor = WorkerSupervisor(
            self.root / "workers", allowed_executables=(self.executable,), base_environment=self.environment,
            require_os_limits=bool(self.enforce_os_limits and os.name == "nt"),
            enforce_os_limits=self.enforce_os_limits, admission_priority=1, poll_seconds=0.02, low_priority=True,
            resource_scheduler=self.resource_scheduler)
        capture: dict = {}
        started = time.perf_counter()

        def on_event(event):
            if event.event == "started":
                self.pids[request.job_id] = event.payload.get("pid")

        result = supervisor.run(worker, source_root=staging,
                                cancellation=DurableCancellation(cancel.is_set),
                                on_event=on_event, capture=capture)
        wall = time.perf_counter() - started
        status = _STATUS.get(result.state)
        detail = result.detail
        if status is None:
            if result.state is WorkerState.FAILED and result.returncode not in (0, None):
                status = "crashed"
                detail = f"worker exited with code {result.returncode}: {capture.get('stderr_text', '')[-400:]}"
            elif result.state is WorkerState.RESOURCE_EXCEEDED:
                status = "crashed"
            else:
                status = "failed"
        workspace = capture.get("workspace", str(self._workspace(request.job_id)))
        peak = int(capture.get("usage", {}).get("peak_memory_bytes", 0) or 0)
        limit = int(request.memory_bytes)
        if result.state is WorkerState.RESOURCE_EXCEEDED and "memory" in (detail or ""):
            status, detail = "refused", memory_limit_detail(limit, max(peak, limit))
        elif status == "succeeded":
            if hit_memory_cap(limit, peak, self._result_failed(workspace)):
                status, detail = "refused", memory_limit_detail(limit, peak)
            else:
                mismatch = self._build_mismatch(workspace)
                if mismatch:
                    status, detail = "failed", mismatch
        elif status == "failed" and hit_memory_cap(limit, peak, True):
            status, detail = "refused", memory_limit_detail(limit, peak)
        return LaunchOutcome(
            status, detail, workspace, result.returncode, capture.get("usage", {}),
            {"launch_wall_s": wall, "admission_wait_ms": capture.get("admission", {}).get("wait_ms", 0.0)},
            retryable=result.state is not WorkerState.RESOURCE_EXCEEDED)

    @staticmethod
    def _result_failed(workspace) -> bool:
        """The worker finished but its result says it produced nothing (for example "Null shape")."""
        try:
            payload = json.loads((Path(workspace) / "result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return not payload.get("ok")  # a "no solids" result too: the service would repeat it in the GUI process

    @staticmethod
    def _build_mismatch(workspace) -> str:
        """A result from a worker of another build is refused, never installed."""
        expected = host_build()
        if not expected:
            return ""
        try:
            payload = json.loads((Path(workspace) / "result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""  # unreadable results are reported by the service itself
        built = payload.get("worker_build", "")
        if built != expected:
            return f"the worker is from a different build ({built or 'unknown'} != {expected}); result refused"
        return ""

    def discard_workspace(self, job_id: str) -> None:
        """Between attempts: drop the failed worker's directory, keep the staged inputs."""
        try:
            _rmtree(self._workspace(job_id))
        except OSError:
            pass

    def cleanup(self, job_id: str) -> None:
        for path in (self.root / "staging" / job_id, self._workspace(job_id)):
            try:
                _rmtree(path)
            except OSError:
                pass
        self.pids.pop(job_id, None)
