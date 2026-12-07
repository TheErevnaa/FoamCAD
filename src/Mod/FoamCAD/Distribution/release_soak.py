# SPDX-License-Identifier: LGPL-2.1-or-later
"""Checkpointed release-duration soak orchestration and resource guardrails."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import signal
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

try:
    from release_protocol import (
        ProtocolError, atomic_json, clean_environment, digest_file, digest_value,
        load_json, summarize_failures,
    )
except ImportError:
    from .release_protocol import (
        ProtocolError, atomic_json, clean_environment, digest_file, digest_value,
        load_json, summarize_failures,
    )


class ReleaseSoakError(RuntimeError):
    pass


@dataclass(frozen=True)
class SoakPolicy:
    name: str
    qualification_class: str
    command: tuple[str, ...]
    duration_s: int
    cycle_timeout_s: int
    minimum_cycles: int
    maximum_failures: int
    sample_interval_s: float
    max_working_set_bytes: int
    max_handle_count: int
    max_child_count: int
    require_deterministic_artifacts: bool
    artifact_globs: tuple[str, ...]
    expected_markers: tuple[str, ...]
    forbidden_markers: tuple[str, ...]
    output_limit_bytes: int

    @classmethod
    def from_dict(cls, value: dict) -> "SoakPolicy":
        allowed = {
            "name", "qualification_class", "command", "duration_s", "cycle_timeout_s", "minimum_cycles",
            "maximum_failures", "sample_interval_s", "max_working_set_bytes",
            "max_handle_count", "max_child_count", "require_deterministic_artifacts",
            "artifact_globs", "expected_markers", "forbidden_markers", "output_limit_bytes",
        }
        extras = set(value) - allowed
        if extras:
            raise ReleaseSoakError(f"unknown soak policy fields: {sorted(extras)}")
        name = str(value.get("name", "release-soak")).strip()
        command = value.get("command")
        if not isinstance(command, list) or not command or not all(isinstance(item, str) and item for item in command):
            raise ReleaseSoakError("command must be a non-empty string array")
        policy = cls(
            name=name,
            qualification_class=str(value.get("qualification_class", "test")),
            command=tuple(command),
            duration_s=int(value.get("duration_s", 8 * 3600)),
            cycle_timeout_s=int(value.get("cycle_timeout_s", 900)),
            minimum_cycles=int(value.get("minimum_cycles", 50)),
            maximum_failures=int(value.get("maximum_failures", 0)),
            sample_interval_s=float(value.get("sample_interval_s", 1.0)),
            max_working_set_bytes=int(value.get("max_working_set_bytes", 8 * 1024**3)),
            max_handle_count=int(value.get("max_handle_count", 10000)),
            max_child_count=int(value.get("max_child_count", 32)),
            require_deterministic_artifacts=bool(value.get("require_deterministic_artifacts", True)),
            artifact_globs=tuple(value.get("artifact_globs", ())),
            expected_markers=tuple(value.get("expected_markers", ())),
            forbidden_markers=tuple(value.get("forbidden_markers", ("Traceback (most recent call last)", "[FAIL]"))),
            output_limit_bytes=int(value.get("output_limit_bytes", 8 * 1024 * 1024)),
        )
        if not 1 <= policy.duration_s <= 30 * 24 * 3600:
            raise ReleaseSoakError("duration_s must be between 1 second and 30 days")
        if not 1 <= policy.cycle_timeout_s <= 7 * 24 * 3600:
            raise ReleaseSoakError("cycle_timeout_s must be between 1 second and 7 days")
        if not 1 <= policy.minimum_cycles <= 1_000_000:
            raise ReleaseSoakError("minimum_cycles must be between 1 and 1000000")
        if not 0 <= policy.maximum_failures <= policy.minimum_cycles:
            raise ReleaseSoakError("maximum_failures is invalid")
        if not 0.05 <= policy.sample_interval_s <= 3600:
            raise ReleaseSoakError("sample_interval_s is invalid")
        if policy.qualification_class not in {"test", "preflight", "release"}:
            raise ReleaseSoakError("qualification_class must be test, preflight, or release")
        if policy.qualification_class == "release" and (
            policy.duration_s < 8 * 3600 or policy.minimum_cycles < 50
        ):
            raise ReleaseSoakError("release-class soak requires at least 8 hours and 50 cycles")
        return policy


class _Capture:
    def __init__(self, limit: int):
        self.limit = limit
        self.data = bytearray()
        self.total = 0
        self.sha = hashlib.sha256()

    def read(self, stream):
        try:
            for block in iter(lambda: stream.read(65536), b""):
                self.total += len(block)
                self.sha.update(block)
                self.data = (self.data + block)[-self.limit:]
        finally:
            stream.close()

    def text(self):
        return self.data.decode("utf-8", errors="replace")


def _windows_process_metrics(pid: int) -> dict:
    """Read bounded process metrics with PowerShell-free native APIs when possible."""
    if os.name != "nt":
        status = Path(f"/proc/{pid}/status")
        values = {}
        if status.is_file():
            for line in status.read_text("utf-8", errors="replace").splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    values[key] = value.strip()
        rss_match = re.match(r"(\d+)", values.get("VmRSS", "0"))
        children = Path(f"/proc/{pid}/task/{pid}/children")
        child_count = len(children.read_text().split()) if children.is_file() else 0
        handles = len(list(Path(f"/proc/{pid}/fd").iterdir())) if Path(f"/proc/{pid}/fd").is_dir() else 0
        return {
            "working_set_bytes": int(rss_match.group(1)) * 1024 if rss_match else 0,
            "handle_count": handles,
            "child_count": child_count,
        }
    try:
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        PROCESS_VM_READ = 0x0010
        handle = ctypes.windll.kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid
        )
        if not handle:
            return {"working_set_bytes": 0, "handle_count": 0, "child_count": 0}
        try:
            count = wintypes.DWORD()
            ctypes.windll.kernel32.GetProcessHandleCount(handle, ctypes.byref(count))

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                ]
            memory = PROCESS_MEMORY_COUNTERS()
            memory.cb = ctypes.sizeof(memory)
            ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(memory), memory.cb)
            return {
                "working_set_bytes": int(memory.WorkingSetSize),
                "handle_count": int(count.value),
                "child_count": 0,
            }
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return {"working_set_bytes": 0, "handle_count": 0, "child_count": 0}


def _kill(process: subprocess.Popen):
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


def _replace(command: tuple[str, ...], variables: dict[str, str], workspace: Path, index: int) -> list[str]:
    replacements = {"workspace": str(workspace), "index": str(index), **variables}
    result = []
    for item in command:
        value = item
        for key, replacement in replacements.items():
            value = value.replace("{" + key + "}", replacement)
        unresolved = re.findall(r"\{[A-Za-z_][A-Za-z0-9_]*\}", value)
        if unresolved:
            raise ReleaseSoakError(f"unresolved command variables: {unresolved}")
        result.append(value)
    return result


def _artifacts(workspace: Path, patterns: tuple[str, ...]) -> list[dict]:
    paths = set()
    for pattern in patterns:
        paths.update(path for path in workspace.glob(pattern) if path.is_file() and not path.is_symlink())
    return [
        {
            "path": path.relative_to(workspace).as_posix(),
            "size": path.stat().st_size,
            "sha256": digest_file(path),
        }
        for path in sorted(paths)
    ]


def run_cycle(
    policy: SoakPolicy, root: Path, index: int, variables: dict[str, str],
    environment: dict[str, str], stop_at_ns: int,
) -> dict:
    workspace = root / "cycles" / f"cycle-{index:06d}"
    workspace.mkdir(parents=True, exist_ok=False)
    command = _replace(policy.command, variables, workspace, index)
    cycle_environment = dict(environment)
    cycle_environment["FOAMCAD_SOAK_WORKSPACE"] = str(workspace)
    cycle_environment["FOAMCAD_SOAK_CYCLE"] = str(index)
    stdout, stderr = _Capture(policy.output_limit_bytes), _Capture(policy.output_limit_bytes)
    started_ns = time.time_ns()
    process = subprocess.Popen(
        command, cwd=workspace, env=cycle_environment, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        start_new_session=os.name != "nt",
    )
    threads = (
        threading.Thread(target=stdout.read, args=(process.stdout,), daemon=True),
        threading.Thread(target=stderr.read, args=(process.stderr,), daemon=True),
    )
    for thread in threads:
        thread.start()
    samples = []
    timed_out = False
    limit_violation = ""
    # Duration controls when a new cycle may start.  A cycle already admitted
    # at the campaign boundary receives its full per-cycle timeout; killing it
    # merely because the wall-clock target was reached would create a false
    # soak failure on every healthy campaign.
    deadline = started_ns + policy.cycle_timeout_s * 1_000_000_000
    while process.poll() is None:
        now = time.time_ns()
        if now >= deadline:
            timed_out = True
            _kill(process)
            break
        metrics = _windows_process_metrics(process.pid)
        sample = {"time_ns": now, **metrics}
        samples.append(sample)
        if metrics["working_set_bytes"] > policy.max_working_set_bytes:
            limit_violation = "working-set limit exceeded"
        elif metrics["handle_count"] > policy.max_handle_count:
            limit_violation = "handle-count limit exceeded"
        elif metrics["child_count"] > policy.max_child_count:
            limit_violation = "child-count limit exceeded"
        if limit_violation:
            _kill(process)
            break
        time.sleep(min(policy.sample_interval_s, max(0.01, (deadline - now) / 1e9)))
    try:
        process.wait(timeout=30)
    except subprocess.TimeoutExpired:
        _kill(process)
        process.wait(timeout=30)
    for thread in threads:
        thread.join(timeout=30)
    combined = stdout.text() + "\n" + stderr.text()
    missing = [marker for marker in policy.expected_markers if marker not in combined]
    forbidden = [marker for marker in policy.forbidden_markers if marker in combined]
    artifacts = _artifacts(workspace, policy.artifact_globs)
    failures = []
    if process.returncode != 0:
        failures.append(f"returncode={process.returncode}")
    if timed_out:
        failures.append("cycle timed out or reached campaign deadline")
    if limit_violation:
        failures.append(limit_violation)
    if missing:
        failures.append(f"missing markers: {missing}")
    if forbidden:
        failures.append(f"forbidden markers: {forbidden}")
    if policy.artifact_globs and not artifacts:
        failures.append("no required artifacts were produced")
    result = {
        "index": index,
        "command": command,
        "workspace": str(workspace),
        "started_ns": started_ns,
        "finished_ns": time.time_ns(),
        "returncode": process.returncode,
        "timed_out": timed_out,
        "limit_violation": limit_violation,
        "stdout_bytes": stdout.total,
        "stderr_bytes": stderr.total,
        "stdout_sha256": stdout.sha.hexdigest(),
        "stderr_sha256": stderr.sha.hexdigest(),
        "output_tail": combined[-policy.output_limit_bytes:],
        "samples": samples,
        "sample_summary": {
            "count": len(samples),
            "peak_working_set_bytes": max((item["working_set_bytes"] for item in samples), default=0),
            "peak_handle_count": max((item["handle_count"] for item in samples), default=0),
            "peak_child_count": max((item["child_count"] for item in samples), default=0),
        },
        "artifacts": artifacts,
        "artifact_set_sha256": digest_value(artifacts),
        "missing_markers": missing,
        "forbidden_markers": forbidden,
        "failures": failures,
        "status": "pass" if not failures else "fail",
    }
    atomic_json(workspace / "cycle-evidence.json", result)
    return result


def _checkpoint(root: Path) -> dict:
    path = root / "soak-checkpoint.json"
    if not path.is_file():
        return {"completed": 0, "cycles": [], "artifact_sha256": ""}
    value = load_json(path, expected_format="foamcad.release-soak-checkpoint")
    if not isinstance(value.get("cycles"), list):
        raise ReleaseSoakError("checkpoint cycles must be an array")
    return value


#: Files whose contents ARE the system under test. A soak measures one build's
#: behaviour over time, so if any of these changes the run is measuring two
#: builds and cannot say which produced which cycle.
_SUT_GLOBS = ("foamcad/**/*.py", "Host/*.py", "Test/qualification_soak_probe.py")


def system_under_test_digest(root: Path) -> str:
    """A digest over the code the soak is exercising.

    A release soak's entire claim is "this build ran N cycles without
    failing". The claim is void if the build changed while it ran, and until
    this existed nothing noticed: a run reported 4735 consecutive clean cycles
    while two of its own modules were rebuilt underneath it, 48 and 80 minutes
    in. Every cycle passed, the checkpoint looked healthy, and the evidence was
    worthless -- the worst combination, because it reads as a strong result.

    The binary is not enough to watch. FoamCAD's operations are Python that
    `cmake --build` copies into the build tree, so the executable's timestamp
    can sit still while the code it loads is replaced wholesale.
    """
    digest = hashlib.sha256()
    for pattern in _SUT_GLOBS:
        for path in sorted(root.glob(pattern)):
            if not path.is_file():
                continue
            digest.update(path.relative_to(root).as_posix().encode("utf-8"))
            digest.update(path.read_bytes())
    return digest.hexdigest()


def run_soak(
    policy: SoakPolicy, output: str | Path, *, variables: dict[str, str] | None = None,
    environment: dict[str, str] | None = None, resume: bool = False,
    source_root: str | Path | None = None,
) -> dict:
    output = Path(output).resolve()
    if output.exists() and any(output.iterdir()) and not resume:
        raise ReleaseSoakError(f"soak output must be new or --resume: {output}")
    output.mkdir(parents=True, exist_ok=True)
    variables = variables or {}
    environment = clean_environment(environment)
    checkpoint = _checkpoint(output) if resume else {"completed": 0, "cycles": [], "artifact_sha256": ""}
    cycles = checkpoint["cycles"]
    started_ns = int(checkpoint.get("started_ns") or time.time_ns())
    stop_at_ns = started_ns + policy.duration_s * 1_000_000_000
    index = int(checkpoint.get("completed", 0)) + 1

    sut_root = Path(source_root).resolve() if source_root else Path(__file__).resolve().parent.parent
    sut_digest = system_under_test_digest(sut_root)
    # On resume, the build must be the one the earlier cycles ran against.
    # Resuming across a rebuild would splice two builds into one record.
    prior_sut = checkpoint.get("sut_sha256") or ""
    sut_changed_at = list(checkpoint.get("sut_changed_at") or [])
    if prior_sut and prior_sut != sut_digest:
        sut_changed_at.append({"cycle": len(cycles), "from": prior_sut, "to": sut_digest})

    while time.time_ns() < stop_at_ns or len(cycles) < policy.minimum_cycles:
        cycle = run_cycle(policy, output, index, variables, environment, stop_at_ns)
        cycles.append(cycle)
        # Re-read per cycle, not once at the start. A change is only evidence
        # if it is noticed at the cycle it happened, so the record can say
        # which cycles belong to which build instead of voiding the whole run.
        current_sut = system_under_test_digest(sut_root)
        if current_sut != sut_digest:
            sut_changed_at.append({"cycle": len(cycles), "from": sut_digest, "to": current_sut})
            sut_digest = current_sut
        checkpoint = {
            "format": "foamcad.release-soak-checkpoint", "version": 1,
            "policy_sha256": digest_value(asdict(policy)), "started_ns": started_ns,
            "updated_ns": time.time_ns(), "completed": len(cycles), "cycles": cycles,
            "artifact_sha256": cycle["artifact_set_sha256"],
            "sut_sha256": sut_digest, "sut_changed_at": sut_changed_at,
        }
        atomic_json(output / "soak-checkpoint.json", checkpoint)
        index += 1
        if len(cycles) >= policy.minimum_cycles and time.time_ns() >= stop_at_ns:
            break
    failures = []
    failed = [cycle for cycle in cycles if cycle["status"] != "pass"]
    if len(failed) > policy.maximum_failures:
        failures.append(f"{len(failed)} cycle failures exceed maximum {policy.maximum_failures}")
    artifact_sets = {cycle["artifact_set_sha256"] for cycle in cycles if cycle["status"] == "pass"}
    if policy.require_deterministic_artifacts and len(artifact_sets) != 1:
        failures.append(f"artifact sets are not deterministic: {sorted(artifact_sets)}")
    elapsed_s = (time.time_ns() - started_ns) / 1e9
    if elapsed_s < policy.duration_s:
        failures.append(f"elapsed duration {elapsed_s:.3f}s is below required {policy.duration_s}s")
    if len(cycles) < policy.minimum_cycles:
        failures.append("minimum cycle count was not reached")
    if sut_changed_at:
        # Blocking, not a warning. A soak whose subject changed mid-run has not
        # measured one build N times; it has measured several builds a few
        # times each, and no amount of clean cycles rescues that.
        where = ", ".join(str(entry["cycle"]) for entry in sut_changed_at)
        failures.append(
            f"the system under test changed during the run (after cycle(s) {where}); "
            f"this run measures more than one build and cannot serve as release evidence"
        )
    result = {
        "format": "foamcad.release-soak", "version": 1,
        "policy": asdict(policy), "policy_sha256": digest_value(asdict(policy)),
        # The identity of what was measured, beside the measurement itself.
        "sut_sha256": sut_digest, "sut_changed_at": sut_changed_at,
        "started_ns": started_ns, "finished_ns": time.time_ns(),
        "cycles": cycles,
        "summary": {
            "required_duration_s": policy.duration_s, "elapsed_s": elapsed_s,
            "minimum_cycles": policy.minimum_cycles, "completed_cycles": len(cycles),
            "passed_cycles": sum(cycle["status"] == "pass" for cycle in cycles),
            "failed_cycles": len(failed),
            "peak_working_set_bytes": max((cycle["sample_summary"]["peak_working_set_bytes"] for cycle in cycles), default=0),
            "peak_handle_count": max((cycle["sample_summary"]["peak_handle_count"] for cycle in cycles), default=0),
            "deterministic_artifacts": len(artifact_sets) == 1,
        },
        "failures": summarize_failures(failures),
        "status": "pass" if not failures else "fail",
    }
    result["soak_sha256"] = digest_value({key: value for key, value in result.items() if key not in {"started_ns", "finished_ns"}})
    atomic_json(output / "release-soak.json", result)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--variable", action="append", default=[])
    parser.add_argument("--environment", action="append", default=[])
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    policy = SoakPolicy.from_dict(load_json(args.policy))
    variables, environment = {}, {}
    for collection, destination, label in (
        (args.variable, variables, "variable"), (args.environment, environment, "environment")
    ):
        for assignment in collection:
            if "=" not in assignment:
                raise ReleaseSoakError(f"{label} requires NAME=VALUE")
            name, value = assignment.split("=", 1)
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                raise ReleaseSoakError(f"invalid {label} name: {name!r}")
            destination[name] = value
    result = run_soak(policy, args.output, variables=variables, environment=environment, resume=args.resume)
    print(
        f"release soak: {result['status']} "
        f"({result['summary']['passed_cycles']}/{result['summary']['completed_cycles']}, "
        f"{result['summary']['elapsed_s']:.1f}s)"
    )
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
