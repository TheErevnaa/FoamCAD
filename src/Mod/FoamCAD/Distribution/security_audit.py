# SPDX-License-Identifier: LGPL-2.1-or-later
"""Executable threat model and release-bundle security audit for Gate I.

This does not pretend to be the formal security approval required by FC11.
It makes the review inputs reproducible: assets, trust boundaries, attacker
goals, mitigations, residual risks, source findings, bundle findings, and
policy exceptions are emitted as one deterministic JSON record.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import stat
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable


class SecurityAuditError(RuntimeError):
    pass


SEVERITY_ORDER = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
EXECUTABLE_SUFFIXES = {".exe", ".dll", ".pyd", ".com", ".bat", ".cmd", ".ps1", ".vbs", ".js"}
SCRIPT_SUFFIXES = {".py", ".pyw", ".ps1", ".bat", ".cmd", ".vbs", ".js"}
ARCHIVE_SUFFIXES = {".zip", ".7z", ".rar", ".tar", ".gz", ".bz2", ".xz"}
SECRET_PATTERNS = {
    "private-key": re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "aws-access-key": re.compile(rb"\bAKIA[0-9A-Z]{16}\b"),
    "github-token": re.compile(rb"\bgh[pousr]_[A-Za-z0-9_]{30,}\b"),
    "generic-secret": re.compile(
        rb"(?i)\b(?:password|passwd|api[_-]?key|client[_-]?secret)\s*[:=]\s*['\"]?[^\s'\"]{12,}"
    ),
}


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str
    category: str
    subject: str
    message: str
    evidence: str = ""
    waiver: str = ""

    @property
    def blocking(self) -> bool:
        return not self.waiver and SEVERITY_ORDER[self.severity] >= SEVERITY_ORDER["high"]


@dataclass(frozen=True)
class Threat:
    identifier: str
    asset: str
    boundary: str
    attacker_goal: str
    mitigation: tuple[str, ...]
    verification: tuple[str, ...]
    residual: str
    status: str


THREATS = (
    Threat(
        "T01", "engineering documents", "document import",
        "execute code through a crafted document or serialized payload",
        ("no pickle/marshal", "grammar-limited formulas", "Facade command allowlist"),
        ("test_security.py", "source AST audit"),
        "FoamCAD and third-party importers remain native attack surface",
        "mitigated-local",
    ),
    Threat(
        "T02", "worker host", "job request JSON",
        "escape approved roots or execute an arbitrary command",
        ("data-only protocol", "canonical paths", "operator-owned executable", "private workspace"),
        ("test_worker_host.py", "worker_process_check.py"),
        "OS sandbox strength varies; Windows Job Objects are containment, not a security boundary",
        "mitigated-local",
    ),
    Threat(
        "T03", "published simulation package", "publication boundary",
        "exfiltrate authoring history or topology-local tokens",
        ("semantic-ID manifest", "topological-token refusal", "separate authoring transfer policy"),
        ("test_security.py", "fc9_publish_check.py"),
        "downstream product access policy requires external integration review",
        "external-review",
    ),
    Threat(
        "T04", "release binaries", "download/install boundary",
        "replace or modify installer/runtime bytes",
        ("SHA-256 bundle manifest", "Authenticode policy", "HTTPS RFC3161 timestamp", "pre-mutation verify"),
        ("security_audit.py", "signature_policy.py", "lifecycle matrix"),
        "certificate procurement and clean-machine verification remain external",
        "external-authority",
    ),
    Threat(
        "T05", "user documents and preferences", "upgrade/uninstall boundary",
        "destroy user data through lifecycle operations",
        ("disjoint roots", "journal recovery", "preserve-by-default uninstall", "explicit purge token"),
        ("test_release_qualification.py", "lifecycle_matrix.py"),
        "VM coverage for Windows ACL and privilege variants remains required",
        "mitigated-local",
    ),
    Threat(
        "T06", "automation credentials", "logs and crash reports",
        "leak secrets through release payloads or diagnostics",
        ("bounded logs", "environment allowlist", "bundle secret scan", "support redaction"),
        ("security_audit.py", "test_support.py"),
        "operator-entered geometry labels can still contain confidential business data",
        "mitigated-local",
    ),
    Threat(
        "T07", "extension trust", "FoamCAD plugin/module discovery",
        "load an unreviewed plugin in Standard or Worker mode",
        ("curated workbenches", "Worker no-GUI profile", "plugin inventory", "mode policy"),
        ("test_layering.py", "profile verification", "bundle audit"),
        "Full/Developer profile deliberately exposes broader native functionality",
        "accepted-by-profile",
    ),
    Threat(
        "T08", "availability", "kernel and geometry operations",
        "consume unbounded CPU, memory, process count, output, or wall time",
        ("Job Object/rlimit", "wall timeout", "bounded drains", "output quota", "cancellation"),
        ("test_worker_host.py", "worker_process_check.py", "soak_runner.py"),
        "kernel work inside the interactive GUI is not isolated",
        "residual-product-risk",
    ),
)


@dataclass(frozen=True)
class AuditPolicy:
    allowed_script_roots: tuple[str, ...] = (
        "Mod/FoamCAD/", "Ext/", "Lib/", "data/Mod/", "bin/Lib/"
    )
    allowed_plugin_groups: tuple[str, ...] = (
        "platforms", "imageformats", "iconengines", "styles"
    )
    forbidden_suffixes: tuple[str, ...] = (".pem", ".key", ".pfx", ".p12", ".kdbx")
    max_single_file_bytes: int = 2 * 1024**3
    fail_severity: str = "high"
    waivers: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_json(cls, path: Path) -> "AuditPolicy":
        try:
            raw = json.loads(path.read_text("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise SecurityAuditError(f"cannot load security policy {path}: {exc}") from exc
        allowed = set(cls.__dataclass_fields__)
        extras = set(raw) - allowed
        if extras:
            raise SecurityAuditError(f"unknown security-policy fields: {sorted(extras)}")
        values = {}
        for key in ("allowed_script_roots", "allowed_plugin_groups", "forbidden_suffixes"):
            if key in raw:
                if not isinstance(raw[key], list) or not all(isinstance(item, str) for item in raw[key]):
                    raise SecurityAuditError(f"security policy {key} must be a string array")
                values[key] = tuple(raw[key])
        if "max_single_file_bytes" in raw:
            values["max_single_file_bytes"] = int(raw["max_single_file_bytes"])
        if "fail_severity" in raw:
            if raw["fail_severity"] not in SEVERITY_ORDER:
                raise SecurityAuditError("invalid fail_severity")
            values["fail_severity"] = raw["fail_severity"]
        if "waivers" in raw:
            if not isinstance(raw["waivers"], dict):
                raise SecurityAuditError("security policy waivers must be an object")
            values["waivers"] = tuple(sorted((str(k), str(v)) for k, v in raw["waivers"].items()))
        return cls(**values)

    def waiver_for(self, rule: str) -> str:
        return dict(self.waivers).get(rule, "")


def _finding(policy: AuditPolicy, rule: str, severity: str, category: str, subject: str, message: str, evidence: str = "") -> Finding:
    return Finding(rule, severity, category, subject, message, evidence, policy.waiver_for(rule))


def _manifest(stage: Path) -> tuple[dict, dict[str, dict]]:
    path = stage / "bundle-manifest.json"
    try:
        raw = json.loads(path.read_text("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SecurityAuditError(f"bundle manifest cannot be read: {exc}") from exc
    if not isinstance(raw.get("files"), list):
        raise SecurityAuditError("bundle manifest files must be an array")
    index = {}
    for entry in raw["files"]:
        relative = entry.get("path", "")
        if not isinstance(relative, str):
            raise SecurityAuditError("manifest path is not a string")
        key = relative.casefold()
        if key in index:
            raise SecurityAuditError(f"duplicate manifest path: {relative}")
        index[key] = entry
    return raw, index


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def audit_bundle(stage: str | Path, policy: AuditPolicy | None = None) -> tuple[Finding, ...]:
    stage = Path(stage).resolve()
    policy = policy or AuditPolicy()
    manifest, index = _manifest(stage)
    findings = []
    actual = []
    for path in sorted(stage.rglob("*")):
        if path.is_symlink():
            findings.append(_finding(policy, "BUNDLE-SYMLINK", "critical", "integrity", str(path), "release payload contains a symbolic link"))
            continue
        if not path.is_file():
            continue
        relative = path.relative_to(stage).as_posix()
        actual.append(relative.casefold())
        if relative == "bundle-manifest.json":
            continue
        entry = index.get(relative.casefold())
        if entry is None:
            findings.append(_finding(policy, "BUNDLE-UNTRACKED", "high", "integrity", relative, "file is not covered by the bundle manifest"))
            continue
        if entry.get("size") != path.stat().st_size or entry.get("sha256", "").lower() != _sha256(path):
            findings.append(_finding(policy, "BUNDLE-HASH", "critical", "integrity", relative, "file bytes differ from the signed manifest inputs"))
        if path.stat().st_size > policy.max_single_file_bytes:
            findings.append(_finding(policy, "BUNDLE-FILE-SIZE", "medium", "availability", relative, "file exceeds the release-policy size ceiling", str(path.stat().st_size)))
        suffix = path.suffix.lower()
        if suffix in policy.forbidden_suffixes:
            findings.append(_finding(policy, "BUNDLE-KEY-MATERIAL", "critical", "confidentiality", relative, "private key or credential container is forbidden"))
        if suffix in SCRIPT_SUFFIXES and not any(relative.startswith(root) for root in policy.allowed_script_roots):
            findings.append(_finding(policy, "BUNDLE-SCRIPT-LOCATION", "high", "execution", relative, "script exists outside an approved runtime script root"))
        if suffix in ARCHIVE_SUFFIXES:
            findings.append(_finding(policy, "BUNDLE-NESTED-ARCHIVE", "medium", "reviewability", relative, "nested archive obscures file-level SBOM and malware review"))
        if path.stat().st_size <= 16 * 1024**2:
            try:
                content = path.read_bytes()
            except OSError:
                content = b""
            for name, pattern in SECRET_PATTERNS.items():
                match = pattern.search(content)
                if match:
                    evidence = hashlib.sha256(match.group(0)).hexdigest()[:16]
                    findings.append(_finding(policy, f"SECRET-{name.upper()}", "critical", "confidentiality", relative, "possible credential material in release payload", f"match_sha256_prefix={evidence}"))
    missing = sorted(set(index) - set(actual))
    for relative in missing:
        findings.append(_finding(policy, "BUNDLE-MISSING", "critical", "integrity", relative, "manifested file is missing"))
    plugin_prefixes = ("bin/plugins/", "plugins/")
    for relative in actual:
        if any(relative.startswith(prefix) for prefix in plugin_prefixes):
            parts = PurePosixPath(relative).parts
            try:
                group_index = next(index for index, part in enumerate(parts) if part == "plugins") + 1
                group = parts[group_index]
            except (StopIteration, IndexError):
                group = ""
            if group and group not in {item.casefold() for item in policy.allowed_plugin_groups}:
                findings.append(_finding(policy, "PLUGIN-GROUP", "high", "extension", relative, f"unapproved plugin group {group!r}"))
    provenance = manifest.get("build_provenance") or {}
    if provenance.get("dirty") is True or provenance.get("production") is not True:
        findings.append(_finding(policy, "PROVENANCE-NONPRODUCTION", "critical", "supply-chain", "bundle-manifest.json", "release candidate does not have clean production provenance"))
    if not provenance.get("record_digest"):
        findings.append(_finding(policy, "PROVENANCE-MISSING", "high", "supply-chain", "bundle-manifest.json", "build provenance digest is absent"))
    return tuple(sorted(findings, key=lambda item: (-SEVERITY_ORDER[item.severity], item.rule, item.subject)))


FORBIDDEN_IMPORTS = {
    "pickle": "critical", "dill": "critical", "marshal": "high",
    "socket": "high", "requests": "high", "urllib": "high", "ftplib": "high",
}
FORBIDDEN_CALLS = {
    "eval": "critical", "exec": "critical", "compile": "high",
    "system": "critical", "popen": "critical",
}


def _call_name(node: ast.Call) -> str:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return ""


def audit_source(source_root: str | Path, policy: AuditPolicy | None = None) -> tuple[Finding, ...]:
    source_root = Path(source_root).resolve()
    policy = policy or AuditPolicy()
    findings = []
    for path in sorted(source_root.rglob("*.py")):
        relative = path.relative_to(source_root).as_posix()
        try:
            tree = ast.parse(path.read_text("utf-8"), filename=str(path))
        except (OSError, UnicodeError, SyntaxError) as exc:
            findings.append(_finding(policy, "SOURCE-PARSE", "high", "reviewability", relative, "source cannot be statically parsed", str(exc)))
            continue
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [item.name for item in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                root = name.split(".")[0]
                if root in FORBIDDEN_IMPORTS:
                    rule = f"SOURCE-IMPORT-{root.upper()}"
                    findings.append(_finding(policy, rule, FORBIDDEN_IMPORTS[root], "execution", relative, f"imports security-sensitive module {name}", f"line={node.lineno}"))
            if isinstance(node, ast.Call):
                name = _call_name(node)
                if name in FORBIDDEN_CALLS:
                    if name in {"eval", "exec", "compile"} and not isinstance(node.func, ast.Name):
                        continue
                    # Formula evaluator and operator-owned Distribution/Host
                    # orchestration have narrowly reviewed uses. Core product
                    # source receives no implicit exception.
                    if relative.endswith("param/formula.py") and name in {"eval", "compile"}:
                        continue
                    if relative.startswith(("Distribution/", "Host/")) and name in {"compile", "popen"}:
                        continue
                    rule = f"SOURCE-CALL-{name.upper()}"
                    findings.append(_finding(policy, rule, FORBIDDEN_CALLS[name], "execution", relative, f"calls security-sensitive builtin {name}", f"line={node.lineno}"))
    return tuple(sorted(findings, key=lambda item: (-SEVERITY_ORDER[item.severity], item.rule, item.subject)))


def threat_model() -> dict:
    assets = sorted({item.asset for item in THREATS})
    boundaries = sorted({item.boundary for item in THREATS})
    return {
        "format": "foamcad.threat-model",
        "version": 1,
        "method": "asset-boundary-abuse-mitigation-residual",
        "assets": assets,
        "trust_boundaries": boundaries,
        "threats": [asdict(item) for item in THREATS],
        "formal_approval": "required-external",
    }


def report(source: Path, stage: Path | None, policy: AuditPolicy) -> dict:
    source_findings = audit_source(source, policy)
    bundle_findings = audit_bundle(stage, policy) if stage else ()
    findings = (*source_findings, *bundle_findings)
    threshold = SEVERITY_ORDER[policy.fail_severity]
    blockers = [item for item in findings if not item.waiver and SEVERITY_ORDER[item.severity] >= threshold]
    counts = {name: sum(item.severity == name for item in findings) for name in SEVERITY_ORDER}
    return {
        "format": "foamcad.security-audit",
        "version": 1,
        "source_root": str(source),
        "stage": str(stage) if stage else None,
        "policy": asdict(policy),
        "threat_model": threat_model(),
        "findings": [asdict(item) | {"blocking": item.blocking} for item in findings],
        "counts": counts,
        "blocking_findings": len(blockers),
        "status": "pass" if not blockers else "fail",
        "formal_security_approval": "required-external",
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--stage", type=Path)
    parser.add_argument("--policy", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    policy = AuditPolicy.from_json(args.policy) if args.policy else AuditPolicy()
    result = report(args.source.resolve(), args.stage.resolve() if args.stage else None, policy)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_name(args.output.name + ".tmp")
    temporary.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", "utf-8")
    os.replace(temporary, args.output)
    print(f"security audit: {result['status']} ({result['blocking_findings']} blocking findings)")
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
