# SPDX-License-Identifier: LGPL-2.1-or-later
"""Add-on Manager core (PLAN-034 R3b, ADR-EXT-001 amendment 2026-12-15).

An add-on is a folder, or a ``.zip`` of it, holding ``foamcad-addon.json`` (the
`release.extensions.ExtensionDefinition` fields plus the ribbon tabs it adds) and the ``Init.py`` /
``InitGui.py`` that register its `foamcad.ribbon.Contribution`. It is installed as ``<user Mod>/<id>``.

This module lists, checks, installs, removes, enables and approves add-ons. It is pure Python and never asks
the application: the caller gives the user Mod folder (`mod_dir`) and the parameter group of the "Disabled
extensions" setting (`params`: anything with ``GetString`` / ``SetString``). Checking a package reads its
files; it never imports or runs them.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path

from . import ribbon
from .release.extensions import (ExtensionDefinition, ExtensionPermission, ExtensionPolicy,
                                 evaluate_extension)
from .release.model import ReleaseDataError, digest_file

MANIFEST_NAME = "foamcad-addon.json"
MANIFEST_FORMAT = "foamcad.addon"
MANIFEST_VERSION = 1
ENTRY_POINTS = ("Init.py", "InitGui.py")
#: The vocabulary of ``Resources/extension-policy.template.json``. A permission is a declaration the user
#: can read before installing, not a sandbox (ADR-EXT-001).
ALLOWED_PERMISSIONS = ("document-read", "document-write", "temporary-files", "controlled-subprocess",
                       "local-solver")
FORBIDDEN_PERMISSIONS = ("credential-store", "arbitrary-network", "shell", "registry-write", "system-install")
#: Preferences > FoamCAD > Add-ons, the Enabled ticks. `Init.py` reads it before any add-on's GUI loads.
DISABLED_GROUP = "User parameter:BaseApp/Preferences/Mod/FoamCAD/Extensions"
DISABLED_KEY = "Disabled"
PENDING_NAME = "addons-pending.json"
TRASH_NAME = "AddonTrash"

_ID = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")


class AddonError(Exception):
    """An add-on package or request was refused; the message is the reason shown to the user."""


@dataclass(frozen=True)
class Manifest:
    definition: ExtensionDefinition
    name: str
    tabs: tuple[tuple[str, str], ...]  # (tab_id, label)
    ribbon_api: str

    @property
    def extension_id(self) -> str:
        return self.definition.extension_id


@dataclass(frozen=True)
class AddonState:
    folder: str  # its folder name in the user Mod folder; "" for a contribution registered from elsewhere
    extension_id: str
    name: str
    version: str
    publisher: str
    tabs: tuple[str, ...]  # ribbon tab labels
    trust: str  # "approved" or "unverified"
    enabled: bool
    loaded: bool  # its ribbon contribution is registered in this process
    has_manifest: bool
    pending_removal: bool
    problems: tuple[str, ...]
    path: str

    def to_dict(self) -> dict:
        return asdict(self) | {"tabs": list(self.tabs), "problems": list(self.problems)}


# -- the manifest -----------------------------------------------------------------------------------

def read_manifest(folder) -> Manifest:
    """The manifest of the add-on in `folder`. Raises `AddonError` with the reason when it is unusable."""
    path = Path(folder) / MANIFEST_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        raise AddonError(f"{MANIFEST_NAME} is missing") from None
    except ValueError as exc:
        raise AddonError(f"{MANIFEST_NAME} is not valid JSON: {exc}") from None
    try:
        if data.get("format") != MANIFEST_FORMAT or data.get("format_version") != MANIFEST_VERSION:
            raise AddonError(f"{MANIFEST_NAME}: format must be {MANIFEST_FORMAT!r} version {MANIFEST_VERSION}")
        extension_id = str(data["id"])
        if not _ID.match(extension_id) or extension_id == "foamcad":
            raise AddonError(f"invalid add-on id {extension_id!r} (lower case letters, digits, '.', '_', '-')")
        tabs = tuple((str(tab["id"]), str(tab["label"])) for tab in data["tabs"])
        if not tabs or any(not _ID.match(tab_id) or not label.strip() for tab_id, label in tabs):
            raise AddonError("an add-on needs at least one ribbon tab with an id and a label")
        definition = ExtensionDefinition(
            extension_id=extension_id,
            version=str(data["version"]),
            publisher=str(data["publisher"]),
            root=extension_id,
            entry_points=tuple(str(item) for item in data["entry_points"]),
            permissions=tuple(ExtensionPermission(str(item["permission"]), str(item["rationale"]))
                              for item in data.get("permissions", ())),
            files=tuple((str(path), str(digest)) for path, digest in dict(data["files"]).items()),
        )
    except AddonError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, ReleaseDataError) as exc:
        detail = f"missing field {exc}" if isinstance(exc, KeyError) else str(exc)
        raise AddonError(f"{MANIFEST_NAME}: {detail}") from None
    return Manifest(definition, str(data.get("name") or extension_id), tabs,
                    str(data.get("ribbon_api", ribbon.RIBBON_API_VERSION)))


def _file_findings(manifest: Manifest, folder: Path, *, strict: bool) -> list[str]:
    """`evaluate_extension` on the folder. The manifest cannot hold its own digest, so it is taken as found.
    Not `strict` (an installed add-on): files it wrote for itself after the install are not findings."""
    definition = manifest.definition
    files = tuple((path, digest) for path, digest in definition.files if path != MANIFEST_NAME)
    files += ((MANIFEST_NAME, digest_file(folder / MANIFEST_NAME)),)
    checked = ExtensionDefinition(definition.extension_id, definition.version, definition.publisher,
                                  definition.root, definition.entry_points, definition.permissions, files)
    policy = ExtensionPolicy(allowed_publishers=(definition.publisher,),
                             allowed_permissions=ALLOWED_PERMISSIONS,
                             forbidden_permissions=FORBIDDEN_PERMISSIONS,
                             require_signature=False, require_production_approval=False,
                             reject_untracked_files=strict)
    try:
        return list(evaluate_extension(checked, policy, folder)["findings"])
    except ReleaseDataError as exc:
        return [str(exc)]


def _label_findings(manifest: Manifest, taken: dict) -> list[str]:
    findings = []
    seen = set()
    for _tab_id, label in manifest.tabs:
        if label in seen:
            findings.append(f"tab label {label!r} is used twice")
        elif label in taken:
            findings.append(f"tab label {label!r} is already used by {taken[label]}")
        seen.add(label)
    return findings


def check_package(folder, *, reserved_labels=(), others=(), strict=True) -> list[str]:
    """Why the add-on in `folder` must be refused; empty when it is good.

    `reserved_labels` are the built-in tab labels, `others` the manifests of the add-ons already installed
    (a second add-on with the same id, or with one of their tab labels, is refused).
    """
    folder = Path(folder)
    try:
        manifest = read_manifest(folder)
    except AddonError as exc:
        return [str(exc)]
    findings = []
    if manifest.ribbon_api != ribbon.RIBBON_API_VERSION:
        findings.append(f"ribbon API version {manifest.ribbon_api!r} is not supported "
                        f"(this FoamCAD supports {ribbon.RIBBON_API_VERSION!r})")
    entries = manifest.definition.entry_points
    if not entries or any(entry not in ENTRY_POINTS for entry in entries):
        findings.append("entry points must be Init.py and/or InitGui.py")
    findings += _file_findings(manifest, folder, strict=strict)
    taken = {label: "a built-in tab" for label in reserved_labels}
    for other in others:
        if other.extension_id == manifest.extension_id:
            findings.append(f"add-on {manifest.extension_id!r} is already installed "
                            f"(version {other.definition.version})")
            continue
        for _tab_id, label in other.tabs:
            taken.setdefault(label, f"add-on {other.extension_id!r}")
    for contribution in ribbon.contributions():
        if contribution.extension_id != manifest.extension_id:
            for tab in contribution.tabs:
                taken.setdefault(tab.label, f"add-on {contribution.extension_id!r}")
    return findings + _label_findings(manifest, taken)


def pack(source, zip_path) -> str:
    """Package the add-on folder `source` as `zip_path`, writing the file digests into its manifest.

    The source manifest gives everything but ``files``; ``__pycache__`` folders are left out. This is the
    packaging step for add-on authors (and for the tests); it changes nothing in `source`.
    """
    source = Path(source)
    try:
        data = json.loads((source / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AddonError(f"{MANIFEST_NAME}: {exc}") from None
    files = [path for path in sorted(item for item in source.rglob("*") if item.is_file())
             if "__pycache__" not in path.parts and path.name != MANIFEST_NAME]
    data["files"] = {path.relative_to(source).as_posix(): digest_file(path) for path in files}
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST_NAME, json.dumps(data, indent=2))
        for path in files:
            archive.write(path, path.relative_to(source).as_posix())
    return str(zip_path)


def _unpack(zip_path, into: Path) -> Path:
    """Extract a package and return the folder that holds its manifest (the root, or its one top folder)."""
    try:
        with zipfile.ZipFile(zip_path) as archive:
            for info in archive.infolist():
                parts = info.filename.replace("\\", "/").rstrip("/").split("/")
                if info.filename.startswith(("/", "\\")) or ":" in info.filename \
                        or any(part in ("", ".", "..") for part in parts):
                    raise AddonError(f"the package holds an unsafe path: {info.filename!r}")
            archive.extractall(into)
    except (zipfile.BadZipFile, OSError) as exc:
        raise AddonError(f"cannot read the package: {exc}") from None
    if (into / MANIFEST_NAME).is_file():
        return into
    children = [child for child in into.iterdir()]
    if len(children) == 1 and (children[0] / MANIFEST_NAME).is_file():
        return children[0]
    raise AddonError(f"{MANIFEST_NAME} is missing")


# -- where things live ------------------------------------------------------------------------------

def disabled_names(params) -> frozenset[str]:
    """The add-on names in the "Disabled extensions" setting, lower case (none when `params` is None)."""
    if params is None:
        return frozenset()
    text = str(params.GetString(DISABLED_KEY, "") or "")
    return frozenset(name.strip().lower() for name in text.replace(",", ";").split(";") if name.strip())


def set_enabled(names, enabled: bool, params) -> frozenset[str]:
    """Tick or untick add-ons in the setting `Init.py` reads at the next start. Returns the disabled set.

    `names` is one name or several (an add-on's folder name and its id when they differ).
    """
    names = {names} if isinstance(names, str) else set(names)
    names = {name.strip().lower() for name in names if name and name.strip()}
    disabled = set(disabled_names(params))
    disabled = disabled - names if enabled else disabled | names
    params.SetString(DISABLED_KEY, ";".join(sorted(disabled)))
    return frozenset(disabled)


def _pending_path(mod_dir) -> Path:
    return Path(mod_dir).parent / PENDING_NAME


def pending_removals(mod_dir) -> tuple[str, ...]:
    """Folder names whose removal waits for the next start."""
    try:
        data = json.loads(_pending_path(mod_dir).read_text(encoding="utf-8"))
        return tuple(str(name) for name in data["remove"])
    except (OSError, ValueError, KeyError, TypeError):
        return ()


def _write_pending(mod_dir, names) -> None:
    path = _pending_path(mod_dir)
    if names:
        path.write_text(json.dumps({"remove": sorted(set(names))}), encoding="utf-8")
    elif path.exists():
        path.unlink()


# -- listing ----------------------------------------------------------------------------------------

def _folders(mod_dir: Path) -> list[Path]:
    if not mod_dir.is_dir():
        return []
    return sorted((child for child in mod_dir.iterdir() if child.is_dir() and not child.name.startswith(".")),
                  key=lambda child: child.name.lower())


def installed_manifests(mod_dir) -> dict:
    """`{folder name: Manifest}` for the installed add-ons that have a readable manifest."""
    found = {}
    for folder in _folders(Path(mod_dir)):
        try:
            found[folder.name] = read_manifest(folder)
        except AddonError:
            continue
    return found


def list_installed(mod_dir, *, params=None, approvals=None, reserved_labels=()) -> list[AddonState]:
    """One `AddonState` per folder of the user Mod folder, then per contribution registered from elsewhere."""
    mod_dir = Path(mod_dir)
    disabled = disabled_names(params)
    approvals = ribbon.read_approvals() if approvals is None else approvals
    pending = {name.lower() for name in pending_removals(mod_dir)}
    live = {contribution.extension_id: contribution for contribution in ribbon.contributions()}
    manifests = installed_manifests(mod_dir)
    states, seen = [], set()
    for folder in _folders(mod_dir):
        manifest = manifests.get(folder.name)
        extension_id = manifest.extension_id if manifest else folder.name.lower()
        contribution = live.get(extension_id)
        seen.add(extension_id)
        if manifest is not None:
            others = [other for name, other in manifests.items() if name != folder.name]
            problems = check_package(folder, reserved_labels=reserved_labels, others=others, strict=False)
            name, version = manifest.name, manifest.definition.version
            publisher, tabs = manifest.definition.publisher, tuple(label for _tab_id, label in manifest.tabs)
        else:
            try:
                read_manifest(folder)
            except AddonError as exc:
                problems = [str(exc)]
            name, publisher = folder.name, ""
            version = contribution.version if contribution else ""
            tabs = tuple(tab.label for tab in contribution.tabs) if contribution else ()
        states.append(AddonState(
            folder=folder.name, extension_id=extension_id, name=name, version=version, publisher=publisher,
            tabs=tabs, trust="approved" if version and approvals.get(extension_id) == version else "unverified",
            enabled=not ({folder.name.lower(), extension_id} & disabled), loaded=contribution is not None,
            has_manifest=manifest is not None, pending_removal=folder.name.lower() in pending,
            problems=tuple(problems), path=str(folder)))
    for extension_id, contribution in live.items():
        if extension_id not in seen:
            states.append(AddonState(
                folder="", extension_id=extension_id, name=extension_id, version=contribution.version,
                publisher="", tabs=tuple(tab.label for tab in contribution.tabs),
                trust="approved" if approvals.get(extension_id) == contribution.version else "unverified",
                enabled=extension_id not in disabled, loaded=True, has_manifest=False, pending_removal=False,
                problems=(), path=""))
    return states


def report(mod_dir, params=None) -> list[dict]:
    """The installed add-ons and their state as plain data (the MCP `capabilities` tool; read only).

    Without ``loaded``: the process that answers is not always the window that loaded the add-ons."""
    return [{key: value for key, value in state.to_dict().items() if key != "loaded"}
            for state in list_installed(mod_dir, params=params)]


def _state(name: str, mod_dir, **kwargs) -> AddonState:
    for state in list_installed(mod_dir, **kwargs):
        if name and name.lower() in (state.folder.lower(), state.extension_id):
            return state
    raise AddonError(f"add-on {name!r} is not installed")


# -- install, remove, approve -----------------------------------------------------------------------

def install(source, mod_dir, *, params=None, reserved_labels=(), replace=False) -> AddonState:
    """Install the package `source` (a ``.zip`` or a folder) as ``<mod_dir>/<id>``.

    The package is checked first and refused with the reasons (`AddonError`) when it fails; nothing is
    copied then. `replace` updates an installed add-on of the same id: the files its old manifest lists are
    replaced, files it wrote for itself (a licence key, its settings) stay. No add-on code is run.
    """
    mod_dir = Path(mod_dir)
    source = Path(source)
    with tempfile.TemporaryDirectory(prefix="foamcad-addon-") as scratch:
        if source.is_dir():
            folder = source
        elif source.is_file():
            folder = _unpack(source, Path(scratch))
        else:
            raise AddonError(f"no such package: {source}")
        manifest = read_manifest(folder)
        installed = installed_manifests(mod_dir)
        target = mod_dir / manifest.extension_id
        exists = target.exists() or any(other.extension_id == manifest.extension_id
                                        for other in installed.values())
        others = [other for name, other in installed.items()
                  if not (replace and other.extension_id == manifest.extension_id)]
        findings = check_package(folder, reserved_labels=reserved_labels, others=others)
        if exists and not replace and not any("already installed" in item for item in findings):
            findings.append(f"add-on {manifest.extension_id!r} is already installed")
        if findings:
            raise AddonError("; ".join(findings))
        if exists:
            for name, other in installed.items():
                if other.extension_id == manifest.extension_id:
                    for path, _digest in other.definition.files:
                        try:
                            (mod_dir / name / path).unlink()
                        except OSError:
                            pass
        try:
            mod_dir.mkdir(parents=True, exist_ok=True)
            shutil.copytree(folder, target, dirs_exist_ok=exists)
        except OSError as exc:
            if not exists:
                shutil.rmtree(target, ignore_errors=True)
            raise AddonError(f"cannot copy the add-on to {target}: {exc}") from None
    _write_pending(mod_dir, [name for name in pending_removals(mod_dir)
                             if name.lower() != manifest.extension_id])
    return _state(manifest.extension_id, mod_dir, params=params, reserved_labels=reserved_labels)


def _delete(mod_dir: Path, name: str) -> bool:
    """Move the folder out of the Mod folder and delete it. False when its files are in use."""
    folder = mod_dir / name
    if not folder.exists():
        return True
    trash = mod_dir.parent / TRASH_NAME
    try:
        trash.mkdir(parents=True, exist_ok=True)
        os.rename(folder, tempfile.mkdtemp(prefix=name + "-", dir=trash) + os.sep + name)
    except OSError:
        return False
    shutil.rmtree(trash, ignore_errors=True)
    return True


def remove(name: str, mod_dir) -> str:
    """Remove an installed add-on's folder. ``"removed"``, or ``"scheduled"`` when its files are in use:
    it is then removed at the next start, before its GUI loads (`apply_pending`)."""
    mod_dir = Path(mod_dir)
    folder = next((child.name for child in _folders(mod_dir) if child.name.lower() == str(name).lower()), "")
    if not folder:
        raise AddonError(f"add-on {name!r} is not installed")
    if _delete(mod_dir, folder):
        _write_pending(mod_dir, [item for item in pending_removals(mod_dir) if item != folder])
        return "removed"
    _write_pending(mod_dir, [*pending_removals(mod_dir), folder])
    return "scheduled"


def apply_pending(mod_dir) -> tuple[str, ...]:
    """At start (`Init.py`): remove the add-ons scheduled for removal. Returns the folder names that are
    still in use; the caller keeps their GUI from loading, and they stay scheduled."""
    mod_dir = Path(mod_dir)
    names = pending_removals(mod_dir)
    if not names:
        return ()
    left = tuple(name for name in names if not _delete(mod_dir, name))
    _write_pending(mod_dir, left)
    return left


def approve(name: str, mod_dir, *, params=None, approvals_path=None, reserved_labels=()) -> AddonState:
    """Approve the installed version of an add-on in the signed approvals file (`foamcad.ribbon.approve`).

    Refused for an add-on with findings (changed files, a label clash) or with no known version.
    """
    kwargs = {"params": params, "reserved_labels": reserved_labels,
              "approvals": ribbon.read_approvals(approvals_path) if approvals_path else None}
    state = _state(name, mod_dir, **kwargs)
    if state.problems:
        raise AddonError("; ".join(state.problems))
    if not state.version:
        raise AddonError(f"add-on {state.name!r} has no manifest and is not loaded, so its version is unknown")
    try:
        ribbon.approve(state.extension_id, state.version, approvals_path)
    except ribbon.RibbonExtensionError as exc:
        raise AddonError(str(exc)) from None
    kwargs["approvals"] = ribbon.read_approvals(approvals_path) if approvals_path else None
    return _state(name, mod_dir, **kwargs)


__all__ = [
    "ALLOWED_PERMISSIONS", "ENTRY_POINTS", "FORBIDDEN_PERMISSIONS", "MANIFEST_NAME", "AddonError",
    "AddonState", "Manifest", "apply_pending", "approve", "check_package", "disabled_names", "install",
    "installed_manifests", "list_installed", "pack", "pending_removals", "read_manifest", "remove", "report",
    "set_enabled",
]
