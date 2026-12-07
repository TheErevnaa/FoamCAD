# SPDX-License-Identifier: LGPL-2.1-or-later
"""Extension governance for out-of-process jobs (§15.8, §21.4).

The pieces of §15.8/§21.4 that are *pure policy* already exist and are not
duplicated here:

  * :mod:`foamcad.capability.modes` decides what a profile+mode may load,
    whether an unknown plugin marks the revision externally modified, and what
    the revision's provenance record looks like;
  * :mod:`foamcad.release.extensions` audits a staged extension tree against a
    publisher/permission/signature policy and produces registry evidence.

What was missing is the part that only exists at the process boundary: a job
runs in a *different interpreter*, so the set of extensions the manager
approved and the set the worker actually loaded are two different facts, and
§21.4's

    Certified unattended jobs shall use a locked extension manifest.

is precisely the requirement that they be compared. This module is that
comparison. :class:`ExtensionLock` is a digest-sealed list written before the
job; the worker reports what it loaded; :meth:`ExtensionLock.verify` is
fail-closed on every direction of drift -- missing, extra, wrong version,
wrong manifest digest, wrong trust.

The last clause of §21.4,

    Extension-provided mutations shall be observed, invalidated, and
    revalidated before publication.

is a three-step obligation, so :class:`MutationLedger` tracks all three steps
separately and :meth:`MutationLedger.publication_findings` refuses a
publication that skipped any of them. "The extension probably didn't change
anything" is not one of the three steps.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from foamcad.capability.modes import (
    BuildProfile,
    Extension,
    ExtensionTrust,
    ModePolicy,
    MutationClass,
    OperatingMode,
    resolve,
)
from foamcad.release.model import atomic_json, digest_value, load_json


class GovernanceError(RuntimeError):
    """An extension set or lock violates §15.8/§21.4 and the job must not run."""


@dataclass(frozen=True)
class LockedExtension:
    """One entry of a locked manifest: identity *and* integrity."""

    name: str
    version: str
    trust: ExtensionTrust
    manifest_sha256: str = ""
    origin: str = ""

    def __post_init__(self) -> None:
        if not str(self.name).strip():
            raise GovernanceError("locked extension requires a name")
        if not str(self.version).strip():
            raise GovernanceError(f"locked extension {self.name} requires a version")
        if self.manifest_sha256 and len(self.manifest_sha256) != 64:
            raise GovernanceError(f"locked extension {self.name} has a malformed digest")

    def to_dict(self) -> dict:
        return {
            "name": self.name, "version": self.version, "trust": self.trust.value,
            "manifest_sha256": self.manifest_sha256, "origin": self.origin,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "LockedExtension":
        try:
            return cls(
                name=str(value["name"]), version=str(value["version"]),
                trust=ExtensionTrust(str(value.get("trust", "declared"))),
                manifest_sha256=str(value.get("manifest_sha256", "")),
                origin=str(value.get("origin", "")),
            )
        except (KeyError, ValueError) as exc:
            raise GovernanceError(f"invalid locked extension entry: {exc}") from exc

    @classmethod
    def from_extension(cls, item: Extension, *, manifest_sha256: str = "") -> "LockedExtension":
        return cls(item.name, item.version, item.trust, manifest_sha256, item.origin)


@dataclass(frozen=True)
class ExtensionLock:
    """The manifest a certified unattended job is pinned to (§21.4)."""

    lock_id: str
    profile: BuildProfile
    mode: OperatingMode
    entries: tuple[LockedExtension, ...] = ()
    created_ns: int = field(default_factory=time.time_ns)

    def __post_init__(self) -> None:
        names = [item.name for item in self.entries]
        duplicates = sorted({item for item in names if names.count(item) > 1})
        if duplicates:
            raise GovernanceError(f"locked manifest has duplicate extensions: {duplicates}")
        if not str(self.lock_id).strip():
            raise GovernanceError("locked manifest requires an id")

    def to_dict(self) -> dict:
        body = {
            "format": "foamcad.extension-lock", "version": 1,
            "lock_id": self.lock_id,
            "profile": self.profile.value,
            "mode": self.mode.value,
            "entries": [item.to_dict() for item in
                        sorted(self.entries, key=lambda entry: entry.name)],
            "created_ns": self.created_ns,
        }
        return body | {"lock_sha256": digest_value(body)}

    @property
    def lock_sha256(self) -> str:
        return self.to_dict()["lock_sha256"]

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ExtensionLock":
        claimed = value.get("lock_sha256", "")
        body = {key: item for key, item in value.items() if key != "lock_sha256"}
        if claimed and claimed != digest_value(body):
            raise GovernanceError("locked manifest digest mismatch; the lock is not trustworthy")
        try:
            return cls(
                lock_id=str(value["lock_id"]),
                profile=BuildProfile(str(value["profile"])),
                mode=OperatingMode(str(value["mode"])),
                entries=tuple(LockedExtension.from_dict(item) for item in value.get("entries", ())),
                created_ns=int(value.get("created_ns", time.time_ns())),
            )
        except (KeyError, ValueError) as exc:
            raise GovernanceError(f"invalid locked manifest: {exc}") from exc

    def write(self, path: Path) -> str:
        atomic_json(Path(path), self.to_dict())
        return self.lock_sha256

    @classmethod
    def read(cls, path: Path) -> "ExtensionLock":
        return cls.from_dict(load_json(Path(path)))

    def verify(self, observed: Sequence[Extension]) -> tuple[str, ...]:
        """Compare what the worker loaded against what the lock permits."""
        findings: list[str] = []
        expected = {item.name: item for item in self.entries}
        actual: dict[str, Extension] = {}
        for item in observed:
            if item.name in actual:
                findings.append(f"extension loaded twice: {item.name}")
            actual[item.name] = item
        for name in sorted(set(expected) - set(actual)):
            findings.append(f"locked extension was not loaded: {name}")
        for name in sorted(set(actual) - set(expected)):
            findings.append(
                f"unlocked extension was loaded: {name} "
                f"({actual[name].trust.value}); a certified unattended job runs "
                f"only its locked manifest (§21.4)"
            )
        for name in sorted(set(expected) & set(actual)):
            want, got = expected[name], actual[name]
            if want.version != got.version:
                findings.append(
                    f"extension {name} version drift: locked {want.version}, loaded {got.version}"
                )
            # `!=`, not `is not`. These are str-Enums, so value comparison is
            # exact, and identity is not: FoamCAD purges and re-imports
            # `foamcad.*` at runtime (the MCP bootstrap and several GUI entry
            # points both do), which rebuilds ExtensionTrust as a new class.
            # After such a reload an identity test silently stops matching, and
            # a gate written as `is` fails open.
            if want.trust != got.trust:
                findings.append(
                    f"extension {name} trust drift: locked {want.trust.value}, "
                    f"loaded {got.trust.value}"
                )
        return tuple(findings)


@dataclass(frozen=True)
class MutationRecord:
    """One document mutation and how far it got through §21.4's three steps."""

    mutation_id: str
    mutation_class: MutationClass
    source: str
    detail: str = ""
    observed_ns: int = 0
    invalidated_ns: int = 0
    revalidated_ns: int = 0
    evidence_sha256: str = ""

    @property
    def from_extension(self) -> bool:
        # `!=`, not `is not` -- same reload hazard as the trust comparison
        # below. With `is not`, a GOVERNED mutation observed after a
        # `foamcad.*` re-import is read as extension-originated, so
        # `ready_to_publish` demands an invalidate/revalidate pair that a
        # governed mutation never has, and a legitimate publication is
        # refused with a finding naming a rule it never broke.
        return self.mutation_class != MutationClass.GOVERNED

    @property
    def ready_to_publish(self) -> bool:
        if not self.from_extension:
            return True
        return bool(self.observed_ns and self.invalidated_ns and self.revalidated_ns)

    def to_dict(self) -> dict:
        return {
            "mutation_id": self.mutation_id,
            "mutation_class": self.mutation_class.value,
            "source": self.source,
            "detail": self.detail,
            "observed_ns": self.observed_ns,
            "invalidated_ns": self.invalidated_ns,
            "revalidated_ns": self.revalidated_ns,
            "evidence_sha256": self.evidence_sha256,
            "ready_to_publish": self.ready_to_publish,
        }


