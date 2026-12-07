# SPDX-License-Identifier: LGPL-2.1-or-later
"""Worker registration, capability matching, health, and workspace custody."""

from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Mapping, Sequence

from .control import CampaignSnapshot, CampaignSpec, ControlError, TaskState, verify
from .model import Decision, digest_file, digest_value, identifier, relative_path, sha256_text, utc_ns, unique


class WorkerState(str, Enum):
    AVAILABLE = "available"
    BUSY = "busy"
    DRAINING = "draining"
    OFFLINE = "offline"
    QUARANTINED = "quarantined"


@dataclass(frozen=True)
class WorkerIdentity:
    worker_id: str
    host_id: str
    environment_sha256: str
    platform: str
    architecture: str
    capabilities: tuple[str, ...]
    tool_digests: tuple[tuple[str, str], ...]
    workspace_root: str
    clean_boot: bool
    external: bool
    registered_ns: int

    def __post_init__(self) -> None:
        for field in ("worker_id", "host_id"):
            object.__setattr__(self, field, identifier(getattr(self, field), field_name=field))
        object.__setattr__(self, "environment_sha256", sha256_text(self.environment_sha256))
        if not self.platform.strip() or not self.architecture.strip():
            raise ControlError("worker platform and architecture are required")
        capabilities = unique(self.capabilities, what="worker capabilities")
        for capability in capabilities:
            identifier(capability, field_name="worker capability")
        object.__setattr__(self, "capabilities", capabilities)
        names = unique((item[0] for item in self.tool_digests), what="worker tools")
        normalized = []
        for name, digest in self.tool_digests:
            normalized.append((identifier(name, field_name="tool name"), sha256_text(digest, field_name="tool digest")))
        object.__setattr__(self, "tool_digests", tuple(normalized))
        root = Path(self.workspace_root)
        if not root.is_absolute():
            raise ControlError("worker workspace root must be absolute")
        if self.registered_ns <= 0:
            raise ControlError("worker registration time must be positive")

    @property
    def identity_sha256(self) -> str:
        return digest_value(asdict(self))


@dataclass(frozen=True)
class WorkerHeartbeat:
    worker_id: str
    identity_sha256: str
    state: WorkerState
    active_lease_sha256: str
    free_bytes: int
    load_percent: float
    observed_ns: int
    message: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "worker_id", identifier(self.worker_id))
        object.__setattr__(self, "identity_sha256", sha256_text(self.identity_sha256))
        if self.active_lease_sha256:
            object.__setattr__(self, "active_lease_sha256", sha256_text(self.active_lease_sha256))
        if self.free_bytes < 0 or not 0 <= self.load_percent <= 100 or self.observed_ns <= 0:
            raise ControlError("worker heartbeat resources or timestamp are invalid")
        if self.state is WorkerState.BUSY and not self.active_lease_sha256:
            raise ControlError("busy worker heartbeat requires an active lease")
        if self.state is not WorkerState.BUSY and self.active_lease_sha256:
            raise ControlError("non-busy worker must not report an active lease")


@dataclass(frozen=True)
class WorkerPolicy:
    heartbeat_ttl_seconds: int = 120
    minimum_free_bytes: int = 5 * 1024 * 1024 * 1024
    maximum_load_percent: float = 90.0
    require_clean_boot_for_external: bool = True
    allowed_platforms: tuple[str, ...] = ("Windows", "Linux", "Darwin")

    def __post_init__(self) -> None:
        if not 10 <= self.heartbeat_ttl_seconds <= 3600:
            raise ControlError("heartbeat TTL must be between ten seconds and one hour")
        if self.minimum_free_bytes < 0 or not 0 <= self.maximum_load_percent <= 100:
            raise ControlError("worker resource policy is invalid")
        object.__setattr__(self, "allowed_platforms", unique(self.allowed_platforms, what="allowed worker platforms"))


def evaluate_worker(
    identity: WorkerIdentity,
    heartbeat: WorkerHeartbeat,
    policy: WorkerPolicy,
    *,
    now_ns: int | None = None,
) -> dict:
    now_ns = now_ns or utc_ns()
    failures = []
    incomplete = []
    if heartbeat.worker_id != identity.worker_id:
        failures.append("heartbeat belongs to another worker")
    if heartbeat.identity_sha256 != identity.identity_sha256:
        failures.append("worker identity changed after registration")
    if identity.platform not in policy.allowed_platforms:
        failures.append(f"worker platform is not allowed: {identity.platform}")
    age_ns = now_ns - heartbeat.observed_ns
    if age_ns < 0:
        failures.append("worker heartbeat is in the future")
    elif age_ns > policy.heartbeat_ttl_seconds * 1_000_000_000:
        incomplete.append("worker heartbeat is stale")
    if heartbeat.free_bytes < policy.minimum_free_bytes:
        incomplete.append("worker has insufficient free space")
    if heartbeat.load_percent > policy.maximum_load_percent:
        incomplete.append("worker load exceeds scheduling policy")
    if heartbeat.state in {WorkerState.OFFLINE, WorkerState.DRAINING}:
        incomplete.append(f"worker is {heartbeat.state.value}")
    if heartbeat.state is WorkerState.QUARANTINED:
        failures.append("worker is quarantined")
    decision = Decision.FAIL if failures else Decision.INCOMPLETE if incomplete else Decision.PASS
    return {
        "format": "foamcad.closure-worker-evaluation",
        "version": 1,
        "worker_id": identity.worker_id,
        "identity_sha256": identity.identity_sha256,
        "state": heartbeat.state.value,
        "failures": failures,
        "incomplete": incomplete,
        "decision": decision.value,
        "created_ns": now_ns,
    }


