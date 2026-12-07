# SPDX-License-Identifier: LGPL-2.1-or-later
"""Qualify a staged FoamCAD ZIP/runtime closure before installer compilation."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile
from dataclasses import asdict
from pathlib import Path

try:
    import license_audit
    import lifecycle_windows
    import security_audit
    from release_protocol import (
        ProtocolError, atomic_json, clean_environment, digest_file, digest_value,
        load_json, relative_to_root, run_command, summarize_failures,
    )
except ImportError:
    from . import license_audit
    from . import lifecycle_windows
    from . import security_audit
    from .release_protocol import (
        ProtocolError, atomic_json, clean_environment, digest_file, digest_value,
        load_json, relative_to_root, run_command, summarize_failures,
    )


class PackageQualificationError(RuntimeError):
    pass


NATIVE_SUFFIXES = frozenset({".exe", ".dll", ".pyd"})
PLUGIN_ROOT_NAMES = frozenset({"plugins", "platforms", "imageformats", "styles", "iconengines"})
REQUIRED_NATIVE_FAMILIES = (
    "foamcad", "python", "qt", "occt", "openssl", "microsoft-runtime",
)


def _native_family(path: str) -> str:
    name = Path(path).name.casefold()
    if "foamcad" in name or path.casefold().startswith("mod/foamcad/"):
        return "foamcad"
    if re.match(r"python3(?:\d+)?\.dll$", name) or name.startswith("python"):
        return "python"
    if name.startswith(("qt6", "pyside6", "shiboken6")) or any(part.casefold() in PLUGIN_ROOT_NAMES for part in Path(path).parts):
        return "qt"
    if name.startswith("tk") and name.endswith(".dll"):
        return "occt"
    if name in {"libssl-3-x64.dll", "libcrypto-3-x64.dll"} or "openssl" in name:
        return "openssl"
    if name.startswith(("vcruntime", "msvcp", "ucrtbase", "concrt")):
        return "microsoft-runtime"
    return "other-native"


def build_sbom(stage: str | Path, manifest: dict) -> dict:
    stage = Path(stage).resolve()
    components = []
    families = {}
    for entry in manifest.get("files", []):
        relative = entry.get("path")
        if not isinstance(relative, str):
            continue
        path = stage.joinpath(*Path(relative).parts)
        suffix = path.suffix.casefold()
        if suffix not in NATIVE_SUFFIXES and ".dist-info/" not in relative.replace("\\", "/"):
            continue
        family = _native_family(relative) if suffix in NATIVE_SUFFIXES else "python-package"
        families[family] = families.get(family, 0) + 1
        component = {
            "type": "file" if suffix in NATIVE_SUFFIXES else "library",
            "bom-ref": f"file:{relative}", "name": path.name,
            "version": str(manifest.get("version", "unknown")),
            "hashes": [{"alg": "SHA-256", "content": entry.get("sha256", "")}],
            "properties": [
                {"name": "foamcad:path", "value": relative},
                {"name": "foamcad:native-family", "value": family},
                {"name": "foamcad:size", "value": str(entry.get("size", 0))},
            ],
        }
        components.append(component)
    metadata = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "component": {
            "type": "application", "bom-ref": "pkg:generic/foamcad",
            "name": "FoamCAD", "version": str(manifest.get("version", "unknown")),
            "licenses": [{"license": {"id": "LGPL-2.1-or-later"}}],
            "properties": [
                {"name": "foamcad:manifest-digest", "value": digest_value(manifest)},
            ],
        },
    }
    return {
        "bomFormat": "CycloneDX", "specVersion": "1.6", "serialNumber": f"urn:uuid:{digest_value(manifest)[:32]}",
        "version": 1, "metadata": metadata,
        "components": sorted(components, key=lambda item: item["bom-ref"].casefold()),
        "properties": [
            {"name": "foamcad:component-count", "value": str(len(components))},
            {"name": "foamcad:native-families", "value": json.dumps(families, sort_keys=True)},
        ],
    }


def audit_sbom_completeness(stage: Path, manifest: dict, sbom: dict) -> dict:
    failures = []
    manifest_native = {
        item["path"]: item for item in manifest.get("files", [])
        if Path(str(item.get("path", ""))).suffix.casefold() in NATIVE_SUFFIXES
    }
    component_paths = {}
    for component in sbom.get("components", []):
        properties = {
            item.get("name"): item.get("value") for item in component.get("properties", [])
            if isinstance(item, dict)
        }
        path = properties.get("foamcad:path")
        if path:
            if path in component_paths:
                failures.append(f"SBOM duplicates component path: {path}")
            component_paths[path] = component
    missing = set(manifest_native) - set(component_paths)
    extra = set(component_paths) - {item.get("path") for item in manifest.get("files", [])}
    if missing:
        failures.append(f"native manifest files absent from SBOM: {sorted(missing)}")
    if extra:
        failures.append(f"SBOM paths absent from manifest: {sorted(extra)}")
    families = {}
    hash_failures = []
    for path, entry in manifest_native.items():
        component = component_paths.get(path, {})
        hashes = {
            item.get("alg", "").upper(): item.get("content", "")
            for item in component.get("hashes", []) if isinstance(item, dict)
        }
        if hashes.get("SHA-256") != entry.get("sha256"):
            hash_failures.append(path)
        family = _native_family(path)
        families[family] = families.get(family, 0) + 1
    if hash_failures:
        failures.append(f"SBOM hashes differ from manifest: {sorted(hash_failures)}")
    missing_families = set(REQUIRED_NATIVE_FAMILIES) - set(families)
    if missing_families:
        failures.append(f"required native families absent: {sorted(missing_families)}")
    return {
        "manifest_native_count": len(manifest_native),
        "sbom_path_count": len(component_paths),
        "families": families, "missing_paths": sorted(missing),
        "extra_paths": sorted(extra), "hash_failures": sorted(hash_failures),
        "missing_families": sorted(missing_families),
        "failures": failures, "status": "pass" if not failures else "fail",
    }


def _safe_zip(stage: Path, output: Path, manifest: dict) -> dict:
    files = {item["path"]: item for item in manifest.get("files", [])}
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for relative in sorted(files, key=str.casefold):
            path = stage.joinpath(*Path(relative).parts)
            info = zipfile.ZipInfo(relative, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if path.suffix.casefold() in NATIVE_SUFFIXES else 0o644) << 16
            archive.writestr(info, path.read_bytes())
        manifest_path = stage / "bundle-manifest.json"
        info = zipfile.ZipInfo("bundle-manifest.json", date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        archive.writestr(info, manifest_path.read_bytes())
    os.replace(temporary, output)
    return {"path": str(output), "size": output.stat().st_size, "sha256": digest_file(output)}


def verify_zip(zip_path: Path, manifest: dict) -> dict:
    failures = []
    expected = {item["path"]: item for item in manifest.get("files", [])}
    observed = {}
    with zipfile.ZipFile(zip_path, "r") as archive:
        for info in archive.infolist():
            name = info.filename
            if name == "bundle-manifest.json":
                continue
            try:
                lifecycle_windows._safe_relative(name)
            except Exception as exc:
                failures.append(f"unsafe ZIP member {name!r}: {exc}")
                continue
            if name.casefold() in {item.casefold() for item in observed}:
                failures.append(f"duplicate/case-colliding ZIP member: {name}")
                continue
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                failures.append(f"ZIP member is a symbolic link: {name}")
                continue
            data = archive.read(info)
            observed[name] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    missing = set(expected) - set(observed)
    extra = set(observed) - set(expected)
    if missing:
        failures.append(f"ZIP misses manifest files: {sorted(missing)}")
    if extra:
        failures.append(f"ZIP contains untracked files: {sorted(extra)}")
    mismatches = []
    for path in set(expected) & set(observed):
        if observed[path]["size"] != expected[path].get("size") or observed[path]["sha256"] != expected[path].get("sha256"):
            mismatches.append(path)
    if mismatches:
        failures.append(f"ZIP member content mismatches: {sorted(mismatches)}")
    return {
        "zip": str(zip_path), "size": zip_path.stat().st_size, "sha256": digest_file(zip_path),
        "expected_files": len(expected), "observed_files": len(observed),
        "missing": sorted(missing), "extra": sorted(extra), "mismatches": sorted(mismatches),
        "failures": failures, "status": "pass" if not failures else "fail",
    }


def moved_path_check(
    stage: Path, command_relative: str, arguments: list[str], timeout_s: int,
    environment: dict[str, str] | None = None,
) -> dict:
    failures = []
    command = stage.joinpath(*Path(command_relative).parts)
    if not command.is_file():
        return {"status": "fail", "failures": [f"moved-path command missing: {command_relative}"]}
    parent = stage.parent
    with tempfile.TemporaryDirectory(prefix="foamcad-moved-", dir=parent) as temporary:
        destination = Path(temporary) / "relocated" / "deep" / "FoamCAD"
        shutil.copytree(stage, destination)
        moved_command = destination.joinpath(*Path(command_relative).parts)
        result = run_command(
            [str(moved_command), *arguments], cwd=destination,
            environment=clean_environment(environment), timeout_s=timeout_s,
            output_limit=8 * 1024 * 1024,
        )
        if not result.ok:
            failures.append(f"moved-path command failed: rc={result.returncode}, timeout={result.timed_out}")
        if str(stage).casefold() in (result.stdout_tail + result.stderr_tail).casefold():
            failures.append("moved-path output references original stage")
        return {
            "command": [str(moved_command), *arguments], "returncode": result.returncode,
            "timed_out": result.timed_out, "stdout_sha256": result.stdout_sha256,
            "stderr_sha256": result.stderr_sha256, "stdout_tail": result.stdout_tail,
            "stderr_tail": result.stderr_tail, "failures": failures,
            "status": "pass" if not failures else "fail",
        }


def qualify(
    stage: str | Path, output: str | Path, *, source_url: str, source_revision: str,
    source_archive_sha256: str = "", security_policy: Path | None = None,
    command_relative: str = "bin/FoamCADCmd.exe", moved_arguments: list[str] | None = None,
    timeout_s: int = 120,
) -> dict:
    stage = Path(stage).resolve()
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    failures = []
    try:
        bundle = lifecycle_windows.verify_bundle(stage)
        manifest = load_json(stage / "bundle-manifest.json")
        bundle_result = {"status": "pass", "bundle": asdict(bundle), "failures": []}
    except Exception as exc:
        raise PackageQualificationError(f"stage bundle verification failed: {exc}") from exc
    sbom = build_sbom(stage, manifest)
    sbom_path = atomic_json(output / "foamcad.cdx.json", sbom)
    completeness = audit_sbom_completeness(stage, manifest, sbom)
    failures.extend(completeness["failures"])
    policy = security_audit.AuditPolicy.from_json(security_policy) if security_policy else security_audit.AuditPolicy()
    security = security_audit.report(stage / "Mod" / "FoamCAD" / "foamcad", stage, policy)
    security_path = atomic_json(output / "security-audit.json", security)
    if security["status"] != "pass":
        failures.extend(f"security: {item}" for item in security.get("blocking_findings", ()))
    licensing = license_audit.audit(
        stage, sbom_path, source_url=source_url, source_revision=source_revision,
        source_archive_sha256=source_archive_sha256,
    )
    license_path = atomic_json(output / "license-audit.json", licensing)
    if licensing["status"] != "pass":
        failures.extend(f"license: {item}" for item in licensing["blocking_findings"])
    zip_first = _safe_zip(stage, output / "FoamCAD-portable-a.zip", manifest)
    zip_second = _safe_zip(stage, output / "FoamCAD-portable-b.zip", manifest)
    reproducible = zip_first["sha256"] == zip_second["sha256"]
    if not reproducible:
        failures.append("independent deterministic ZIP creations differ")
    zip_verification = verify_zip(Path(zip_first["path"]), manifest)
    failures.extend(zip_verification["failures"])
    moved = moved_path_check(
        stage, command_relative, moved_arguments or ["--version"], timeout_s
    )
    if moved["status"] != "pass":
        failures.extend(f"moved-path: {item}" for item in moved["failures"])
    result = {
        "format": "foamcad.package-qualification", "version": 1,
        "created_ns": time.time_ns(), "stage": str(stage),
        "bundle": bundle_result, "sbom": str(sbom_path),
        "sbom_sha256": digest_file(sbom_path), "sbom_completeness": completeness,
        "security": str(security_path), "security_sha256": digest_file(security_path),
        "licensing": str(license_path), "licensing_sha256": digest_file(license_path),
        "portable_zip": zip_first, "reproducibility_witness": zip_second,
        "portable_zip_reproducible": reproducible, "zip_verification": zip_verification,
        "moved_path": moved, "failures": summarize_failures(failures),
        "status": "pass" if not failures else "fail",
        "formal_security_approval": "required-external",
        "formal_licensing_approval": "required-external",
    }
    result["qualification_sha256"] = digest_value({key: value for key, value in result.items() if key != "created_ns"})
    atomic_json(output / "package-qualification.json", result)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--source-archive-sha256", default="")
    parser.add_argument("--security-policy", type=Path)
    parser.add_argument("--command-relative", default="bin/FoamCADCmd.exe")
    parser.add_argument("--moved-argument", action="append", default=[])
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args(argv)
    result = qualify(
        args.stage, args.output, source_url=args.source_url,
        source_revision=args.source_revision,
        source_archive_sha256=args.source_archive_sha256,
        security_policy=args.security_policy, command_relative=args.command_relative,
        moved_arguments=args.moved_argument or None, timeout_s=args.timeout,
    )
    print(f"package qualification: {result['status']} ({len(result['failures'])} blockers)")
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
