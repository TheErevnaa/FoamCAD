# SPDX-License-Identifier: LGPL-2.1-or-later
"""Strict JSON protocol shared by the worker supervisor and worker entrypoint."""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence


class ProtocolError(ValueError):
    """A worker envelope is malformed or violates the boundary contract."""


class WorkerState(str, Enum):
    QUEUED = "queued"
    STARTING = "starting"
    RUNNING = "running"
    CANCELLING = "cancelling"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    RESOURCE_EXCEEDED = "resource_exceeded"
    PROTOCOL_ERROR = "protocol_error"

    @property
    def terminal(self) -> bool:
        return self in {
            WorkerState.SUCCEEDED, WorkerState.FAILED, WorkerState.TIMED_OUT,
            WorkerState.CANCELLED, WorkerState.RESOURCE_EXCEEDED,
            WorkerState.PROTOCOL_ERROR,
        }


_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,95}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")

#: Environment prefixes that make the *dynamic loader or interpreter* run code
#: the request never named: ``LD_PRELOAD`` injects a shared object into the
#: worker before ``main``, ``PYTHONPATH``/``PYTHONSTARTUP`` redirect imports at
#: startup, and ``DYLD_*`` is the macOS equivalent. §21.1 forbids unrestricted
#: Python in production automation; a request that could set these would have
#: unrestricted *native* execution, which is strictly worse. The host may still
#: set them from its own configuration -- the supervisor's allowlist decides
#: that -- but they are never accepted from the wire.
_CODE_INJECTING_PREFIXES = ("PYTHON", "LD_", "DYLD_")


def _identifier(value: object, name: str) -> str:
    text = str(value)
    if not _ID.fullmatch(text):
        raise ProtocolError(f"{name} is not a safe identifier: {text!r}")
    return text


def _digest(value: object, name: str) -> str:
    text = str(value).lower()
    if not _SHA.fullmatch(text):
        raise ProtocolError(f"{name} is not a SHA-256 digest")
    return text


def _relative(value: object, name: str) -> str:
    path = PurePosixPath(str(value).replace("\\", "/"))
    if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
        raise ProtocolError(f"{name} must be a safe relative path")
    if ":" in path.parts[0]:
        raise ProtocolError(f"{name} contains a drive prefix")
    return path.as_posix()


def _json_value(value: Any, path: str = "value") -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ProtocolError(f"{path} is not finite")
        return value
    if isinstance(value, (list, tuple)):
        return [_json_value(item, f"{path}[]") for item in value]
    if isinstance(value, Mapping):
        return {str(key): _json_value(item, f"{path}.{key}") for key, item in value.items()}
    raise ProtocolError(f"{path} has unsupported type {type(value).__name__}")


