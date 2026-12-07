# SPDX-License-Identifier: LGPL-2.1-or-later
"""Authenticode signing plan, inventory, verification, and approval evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path


class SignaturePolicyError(RuntimeError):
    pass


SIGNABLE_SUFFIXES = {".exe", ".dll", ".pyd", ".msi", ".cab"}
THUMBPRINT = re.compile(r"^[0-9A-Fa-f]{40,128}$")


@dataclass(frozen=True)
class SignatureRequirement:
    path: str
    sha256: str
    size: int
    role: str
    required: bool


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _role(path: Path) -> str:
    lower = path.name.lower()
    if "uninstall" in lower:
        return "uninstaller"
    if lower.endswith(".exe"):
        return "executable"
    if lower.endswith(".pyd"):
        return "python-native-extension"
    if lower.startswith(("qt", "pyside", "shiboken")):
        return "qt-runtime"
    if lower.startswith("tk"):
        return "geometry-kernel-runtime"
    return "native-library"


def inventory(root: str | Path) -> tuple[SignatureRequirement, ...]:
    root = Path(root).resolve()
    records = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in SIGNABLE_SUFFIXES:
            continue
        role = _role(path)
        # Every executable FoamCAD produces must be signed. Third-party DLLs
        # may retain their upstream signatures and are still verified/inventoried.
        required = role in {"executable", "uninstaller"} or "foamcad" in path.name.lower()
        records.append(SignatureRequirement(
            path=path.relative_to(root).as_posix(), sha256=_sha256(path),
            size=path.stat().st_size, role=role, required=required,
        ))
    return tuple(records)


def sign_command(signtool: str, path: Path, thumbprint: str, timestamp_url: str) -> list[str]:
    if not THUMBPRINT.fullmatch(thumbprint):
        raise SignaturePolicyError("certificate thumbprint must be 40-128 hexadecimal characters")
    if not timestamp_url.lower().startswith("https://"):
        raise SignaturePolicyError("RFC3161 timestamp URL must use HTTPS")
    return [
        signtool, "sign", "/sha1", thumbprint.upper(), "/fd", "SHA256",
        "/tr", timestamp_url, "/td", "SHA256", "/v", str(path.resolve()),
    ]


def verify_command(signtool: str, path: Path) -> list[str]:
    return [signtool, "verify", "/pa", "/all", "/v", str(path.resolve())]


def parse_verification(output: str, returncode: int) -> dict:
    lower = output.lower()
    success = returncode == 0 and (
        "successfully verified" in lower or "successfully signed" in lower
    )
    timestamped = any(token in lower for token in ("timestamp:", "timestamped", "signing time:"))
    sha256 = "sha256" in lower or "sha-256" in lower
    subject = ""
    issuer = ""
    for line in output.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("issued to:"):
            subject = stripped.split(":", 1)[1].strip()
        elif stripped.lower().startswith("issued by:"):
            issuer = stripped.split(":", 1)[1].strip()
    return {
        "verified": success,
        "timestamped": timestamped,
        "sha256_digest": sha256,
        "subject": subject,
        "issuer": issuer,
        "returncode": returncode,
        "output_tail": "\n".join(output.splitlines()[-80:]),
    }


def build_plan(root: str | Path, *, timestamp_url: str, certificate_thumbprint: str = "") -> dict:
    root = Path(root).resolve()
    records = inventory(root)
    blockers = []
    if not records:
        blockers.append("no signable artifacts found")
    if not timestamp_url.lower().startswith("https://"):
        blockers.append("timestamp service is not HTTPS")
    if certificate_thumbprint and not THUMBPRINT.fullmatch(certificate_thumbprint):
        blockers.append("certificate thumbprint is malformed")
    if not certificate_thumbprint:
        blockers.append("release certificate has not been assigned")
    return {
        "format": "foamcad.signature-plan",
        "version": 1,
        "root": str(root),
        "timestamp_url": timestamp_url,
        "certificate_thumbprint": certificate_thumbprint.upper(),
        "digest_algorithm": "SHA256",
        "timestamp_digest_algorithm": "SHA256",
        "artifacts": [asdict(item) for item in records],
        "required_count": sum(item.required for item in records),
        "inventory_count": len(records),
        "blocking_findings": blockers,
        "status": "ready-to-sign" if not blockers else "blocked",
        "certificate_authority_action": "required-external",
    }


def verify_inventory(root: str | Path, signtool: str) -> dict:
    root = Path(root).resolve()
    results = []
    for item in inventory(root):
        path = root / item.path
        completed = subprocess.run(
            verify_command(signtool, path), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120,
        )
        parsed = parse_verification((completed.stdout or "") + "\n" + (completed.stderr or ""), completed.returncode)
        results.append(asdict(item) | parsed)
    blockers = [item for item in results if item["required"] and not (
        item["verified"] and item["timestamped"] and item["sha256_digest"]
    )]
    return {
        "format": "foamcad.signature-verification",
        "version": 1,
        "root": str(root),
        "signtool": str(Path(signtool).resolve()),
        "artifacts": results,
        "required_failures": len(blockers),
        "status": "pass" if not blockers else "fail",
        "clean_machine_trust_verification": "required-external",
    }


def execute_signing(root: str | Path, signtool: str, thumbprint: str, timestamp_url: str) -> dict:
    root = Path(root).resolve()
    records = inventory(root)
    results = []
    for item in records:
        if not item.required:
            continue
        path = root / item.path
        before = _sha256(path)
        completed = subprocess.run(
            sign_command(signtool, path, thumbprint, timestamp_url),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
        )
        if completed.returncode:
            raise SignaturePolicyError(f"signing failed for {item.path}:\n{completed.stdout}\n{completed.stderr}")
        after = _sha256(path)
        verification = subprocess.run(
            verify_command(signtool, path), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120,
        )
        parsed = parse_verification((verification.stdout or "") + "\n" + (verification.stderr or ""), verification.returncode)
        results.append({
            "path": item.path, "unsigned_sha256": before, "signed_sha256": after,
            "bytes_changed": before != after, **parsed,
        })
    failures = [item for item in results if not (
        item["bytes_changed"] and item["verified"] and item["timestamped"] and item["sha256_digest"]
    )]
    return {
        "format": "foamcad.signing-evidence", "version": 1,
        "root": str(root), "timestamp_url": timestamp_url,
        "certificate_thumbprint": thumbprint.upper(), "artifacts": results,
        "status": "pass" if not failures else "fail",
    }


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", "utf-8")
    os.replace(temporary, path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    plan = sub.add_parser("plan")
    plan.add_argument("--root", type=Path, required=True)
    plan.add_argument("--timestamp-url", required=True)
    plan.add_argument("--thumbprint", default="")
    plan.add_argument("--output", type=Path, required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("--root", type=Path, required=True)
    verify.add_argument("--signtool", required=True)
    verify.add_argument("--output", type=Path, required=True)
    sign = sub.add_parser("sign")
    sign.add_argument("--root", type=Path, required=True)
    sign.add_argument("--signtool", required=True)
    sign.add_argument("--thumbprint", required=True)
    sign.add_argument("--timestamp-url", required=True)
    sign.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.action == "plan":
        result = build_plan(args.root, timestamp_url=args.timestamp_url, certificate_thumbprint=args.thumbprint)
    elif args.action == "verify":
        result = verify_inventory(args.root, args.signtool)
    else:
        result = execute_signing(args.root, args.signtool, args.thumbprint, args.timestamp_url)
    _write(args.output, result)
    print(f"signature {args.action}: {result['status']}")
    return 0 if result["status"] in {"pass", "ready-to-sign"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
