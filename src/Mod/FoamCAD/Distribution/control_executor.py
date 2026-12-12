# SPDX-License-Identifier: LGPL-2.1-or-later
"""Bounded command execution for closure-control workers.

Recipes are data, never shell strings.  Every executable is resolved before
launch, working directories remain under the leased workspace, inherited
credential variables are stripped, output is bounded, and produced artifacts
are hashed without following symlinks.  The resulting execution record is an
observation only; a task still needs a verified evidence receipt to pass.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Mapping, Sequence

import sys

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from foamcad.release.control import CampaignSpec, ControlError, TaskLease  # noqa: E402
from foamcad.release.control_recipe import (  # noqa: E402
    ArtifactExpectation,
    CommandStep,
    ExecutionRecipe,
    SENSITIVE_ENVIRONMENT,
)
from foamcad.release.model import Decision, digest_file, digest_value, relative_path, utc_ns  # noqa: E402


SAFE_INHERITED_ENVIRONMENT = {
    "COMSPEC", "LANG", "LC_ALL", "NUMBER_OF_PROCESSORS", "OS", "PATHEXT",
    "PROCESSOR_ARCHITECTURE", "SystemDrive", "SystemRoot", "TEMP", "TMP",
    "TZ", "WINDIR",
}


class _BoundedCapture:
    def __init__(self, stream, path: Path, limit: int):
        self.stream = stream
        self.path = path
        self.limit = limit
        self.bytes_seen = 0
        self.bytes_written = 0
        self.truncated = False
        self.error = ""

    def run(self) -> None:
        try:
            with self.path.open("wb") as output:
                while True:
                    chunk = self.stream.read(64 * 1024)
                    if not chunk:
                        break
                    self.bytes_seen += len(chunk)
                    remaining = self.limit - self.bytes_written
                    if remaining > 0:
                        output.write(chunk[:remaining])
                        self.bytes_written += min(len(chunk), remaining)
                    if len(chunk) > remaining:
                        self.truncated = True
                output.flush()
                os.fsync(output.fileno())
        except OSError as exc:
            self.error = str(exc)


def _workspace_path(root: Path, relative: str, *, directory: bool = False) -> Path:
    target = (root / relative_path(relative)).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ControlError(f"workspace path escaped root: {relative}") from exc
    if target.is_symlink():
        raise ControlError(f"workspace path is a symlink: {relative}")
    if directory and not target.is_dir():
        raise ControlError(f"workspace directory is missing: {relative}")
    return target


def _environment(step: CommandStep, executable: str) -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if key in SAFE_INHERITED_ENVIRONMENT and key.upper() not in SENSITIVE_ENVIRONMENT
    }
    executable_path = Path(executable)
    environment["PATH"] = str(executable_path.parent)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["FOAMCAD_CLOSURE_EXECUTION"] = "1"
    for key, value in step.environment:
        environment[key] = value
    return environment


def _resolve_executable(value: str, allowed_tools: Mapping[str, str]) -> str:
    configured = allowed_tools.get(value)
    if not configured:
        raise ControlError(f"executable is not in worker allowlist: {value}")
    resolved = shutil.which(configured) or (configured if Path(configured).is_file() else "")
    if not resolved:
        raise ControlError(f"allowed executable cannot be resolved: {configured}")
    path = Path(resolved).resolve()
    if path.is_symlink() or not path.is_file():
        raise ControlError(f"allowed executable is not a regular file: {path}")
    return str(path)


def execute_step(
    step: CommandStep,
    *,
    workspace: Path,
    logs: Path,
    allowed_tools: Mapping[str, str],
    cancel_event: threading.Event | None = None,
) -> dict:
    executable = _resolve_executable(step.argv[0], allowed_tools)
    command = [executable, *step.argv[1:]]
    cwd = _workspace_path(workspace, step.working_directory, directory=True)
    logs.mkdir(parents=True, exist_ok=True)
    stdout_path = logs / f"{step.step_id}.stdout.log"
    stderr_path = logs / f"{step.step_id}.stderr.log"
    started_ns = utc_ns()
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=_environment(step, executable),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
        creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0),
        start_new_session=(os.name != "nt"),
    )
    stdout_capture = _BoundedCapture(process.stdout, stdout_path, step.output_limit_bytes)
    stderr_capture = _BoundedCapture(process.stderr, stderr_path, step.output_limit_bytes)
    threads = [threading.Thread(target=item.run, daemon=True) for item in (stdout_capture, stderr_capture)]
    for thread in threads:
        thread.start()
    timed_out = cancelled = False
    begun = time.monotonic()
    deadline = begun + step.timeout_seconds
    while process.poll() is None:
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break
        if time.monotonic() >= deadline:
            timed_out = True
            break
        time.sleep(0.05)
    if process.poll() is None:
        try:
            if os.name == "nt" and time.monotonic() - begun < 2.0:
                # BUG-4689: a break that reaches a process still loading its DLLs makes Windows show "The application
                # was unable to start correctly (0xc0000142)" and wait for a click; ending it shows nothing
                process.kill()
            elif os.name == "nt":
                process.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait(timeout=10)
    for thread in threads:
        thread.join(timeout=10)
    for stream in (process.stdout, process.stderr):
        if stream is not None:
            stream.close()
    ended_ns = utc_ns()
    errors = [item.error for item in (stdout_capture, stderr_capture) if item.error]
    output_exceeded = stdout_capture.truncated or stderr_capture.truncated
    returncode = process.returncode
    passed = (
        not timed_out
        and not cancelled
        and not output_exceeded
        and not errors
        and returncode in step.expected_exit_codes
    )
    return {
        "step_id": step.step_id,
        "argv": list(step.argv),
        "resolved_executable": executable,
        "working_directory": step.working_directory,
        "started_ns": started_ns,
        "ended_ns": ended_ns,
        "duration_seconds": (ended_ns - started_ns) / 1_000_000_000,
        "returncode": returncode,
        "timed_out": timed_out,
        "cancelled": cancelled,
        "output_exceeded": output_exceeded,
        "stdout": stdout_path.relative_to(workspace).as_posix(),
        "stderr": stderr_path.relative_to(workspace).as_posix(),
        "stdout_bytes_seen": stdout_capture.bytes_seen,
        "stderr_bytes_seen": stderr_capture.bytes_seen,
        "stdout_sha256": digest_file(stdout_path),
        "stderr_sha256": digest_file(stderr_path),
        "errors": errors,
        "decision": (Decision.PASS if passed else Decision.FAIL).value,
    }


def inspect_artifacts(workspace: Path, expectations: Sequence[ArtifactExpectation]) -> tuple[list[dict], list[str]]:
    artifacts = []
    failures = []
    for expectation in expectations:
        path = _workspace_path(workspace, expectation.path)
        if path.is_symlink() or not path.is_file():
            failures.append(f"{expectation.artifact_id}: artifact is missing or unsafe")
            continue
        size = path.stat().st_size
        if not expectation.minimum_bytes <= size <= expectation.maximum_bytes:
            failures.append(f"{expectation.artifact_id}: size {size} is outside policy")
        artifacts.append({
            "artifact_id": expectation.artifact_id,
            "path": expectation.path,
            "artifact_format": expectation.artifact_format,
            "sha256": digest_file(path),
            "size": size,
        })
    return artifacts, failures


def execute_recipe(
    spec: CampaignSpec,
    lease: TaskLease,
    recipe: ExecutionRecipe,
    *,
    workspace: str | Path,
    allowed_tools: Mapping[str, str],
    cancel_event: threading.Event | None = None,
) -> dict:
    workspace = Path(workspace).resolve()
    if workspace.is_symlink() or not workspace.is_dir():
        raise ControlError(f"worker workspace must be a regular directory: {workspace}")
    if recipe.spec_sha256 != spec.spec_sha256 or recipe.task_id != lease.task_id:
        raise ControlError("recipe is not bound to the leased campaign task")
    if recipe.source_revision != spec.source_revision:
        raise ControlError("recipe source revision differs from campaign")
    task = spec.task(recipe.task_id)
    if lease.expires_ns <= utc_ns():
        raise ControlError("cannot execute an expired lease")
    if recipe.clean_workspace_required:
        allowed = {"input", "work", "output", "logs"}
        unexpected = sorted(item.name for item in workspace.iterdir() if item.name not in allowed)
        if unexpected:
            raise ControlError(f"worker workspace is not clean: {unexpected}")
    for directory in ("input", "work", "output", "logs"):
        (workspace / directory).mkdir(exist_ok=True)
    started_ns = utc_ns()
    results = []
    failures = []
    for step in recipe.steps:
        result = execute_step(step, workspace=workspace, logs=workspace / "logs", allowed_tools=allowed_tools, cancel_event=cancel_event)
        results.append(result)
        if result["decision"] != "pass":
            failures.append(f"step failed: {step.step_id}")
            break
    artifacts, artifact_failures = inspect_artifacts(workspace, recipe.artifacts)
    failures.extend(artifact_failures)
    produced_formats = {item["artifact_format"] for item in artifacts}
    missing_formats = set(task.required_formats) - produced_formats
    if missing_formats:
        failures.append(f"required artifact formats not produced: {sorted(missing_formats)}")
    body = {
        "format": "foamcad.closure-execution",
        "version": 1,
        "campaign_id": spec.campaign_id,
        "candidate_id": spec.candidate_id,
        "source_revision": spec.source_revision,
        "spec_sha256": spec.spec_sha256,
        "task_id": recipe.task_id,
        "lease_sha256": lease.lease_sha256,
        "recipe_sha256": recipe.recipe_sha256,
        "worker_id": lease.worker_id,
        "steps": results,
        "artifacts": artifacts,
        "failures": failures,
        "started_ns": started_ns,
        "ended_ns": utc_ns(),
        "decision": (Decision.PASS if not failures else Decision.FAIL).value,
    }
    return body | {"execution_sha256": digest_value(body)}
