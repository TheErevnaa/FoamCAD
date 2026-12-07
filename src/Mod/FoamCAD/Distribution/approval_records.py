# SPDX-License-Identifier: LGPL-2.1-or-later
"""Validate named, scoped, digest-bound release authority decisions."""

from __future__ import annotations

import argparse
import base64
import json
import re
import subprocess
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from release_protocol import (
        ProtocolError, atomic_json, canonical_json, digest_file, digest_value,
        load_json, require_bool, require_identifier, require_mapping,
        require_sequence, require_sha256, require_text, summarize_failures,
    )
except ImportError:
    from .release_protocol import (
        ProtocolError, atomic_json, canonical_json, digest_file, digest_value,
        load_json, require_bool, require_identifier, require_mapping,
        require_sequence, require_sha256, require_text, summarize_failures,
    )


class ApprovalError(RuntimeError):
    pass


REQUIRED_AUTHORITIES = (
    "product-lead", "architect", "qa", "release", "security", "licensing",
)
ALLOWED_DECISIONS = frozenset({"approve", "reject"})
ALLOWED_SIGNATURES = frozenset({"authenticode-catalog", "minisign", "gpg", "organizational-attestation"})


@dataclass(frozen=True)
class Authority:
    role: str
    identity: str
    organization: str
    contact: str
    independence_group: str


@dataclass(frozen=True)
class ScopeReference:
    identifier: str
    path: str
    sha256: str
    format: str
    status: str


@dataclass(frozen=True)
class Signature:
    method: str
    signer_fingerprint: str
    signature: str
    timestamp: str
    timestamp_authority: str
    verification_command: tuple[str, ...]


def _time(value: object, field: str) -> datetime:
    text = require_text(value, field, maximum=64)
    try:
        result = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ProtocolError(f"{field} must be ISO-8601") from exc
    if result.tzinfo is None:
        raise ProtocolError(f"{field} must include timezone")
    return result.astimezone(timezone.utc)


def _authority(raw: dict) -> Authority:
    return Authority(
        require_text(raw.get("role"), "authority.role", maximum=64),
        require_text(raw.get("identity"), "authority.identity", maximum=256),
        require_text(raw.get("organization"), "authority.organization", maximum=256),
        require_text(raw.get("contact"), "authority.contact", maximum=320),
        require_identifier(raw.get("independence_group"), "authority.independence_group"),
    )


def _scope(root: Path, raw: dict, index: int) -> tuple[ScopeReference, list[str]]:
    failures = []
    identifier = require_identifier(raw.get("identifier"), f"scope[{index}].identifier")
    relative = require_text(raw.get("path"), f"scope[{index}].path", maximum=32768)
    if "\\" in relative or relative.startswith("/") or ".." in Path(relative).parts:
        raise ProtocolError(f"scope[{index}].path must be a safe relative path")
    expected = require_sha256(raw.get("sha256"), f"scope[{index}].sha256")
    path = (root / relative).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError as exc:
        raise ProtocolError(f"scope[{index}].path escapes approval root") from exc
    if path.is_symlink() or not path.is_file():
        failures.append(f"scope evidence missing or linked: {relative}")
    else:
        actual = digest_file(path)
        if actual != expected:
            failures.append(f"scope evidence digest mismatch: {relative}")
        try:
            value = load_json(path)
            expected_format = str(raw.get("format", ""))
            expected_status = str(raw.get("status", ""))
            if expected_format and value.get("format") != expected_format:
                failures.append(f"scope format mismatch: {relative}")
            observed_status = value.get("status") or ("pass" if value.get("overall_ok") is True else "unknown")
            if expected_status and observed_status != expected_status:
                failures.append(f"scope status mismatch: {relative}")
        except ProtocolError as exc:
            failures.append(str(exc))
    return ScopeReference(
        identifier, relative, expected, str(raw.get("format", "")), str(raw.get("status", ""))
    ), failures


def signing_payload(record: dict) -> bytes:
    excluded = {"signature", "record_sha256", "created_ns"}
    return canonical_json({key: value for key, value in record.items() if key not in excluded})