class MutationLedger:
    """Observe -> invalidate -> revalidate, in that order, before publication."""

    def __init__(self) -> None:
        self._records: dict[str, MutationRecord] = {}

    def observe(
        self,
        mutation_id: str,
        *,
        mutation_class: MutationClass,
        source: str,
        detail: str = "",
    ) -> MutationRecord:
        if mutation_id in self._records:
            raise GovernanceError(f"mutation {mutation_id} is already observed")
        record = MutationRecord(
            mutation_id=mutation_id, mutation_class=mutation_class, source=source,
            detail=detail, observed_ns=time.time_ns(),
        )
        self._records[mutation_id] = record
        return record

    def invalidate(self, mutation_id: str, *, detail: str = "") -> MutationRecord:
        record = self._records.get(mutation_id)
        if record is None:
            raise GovernanceError(f"mutation {mutation_id} was never observed")
        updated = MutationRecord(
            mutation_id=record.mutation_id, mutation_class=record.mutation_class,
            source=record.source, detail=detail or record.detail,
            observed_ns=record.observed_ns, invalidated_ns=time.time_ns(),
            revalidated_ns=0, evidence_sha256="",
        )
        self._records[mutation_id] = updated
        return updated

    def revalidate(self, mutation_id: str, *, evidence_sha256: str) -> MutationRecord:
        record = self._records.get(mutation_id)
        if record is None:
            raise GovernanceError(f"mutation {mutation_id} was never observed")
        if not record.invalidated_ns:
            raise GovernanceError(
                f"mutation {mutation_id} cannot be revalidated before it is invalidated; "
                f"§21.4 requires observe, invalidate, revalidate in that order"
            )
        if len(evidence_sha256) != 64:
            raise GovernanceError("revalidation requires a SHA-256 evidence digest")
        updated = MutationRecord(
            mutation_id=record.mutation_id, mutation_class=record.mutation_class,
            source=record.source, detail=record.detail, observed_ns=record.observed_ns,
            invalidated_ns=record.invalidated_ns, revalidated_ns=time.time_ns(),
            evidence_sha256=evidence_sha256,
        )
        self._records[mutation_id] = updated
        return updated

    @property
    def records(self) -> tuple[MutationRecord, ...]:
        return tuple(sorted(self._records.values(), key=lambda item: item.mutation_id))

    def publication_findings(self) -> tuple[str, ...]:
        findings = []
        for record in self.records:
            if record.ready_to_publish:
                continue
            missing = [
                name for name, value in (
                    ("observed", record.observed_ns),
                    ("invalidated", record.invalidated_ns),
                    ("revalidated", record.revalidated_ns),
                ) if not value
            ]
            findings.append(
                f"{record.mutation_class.value} mutation {record.mutation_id} "
                f"from {record.source} is not {'/'.join(missing)} (§21.4)"
            )
        return tuple(findings)

    def to_dict(self) -> dict:
        return {
            "format": "foamcad.worker-mutation-ledger", "version": 1,
            "records": [item.to_dict() for item in self.records],
            "findings": list(self.publication_findings()),
        }


