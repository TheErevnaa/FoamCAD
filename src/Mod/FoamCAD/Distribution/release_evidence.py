# SPDX-License-Identifier: LGPL-2.1-or-later
"""Generate deterministic FC11 SBOM and source/license compliance evidence."""

from __future__ import annotations

import argparse
import email.parser
import hashlib
import json
import re
from pathlib import Path


REQUIRED_NOTICE_TERMS = (
    "freecad",  # upstream attribution is a licence requirement (named exception in brand_audit.py)
    "lgpl",
    "open cascade",
    "foamcad",
)


def _metadata_components(stage: Path) -> list[dict]:
    components = []
    for metadata in sorted(stage.glob("Lib/site-packages/*.dist-info/METADATA")):
        message = email.parser.Parser().parsestr(metadata.read_text("utf-8", errors="replace"))
        name = message.get("Name")
        version = message.get("Version")
        if not name or not version:
            continue
        license_value = message.get("License") or message.get("Classifier", "UNKNOWN")
        components.append({
            "type": "library",
            "name": name,
            "version": version,
            "licenses": [{"license": {"name": license_value}}],
            "purl": f"pkg:pypi/{name.lower()}@{version}",
        })
    return components


_NATIVE_SUFFIXES = {".exe", ".dll", ".pyd", ".so", ".dylib"}


def _family(path: str) -> str:
    name = Path(path).name.lower()
    if name.startswith(("qt6", "pyside6", "shiboken6")):
        return "Qt/PySide"
    if name.startswith(("tk", "tbb")):
        return "Open CASCADE or runtime dependency"
    if name.startswith("python"):
        return "CPython"
    if "foamcad" in name:
        return "FoamCAD"
    if name.startswith(("libssl", "libcrypto", "openssl")):
        return "OpenSSL"
    if name.startswith(("vcruntime", "msvcp", "concrt", "ucrt")):
        return "Microsoft runtime"
    if path.lower().startswith("bin/plugins/"):
        return "Qt plugin"
    if path.lower().endswith(".pyd"):
        return "Python native extension"
    return "native dependency"


def _native_components(manifest: dict) -> list[dict]:
    components = []
    for item in manifest.get("files", []):
        path = item.get("path", "")
        if Path(path).suffix.lower() not in _NATIVE_SUFFIXES:
            continue
        digest = item.get("sha256", "")
        bom_ref = f"file:{digest}:{path}"
        components.append({
            "type": "file",
            "bom-ref": bom_ref,
            "name": Path(path).name,
            "version": "file-version-unavailable",
            "hashes": [{"alg": "SHA-256", "content": digest}],
            "properties": [
                {"name": "foamcad:path", "value": path},
                {"name": "foamcad:size", "value": str(item.get("size", 0))},
                {"name": "foamcad:native_family", "value": _family(path)},
            ],
        })
    return components


def _file_inventory(manifest: dict, components: list[dict]) -> dict:
    files = manifest.get("files", [])
    native_paths = {
        prop["value"]
        for component in components
        if component.get("type") == "file"
        for prop in component.get("properties", [])
        if prop.get("name") == "foamcad:path"
    }
    missing_hash = [item.get("path", "") for item in files if not item.get("sha256")]
    native_files = [
        item.get("path", "")
        for item in files
        if Path(item.get("path", "")).suffix.lower() in _NATIVE_SUFFIXES
    ]
    unaccounted_native = sorted(set(native_files) - native_paths)
    return {
        "manifest_files": len(files),
        "manifest_bytes": sum(int(item.get("size", 0)) for item in files),
        "files_with_sha256": len(files) - len(missing_hash),
        "native_files": len(native_files),
        "native_components": len(native_paths),
        "missing_hash_paths": missing_hash,
        "unaccounted_native_paths": unaccounted_native,
        "coverage": "complete" if not missing_hash and not unaccounted_native else "incomplete",
    }


def generate(stage: Path, *, source_url: str, source_revision: str) -> tuple[dict, dict]:
    manifest_path = stage / "bundle-manifest.json"
    manifest = json.loads(manifest_path.read_text("utf-8"))
    application_ref = f"pkg:generic/foamcad@{manifest['version']}"
    components = [{
        "type": "application",
        "bom-ref": application_ref,
        "name": manifest.get("product", "FoamCAD"),
        "version": manifest["version"],
        "properties": [
            {"name": "foamcad:source_url", "value": source_url},
            {"name": "foamcad:source_revision", "value": source_revision},
        ],
    }, *_metadata_components(stage), *_native_components(manifest)]
    components = sorted(
        components,
        key=lambda item: (item["type"], item["name"].lower(), item.get("bom-ref", "")),
    )
    inventory = _file_inventory(manifest, components)
    dependency_refs = sorted(
        item.get("bom-ref") or item.get("purl")
        for item in components
        if item.get("type") != "application" and (item.get("bom-ref") or item.get("purl"))
    )
    sbom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "component": {"type": "application", "bom-ref": application_ref, "name": "FoamCAD", "version": manifest["version"]},
            "properties": [
                {"name": "foamcad:bundle_manifest_sha256", "value": hashlib.sha256((stage / "bundle-manifest.json").read_bytes()).hexdigest()},
                {"name": "foamcad:file_inventory_coverage", "value": inventory["coverage"]},
            ],
        },
        "components": components,
        "dependencies": [{"ref": application_ref, "dependsOn": dependency_refs}],
    }

    notice_files = sorted(
        path for path in stage.rglob("*")
        if path.is_file() and any(term in path.name.lower() for term in ("license", "copying", "notice"))
    )
    notice_text = "\n".join(
        path.read_text("utf-8", errors="replace") for path in notice_files
    ).lower()
    missing = [term for term in REQUIRED_NOTICE_TERMS if term not in notice_text]
    report = {
        "product": manifest.get("product", "FoamCAD"),
        "version": manifest["version"],
        "source": {"url": source_url, "revision": source_revision},
        "notice_files": [path.relative_to(stage).as_posix() for path in notice_files],
        "required_notice_terms": list(REQUIRED_NOTICE_TERMS),
        "missing_notice_terms": missing,
        "file_inventory": inventory,
        "build_provenance": manifest.get("build_provenance"),
        "status": "pass" if (
            not missing
            and source_url
            and source_revision
            and inventory["coverage"] == "complete"
        ) else "fail",
        "formal_legal_review": "external approval required",
    }
    return sbom, report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--source-revision", required=True)
    args = parser.parse_args(argv)
    sbom, report = generate(
        args.stage.resolve(), source_url=args.source_url, source_revision=args.source_revision
    )
    (args.stage / "foamcad-sbom.cdx.json").write_text(
        json.dumps(sbom, indent=2, sort_keys=True) + "\n", "utf-8"
    )
    (args.stage / "source-license-compliance.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", "utf-8"
    )
    print(f"SBOM components: {len(sbom['components'])}; compliance: {report['status']}")
    return 0 if report["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
