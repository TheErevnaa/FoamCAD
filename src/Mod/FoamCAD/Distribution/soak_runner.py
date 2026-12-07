# SPDX-License-Identifier: LGPL-2.1-or-later
"""Bounded repetition, determinism, and crash-free release soak evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable


class SoakError(RuntimeError):
    pass


@dataclass(frozen=True)
class SoakSpec:
    name: str
    command: tuple[str, ...]
    repetitions: int = 3
    timeout_s: float = 600.0
    expected_markers: tuple[str, ...] = ()
    forbidden_markers: tuple[str, ...] = ("[FAIL]", "Traceback (most recent call last)")
    normalize_patterns: tuple[str, ...] = ()
    artifact_globs: tuple[str, ...] = ()
    stdout_limit: int = 8 * 1024**2
    stderr_limit: int = 8 * 1024**2
    require_deterministic_output: bool = True
    require_deterministic_artifacts: bool = True

    @classmethod
    def from_dict(cls, raw: dict) -> "SoakSpec":
        allowed = set(cls.__dataclass_fields__)
        extras = set(raw) - allowed
        if extras:
            raise SoakError(f"unknown soak spec fields: {sorted(extras)}")
        if not isinstance(raw.get("name"), str) or not raw["name"]:
            raise SoakError("soak spec needs a non-empty name")
        if not isinstance(raw.get("command"), list) or not raw["command"]:
            raise SoakError("soak command must be a non-empty string array")
        values = dict(raw)
        for key in ("command", "expected_markers", "forbidden_markers", "normalize_patterns", "artifact_globs"):
            if key in values:
                if not isinstance(values[key], list) or not all(isinstance(item, str) for item in values[key]):
                    raise SoakError(f"{key} must be a string array")
                values[key] = tuple(values[key])
        spec = cls(**values)
        if not 1 <= spec.repetitions <= 10_000:
            raise SoakError("repetitions must be between 1 and 10,000")
        if not 0.1 <= spec.timeout_s <= 86_400:
            raise SoakError("timeout_s must be between 0.1 and 86,400")
        if spec.stdout_limit < 1024 or spec.stderr_limit < 1024:
            raise SoakError("log limits must be at least 1 KiB")
        return spec


class _BoundedCapture:
    def __init__(self, stream, limit: int):
        self.stream = stream
        self.limit = limit
        self.data = bytearray()
        self.total = 0
        self.truncated = False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def join(self):
        self.thread.join(timeout=10)

    def _run(self):
        while True:
            chunk = self.stream.read(64 * 1024)
            if not chunk:
                break
            self.total += len(chunk)
            remaining = self.limit - len(self.data)
            if remaining > 0:
                self.data.extend(chunk[:remaining])
            if len(chunk) > remaining:
                self.truncated = True

    def text(self) -> str:
        return bytes(self.data).decode("utf-8", errors="replace")


def _kill_tree(process: subprocess.Popen) -> None:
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


def _normalize(text: str, patterns: Iterable[str], workspace: Path) -> str:
    value = text.replace("\r\n", "\n").replace("\r", "\n")
    value = value.replace(str(workspace), "<WORKSPACE>").replace(str(workspace).replace("\\", "/"), "<WORKSPACE>")
    for pattern in patterns:
        try:
            value = re.sub(pattern, "<NORMALIZED>", value, flags=re.MULTILINE)
        except re.error as exc:
            raise SoakError(f"invalid normalization pattern {pattern!r}: {exc}") from exc
    return "\n".join(line.rstrip() for line in value.splitlines()).strip() + "\n"


def _artifact_record(workspace: Path, globs: Iterable[str]) -> tuple[dict, ...]:
    paths = set()
    for pattern in globs:
        paths.update(path for path in workspace.glob(pattern) if path.is_file())
    records = []
    for path in sorted(paths):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        records.append({
            "path": path.relative_to(workspace).as_posix(),
            "size": path.stat().st_size,
            "sha256": digest,
        })
    return tuple(records)


def _digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _base_environment(workspace: Path, inherited: dict[str, str] | None = None) -> dict[str, str]:
    source = os.environ if inherited is None else inherited
    allow = (
        "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
        "PYTHONHOME", "PYTHONPATH", "PYTHONNOUSERSITE", "QT_PLUGIN_PATH",
        "QT_QPA_PLATFORM_PLUGIN_PATH", "LANG", "LC_ALL",
    )
    environment = {key: source[key] for key in allow if key in source}
    environment.update({
        "FOAMCAD_SOAK_WORKSPACE": str(workspace),
        "FOAMCAD_SOAK_MODE": "1",
        "PYTHONHASHSEED": "0",
        "TZ": "UTC",
    })
    return environment


def run_once(
    spec: SoakSpec,
    index: int,
    root: Path,
    environment: dict[str, str] | None = None,
    variables: dict[str, str] | None = None,
) -> dict:
    workspace = root / f"run-{index:05d}"
    workspace.mkdir(parents=True, exist_ok=False)
    replacements = {"workspace": str(workspace), "index": str(index), **(variables or {})}
    command = []
    for item in spec.command:
        value = item
        for key, replacement in replacements.items():
            value = value.replace("{" + key + "}", replacement)
        unresolved = re.findall(r"\{[A-Za-z_][A-Za-z0-9_]*\}", value)
        if unresolved:
            raise SoakError(f"unresolved command variables: {unresolved}")
        command.append(value)
    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    started = time.monotonic()
    process = subprocess.Popen(
        command,
        cwd=workspace,
        env=_base_environment(workspace, environment),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
        start_new_session=os.name != "nt",
    )
    assert process.stdout is not None and process.stderr is not None
    stdout = _BoundedCapture(process.stdout, spec.stdout_limit)
    stderr = _BoundedCapture(process.stderr, spec.stderr_limit)
    stdout.start()
    stderr.start()
    timed_out = False
    try:
        returncode = process.wait(timeout=spec.timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(process)
        returncode = process.wait(timeout=30)
    stdout.join()
    stderr.join()
    process.stdout.close()
    process.stderr.close()
    wall_time = time.monotonic() - started
    stdout_text = stdout.text()
    stderr_text = stderr.text()
    combined = stdout_text + "\n" + stderr_text
    missing = [marker for marker in spec.expected_markers if marker not in combined]
    forbidden = [marker for marker in spec.forbidden_markers if marker in combined]
    normalized = _normalize(combined, spec.normalize_patterns, workspace)
    artifacts = _artifact_record(workspace, spec.artifact_globs)
    failures = []
    if timed_out:
        failures.append("timeout")
    if returncode != 0:
        failures.append(f"returncode={returncode}")
    if missing:
        failures.append(f"missing markers: {missing}")
    if forbidden:
        failures.append(f"forbidden markers: {forbidden}")
    if stdout.truncated or stderr.truncated:
        failures.append("log limit exceeded")
    return {
        "index": index,
        "command": command,
        "workspace": str(workspace),
        "pid": process.pid,
        "returncode": returncode,
        "timed_out": timed_out,
        "wall_time_s": wall_time,
        "stdout_bytes": stdout.total,
        "stderr_bytes": stderr.total,
        "stdout_truncated": stdout.truncated,
        "stderr_truncated": stderr.truncated,
        "normalized_output_sha256": hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
        "artifact_set_sha256": _digest(artifacts),
        "artifacts": list(artifacts),
        "missing_markers": missing,
        "forbidden_markers": forbidden,
        "failures": failures,
        "ok": not failures,
        "output_tail": "\n".join(combined.splitlines()[-80:]),
    }


def run_soak(
    spec: SoakSpec,
    output_root: str | Path,
    environment: dict[str, str] | None = None,
    variables: dict[str, str] | None = None,
) -> dict:
    output_root = Path(output_root).resolve()
    output_root.mkdir(parents=True, exist_ok=False)
    started_ns = time.time_ns()
    runs = []
    for index in range(1, spec.repetitions + 1):
        runs.append(run_once(spec, index, output_root, environment, variables))
    output_digests = {item["normalized_output_sha256"] for item in runs}
    artifact_digests = {item["artifact_set_sha256"] for item in runs}
    deterministic_output = len(output_digests) <= 1
    deterministic_artifacts = len(artifact_digests) <= 1
    failures = []
    if not all(item["ok"] for item in runs):
        failures.append("one or more repetitions failed")
    if spec.require_deterministic_output and not deterministic_output:
        failures.append("normalized output differs between repetitions")
    if spec.require_deterministic_artifacts and not deterministic_artifacts:
        failures.append("artifact sets differ between repetitions")
    durations = [item["wall_time_s"] for item in runs]
    result = {
        "format": "foamcad.soak-evidence",
        "version": 1,
        "spec": asdict(spec),
        "started_ns": started_ns,
        "finished_ns": time.time_ns(),
        "runs": runs,
        "summary": {
            "repetitions": len(runs),
            "passed": sum(item["ok"] for item in runs),
            "failed": sum(not item["ok"] for item in runs),
            "crashes": sum(item["returncode"] not in (0, None) for item in runs),
            "timeouts": sum(item["timed_out"] for item in runs),
            "deterministic_output": deterministic_output,
            "deterministic_artifacts": deterministic_artifacts,
            "min_wall_time_s": min(durations),
            "max_wall_time_s": max(durations),
            "mean_wall_time_s": sum(durations) / len(durations),
        },
        "failures": failures,
        "status": "pass" if not failures else "fail",
    }
    evidence = output_root / "soak-evidence.json"
    evidence.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", "utf-8")
    return result


def load_spec(path: Path) -> SoakSpec:
    try:
        raw = json.loads(path.read_text("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SoakError(f"cannot read soak spec {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise SoakError("soak spec must be a JSON object")
    return SoakSpec.from_dict(raw)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repetitions", type=int)
    parser.add_argument("--variable", action="append", default=[], metavar="NAME=VALUE")
    parser.add_argument(
        "--environment", action="append", default=[], metavar="NAME=VALUE",
        help="explicit child environment entry (record secrets only outside checked-in specs)",
    )
    args = parser.parse_args(argv)
    spec = load_spec(args.spec)
    if args.repetitions is not None:
        spec = SoakSpec(**{**asdict(spec), "repetitions": args.repetitions})
    variables = {}
    for assignment in args.variable:
        if "=" not in assignment:
            raise SoakError(f"--variable requires NAME=VALUE: {assignment!r}")
        name, value = assignment.split("=", 1)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise SoakError(f"invalid variable name: {name!r}")
        variables[name] = value
    environment = dict(os.environ)
    for assignment in args.environment:
        if "=" not in assignment:
            raise SoakError(f"--environment requires NAME=VALUE: {assignment!r}")
        name, value = assignment.split("=", 1)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise SoakError(f"invalid environment name: {name!r}")
        # Windows environment keys are case-insensitive, but Python can receive
        # duplicate spellings from process launchers.  Remove every alias so the
        # explicitly supplied value is the only value passed to CreateProcess.
        for existing in tuple(environment):
            if existing.casefold() == name.casefold():
                del environment[existing]
        environment[name] = value
    result = run_soak(spec, args.output, environment=environment, variables=variables)
    print(
        f"soak {spec.name}: {result['status']} "
        f"({result['summary']['passed']}/{result['summary']['repetitions']})"
    )
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
