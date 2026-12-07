# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native dependency closure from captured PE inspection records."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_file, digest_value, relative_path, sha256_text, utc_ns, unique


class NativeDependencyError(ReleaseDataError):
    """Native dependency evidence is incomplete or ambiguous."""


SYSTEM_DLLS = {
    "advapi32.dll", "bcrypt.dll", "comdlg32.dll", "crypt32.dll", "dwmapi.dll",
    "gdi32.dll", "imm32.dll", "iphlpapi.dll", "kernel32.dll", "mpr.dll",
    "netapi32.dll", "ntdll.dll", "ole32.dll", "oleaut32.dll", "opengl32.dll",
    "powrprof.dll", "psapi.dll", "rpcrt4.dll", "secur32.dll", "setupapi.dll",
    "shell32.dll", "shlwapi.dll", "user32.dll", "userenv.dll", "uxtheme.dll",
    "version.dll", "winhttp.dll", "winmm.dll", "ws2_32.dll",
}
API_SET = re.compile(r"^(?:api|ext)-ms-win-[a-z0-9-]+-l\d+-\d+-\d+\.dll$", re.I)
DLL_NAME = re.compile(r"^[A-Za-z0-9_.+-]+\.dll$", re.I)


@dataclass(frozen=True)
class NativeBinary:
    path: str
    sha256: str
    machine: str
    imports: tuple[str, ...]
    delay_imports: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", relative_path(self.path))
        object.__setattr__(self, "sha256", sha256_text(self.sha256, field_name="native binary sha256"))
        if self.machine not in {"x64", "arm64"}:
            raise NativeDependencyError("native binary machine must be x64 or arm64")
        for name in (*self.imports, *self.delay_imports):
            if not DLL_NAME.fullmatch(name):
                raise NativeDependencyError(f"invalid DLL import name: {name}")
        object.__setattr__(self, "imports", unique(tuple(item.casefold() for item in self.imports), what="native imports"))
        object.__setattr__(self, "delay_imports", unique(tuple(item.casefold() for item in self.delay_imports), what="delay imports"))

    def to_dict(self) -> dict:
        return asdict(self)


def parse_dumpbin_dependencies(text: str) -> tuple[str, ...]:
    dependencies = []
    active = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.casefold() in {"image has the following dependencies:", "image has the following delay load dependencies:"}:
            active = True
            continue
        if active and DLL_NAME.fullmatch(line):
            dependencies.append(line.casefold())
        elif active and line and dependencies and not line.startswith("Summary"):
            # dumpbin adds blank lines and section summaries; unrelated text ends the list.
            active = False
    return tuple(dict.fromkeys(dependencies))


def inventory_native(stage_root: Path, captured: Mapping[str, Mapping]) -> tuple[NativeBinary, ...]:
    stage_root = stage_root.resolve()
    binaries = []
    actual = sorted(
        path for path in stage_root.rglob("*")
        if path.is_file() and path.suffix.casefold() in {".exe", ".dll", ".pyd"}
    )
    normalized_capture = {relative_path(key).casefold(): value for key, value in captured.items()}
    for path in actual:
        relative = path.relative_to(stage_root).as_posix()
        value = normalized_capture.get(relative.casefold())
        if value is None:
            raise NativeDependencyError(f"native inspection record missing: {relative}")
        binaries.append(NativeBinary(
            relative,
            digest_file(path),
            value["machine"],
            tuple(value.get("imports", ())),
            tuple(value.get("delay_imports", ())),
        ))
    extras = set(normalized_capture) - {item.path.casefold() for item in binaries}
    if extras:
        raise NativeDependencyError(f"inspection records reference absent binaries: {sorted(extras)}")
    return tuple(binaries)


def evaluate_closure(
    binaries: Sequence[NativeBinary],
    *,
    allowed_system: Iterable[str] = SYSTEM_DLLS,
    allowed_external: Iterable[str] = (),
) -> dict:
    by_name: dict[str, list[NativeBinary]] = {}
    for binary in binaries:
        by_name.setdefault(Path(binary.path).name.casefold(), []).append(binary)
    system = {item.casefold() for item in allowed_system}
    external = {item.casefold() for item in allowed_external}
    findings = []
    edges = []
    for name, providers in sorted(by_name.items()):
        digests = {item.sha256 for item in providers}
        if len(digests) > 1:
            findings.append({
                "code": "NATIVE-DUPLICATE-NAME",
                "severity": "high",
                "subject": name,
                "detail": "multiple staged binaries share a name with different bytes",
            })
    for binary in sorted(binaries, key=lambda item: item.path.casefold()):
        for dependency in (*binary.imports, *binary.delay_imports):
            if dependency in by_name:
                resolution = "staged"
            elif dependency in system or API_SET.fullmatch(dependency):
                resolution = "windows-system"
            elif dependency in external:
                resolution = "approved-external"
            else:
                resolution = "missing"
                findings.append({
                    "code": "NATIVE-MISSING-DEPENDENCY",
                    "severity": "critical",
                    "subject": binary.path,
                    "detail": f"unresolved native dependency: {dependency}",
                })
            edges.append({
                "binary": binary.path,
                "dependency": dependency,
                "resolution": resolution,
                "delay_loaded": dependency in binary.delay_imports,
            })
    body = {
        "format": "foamcad.native-closure",
        "version": 1,
        "binaries": [item.to_dict() for item in binaries],
        "edges": edges,
        "findings": findings,
        "decision": (Decision.PASS if binaries and not findings else Decision.FAIL).value,
        "created_ns": utc_ns(),
    }
    return body | {"closure_sha256": digest_value(body)}


def compare_architectures(binaries: Sequence[NativeBinary], expected: str) -> tuple[str, ...]:
    if expected not in {"x64", "arm64"}:
        raise NativeDependencyError("expected architecture must be x64 or arm64")
    return tuple(
        f"{item.path}: expected {expected}, found {item.machine}"
        for item in binaries
        if item.machine != expected
    )