def compatible_tasks(
    spec: CampaignSpec,
    snapshot: CampaignSnapshot,
    identity: WorkerIdentity,
    heartbeat: WorkerHeartbeat,
    policy: WorkerPolicy | None = None,
    *,
    now_ns: int | None = None,
) -> tuple[dict, ...]:
    now_ns = now_ns or utc_ns()
    policy = policy or WorkerPolicy()
    verify(spec, snapshot)
    evaluation = evaluate_worker(identity, heartbeat, policy, now_ns=now_ns)
    if evaluation["decision"] != "pass" or heartbeat.state is not WorkerState.AVAILABLE:
        return ()
    capabilities = set(identity.capabilities)
    matches = []
    order = {task_id: index for index, task_id in enumerate(spec.topological_order())}
    for record in snapshot.records:
        if record.state is not TaskState.READY:
            continue
        task = spec.task(record.task_id)
        missing = sorted(set(task.capabilities) - capabilities)
        if missing:
            continue
        if task.external and not identity.external:
            continue
        if task.external and policy.require_clean_boot_for_external and not identity.clean_boot:
            continue
        matches.append({
            "task_id": task.task_id,
            "title": task.title,
            "stage": task.stage,
            "external": task.external,
            "manual": task.manual,
            "timeout_seconds": task.timeout_seconds,
            "topological_index": order[task.task_id],
            "capabilities": list(task.capabilities),
        })
    return tuple(sorted(matches, key=lambda item: (item["manual"], item["external"], item["topological_index"], item["task_id"])))


class WorkspaceCustodian:
    """Creates task workspaces and quarantines rather than deletes failures."""

    def __init__(self, identity: WorkerIdentity):
        self.identity = identity
        self.root = Path(identity.workspace_root).resolve()
        self.active = self.root / "active"
        self.completed = self.root / "completed"
        self.quarantine = self.root / "quarantine"

    def initialize(self) -> None:
        if self.root.is_symlink():
            raise ControlError("worker workspace root must not be a symlink")
        for path in (self.active, self.completed, self.quarantine):
            path.mkdir(parents=True, exist_ok=True)

    def allocate(self, lease_sha256: str) -> Path:
        lease_sha256 = sha256_text(lease_sha256, field_name="lease sha256")
        self.initialize()
        destination = self.active / lease_sha256
        if destination.exists():
            raise ControlError(f"lease workspace already exists: {destination}")
        temporary = Path(tempfile.mkdtemp(prefix=f".{lease_sha256}.", dir=str(self.active)))
        try:
            for name in ("input", "work", "output", "logs"):
                (temporary / name).mkdir()
            (temporary / "LEASE").write_text(lease_sha256 + "\n", "ascii")
            os.replace(temporary, destination)
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)
        return destination

    def locate(self, lease_sha256: str) -> Path:
        lease_sha256 = sha256_text(lease_sha256, field_name="lease sha256")
        path = (self.active / lease_sha256).resolve()
        if path.parent != self.active.resolve() or path.is_symlink() or not path.is_dir():
            raise ControlError(f"active lease workspace is missing or unsafe: {lease_sha256}")
        marker = path / "LEASE"
        if marker.read_text("ascii").strip() != lease_sha256:
            raise ControlError("lease workspace marker mismatch")
        return path

    def finish(self, lease_sha256: str, *, successful: bool, reason: str = "") -> Path:
        path = self.locate(lease_sha256)
        target_root = self.completed if successful else self.quarantine
        suffix = "" if successful else f"-{digest_value(reason)[:12]}"
        destination = target_root / f"{lease_sha256}{suffix}"
        if destination.exists():
            raise ControlError(f"workspace custody destination exists: {destination}")
        os.replace(path, destination)
        return destination

    def inventory(self) -> dict:
        self.initialize()
        records = []
        failures = []
        for state, root in (("active", self.active), ("completed", self.completed), ("quarantine", self.quarantine)):
            for path in sorted(root.iterdir()):
                if path.is_symlink() or not path.is_dir():
                    failures.append(f"unsafe workspace entry: {path}")
                    continue
                files = []
                for item in sorted(path.rglob("*")):
                    if item.is_symlink():
                        failures.append(f"workspace contains symlink: {item}")
                    elif item.is_file():
                        files.append({"path": item.relative_to(path).as_posix(), "size": item.stat().st_size, "sha256": digest_file(item)})
                records.append({"state": state, "name": path.name, "files": files})
        return {
            "format": "foamcad.closure-workspace-inventory",
            "version": 1,
            "worker_id": self.identity.worker_id,
            "identity_sha256": self.identity.identity_sha256,
            "records": records,
            "failures": failures,
            "decision": "pass" if not failures else "fail",
            "created_ns": utc_ns(),
        }