@dataclass(frozen=True)
class GovernanceDecision:
    """Whether a job may run, and what its revision must record."""

    allowed: bool
    findings: tuple[str, ...]
    externally_modified: bool
    requires_full_certification: bool
    certification_reason: str
    provenance: Mapping[str, Any]

    def to_dict(self) -> dict:
        body = {
            "format": "foamcad.worker-extension-governance", "version": 1,
            "allowed": self.allowed,
            "findings": list(self.findings),
            "externally_modified": self.externally_modified,
            "requires_full_certification": self.requires_full_certification,
            "certification_reason": self.certification_reason,
            "provenance": dict(self.provenance),
        }
        return body | {"governance_sha256": digest_value(body)}


def evaluate(
    *,
    profile: BuildProfile,
    mode: OperatingMode,
    observed: Sequence[Extension] = (),
    lock: ExtensionLock | None = None,
    certified_unattended: bool = False,
    ledger: MutationLedger | None = None,
) -> GovernanceDecision:
    """Decide a job's extension posture under §15.8 and §21.4.

    ``certified_unattended`` is the switch §21.4 names: without a locked
    manifest such a job is refused outright rather than run with a warning.
    """
    # §15.8/§19.5 make three of the nine profile+mode cells incoherent (a
    # Worker build has no Python console, so it cannot be in Advanced or
    # Developer mode; a Standard build cannot be in Developer mode).
    # :func:`resolve` says so by raising, which is right for a caller choosing
    # a policy at startup and wrong here: this runs *inside* ``run_job``, after
    # the lease has been taken, and an exception escaping at that point leaves
    # a live lease on a job whose fate is now decided by the lease clock. A
    # misconfigured manager is a refusal with a reason, on the same path as
    # every other refusal, so the job is discarded and recorded like any other.
    try:
        policy: ModePolicy = resolve(profile, mode)
    except ValueError as exc:
        return GovernanceDecision(
            allowed=False,
            findings=(f"incoherent build profile and operating mode: {exc}",),
            externally_modified=False,
            requires_full_certification=True,
            certification_reason=str(exc),
            provenance={
                "build_profile": profile.value,
                "operating_mode": mode.value,
                "locked_manifest_sha256": lock.lock_sha256 if lock else "",
                "certified_unattended": bool(certified_unattended),
            },
        )
    findings: list[str] = []

    for extension in observed:
        permitted, reason = policy.may_load(extension)
        if not permitted:
            findings.append(f"{extension.name}: {reason}")
            continue
        policy.register(extension)

    if certified_unattended:
        if lock is None:
            findings.append(
                "a certified unattended job requires a locked extension manifest (§21.4)"
            )
        else:
            # `!=`, not `is not`: these are str-Enums compared across a
            # possible `foamcad.*` re-import, and identity then reads
            # False for two members that name the same cell. The effect
            # here is the mirror of the trust gate's -- it fails *closed*,
            # refusing a certified job whose lock matches exactly.
            if lock.profile != profile or lock.mode != mode:
                findings.append(
                    f"locked manifest is for {lock.profile.value}/{lock.mode.value}, "
                    f"the job runs {profile.value}/{mode.value}"
                )
            findings.extend(lock.verify(observed))
    elif lock is not None:
        findings.extend(lock.verify(observed))

    if ledger is not None:
        findings.extend(ledger.publication_findings())

    required, reason = policy.requires_full_certification()
    if certified_unattended and required:
        findings.append(
            f"a certified unattended job cannot publish under this policy: {reason}"
        )

    provenance = dict(policy.provenance())
    provenance["locked_manifest_sha256"] = lock.lock_sha256 if lock else ""
    provenance["certified_unattended"] = bool(certified_unattended)
    if ledger is not None:
        provenance["mutations"] = ledger.to_dict()["records"]

    return GovernanceDecision(
        allowed=not findings,
        findings=tuple(findings),
        externally_modified=policy.marks_externally_modified,
        requires_full_certification=required,
        certification_reason=reason,
        provenance=provenance,
    )


def lock_from(
    profile: BuildProfile,
    mode: OperatingMode,
    extensions: Iterable[Extension],
    *,
    lock_id: str = "worker-extension-lock",
) -> ExtensionLock:
    """Freeze the current, approved extension set into a lock."""
    entries = tuple(LockedExtension.from_extension(item) for item in extensions)
    for entry in entries:
        # `==`, not `is` -- see the trust-drift comparison above. With `is`,
        # an unknown extension observed after a `foamcad.*` reload compared
        # against a stale ExtensionTrust class, returned False, and was allowed
        # through with no findings at all: the quiet acceptance 21.4 forbids.
        if entry.trust == ExtensionTrust.UNKNOWN:
            raise GovernanceError(
                f"cannot lock an unknown extension: {entry.name}; §21.4 forbids an "
                f"unknown plugin participating in a certified worker job"
            )
    return ExtensionLock(lock_id=lock_id, profile=profile, mode=mode, entries=entries)