def _signature(raw: dict) -> Signature:
    method = require_text(raw.get("method"), "signature.method", maximum=64)
    if method not in ALLOWED_SIGNATURES:
        raise ProtocolError(f"unsupported signature method: {method}")
    fingerprint = require_text(raw.get("signer_fingerprint"), "signature.signer_fingerprint", minimum=16, maximum=256)
    signature = require_text(raw.get("signature"), "signature.signature", minimum=16, maximum=65536)
    timestamp = require_text(raw.get("timestamp"), "signature.timestamp", maximum=64)
    _time(timestamp, "signature.timestamp")
    authority = require_text(raw.get("timestamp_authority"), "signature.timestamp_authority", maximum=2048)
    command = tuple(raw.get("verification_command", ()))
    if not command or not all(isinstance(item, str) and item for item in command):
        raise ProtocolError("signature.verification_command must be a non-empty string array")
    return Signature(method, fingerprint, signature, timestamp, authority, command)


def verify_external_signature(record: dict, signature: Signature, root: Path) -> tuple[bool, str]:
    """Run a tightly templated verifier; organizational attestation stays external."""
    if signature.method == "organizational-attestation":
        return False, "organizational attestation requires external trust-system verification evidence"
    payload_path = root / ".approval-payload.json"
    signature_path = root / ".approval-signature.txt"
    payload_path.write_bytes(signing_payload(record))
    signature_path.write_text(signature.signature, "utf-8")
    replacements = {
        "{payload}": str(payload_path), "{signature}": str(signature_path),
        "{fingerprint}": signature.signer_fingerprint,
    }
    command = []
    for item in signature.verification_command:
        value = item
        for marker, replacement in replacements.items():
            value = value.replace(marker, replacement)
        if re.search(r"\{[A-Za-z_][A-Za-z0-9_]*\}", value):
            payload_path.unlink(missing_ok=True)
            signature_path.unlink(missing_ok=True)
            return False, "verification command contains unresolved variables"
        command.append(value)
    allowed_tools = {"gpg", "gpg.exe", "minisign", "minisign.exe"}
    if Path(command[0]).name.casefold() not in {item.casefold() for item in allowed_tools}:
        payload_path.unlink(missing_ok=True)
        signature_path.unlink(missing_ok=True)
        return False, f"verification tool is not approved: {command[0]}"
    try:
        completed = subprocess.run(
            command, cwd=root, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        combined = ((completed.stdout or "") + "\n" + (completed.stderr or ""))[-8192:]
        return completed.returncode == 0, combined
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    finally:
        payload_path.unlink(missing_ok=True)
        signature_path.unlink(missing_ok=True)


def validate_record(path: str | Path, *, verify_signature: bool = False) -> dict:
    path = Path(path).resolve()
    root = path.parent
    value = load_json(path, expected_format="foamcad.release-approval")
    failures = []
    if value.get("version") != 1:
        failures.append("unsupported approval version")
    approval_id = str(value.get("approval_id", ""))
    try:
        require_identifier(approval_id, "approval_id")
    except ProtocolError as exc:
        failures.append(str(exc))
    authority = None
    try:
        authority = _authority(require_mapping(value.get("authority"), "authority"))
        if authority.role not in REQUIRED_AUTHORITIES:
            failures.append(f"unrecognized approval authority role: {authority.role}")
    except ProtocolError as exc:
        failures.append(str(exc))
    decision = value.get("decision")
    if decision not in ALLOWED_DECISIONS:
        failures.append(f"decision must be approve or reject: {decision!r}")
    try:
        decided_at = _time(value.get("decided_at"), "decided_at")
        expires_at = _time(value.get("expires_at"), "expires_at")
        if expires_at <= decided_at:
            failures.append("approval expires_at must be after decided_at")
        if expires_at - decided_at > timedelta(days=366):
            failures.append("approval validity exceeds 366 days")
        if expires_at <= datetime.now(timezone.utc):
            failures.append("approval is expired")
    except ProtocolError as exc:
        decided_at = expires_at = datetime.now(timezone.utc)
        failures.append(str(exc))
    try:
        rationale = require_text(value.get("rationale"), "rationale", minimum=20, maximum=32768)
    except ProtocolError as exc:
        rationale = ""
        failures.append(str(exc))
    findings = value.get("findings")
    try:
        findings = require_sequence(findings, "findings", maximum=10000)
        blocking = []
        for index, finding in enumerate(findings):
            finding = require_mapping(finding, f"findings[{index}]")
            require_identifier(finding.get("identifier"), f"findings[{index}].identifier")
            disposition = require_text(finding.get("disposition"), f"findings[{index}].disposition", maximum=64)
            severity = require_text(finding.get("severity"), f"findings[{index}].severity", maximum=32)
            if severity in {"critical", "high"} and disposition not in {"resolved", "accepted-by-authority"}:
                blocking.append(str(finding.get("identifier")))
        if decision == "approve" and blocking:
            failures.append(f"approval has unresolved blocking findings: {blocking}")
    except ProtocolError as exc:
        findings = []
        failures.append(str(exc))
    scopes = []
    try:
        for index, raw in enumerate(require_sequence(value.get("scope"), "scope", minimum=1, maximum=1000)):
            scope, scope_failures = _scope(root, require_mapping(raw, f"scope[{index}]"), index)
            scopes.append(scope)
            failures.extend(scope_failures)
    except ProtocolError as exc:
        failures.append(str(exc))
    if len({item.identifier for item in scopes}) != len(scopes):
        failures.append("approval scope has duplicate identifiers")
    signature = None
    signature_verified = False
    signature_output = ""
    try:
        signature = _signature(require_mapping(value.get("signature"), "signature"))
        if signature.timestamp != value.get("decided_at"):
            failures.append("signature timestamp differs from decision timestamp")
        if verify_signature:
            signature_verified, signature_output = verify_external_signature(value, signature, root)
            if not signature_verified:
                failures.append("detached approval signature verification failed")
        else:
            failures.append("detached approval signature was not cryptographically verified")
    except ProtocolError as exc:
        failures.append(str(exc))
    expected_record_digest = value.get("record_sha256")
    calculated_record_digest = digest_value({key: item for key, item in value.items() if key != "record_sha256"})
    if expected_record_digest != calculated_record_digest:
        failures.append("approval record_sha256 mismatch")
    return {
        "approval": str(path), "approval_sha256": digest_file(path),
        "approval_id": approval_id, "authority": asdict(authority) if authority else {},
        "decision": decision, "decided_at": decided_at.isoformat(),
        "expires_at": expires_at.isoformat(), "rationale": rationale,
        "scope": [asdict(item) for item in scopes], "findings": findings,
        "signature": asdict(signature) if signature else {},
        "signature_verified": signature_verified, "signature_output_tail": signature_output[-4096:],
        "record_sha256": calculated_record_digest,
        "failures": summarize_failures(failures), "status": "pass" if not failures else "fail",
    }


def assess_approvals(paths: list[str | Path], *, verify_signatures: bool = False) -> dict:
    approvals = [validate_record(path, verify_signature=verify_signatures) for path in paths]
    failures = []
    by_role = {}
    identities = set()
    groups = {}
    for approval in approvals:
        authority = approval["authority"]
        role = authority.get("role", "")
        identity = authority.get("identity", "")
        group = authority.get("independence_group", "")
        if role in by_role:
            failures.append(f"duplicate approval authority role: {role}")
        by_role[role] = approval
        if identity in identities and identity:
            failures.append(f"same person supplied multiple authority approvals: {identity}")
        identities.add(identity)
        groups.setdefault(group, set()).add(role)
        failures.extend(f"{role or approval['approval_id']}: {item}" for item in approval["failures"])
        if approval["decision"] != "approve":
            failures.append(f"authority did not approve: {role}")
    missing = set(REQUIRED_AUTHORITIES) - set(by_role)
    if missing:
        failures.append(f"required authority approvals missing: {sorted(missing)}")
    if by_role.get("security", {}).get("authority", {}).get("independence_group") == by_role.get("release", {}).get("authority", {}).get("independence_group"):
        failures.append("security and release authorities are not independent")
    if by_role.get("licensing", {}).get("authority", {}).get("independence_group") == by_role.get("release", {}).get("authority", {}).get("independence_group"):
        failures.append("licensing and release authorities are not independent")
    result = {
        "format": "foamcad.release-approvals", "version": 1,
        "created_ns": time.time_ns(), "required_authorities": list(REQUIRED_AUTHORITIES),
        "approvals": approvals,
        "coverage": {
            "required": len(REQUIRED_AUTHORITIES), "submitted": len(approvals),
            "passed": sum(item["status"] == "pass" and item["decision"] == "approve" for item in approvals),
            "missing": sorted(missing), "unique_identities": len(identities),
            "independence_groups": {key: sorted(value) for key, value in groups.items()},
        },
        "failures": summarize_failures(failures), "status": "pass" if not failures else "fail",
    }
    result["approval_set_sha256"] = digest_value({key: value for key, value in result.items() if key != "created_ns"})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approval", type=Path, action="append", default=[])
    parser.add_argument("--verify-signatures", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    result = assess_approvals(args.approval, verify_signatures=args.verify_signatures)
    atomic_json(args.output, result)
    print(f"release approvals: {result['status']} ({result['coverage']['passed']}/{result['coverage']['required']})")
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
