# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fail-closed extension/plugin inventory and compatibility qualification."""

from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

try:
    from release_protocol import atomic_json, digest_file, digest_value, load_json, summarize_failures
except ImportError:
    from .release_protocol import atomic_json, digest_file, digest_value, load_json, summarize_failures


PLUGIN_SUFFIXES = frozenset({".dll", ".pyd", ".py"})


@dataclass(frozen=True)
class Extension:
    path: str
    size: int
    sha256: str
    kind: str
    publisher: str
    version: str
    abi: str
    approved: bool
    signature_status: str
    sandbox: str


def _kind(relative: str) -> str:
    lower = relative.casefold()
    if "/platforms/" in f"/{lower}":
        return "qt-platform"
    if "/imageformats/" in f"/{lower}":
        return "qt-imageformat"
    if "/styles/" in f"/{lower}":
        return "qt-style"
    if "/iconengines/" in f"/{lower}":
        return "qt-iconengine"
    if lower.startswith("mod/"):
        return "foamcad-module"
    return "native-extension" if Path(relative).suffix.casefold() in {".dll", ".pyd"} else "python-extension"


def audit(stage: str | Path, registry_path: str | Path) -> dict:
    stage = Path(stage).resolve()
    registry = load_json(registry_path, expected_format="foamcad.extension-registry")
    rules = {str(item.get("path", "")).casefold(): item for item in registry.get("extensions", []) if isinstance(item, dict)}
    failures = []
    extensions = []
    observed = set()
    for path in sorted(stage.rglob("*"), key=lambda item: item.as_posix().casefold()):
        if path.is_symlink() or not path.is_file() or path.suffix.casefold() not in PLUGIN_SUFFIXES:
            continue
        relative = path.relative_to(stage).as_posix()
        kind = _kind(relative)
        if kind == "python-extension" and not relative.casefold().startswith("mod/"):
            continue
        rule = rules.get(relative.casefold(), {})
        observed.add(relative.casefold())
        extension = Extension(
            relative, path.stat().st_size, digest_file(path), kind,
            str(rule.get("publisher", "")), str(rule.get("version", "")),
            str(rule.get("abi", "")), rule.get("approved") is True,
            str(rule.get("signature_status", "unknown")), str(rule.get("sandbox", "none")),
        )
        extensions.append(extension)
        if not rule:
            failures.append(f"unregistered extension: {relative}")
        if not extension.approved:
            failures.append(f"extension is not approved: {relative}")
        if not extension.publisher or not extension.version or not extension.abi:
            failures.append(f"extension identity/ABI is incomplete: {relative}")
        if path.suffix.casefold() in {".dll", ".pyd"} and extension.signature_status != "verified":
            failures.append(f"native extension signature is not verified: {relative}")
        if kind in {"python-extension", "foamcad-module"} and extension.sandbox not in {"core-trusted", "worker-isolated", "restricted-api"}:
            failures.append(f"script extension has no approved execution boundary: {relative}")
    missing = set(rules) - observed
    if missing:
        failures.append(f"registered extensions absent from stage: {sorted(missing)}")
    if len(observed) != len(extensions):
        failures.append("case-colliding extension paths detected")
    result = {
        "format": "foamcad.extension-qualification", "version": 1,
        "created_ns": time.time_ns(), "stage": str(stage),
        "registry": str(Path(registry_path).resolve()), "registry_sha256": digest_file(registry_path),
        "extensions": [asdict(item) for item in extensions],
        "coverage": {
            "registered": len(rules), "observed": len(extensions),
            "missing": sorted(missing), "unregistered": sorted(observed - set(rules)),
        },
        "failures": summarize_failures(failures), "status": "pass" if not failures else "fail",
        "formal_extension_approval": "required-external",
    }
    result["qualification_sha256"] = digest_value({key: value for key, value in result.items() if key != "created_ns"})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    result = audit(args.stage, args.registry)
    atomic_json(args.output, result)
    print(f"extension qualification: {result['status']} ({len(result['failures'])} failures)")
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
