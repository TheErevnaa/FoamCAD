# SPDX-License-Identifier: LGPL-2.1-or-later
"""Privacy-aware diagnostic support bundle assembly and verification."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import tempfile
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence

from .model import Decision, ReleaseDataError, digest_file, digest_value, relative_path, utc_ns, unique


class SupportBundleError(ReleaseDataError):
    """Diagnostic bundle policy or input is unsafe."""


_SECRET_WORD = rb"(?:password|passwd|passphrase|pwd|token|(?:api|access|private)[_ -]?key|secret|credential)"
#: PLAN-038 F-19-7: a secret in every form a log holds it: ini and environment (``MY_TOKEN_FILE=x``), JSON and repr
#: (quotes, also escaped, round the name and round a value with spaces), XML, a command line and its repr'd argv.
SENSITIVE = (
    re.compile(rb"(?i)" + _SECRET_WORD + rb"[a-z0-9_-]{0,40}"
               rb"(?:\\*[\"']?\s*[:=]\s*(?:b?\\*\"[^\"\r\n]*\"|b?\\*'[^'\r\n]*'|[^\s,;]+)"
               rb"|\\*[\"']?>[^<\r\n]+"
               rb"|[\"']\s+value\s*=\s*(?:\"[^\"\r\n]*\"|'[^'\r\n]*'))"),
    re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----(?:(?:[A-Za-z0-9+/=\s\\]|[A-Za-z-]+: [^\r\n]*)*"
               rb"-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----|(?:(?:[\r\n]|\\[rn])+[A-Za-z0-9+/=]+(?=[\r\n\\]|$))*)"),
    re.compile(rb"(?i)authorization\\*[\"']?\s*[:=]\s*\\*[\"']?(?:(?:bearer|basic|digest|token)\s+)?[^\s\"'\\,;]+"),
    re.compile(rb"(?i)(?<![a-z0-9-])--?[a-z0-9-]{0,40}?" + _SECRET_WORD + rb"[a-z0-9-]{0,40}"
               rb"(?:[\"']\s*,\s*(?:\"[^\"\r\n]*\"|'[^'\r\n]*')|[ \t]+(?:\"[^\"\r\n]*\"|'[^'\r\n]*'|(?!-)[^\s,;]+))"),
    re.compile(rb"(?<=://)[^\s/@\"'<>]+@"),  # https://user:password@host
    re.compile(rb"(?i)\b(?:bearer)\s+[a-z0-9._~+/=-]{16,}"),
    re.compile(rb"\b(?:sk-[A-Za-z0-9_-]{8,}|gh[a-z]_[A-Za-z0-9]{16,}|github_pat_\w{16,}|AKIA[0-9A-Z]{16}"
               rb"|xox[a-z]-[A-Za-z0-9-]{8,}|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*)"),
)
#: Who and which machine, as the environment and settings name them; the name of the setting stays.
_IDENTITY = re.compile(
    rb"((?<![A-Za-z0-9])(?:USER|LOGNAME|USERDOMAIN(?:_ROAMINGPROFILE)?|COMPUTERNAME|HOSTNAME|LOGONSERVER"
    rb"|(?i:user[_-]?name|login[_-]?name))\\*[\"']?\s*[:=][ \t]*\\*[\"']?)(?!\[REDACTED)([^\s\"',;][^\"',;\r\n]*)")
WINDOWS_USER = re.compile(rb"(?i)[A-Z]:[\\/]+Users[\\/]+[^\\/\r\n]+")
#: The lookbehind lets a match start only where a run of local-part characters starts. The matches are the same
#: (a leftmost match always starts there), but a long run without "@" is scanned once, not once per byte (BUG-2492).
EMAIL = re.compile(rb"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

#: N9-29: a local bundle never carries geometry (BRIEF: "excludes geometry ... by default"). Refused by
#: file suffix and by content signature, so a renamed model still stops at assembly.
GEOMETRY_SUFFIXES = frozenset((
    ".foamcad", ".fcstd", ".fcbak", ".bak", ".step", ".stp", ".iges", ".igs", ".brep", ".brp", ".stl", ".obj", ".3mf", ".ifc",
    ".dxf", ".dwg", ".sat", ".x_t", ".x_b", ".dmp", ".mdmp", ".msh", ".vtk", ".vtu", ".foam"))
GEOMETRY_SIGNATURES = (
    b"MDMP", b"ISO-10303-21", b"DBRep_DrawableShape", b"CASCADE Topology", b"solid ", b"ply\n",
    b"PK\x03\x04", b"AC10", b"AutoCAD Binary DXF")

#: Absolute paths other than the user-profile ones: the directories go, the file name stays.
#: M7 D-B028-6: a separator may be doubled, as in a repr()'d path ('C:\\N\\bin\\FoamCAD.exe' in a logged argv).
#: PLAN-038 F-19-7: a network path in its forms (\\server\share\..., //server/share/..., repr'd, \\?\UNC\server\...,
#: file://server/share/...), but no other URL. Group 1 is what goes, group 2 the file name.
_UNC_PATH = re.compile(rb"(?<![A-Za-z0-9:/\\\]])((?:(?i:file):)?[\\/]{2,}(?:\?[\\/]+(?i:UNC)[\\/]+)?[A-Za-z0-9][A-Za-z0-9._$-]*[\\/]+"
                       rb"(?:[^\\/:*?\"<>|\r\n]+[\\/]+)*)([^\\/:*?\"<>|\s']*)")
_DRIVE_PATH = re.compile(rb"((?:(?<![A-Za-z0-9])[A-Za-z]:|(?<![A-Za-z0-9.:/\\\]])(?=[\\/]+(?i:Users)[\\/]))[\\/]+"
                         rb"(?:[^\\/:*?\"<>|\r\n]+[\\/]+)*)([^\\/:*?\"<>|\s]*)")
_UNIX_PATH = re.compile(rb"(?<![A-Za-z0-9.\]])(/(?:home|Users|mnt|media|opt|var|tmp|srv|root|Volumes|private|cygdrive|[A-Za-z])/"
                        rb"(?:[^/\s\"'<>|]+/)*)([^/\s\"'<>|]*)")
#: a path that ends at a user's own folder names the user, not a file
_LONG_UNC = re.compile(rb"(?i)\?[\\/]+UNC[\\/]")
_USER_FOLDER = re.compile(rb"(?i)[\\/](?:Users|home|Documents and Settings)[\\/]+$")


@dataclass(frozen=True)
class DiagnosticInput:
    source: str
    destination: str
    media_type: str
    required: bool = True
    redact_text: bool = True
    maximum_bytes: int = 16 * 1024 * 1024
    #: M7 D-B028-7: replacements made while the file was staged (path folders, user names), for the manifest.
    staged: tuple = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "source", relative_path(self.source))
        object.__setattr__(self, "destination", relative_path(self.destination))
        if not self.media_type.strip() or self.maximum_bytes < 1:
            raise SupportBundleError("diagnostic media type and positive byte limit are required")
        for name in (self.source, self.destination):
            if Path(name).suffix.casefold() in GEOMETRY_SUFFIXES:
                raise SupportBundleError(
                    f"support bundles carry no geometry or crash dumps: {name!r} has a model or dump file type; "
                    f"remove it from the bundle (list it by name in a text file instead)")


def looks_like_geometry(content: bytes) -> bool:
    """True when the bytes start like a model, mesh, CAD exchange file or crash dump (BRIEF: no geometry)."""
    head = content[:64].lstrip()
    return any(head.startswith(signature) for signature in GEOMETRY_SIGNATURES)


def redact_paths(content: bytes, extra_names: Sequence[str] = ()) -> tuple[bytes, int]:
    """Drop the directories from absolute paths (the file name stays) and any literal user names given.

    `redact` already removes the user-profile folder (drive, Users, name); this removes the rest of the user's folder structure
    (project and document folders), which names clients and products, from a bundle meant to be handed on.
    """
    total = 0
    result = content
    for pattern, marker in ((_UNC_PATH, b"[PATH]\\"), (_DRIVE_PATH, b"[PATH]\\"), (_UNIX_PATH, b"[PATH]/")):
        def cut(match, marker=marker, unc=pattern is _UNC_PATH):
            folders, name = match.groups()
            if name and _USER_FOLDER.search(folders):
                name = b"[REDACTED-USER]"
            elif unc and len(re.findall(rb"[\\/]+[^\\/?]", folders + name)) - bool(_LONG_UNC.search(folders)) < 3:
                return b"[PATH]"  # the server and its share only: no file
            return marker + name

        result, count = pattern.subn(cut, result)
        total += count
    for name in extra_names:
        if len(name) >= 3:
            result, count = re.subn(rb"(?i)(?<![A-Za-z0-9@])" + re.escape(name.encode("utf-8")) + rb"(?![A-Za-z0-9@])",
                                    b"[REDACTED-USER]", result)
            total += count
    return result, total


@dataclass(frozen=True)
class Redaction:
    code: str
    count: int


def redact(content: bytes) -> tuple[bytes, tuple[Redaction, ...]]:
    result = content
    records = []
    for index, pattern in enumerate(SENSITIVE, 1):
        result, count = pattern.subn(b"[REDACTED-SECRET]", result)
        if count:
            records.append(Redaction(f"SECRET-{index}", count))
    result, count = _IDENTITY.subn(rb"\1[REDACTED-USER]", result)
    if count:
        records.append(Redaction("USER-NAME", count))
    result, count = WINDOWS_USER.subn(lambda _match: b"C:\\Users\\[REDACTED-USER]", result)
    if count:
        records.append(Redaction("WINDOWS-USER", count))
    result, count = EMAIL.subn(b"[REDACTED-EMAIL]", result)
    if count:
        records.append(Redaction("EMAIL", count))
    return result, tuple(records)


def assemble(
    source_root: Path,
    output: Path,
    inputs: Sequence[DiagnosticInput],
    *,
    candidate_id: str,
    support_case_id: str,
) -> dict:
    source_root = source_root.resolve()
    unique((item.destination.casefold() for item in inputs), what="diagnostic destinations")
    if output.exists():
        raise SupportBundleError("support bundle output already exists")
    entries = []
    missing = []
    payloads = []
    for item in sorted(inputs, key=lambda value: value.destination.casefold()):
        source = (source_root / item.source).resolve()
        try:
            source.relative_to(source_root)
        except ValueError as exc:
            raise SupportBundleError(f"diagnostic source escaped root: {item.source}") from exc
        if not source.is_file():
            if item.required:
                missing.append(item.source)
            continue
        if source.stat().st_size > item.maximum_bytes:
            raise SupportBundleError(f"diagnostic input exceeds byte limit: {item.source}")
        content = source.read_bytes()
        if looks_like_geometry(content):
            raise SupportBundleError(
                f"support bundles carry no geometry or crash dumps: {item.source!r} starts like a model or dump file; "
                f"remove it from the bundle")
        original_sha256 = hashlib.sha256(content).hexdigest()
        redactions = ()
        if item.redact_text:
            content, redactions = redact(content)
        redactions = tuple(item.staged) + tuple(redactions)
        payloads.append((item.destination, content))
        entries.append({
            "path": item.destination,
            "media_type": item.media_type,
            "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
            "source_sha256": original_sha256,
            "redactions": [asdict(record) for record in redactions],
        })
    if missing:
        raise SupportBundleError(f"required diagnostic inputs are missing: {sorted(missing)}")
    manifest_body = {
        "format": "foamcad.support-bundle",
        "version": 1,
        "candidate_id": candidate_id,
        "support_case_id": support_case_id,
        "entries": entries,
        "created_ns": utc_ns(),
    }
    manifest = manifest_body | {"manifest_sha256": digest_value(manifest_body)}
    output.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
    os.close(handle)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for relative, content in payloads:
                info = zipfile.ZipInfo(relative, (1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (0o600 & 0xFFFF) << 16
                archive.writestr(info, content)
            info = zipfile.ZipInfo("support-manifest.json", (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o600 & 0xFFFF) << 16
            archive.writestr(info, json.dumps(manifest, sort_keys=True, indent=2).encode("utf-8") + b"\n")
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    return manifest | {"bundle_sha256": digest_file(output), "bundle_size": output.stat().st_size}


def verify(path: Path) -> tuple[str, ...]:
    failures = []
    try:
        with zipfile.ZipFile(path, "r") as archive:
            names = archive.namelist()
            if "support-manifest.json" not in names:
                return ("support manifest is missing",)
            manifest = json.loads(archive.read("support-manifest.json"))
            body = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
            if manifest.get("manifest_sha256") != digest_value(body):
                failures.append("support manifest digest mismatch")
            declared = {item["path"]: item for item in manifest.get("entries", [])}
            actual = set(names) - {"support-manifest.json"}
            for missing in sorted(set(declared) - actual):
                failures.append(f"support entry missing: {missing}")
            for extra in sorted(actual - set(declared)):
                failures.append(f"untracked support entry: {extra}")
            for relative in sorted(set(declared) & actual):
                try:
                    relative_path(relative)
                    content = archive.read(relative)
                    entry = declared[relative]
                    if len(content) != entry["size"] or hashlib.sha256(content).hexdigest() != entry["sha256"]:
                        failures.append(f"support entry changed: {relative}")
                    if any(pattern.search(content) for pattern in SENSITIVE):
                        failures.append(f"support entry contains secret signature: {relative}")
                except (KeyError, TypeError, ReleaseDataError) as exc:
                    failures.append(f"invalid support entry {relative}: {exc}")
    except (OSError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
        failures.append(f"support bundle unreadable: {exc}")
    return tuple(failures)


def stage_local_inputs(diagnostics: Path, report_text: str, system_text: str, stage: Path,
                       ids: "dict | None" = None, user_names: Sequence[str] = ()):
    """Stage what a user-made, local-only bundle holds and return ``(inputs, info)``.

    fault.log and the Report view text go in (redacted by `assemble`, and with the folders of
    absolute paths removed by `redact_paths`); crash dumps are only listed by name and size,
    because a minidump can hold model data and the bundle is meant to be safe to hand to
    someone. `ids` (product build, session and document identifiers; no file names) are written
    into system.txt so support can tie the bundle to a build. No model geometry is ever staged.
    Nothing is sent anywhere.
    """
    stage.mkdir(parents=True, exist_ok=True)
    inputs = []
    path_redactions = [0]

    def add(name, text, required=True):
        cleaned, folders = redact_paths(text.encode("utf-8"))
        cleaned, users = redact_paths(cleaned, user_names)
        path_redactions[0] += folders + users
        (stage / name).write_bytes(cleaned)
        staged = tuple(Redaction(code, count) for code, count in (("PATH-FOLDERS", folders), ("USER-NAME", users)) if count)
        inputs.append(DiagnosticInput(name, name, "text/plain", required=required, staged=staged))

    diagnostics = Path(diagnostics)
    fault = diagnostics / "fault.log"
    if fault.is_file():
        add("fault.log", fault.read_text(encoding="utf-8", errors="replace"))
    dumps = sorted(diagnostics.glob("*.dmp")) if diagnostics.is_dir() else []
    lines = [f"{dump.name}  {dump.stat().st_size} bytes" for dump in dumps]
    add("crash-dumps.txt", "Crash dumps found (not included: a dump can hold model data; "
                           "send one only if you choose to):\n" + ("\n".join(lines) or "none") + "\n")
    add("report-view.txt", report_text)
    id_lines = "".join(f"{key}: {value}\n" for key, value in sorted((ids or {}).items()))
    add("system.txt", system_text + "\n" + (("ids:\n" + id_lines) if id_lines else ""))
    return inputs, {"dumps": len(dumps), "fault_log": fault.is_file(), "path_redactions": path_redactions[0]}


def preview_text(manifest: dict, info: dict) -> str:
    """What the user is shown BEFORE the bundle is saved: every file, its size and what was removed."""
    lines = ["This support bundle will contain these files (nothing is uploaded; you decide where it goes):", ""]
    for entry in manifest["entries"]:
        removed = sum(item["count"] for item in entry["redactions"] if item["code"] != "PATH-FOLDERS")
        note = f", {removed} secret/e-mail/user item(s) removed" if removed else ""
        lines.append(f"  {entry['path']}  ({entry['size']} bytes{note})")
    lines.append("  support-manifest.json  (the list above with each file's checksum)")  # M7 D-B028-5
    lines += [
        "",
        f"Folders removed from {info.get('path_redactions', 0)} file path(s); only file names remain.",
        f"Crash dumps: {info.get('dumps', 0)} listed by name, none copied.",
        "Model geometry: none included.",
        f"Bundle id: {manifest['support_case_id']}",
    ]
    return "\n".join(lines)
