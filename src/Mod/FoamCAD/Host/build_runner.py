# SPDX-License-Identifier: LGPL-2.1-or-later
"""Out-of-process clean-build request executor.

This host-side module is deliberately outside ``foamcad``. It owns process
creation while the core release model remains deterministic and process-free.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Mapping, Sequence

from foamcad.release.cleanbuild import (
    BuildArtifactObservation,
    CleanBuildObservation,
    CleanBuildRequest,
    CleanBuildError,
    CommandObservation,
)
from foamcad.release.model import digest_file, digest_value, identifier, utc_ns
from .resource_scheduler import QueueCancelled, ResourceScheduler


class BuildRunnerError(RuntimeError):
    """Build host cannot execute a request within its containment policy."""


class _BuildTreeGuard:
    """Windows kill-on-close tree guard without a compiler-count ceiling."""

    def __init__(self):
        self.handle = None
        self.attached = False
        if os.name != "nt":
            return
        import ctypes
        from .limits import (_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
                             _JOBOBJECT_EXTENDED_LIMIT_INFORMATION, _kernel32)
        self._kernel = _kernel32
        self.handle = _kernel32.CreateJobObjectW(None, None)
        if not self.handle:
            raise BuildRunnerError("could not create clean-build Job Object")
        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _kernel32.SetInformationJobObject(
                self.handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            self.close()
            raise BuildRunnerError("could not set clean-build kill-on-close policy")

    def popen_kwargs(self):
        if os.name != "nt":
            return {"start_new_session": True}
        # Job assignment precedes the child's first instruction.
        # BUG-4008: a hidden console, not DETACHED_PROCESS. With no console, every console program the build starts
        # (compiler, linker, python) got a console window of its own, opened by Windows Terminal on this machine.
        # This job has no process-count limit, so the conhost.exe that comes with the console costs nothing.
        return {"creationflags": (getattr(subprocess, "CREATE_SUSPENDED", 0x00000004)
                                  | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                                  | 0x08000000)}  # CREATE_NO_WINDOW (BUG-4008)

    def attach(self, process):
        if os.name != "nt":
            return
        import ctypes
        from .limits import _resume_process
        if not self._kernel.AssignProcessToJobObject(
                self.handle, ctypes.c_void_p(int(process._handle))):
            raise BuildRunnerError("could not assign clean build to its Job Object")
        self.attached = True
        _resume_process(process.pid)

    def terminate(self):
        if self.handle:
            self._kernel.TerminateJobObject(self.handle, 1)

    def close(self):
        if self.handle:
            import ctypes
            self._kernel.CloseHandle(ctypes.c_void_p(self.handle))
            self.handle = None


class _Capture:
    def __init__(self, stream, limit: int):
        self.stream = stream
        self.limit = limit
        self.digest = hashlib.sha256()
        self.total = 0
        self.buffer = bytearray()
        self.thread = threading.Thread(target=self._read, daemon=True)

    def _read(self):
        while True:
            block = self.stream.read(64 * 1024)
            if not block:
                break
            self.digest.update(block)
            self.total += len(block)
            remaining = self.limit - len(self.buffer)
            if remaining > 0:
                self.buffer.extend(block[:remaining])

    def start(self):
        self.thread.start()

    def finish(self):
        self.thread.join(timeout=10)
        if self.thread.is_alive():
            raise BuildRunnerError("build output capture thread did not terminate")
        self.stream.close()
        return {
            "sha256": self.digest.hexdigest(),
            "total_bytes": self.total,
            "captured_bytes": len(self.buffer),
            "truncated": self.total > len(self.buffer),
            "text": bytes(self.buffer).decode("utf-8", errors="replace"),
        }


def _terminate(process: subprocess.Popen, guard: _BuildTreeGuard | None = None) -> None:
    if process.poll() is not None:
        return
    if guard is not None and guard.handle:
        guard.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        return
    if os.name == "nt":
        # A build command may be Ninja or MSBuild with many compiler children.
        # Ending just that parent would free its exclusive reservation while
        # compilers still consume the machine.
        try:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=5, check=False)
            process.wait(timeout=5)
            return
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        import signal
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
            return
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        process.terminate()
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        try:
            process.kill()
        except OSError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _contained(root: Path, relative: str) -> Path:
    target = (root / relative).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise BuildRunnerError(f"build path escaped root: {relative}") from exc
    return target


def _approved_executable(argv0: str, executable_roots: Sequence[Path]) -> Path:
    candidate = Path(argv0)
    if not candidate.is_absolute():
        raise BuildRunnerError("build executable path must be absolute")
    resolved = candidate.resolve()
    if not resolved.is_file():
        raise BuildRunnerError(f"build executable is missing: {resolved}")
    if not any(root.resolve() == resolved.parent or root.resolve() in resolved.parents for root in executable_roots):
        raise BuildRunnerError(f"build executable is outside approved roots: {resolved}")
    return resolved


def scrub_environment(
    supplied: Mapping[str, str],
    allowlist: Sequence[str],
    *,
    additions: Mapping[str, str] | None = None,
) -> dict[str, str]:
    allowed = {item.upper() for item in allowlist}
    environment = {
        key: value
        for key, value in supplied.items()
        if key.upper() in allowed
    }
    for key, value in (additions or {}).items():
        if key.upper() not in allowed:
            raise BuildRunnerError(f"environment addition is not allowlisted: {key}")
        if "\x00" in key or "\x00" in value or "=" in key:
            raise BuildRunnerError("environment addition contains invalid characters")
        environment[key] = value
    return environment


def execute(
    request: CleanBuildRequest,
    root: Path,
    *,
    host_id: str,
    root_id: str,
    image_id: str,
    executable_roots: Sequence[Path],
    source_revision: str,
    source_clean: bool,
    environment_source: Mapping[str, str] | None = None,
    environment_additions: Mapping[str, str] | None = None,
    output_limit: int = 4 * 1024 * 1024,
    resource_scheduler: ResourceScheduler | None = None,
    cancellation=None,
) -> tuple[CleanBuildObservation, dict]:
    """Reserve the entire shared budget for this build process tree.

    This is coarse exclusion from CAD workers, not a compiler-thread limit.
    """
    scheduler = resource_scheduler or ResourceScheduler()
    try:
        with scheduler.acquire_exclusive(priority=20, cancellation=cancellation):
            return _execute_admitted(
                request, root, host_id=host_id, root_id=root_id, image_id=image_id,
                executable_roots=executable_roots, source_revision=source_revision,
                source_clean=source_clean, environment_source=environment_source,
                environment_additions=environment_additions, output_limit=output_limit,
                cancellation=cancellation)
    except QueueCancelled as exc:
        raise BuildRunnerError(str(exc)) from exc


def _execute_admitted(
    request: CleanBuildRequest,
    root: Path,
    *,
    host_id: str,
    root_id: str,
    image_id: str,
    executable_roots: Sequence[Path],
    source_revision: str,
    source_clean: bool,
    environment_source: Mapping[str, str] | None = None,
    environment_additions: Mapping[str, str] | None = None,
    output_limit: int = 4 * 1024 * 1024,
    cancellation=None,
) -> tuple[CleanBuildObservation, dict]:
    root = root.resolve()
    if not root.is_dir():
        raise BuildRunnerError("prepared clean-build root does not exist")
    if output_limit < 1024 or output_limit > 256 * 1024 * 1024:
        raise BuildRunnerError("build output limit is outside policy")
    environment = scrub_environment(
        environment_source or os.environ,
        request.environment_allowlist,
        additions=environment_additions,
    )
    started_ns = utc_ns()
    observations = []
    captures = {}
    for command in request.commands:
        executable = _approved_executable(command.argv[0], executable_roots)
        argv = (str(executable), *command.argv[1:])
        working = _contained(root, command.working_directory)
        if not working.is_dir():
            raise BuildRunnerError(f"build working directory is missing: {command.working_directory}")
        command_started = time.monotonic_ns()
        guard = _BuildTreeGuard()
        process = None
        try:
            process = subprocess.Popen(
                argv, cwd=working, env=environment, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False,
                **guard.popen_kwargs(),
            )
            guard.attach(process)
        except BaseException:
            try:
                if process is not None:
                    if os.name == "nt" and not guard.attached:
                        # The child is still suspended and was never allowed
                        # to create descendants outside the Job Object.
                        process.kill()
                        process.wait()
                    else:
                        _terminate(process, guard)
                    if process.stdout is not None:
                        process.stdout.close()
                    if process.stderr is not None:
                        process.stderr.close()
            finally:
                guard.close()
            raise
        assert process.stdout is not None and process.stderr is not None
        stdout = _Capture(process.stdout, output_limit)
        stderr = _Capture(process.stderr, output_limit)
        stdout.start()
        stderr.start()
        timed_out = False
        try:
            deadline = time.monotonic() + command.timeout_seconds
            while process.poll() is None:
                if cancellation is not None and cancellation.requested:
                    _terminate(process, guard)
                    raise BuildRunnerError("clean build cancelled")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    _terminate(process, guard)
                    break
                try:
                    process.wait(timeout=min(.1, remaining))
                except subprocess.TimeoutExpired:
                    pass
        except BaseException:
            _terminate(process, guard)
            guard.close()
            stdout.finish()
            stderr.finish()
            raise
        guard.close()  # reaps any lingering compiler descendants on success
        stdout_result = stdout.finish()
        stderr_result = stderr.finish()
        command_ended = time.monotonic_ns()
        captures[command.command_id] = {"stdout": stdout_result, "stderr": stderr_result}
        observations.append(CommandObservation(
            command.command_id,
            process.returncode,
            command_ended - command_started,
            stdout_result["sha256"],
            stderr_result["sha256"],
            timed_out,
        ))
        if timed_out or process.returncode != 0:
            break
    artifacts = []
    for relative in request.expected_artifacts:
        path = _contained(root, relative)
        if path.is_file() and not path.is_symlink():
            artifacts.append(BuildArtifactObservation(
                relative,
                digest_file(path),
                path.stat().st_size,
            ))
    ended_ns = utc_ns()
    observation_id = f"build-{digest_value((request.request_sha256, host_id, root_id, started_ns))[:24]}"
    observation = CleanBuildObservation(
        observation_id,
        request.request_sha256,
        identifier(host_id),
        identifier(root_id),
        identifier(image_id),
        source_clean,
        source_revision,
        tuple(sorted(environment.items(), key=lambda item: item[0].casefold())),
        tuple(observations),
        tuple(artifacts),
        started_ns,
        ended_ns,
    )
    return observation, {
        "format": "foamcad.clean-build-host-captures",
        "version": 1,
        "observation_id": observation_id,
        "captures": captures,
        "created_ns": ended_ns,
    }
