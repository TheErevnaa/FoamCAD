# SPDX-License-Identifier: LGPL-2.1-or-later
"""Compile and structurally audit the FoamCAD NSIS installer."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path


class InstallerAuditError(RuntimeError):
    pass


REQUIRED_DIRECTIVES = {
    "unicode": re.compile(r"(?im)^\s*Unicode\s+True\s*$"),
    # BUG-900: MultiUser.nsh sets the level from the chosen install scope.
    "execution-level": re.compile(r'(?im)^\s*(?:RequestExecutionLevel\s+(?:admin|user)\s*$|!include\s+"MultiUser\.nsh")'),
    "staged-input": re.compile(r"\$\{STAGE_DIR\}"),
    "uninstaller": re.compile(r"(?im)^\s*WriteUninstaller\b"),
    "display-version": re.compile(r"DisplayVersion"),
    "quiet-uninstall": re.compile(r"(?i)/S"),
    "user-data-preservation": re.compile(r"(?i)(preserve|user.?data|APPDATA)"),
    "manifest-install": re.compile(r"bundle-manifest\.json", re.IGNORECASE),
}

FORBIDDEN_PATTERNS = {
    "broad-user-data-delete": re.compile(r"(?im)^\s*RMDir\s+/r\s+\"?\$(?:APPDATA|LOCALAPPDATA|DOCUMENTS)"),
    "shell-execution": re.compile(r"(?im)^\s*(?:Exec|nsExec::Exec)\s+['\"](?:cmd|powershell)"),
    # BUG-903: a bare "get" matched every "Target"/"GetParameters" in any script.
    "download-at-install": re.compile(r"(?i)(?:inetc::|nsisdl::|https?://)"),
}


# BUG-900: the same per-user rules as foamcad.release.installer.audit_nsis, applied to a MultiUser script.
MULTIUSER = re.compile(r'(?im)^\s*!include\s+"MultiUser\.nsh"')
PER_USER_VIOLATIONS = {
    "elevating-multiuser-level": re.compile(r"(?im)^\s*!define\s+MULTIUSER_EXECUTIONLEVEL\s+(?!Standard\b)\w+"),
    "machine-hive": re.compile(r"(?im)^\s*(?:WriteReg\w+|DeleteReg\w+|ReadReg\w+)\s+HKLM\b"),
    "all-users-shell-folders": re.compile(r"(?im)^\s*SetShellVarContext\s+all\b"),
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def audit_script(script: str | Path) -> dict:
    script = Path(script).resolve()
    text = script.read_text("utf-8")
    checks = {name: bool(pattern.search(text)) for name, pattern in REQUIRED_DIRECTIVES.items()}
    forbidden = {name: bool(pattern.search(text)) for name, pattern in FORBIDDEN_PATTERNS.items()}
    failures = [f"missing:{name}" for name, ok in checks.items() if not ok]
    failures.extend(f"forbidden:{name}" for name, found in forbidden.items() if found)
    if MULTIUSER.search(text):
        failures.extend(f"per-user:{name}" for name, pattern in PER_USER_VIOLATIONS.items() if pattern.search(text))
    sections = re.findall(r"(?im)^\s*Section\s+(?:\"([^\"]+)\"|([^\s]+))", text)
    section_names = [left or right for left, right in sections]
    if "Uninstall" not in section_names:
        failures.append("missing:Uninstall-section")
    return {
        "script": str(script),
        "sha256": sha256(script),
        "required_checks": checks,
        "forbidden_checks": forbidden,
        "sections": section_names,
        "failures": failures,
        "status": "pass" if not failures else "fail",
    }


def compile_installer(script: Path, stage: Path, output: Path, makensis: str = "") -> dict:
    compiler = makensis or shutil.which("makensis") or shutil.which("makensis.exe") or ""
    if not compiler:
        return {
            "status": "blocked", "reason": "makensis is not installed",
            "compiler": "", "installer": "", "installer_sha256": "",
        }
    stage = stage.resolve()
    if not (stage / "bundle-manifest.json").is_file():
        raise InstallerAuditError("staged bundle is missing bundle-manifest.json")
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="foamcad_nsis_") as temporary:
        build = Path(temporary)
        completed = subprocess.run(
            [compiler, "/V4", f"/DSTAGE_DIR={stage}", f"/DOUTPUT_DIR={output}", str(script.resolve())],
            cwd=build, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
        )
        combined = (completed.stdout or "") + "\n" + (completed.stderr or "")
    candidates = sorted(output.glob("FoamCAD-*-Windows-*.exe"), key=lambda path: path.stat().st_mtime_ns)
    installer = candidates[-1] if candidates else None
    ok = completed.returncode == 0 and installer is not None and installer.stat().st_size > 0
    return {
        "status": "pass" if ok else "fail",
        "compiler": str(Path(compiler).resolve()),
        "returncode": completed.returncode,
        "output_tail": "\n".join(combined.splitlines()[-120:]),
        "installer": str(installer) if installer else "",
        "installer_sha256": sha256(installer) if installer else "",
        "installer_size": installer.stat().st_size if installer else 0,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--script", type=Path, required=True)
    parser.add_argument("--stage", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--makensis", default="")
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args(argv)
    audit = audit_script(args.script)
    compilation = None
    if args.stage and args.output_dir:
        compilation = compile_installer(args.script, args.stage, args.output_dir, args.makensis)
    result = {
        "format": "foamcad.installer-evidence", "version": 1,
        "audit": audit, "compilation": compilation,
        "status": "pass" if audit["status"] == "pass" and (
            compilation is None or compilation["status"] == "pass"
        ) else ("blocked" if compilation and compilation["status"] == "blocked" and audit["status"] == "pass" else "fail"),
        "clean_machine_install_matrix": "required-external",
    }
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.evidence.with_name(args.evidence.name + ".tmp")
    temporary.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", "utf-8")
    os.replace(temporary, args.evidence)
    print(f"installer audit: {result['status']}")
    return 0 if result["status"] in {"pass", "blocked"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
