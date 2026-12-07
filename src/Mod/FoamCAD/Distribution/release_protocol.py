# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared fail-closed primitives for FoamCAD release-lab evidence.

The release tools deliberately avoid a general workflow dependency.  This
module provides the small common layer they need: canonical JSON identities,
safe rooted paths, atomic durable writes, bounded command execution, schema
markers, evidence references, and strict validation helpers.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable, Mapping, Sequence


class ProtocolError(RuntimeError):
    """Raised when evidence is malformed, ambiguous, or unsafe."""


HEX_SHA256 = re.compile(r"^[0-9a-f]{64}$")
IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{1,127}$")
VERSION = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,127}$")
DECISIONS = frozenset({"pass", "fail", "blocked", "open", "not-applicable"})


def canonical_json(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def digest_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest_value(value: object) -> str:
    return digest_bytes(canonical_json(value))


def digest_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def require_identifier(value: object, field: str = "identifier") -> str:
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ProtocolError(f"{field} must match {IDENTIFIER.pattern}: {value!r}")
    return value


def require_version(value: object, field: str = "version") -> str:
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise ProtocolError(f"{field} is not a bounded version token: {value!r}")
    return value


def require_sha256(value: object, field: str = "sha256") -> str:
    if not isinstance(value, str) or not HEX_SHA256.fullmatch(value):
        raise ProtocolError(f"{field} must be a lowercase SHA-256 digest")
    return value


def require_bool(value: object, field: str) -> bool:
    if type(value) is not bool:
        raise ProtocolError(f"{field} must be boolean")
    return value


def require_int(value: object, field: str, minimum: int = 0, maximum: int = 2**63 - 1) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ProtocolError(f"{field} must be an integer in [{minimum}, {maximum}]")
    return value


def require_text(value: object, field: str, *, minimum: int = 1, maximum: int = 4096) -> str:
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
        raise ProtocolError(f"{field} must contain {minimum}..{maximum} non-blank characters")
    return value.strip()


def require_sequence(value: object, field: str, *, minimum: int = 0, maximum: int = 10000) -> list:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise ProtocolError(f"{field} must be an array with {minimum}..{maximum} entries")
    return value


def require_mapping(value: object, field: str) -> dict:
    if not isinstance(value, dict):
        raise ProtocolError(f"{field} must be an object")
    return value


def reject_unknown(mapping: Mapping, allowed: Iterable[str], field: str = "object") -> None:
    extras = set(mapping) - set(allowed)
    if extras:
        raise ProtocolError(f"{field} has unknown fields: {sorted(extras)}")


def safe_relative(value: object, field: str = "path") -> PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        raise ProtocolError(f"{field} must be a canonical POSIX relative path")
    path = PurePosixPath(value)
    if path.is_absolute() or path.as_posix() != value:
        raise ProtocolError(f"{field} must be canonical and relative: {value!r}")
    if any(part in ("", ".", "..") for part in path.parts):
        raise ProtocolError(f"{field} contains an unsafe segment: {value!r}")
    if re.match(r"^[A-Za-z]:", value):
        raise ProtocolError(f"{field} contains a drive prefix: {value!r}")
    return path


def rooted_path(root: str | Path, relative: object, field: str = "path") -> Path:
    root = Path(root).resolve()
    value = safe_relative(relative, field)
    candidate = root.joinpath(*value.parts).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ProtocolError(f"{field} escapes root: {relative!r}") from exc
    return candidate


def relative_to_root(root: str | Path, path: str | Path, field: str = "path") -> str:
    root = Path(root).resolve()
    path = Path(path).resolve()
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise ProtocolError(f"{field} escapes root: {path}") from exc
    return safe_relative(relative.as_posix(), field).as_posix()


def load_json(path: str | Path, *, expected_format: str = "", maximum_bytes: int = 64 * 1024 * 1024) -> dict:
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ProtocolError(f"JSON evidence is not a regular file: {path}")
    size = path.stat().st_size
    if size > maximum_bytes:
        raise ProtocolError(f"JSON evidence exceeds {maximum_bytes} bytes: {path}")
    try:
        value = json.loads(path.read_text("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ProtocolError(f"cannot load JSON evidence {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ProtocolError(f"JSON evidence must contain an object: {path}")
    if expected_format and value.get("format") != expected_format:
        raise ProtocolError(
            f"evidence format is {value.get('format')!r}, expected {expected_format!r}: {path}"
        )
    return value


def atomic_json(path: str | Path, value: object) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp-{os.getpid()}-{threading.get_ident()}")
    encoded = json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        if hasattr(os, "O_DIRECTORY"):
            descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    finally:
        temporary.unlink(missing_ok=True)
    return path


@dataclass(frozen=True)
class EvidenceReference:
    identifier: str
    path: str
    sha256: str
    size: int
    format: str
    status: str

    @classmethod
    def capture(cls, root: str | Path, path: str | Path, identifier: str = "") -> "EvidenceReference":
        root = Path(root).resolve()
        path = Path(path).resolve()
        value = load_json(path)
        relative = relative_to_root(root, path, "evidence.path")
        identity = identifier or f"{value.get('format', 'json')}:{relative}"
        require_identifier(identity, "evidence.identifier")
        status = value.get("status")
        if status is None:
            status = "pass" if value.get("overall_ok") is True else "unknown"
        if not isinstance(status, str):
            raise ProtocolError("evidence status must be text")
        return cls(identity, relative, digest_file(path), path.stat().st_size, str(value.get("format", "")), status)

    def verify(self, root: str | Path) -> tuple[str, ...]:
        failures = []
        try:
            require_identifier(self.identifier, "evidence.identifier")
            require_sha256(self.sha256, "evidence.sha256")
            path = rooted_path(root, self.path, "evidence.path")
            if path.is_symlink() or not path.is_file():
                failures.append(f"missing regular evidence: {self.path}")
                return tuple(failures)
            if path.stat().st_size != self.size:
                failures.append(f"size mismatch: {self.path}")
            if digest_file(path) != self.sha256:
                failures.append(f"digest mismatch: {self.path}")
            value = load_json(path)
            if self.format and value.get("format") != self.format:
                failures.append(f"format mismatch: {self.path}")
        except ProtocolError as exc:
            failures.append(str(exc))
        return tuple(failures)


@dataclass(frozen=True)
class CommandResult:
    command: tuple[str, ...]
    cwd: str
    returncode: int | None
    timed_out: bool
    started_ns: int
    finished_ns: int
    stdout_bytes: int
    stderr_bytes: int
    stdout_sha256: str
    stderr_sha256: str
    stdout_tail: str
    stderr_tail: str

    @property
    def ok(self) -> bool:
        return not self.timed_out and self.returncode == 0


class _BoundedCapture:
    def __init__(self, limit: int):
        self.limit = limit
        self.data = bytearray()
        self.total = 0
        self.digest = hashlib.sha256()
        self.lock = threading.Lock()

    def consume(self, stream) -> None:
        try:
            while True:
                block = stream.read(65536)
                if not block:
                    break
                with self.lock:
                    self.total += len(block)
                    self.digest.update(block)
                    if self.limit:
                        combined = self.data + block
                        self.data = combined[-self.limit:]
        finally:
            stream.close()

    def text(self) -> str:
        return bytes(self.data).decode("utf-8", errors="replace")


def _kill_process_tree(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def run_command(
    command: Sequence[str], *, cwd: str | Path, environment: Mapping[str, str],
    timeout_s: float, output_limit: int = 4 * 1024 * 1024,
) -> CommandResult:
    if not command or any(not isinstance(item, str) or not item for item in command):
        raise ProtocolError("command must contain non-empty string arguments")
    if not 0.05 <= timeout_s <= 7 * 24 * 3600:
        raise ProtocolError("timeout must be between 0.05 seconds and seven days")
    cwd = Path(cwd).resolve()
    if not cwd.is_dir():
        raise ProtocolError(f"command cwd does not exist: {cwd}")
    started_ns = time.time_ns()
    process = subprocess.Popen(
        list(command), cwd=cwd, env=dict(environment), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        start_new_session=os.name != "nt",
    )
    stdout = _BoundedCapture(output_limit)
    stderr = _BoundedCapture(output_limit)
    threads = (
        threading.Thread(target=stdout.consume, args=(process.stdout,), daemon=True),
        threading.Thread(target=stderr.consume, args=(process.stderr,), daemon=True),
    )
    for thread in threads:
        thread.start()
    timed_out = False
    try:
        process.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_process_tree(process)
        process.wait(timeout=30)
    for thread in threads:
        thread.join(timeout=30)
    finished_ns = time.time_ns()
    return CommandResult(
        tuple(command), str(cwd), process.returncode, timed_out, started_ns, finished_ns,
        stdout.total, stderr.total, stdout.digest.hexdigest(), stderr.digest.hexdigest(),
        stdout.text(), stderr.text(),
    )


def clean_environment(overrides: Mapping[str, str] | None = None) -> dict[str, str]:
    allow = {
        "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
        "PYTHONHOME", "PYTHONPATH", "PYTHONNOUSERSITE", "QT_PLUGIN_PATH",
        "QT_QPA_PLATFORM_PLUGIN_PATH", "LANG", "LC_ALL", "NUMBER_OF_PROCESSORS",
    }
    result = {}
    for key, value in os.environ.items():
        if key.upper() in allow:
            result[key.upper()] = value
    for key, value in (overrides or {}).items():
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise ProtocolError(f"invalid environment name: {key!r}")
        if not isinstance(value, str) or "\x00" in value:
            raise ProtocolError(f"invalid environment value for {key}")
        result[key.upper()] = value
    result.setdefault("PYTHONHASHSEED", "0")
    result.setdefault("TZ", "UTC")
    return result


def summarize_failures(items: Iterable[str], limit: int = 1000) -> list[str]:
    unique = []
    seen = set()
    for item in items:
        text = str(item).strip()
        if text and text not in seen:
            seen.add(text)
            unique.append(text[:4096])
        if len(unique) >= limit:
            break
    return unique


def validate_digest_set(records: Sequence[Mapping], *, path_field: str = "path") -> tuple[str, ...]:
    failures = []
    paths = set()
    for index, record in enumerate(records):
        try:
            mapping = require_mapping(record, f"records[{index}]")
            path = safe_relative(mapping.get(path_field), f"records[{index}].{path_field}")
            alias = path.as_posix().casefold()
            if alias in paths:
                failures.append(f"duplicate case-insensitive path: {path}")
            paths.add(alias)
            require_sha256(mapping.get("sha256"), f"records[{index}].sha256")
            require_int(mapping.get("size"), f"records[{index}].size")
        except ProtocolError as exc:
            failures.append(str(exc))
    return tuple(failures)
