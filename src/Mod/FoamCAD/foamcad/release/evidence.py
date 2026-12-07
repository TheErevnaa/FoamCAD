# SPDX-License-Identifier: LGPL-2.1-or-later
"""Content-addressed, revision-bound release evidence.

The store is intentionally append-only.  Records are immutable JSON leaves;
an index names them and commits to their ordered metadata.  Verification
re-hashes both leaf bytes and the index body, detects untracked JSON, and
ensures every promotable record carries identical clean provenance.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from .model import (
    EvidenceRef,
    Provenance,
    ReleaseDataError,
    atomic_json,
    canonical_bytes,
    digest_file,
    digest_value,
    identifier,
    load_json,
    relative_path,
    sha256_text,
    utc_ns,
)


FORMAT = "foamcad.evidence-index"
VERSION = 1


class EvidenceError(ReleaseDataError):
    """The evidence store is incomplete or has been altered."""


@dataclass(frozen=True)
class VerificationIssue:
    code: str
    subject: str
    detail: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class VerificationReport:
    root: str
    records: int
    verified: int
    index_sha256: str
    provenance_identities: tuple[str, ...]
    promotable: bool
    issues: tuple[VerificationIssue, ...]

    @property
    def ok(self) -> bool:
        return not self.issues

    def to_dict(self) -> dict:
        return {
            **asdict(self),
            "ok": self.ok,
            "issues": [item.to_dict() for item in self.issues],
        }


def _record_body(
    evidence_id: str,
    format_name: str,
    version: int,
    payload: Any,
    provenance: Provenance,
    created_ns: int,
) -> dict:
    return {
        "format": format_name,
        "version": version,
        "evidence_id": evidence_id,
        "created_ns": created_ns,
        "provenance": provenance.to_dict(),
        "payload": payload,
    }


class EvidenceStore:
    """Append-only evidence directory with one canonical index."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.records_dir = self.root / "records"
        self.index_path = self.root / "index.json"

    def initialize(self) -> None:
        self.records_dir.mkdir(parents=True, exist_ok=True)
        if not self.index_path.exists():
            self._write_index([])

    def _load_index(self) -> dict:
        if not self.index_path.is_file():
            raise EvidenceError(f"evidence index does not exist: {self.index_path}")
        value = load_json(self.index_path)
        if not isinstance(value, dict):
            raise EvidenceError("evidence index must be a JSON object")
        if value.get("format") != FORMAT or value.get("version") != VERSION:
            raise EvidenceError(
                f"unsupported evidence index {value.get('format')!r} v{value.get('version')!r}"
            )
        records = value.get("records")
        if not isinstance(records, list):
            raise EvidenceError("evidence index records must be a list")
        expected = value.get("records_sha256")
        actual = digest_value(records)
        if expected != actual:
            raise EvidenceError("evidence index record digest does not match its body")
        return value

    def _write_index(self, records: list[dict]) -> None:
        ids = [item.get("evidence_id") for item in records]
        if len(ids) != len(set(ids)):
            raise EvidenceError("evidence index contains duplicate IDs")
        records = sorted(records, key=lambda item: item["evidence_id"])
        atomic_json(
            self.index_path,
            {
                "format": FORMAT,
                "version": VERSION,
                "updated_ns": utc_ns(),
                "records": records,
                "records_sha256": digest_value(records),
            },
        )

    def add(
        self,
        evidence_id: str,
        *,
        format_name: str,
        version: int,
        payload: Any,
        provenance: Provenance,
        created_ns: int | None = None,
    ) -> EvidenceRef:
        self.initialize()
        evidence_id = identifier(evidence_id)
        format_name = identifier(format_name, field_name="format_name")
        if version < 1:
            raise EvidenceError("record version must be >= 1")
        index = self._load_index()
        if any(item["evidence_id"] == evidence_id for item in index["records"]):
            raise EvidenceError(f"evidence ID already exists: {evidence_id}")
        body = _record_body(
            evidence_id,
            format_name,
            version,
            payload,
            provenance,
            created_ns or utc_ns(),
        )
        body["record_sha256"] = digest_value(body)
        filename = f"{evidence_id}.json"
        path = self.records_dir / filename
        if path.exists():
            raise EvidenceError(f"record path already exists but is not indexed: {path}")
        atomic_json(path, body)
        reference = EvidenceRef(
            evidence_id=evidence_id,
            path=relative_path(path.relative_to(self.root)),
            sha256=digest_file(path),
            format=format_name,
            version=version,
            provenance_identity=provenance.identity,
        )
        self._write_index([*index["records"], reference.to_dict()])
        return reference

    def get(self, evidence_id: str) -> dict:
        evidence_id = identifier(evidence_id)
        index = self._load_index()
        entries = [item for item in index["records"] if item["evidence_id"] == evidence_id]
        if not entries:
            raise KeyError(evidence_id)
        entry = EvidenceRef(**entries[0])
        path = self.root / entry.path
        if digest_file(path) != entry.sha256:
            raise EvidenceError(f"record bytes changed after indexing: {evidence_id}")
        return load_json(path)

    def references(self) -> tuple[EvidenceRef, ...]:
        return tuple(EvidenceRef(**item) for item in self._load_index()["records"])

    def seal(self, path: Path, *, campaign_id: str) -> dict:
        report = self.verify(require_clean=True, reject_untracked=True)
        if not report.ok or not report.promotable:
            raise EvidenceError("only a complete clean evidence store can be sealed")
        value = {
            "format": "foamcad.evidence-seal",
            "version": 1,
            "campaign_id": identifier(campaign_id),
            "created_ns": utc_ns(),
            "index_sha256": digest_file(self.index_path),
            "records": [item.to_dict() for item in self.references()],
            "records_root_sha256": digest_value(
                [(item.evidence_id, item.sha256) for item in self.references()]
            ),
            "provenance_identity": report.provenance_identities[0],
        }
        value["seal_sha256"] = digest_value(value)
        atomic_json(path, value)
        return value

    def verify(
        self, *, require_clean: bool = False, reject_untracked: bool = True
    ) -> VerificationReport:
        issues: list[VerificationIssue] = []
        try:
            index = self._load_index()
        except EvidenceError as exc:
            return VerificationReport(
                root=str(self.root), records=0, verified=0, index_sha256="",
                provenance_identities=(), promotable=False,
                issues=(VerificationIssue("INDEX_INVALID", "index.json", str(exc)),),
            )
        references: list[EvidenceRef] = []
        identities: set[str] = set()
        clean_flags: list[bool] = []
        verified = 0
        for position, raw in enumerate(index["records"]):
            try:
                reference = EvidenceRef(**raw)
                references.append(reference)
            except (TypeError, ReleaseDataError) as exc:
                issues.append(VerificationIssue("REFERENCE_INVALID", str(position), str(exc)))
                continue
            path = (self.root / reference.path).resolve()
            try:
                path.relative_to(self.root)
            except ValueError:
                issues.append(
                    VerificationIssue("PATH_ESCAPE", reference.evidence_id, reference.path)
                )
                continue
            if not path.is_file():
                issues.append(
                    VerificationIssue("RECORD_MISSING", reference.evidence_id, reference.path)
                )
                continue
            actual = digest_file(path)
            if actual != reference.sha256:
                issues.append(
                    VerificationIssue(
                        "BYTE_DIGEST_MISMATCH", reference.evidence_id,
                        f"expected {reference.sha256}, got {actual}",
                    )
                )
                continue
            try:
                body = load_json(path)
                claimed = body.pop("record_sha256")
                if claimed != digest_value(body):
                    raise EvidenceError("record body digest mismatch")
                if body.get("evidence_id") != reference.evidence_id:
                    raise EvidenceError("record evidence_id differs from index")
                if body.get("format") != reference.format or body.get("version") != reference.version:
                    raise EvidenceError("record format/version differs from index")
                provenance = Provenance.from_dict(body["provenance"])
                if provenance.identity != reference.provenance_identity:
                    raise EvidenceError("record provenance identity differs from index")
                identities.add(provenance.identity)
                clean_flags.append(provenance.promotable)
                verified += 1
            except (KeyError, TypeError, ReleaseDataError) as exc:
                issues.append(
                    VerificationIssue("RECORD_INVALID", reference.evidence_id, str(exc))
                )
        if len(identities) > 1:
            issues.append(
                VerificationIssue(
                    "MIXED_PROVENANCE", "records", f"found {len(identities)} identities"
                )
            )
        if require_clean and (not clean_flags or not all(clean_flags)):
            issues.append(
                VerificationIssue("DIRTY_PROVENANCE", "records", "clean promotable provenance required")
            )
        if reject_untracked and self.records_dir.exists():
            indexed = {Path(item.path).as_posix() for item in references}
            actual = {
                path.relative_to(self.root).as_posix()
                for path in self.records_dir.rglob("*.json")
            }
            for extra in sorted(actual - indexed):
                issues.append(VerificationIssue("UNTRACKED_RECORD", extra, "JSON is not indexed"))
        promotable = (
            verified == len(references)
            and len(identities) == 1
            and bool(clean_flags)
            and all(clean_flags)
            and not issues
        )
        return VerificationReport(
            root=str(self.root), records=len(index["records"]), verified=verified,
            index_sha256=digest_file(self.index_path),
            provenance_identities=tuple(sorted(identities)), promotable=promotable,
            issues=tuple(issues),
        )


def verify_seal(store_root: Path, seal_path: Path) -> tuple[bool, tuple[str, ...]]:
    errors: list[str] = []
    try:
        seal = load_json(seal_path)
        claimed = seal.pop("seal_sha256")
        if claimed != digest_value(seal):
            errors.append("seal body digest mismatch")
        store = EvidenceStore(store_root)
        if seal.get("index_sha256") != digest_file(store.index_path):
            errors.append("indexed evidence changed after seal")
        references = store.references()
        root = digest_value([(item.evidence_id, item.sha256) for item in references])
        if seal.get("records_root_sha256") != root:
            errors.append("record Merkle-style root differs from seal")
        if seal.get("records") != [item.to_dict() for item in references]:
            errors.append("sealed record list differs from store")
    except (KeyError, TypeError, OSError, ReleaseDataError) as exc:
        errors.append(str(exc))
    return not errors, tuple(errors)