@dataclass(frozen=True)
class ResourceLimits:
    wall_seconds: float = 900.0
    cpu_seconds: float = 600.0
    memory_bytes: int = 4 * 1024**3
    output_bytes: int = 32 * 1024**2
    process_count: int = 1

    def __post_init__(self) -> None:
        if not 0.1 <= self.wall_seconds <= 86400:
            raise ProtocolError("wall_seconds must be within 0.1..86400")
        if not 0.1 <= self.cpu_seconds <= 86400:
            raise ProtocolError("cpu_seconds must be within 0.1..86400")
        if not 16 * 1024**2 <= self.memory_bytes <= 1024**4:
            raise ProtocolError("memory_bytes must be within 16 MiB..1 TiB")
        if not 1024 <= self.output_bytes <= 1024**3:
            raise ProtocolError("output_bytes must be within 1 KiB..1 GiB")
        if not 1 <= self.process_count <= 64:
            raise ProtocolError("process_count must be within 1..64")

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class InputArtifact:
    path: str
    sha256: str
    size: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", _relative(self.path, "input path"))
        object.__setattr__(self, "sha256", _digest(self.sha256, "input sha256"))
        if self.size < 0:
            raise ProtocolError("input size cannot be negative")

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class WorkerRequest:
    request_id: str
    job_id: str
    command: tuple[str, ...]
    workspace: str
    inputs: tuple[InputArtifact, ...]
    expected_outputs: tuple[str, ...]
    limits: ResourceLimits
    environment: Mapping[str, str] = field(default_factory=dict)
    protocol_version: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "request_id", _identifier(self.request_id, "request_id"))
        object.__setattr__(self, "job_id", _identifier(self.job_id, "job_id"))
        if self.protocol_version != 1:
            raise ProtocolError(f"unsupported worker protocol version {self.protocol_version}")
        if not self.command or any(not isinstance(item, str) or not item for item in self.command):
            raise ProtocolError("command must be a non-empty argv array")
        if any("\x00" in item for item in self.command):
            raise ProtocolError("command contains NUL")
        object.__setattr__(self, "workspace", _relative(self.workspace, "workspace"))
        paths = [item.path.casefold() for item in self.inputs]
        if len(paths) != len(set(paths)):
            raise ProtocolError("input paths contain case-folded duplicates")
        outputs = tuple(_relative(item, "expected output") for item in self.expected_outputs)
        if len(outputs) != len(set(item.casefold() for item in outputs)):
            raise ProtocolError("expected outputs contain case-folded duplicates")
        object.__setattr__(self, "expected_outputs", outputs)
        env = {}
        for key, value in self.environment.items():
            if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", str(key)):
                raise ProtocolError(f"unsafe environment key {key!r}")
            if str(key).startswith(_CODE_INJECTING_PREFIXES):
                raise ProtocolError(
                    f"environment key {key!r} can load code into the worker and may "
                    f"not come from a request (§21.1); it is host configuration"
                )
            if "\x00" in str(value):
                raise ProtocolError(f"environment {key} contains NUL")
            env[str(key)] = str(value)
        object.__setattr__(self, "environment", env)

    def to_dict(self) -> dict:
        return {
            "protocol_version": self.protocol_version, "request_id": self.request_id,
            "job_id": self.job_id, "command": list(self.command), "workspace": self.workspace,
            "inputs": [item.to_dict() for item in self.inputs],
            "expected_outputs": list(self.expected_outputs),
            "limits": self.limits.to_dict(), "environment": dict(sorted(self.environment.items())),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "WorkerRequest":
        allowed = {
            "protocol_version", "request_id", "job_id", "command", "workspace",
            "inputs", "expected_outputs", "limits", "environment",
        }
        unknown = set(value) - allowed
        if unknown:
            raise ProtocolError(f"unknown request fields: {sorted(unknown)}")
        try:
            return cls(
                protocol_version=int(value.get("protocol_version", 1)),
                request_id=str(value["request_id"]), job_id=str(value["job_id"]),
                command=tuple(value["command"]), workspace=str(value["workspace"]),
                inputs=tuple(InputArtifact(**item) for item in value.get("inputs", ())),
                expected_outputs=tuple(value.get("expected_outputs", ())),
                limits=ResourceLimits(**value.get("limits", {})),
                environment=value.get("environment", {}),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProtocolError(f"invalid worker request: {exc}") from exc


@dataclass(frozen=True)
class OutputArtifact:
    path: str
    sha256: str
    size: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", _relative(self.path, "output path"))
        object.__setattr__(self, "sha256", _digest(self.sha256, "output sha256"))
        if self.size < 0:
            raise ProtocolError("output size cannot be negative")

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class WorkerEvent:
    sequence: int
    event: str
    created_ns: int
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        if self.sequence < 1 or self.created_ns <= 0:
            raise ProtocolError("event sequence and timestamp must be positive")
        object.__setattr__(self, "event", _identifier(self.event, "event"))
        object.__setattr__(self, "payload", _json_value(self.payload, "event payload"))

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class WorkerResult:
    request_id: str
    job_id: str
    state: WorkerState
    returncode: int | None
    started_ns: int
    finished_ns: int
    outputs: tuple[OutputArtifact, ...]
    events: tuple[WorkerEvent, ...]
    stdout_sha256: str
    stderr_sha256: str
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    detail: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "request_id", _identifier(self.request_id, "request_id"))
        object.__setattr__(self, "job_id", _identifier(self.job_id, "job_id"))
        if not self.state.terminal:
            raise ProtocolError("worker result state must be terminal")
        if self.started_ns <= 0 or self.finished_ns < self.started_ns:
            raise ProtocolError("result timestamps are invalid")
        object.__setattr__(self, "stdout_sha256", _digest(self.stdout_sha256, "stdout_sha256"))
        object.__setattr__(self, "stderr_sha256", _digest(self.stderr_sha256, "stderr_sha256"))
        sequences = [item.sequence for item in self.events]
        if sequences != list(range(1, len(sequences) + 1)):
            raise ProtocolError("event sequences must be contiguous from one")

    @property
    def ok(self) -> bool:
        return self.state is WorkerState.SUCCEEDED and self.returncode == 0

    def to_dict(self) -> dict:
        return {
            "protocol_version": 1, "request_id": self.request_id, "job_id": self.job_id,
            "state": self.state.value, "returncode": self.returncode,
            "started_ns": self.started_ns, "finished_ns": self.finished_ns,
            "outputs": [item.to_dict() for item in self.outputs],
            "events": [item.to_dict() for item in self.events],
            "stdout_sha256": self.stdout_sha256, "stderr_sha256": self.stderr_sha256,
            "stdout_truncated": self.stdout_truncated, "stderr_truncated": self.stderr_truncated,
            "detail": self.detail, "ok": self.ok,
        }


# ---------------------------------------------------------------------------
# Shipped-schema projections
# ---------------------------------------------------------------------------
#
# ``Resources/schemas/worker-request.schema.json`` and its result counterpart
# are the *published* contract: they are what an auditor validates, and they
# are deliberately narrower than the in-process dataclasses above (lowercase
# identifiers, integral second counts, separate stdout/stderr byte caps). The
# dataclasses are not redefined to match, because widening the wire format to
# fit an internal type is how a contract stops meaning anything. Instead the
# projection is explicit and one-way, and a test validates its output against
# the shipped schema file.

_SCHEMA_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")


def _schema_identifier(value: object, name: str) -> str:
    text = str(value).casefold().replace("_", "-")
    if not _SCHEMA_ID.fullmatch(text):
        raise ProtocolError(f"{name} cannot be expressed as a schema identifier: {value!r}")
    return text


def capture_block(*, sha256: str, total_bytes: int, text: str, truncated: bool) -> dict:
    """One ``$defs/capture`` object for the worker-result schema."""
    if total_bytes < 0:
        raise ProtocolError("capture total_bytes cannot be negative")
    return {
        "sha256": _digest(sha256, "capture sha256"),
        "total_bytes": int(total_bytes),
        "captured_bytes": len(text.encode("utf-8")),
        "truncated": bool(truncated),
        "text": text,
    }


def schema_request(
    request: WorkerRequest,
    *,
    operation: str,
    arguments: Mapping[str, Any] | None = None,
    stdout_bytes: int | None = None,
    stderr_bytes: int | None = None,
    output_file_limit: int | None = None,
) -> dict:
    """Project a :class:`WorkerRequest` onto ``foamcad.worker-request``."""
    capped = max(1024, min(int(request.limits.output_bytes), 104857600))
    return {
        "format": "foamcad.worker-request",
        "version": 1,
        "request_id": _schema_identifier(request.request_id, "request_id"),
        "operation": _schema_identifier(operation, "operation"),
        "arguments": dict(_json_value(arguments or {}, "arguments")),
        "input_files": [item.to_dict() for item in request.inputs],
        "output_files": list(request.expected_outputs),
        "limits": {
            "wall_seconds": max(1, min(int(round(request.limits.wall_seconds)), 86400)),
            "stdout_bytes": int(stdout_bytes or capped),
            "stderr_bytes": int(stderr_bytes or capped),
            "output_bytes": max(1, int(request.limits.memory_bytes)),
            "output_files": max(1, int(output_file_limit or len(request.expected_outputs) or 1)),
        },
    }


def schema_result(
    result: WorkerResult,
    *,
    stdout: Mapping[str, Any],
    stderr: Mapping[str, Any],
) -> dict:
    """Project a :class:`WorkerResult` onto ``foamcad.worker-result``."""
    if result.ok:
        decision = "pass"
    elif result.state is WorkerState.PROTOCOL_ERROR:
        decision = "incomplete"
    else:
        decision = "fail"
    return {
        "format": "foamcad.worker-result",
        "version": 1,
        "request_id": _schema_identifier(result.request_id, "request_id"),
        "decision": decision,
        "exit_code": result.returncode,
        "duration_ns": max(0, result.finished_ns - result.started_ns),
        "terminated_reason": result.detail or None,
        "outputs": [item.to_dict() for item in result.outputs],
        "stdout": dict(stdout),
        "stderr": dict(stderr),
    }


def encode_message(value: Mapping[str, Any]) -> bytes:
    return (json.dumps(_json_value(value), sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def decode_message(data: bytes, *, maximum: int = 1024 * 1024) -> Mapping[str, Any]:
    if len(data) > maximum:
        raise ProtocolError("protocol message exceeds size limit")
    if not data.endswith(b"\n"):
        raise ProtocolError("protocol message is not newline terminated")
    try:
        value = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ProtocolError(f"invalid protocol JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ProtocolError("protocol message must be an object")
    return value
