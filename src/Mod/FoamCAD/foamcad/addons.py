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
import sys
import tempfile
import zipfile
from dataclasses import asdict, dataclass
from dataclasses import replace as dataclass_replace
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
#: Beside the Mod folder: updates that wait for the next start, and replaced folders that held changed files.
UPDATES_NAME = "AddonUpdates"
KEPT_NAME = "AddonsReplaced"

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
    failed: bool = False  # it was there and enabled when this FoamCAD started, and has registered nothing
    pending_update: str = ""  # the version that replaces it at the next start
    kept: str = ""  # after `install`: where the replaced folder is, when it was more than the package as installed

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


def _read_pending(mod_dir) -> dict:
    """`{"remove": [folder names], "update": {extension_id: [folder names it replaces]}}`"""
    try:
        data = json.loads(_pending_path(mod_dir).read_text(encoding="utf-8"))
        return {"remove": [str(name) for name in data["remove"]],
                "update": {str(key): [str(name) for name in names] for key, names in data.get("update", {}).items()}}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {"remove": [], "update": {}}


def pending_removals(mod_dir) -> tuple[str, ...]:
    """Folder names whose removal waits for the next start."""
    return tuple(_read_pending(mod_dir)["remove"])


def _write_pending(mod_dir, remove, update) -> None:
    path = _pending_path(mod_dir)
    if remove or update:
        path.write_text(json.dumps({"remove": sorted(set(remove)), "update": update}), encoding="utf-8")
    elif path.exists():
        path.unlink()


def _drop_update(mod_dir: Path, extension_id: str) -> None:
    """Forget the update that waits for this add-on."""
    pending = _read_pending(mod_dir)
    if pending["update"].pop(extension_id, None) is not None:
        _write_pending(mod_dir, pending["remove"], pending["update"])
    shutil.rmtree(mod_dir.parent / UPDATES_NAME / extension_id, ignore_errors=True)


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


_CONTENTS: dict = {}


def _content(folder: Path, manifest: Manifest) -> str:
    """The digest an approval is for: that of the manifest, which holds the digests of the files; "" when a file is not
    as the manifest says. The files are read again only when one changed."""
    names = [MANIFEST_NAME, *(path for path, _digest in manifest.definition.files if path != MANIFEST_NAME)]
    try:
        stamp = tuple((name, info.st_size, info.st_mtime_ns, info.st_ino)
                      for name, info in ((name, os.stat(folder / name)) for name in names))
        if _CONTENTS.get(str(folder), (None,))[0] != stamp:
            whole = all(digest_file(folder / path) == digest for path, digest in manifest.definition.files
                        if path != MANIFEST_NAME)
            _CONTENTS[str(folder)] = (stamp, digest_file(folder / MANIFEST_NAME) if whole else "")
    except OSError:
        return ""
    return _CONTENTS[str(folder)][1]


def contents(mod_dir, wanted) -> dict[str, str]:
    """`{extension_id: digest of its files}` for the user Mod folder, as `ribbon.holds` wants it; the files are read for
    the ids in `wanted` only, the others have ""."""
    found = {folder.name.lower(): "" for folder in _folders(Path(mod_dir))}
    for name, manifest in installed_manifests(mod_dir).items():
        found[manifest.extension_id] = _content(Path(mod_dir) / name, manifest) \
            if manifest.extension_id in wanted else ""
    return found


#: `{folder name: digest of its manifest}` of the enabled add-ons at the start of this FoamCAD (`note_start`).
_AT_START: dict = {}


def _manifest_digest(folder: Path) -> str:
    try:
        return digest_file(folder / MANIFEST_NAME)
    except OSError:
        return ""


def note_start(mod_dir, loading, disabled=()) -> None:
    """At start (`Init.py`): remember which add-ons this FoamCAD is going to load (the folders `loading` without the
    names in `disabled`), so that one that registers nothing is known as failed (F-19-12)."""
    loading = {os.path.basename(path).lower() for path in loading} - {name.lower() for name in disabled}
    _AT_START.clear()
    _AT_START.update({folder.name: _manifest_digest(folder) for folder in _folders(Path(mod_dir))
                      if folder.name.lower() in loading})


def list_installed(mod_dir, *, params=None, approvals_path=None, reserved_labels=()) -> list[AddonState]:
    """One `AddonState` per folder of the user Mod folder, then per contribution registered from elsewhere."""
    mod_dir = Path(mod_dir)
    disabled = disabled_names(params)
    approvals, approved = ribbon.read_approvals(approvals_path), ribbon.approved_contents(approvals_path)
    waiting = _read_pending(mod_dir)
    pending = {name.lower() for name in waiting["remove"]}
    updates = {}
    for extension_id in waiting["update"]:
        try:
            updates[extension_id] = read_manifest(mod_dir.parent / UPDATES_NAME / extension_id).definition.version
        except AddonError:
            continue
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
        trusted = version and approvals.get(extension_id) == version and manifest is not None \
            and ribbon.holds(extension_id, {extension_id: _content(folder, manifest)}, approved)
        enabled = not ({folder.name.lower(), extension_id} & disabled)
        states.append(AddonState(
            folder=folder.name, extension_id=extension_id, name=name, version=version, publisher=publisher,
            tabs=tabs, trust="approved" if trusted else "unverified", enabled=enabled,
            loaded=contribution is not None, has_manifest=manifest is not None,
            pending_removal=folder.name.lower() in pending, problems=tuple(problems), path=str(folder),
            failed=enabled and contribution is None and _AT_START.get(folder.name) == _manifest_digest(folder),
            pending_update=updates.get(extension_id, "")))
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

    Without ``loaded`` and ``failed``: the process that answers is not always the window that loaded the add-ons."""
    return [{key: value for key, value in state.to_dict().items() if key not in ("loaded", "failed", "kept")}
            for state in list_installed(mod_dir, params=params)]


def _state(name: str, mod_dir, **kwargs) -> AddonState:
    for state in list_installed(mod_dir, **kwargs):
        if name and name.lower() in (state.folder.lower(), state.extension_id):
            return state
    raise AddonError(f"add-on {name!r} is not installed")


# -- install, remove, approve -----------------------------------------------------------------------

def _is_link(path) -> bool:
    return os.path.islink(path) or os.path.isjunction(path)


def _within(path: Path, folder: Path) -> bool:
    """Whether `path` is `folder` or lies in it, whatever links or drive letters name them."""
    path = Path(os.path.realpath(path))
    try:
        return any(parent.exists() and os.path.samefile(parent, folder) for parent in (path, *path.parents))
    except OSError:
        return False


def _leave_out(folder: Path, manifest: Manifest):
    """`shutil.copytree`'s ``ignore``: the compiled files Python left in a source folder, unless the package lists them.
    """
    listed = {path for path, _digest in manifest.definition.files}

    def ignore(where, names):
        inside = Path(where).relative_to(folder).as_posix() + "/"
        inside = "" if inside == "./" else inside
        return [name for name in names if name == "__pycache__"
                and not any(path.startswith(f"{inside}{name}/") for path in listed)]
    return ignore


def _carry_over(old: Path, new: Path, copied: list) -> bool:
    """Copy into `new` the files of the replaced folder `old` that are not of its package (a licence key, settings).
    False when `old` then still holds something `new` does not: a file changed in place, one whose name the new package
    uses, a link."""
    try:
        package = dict(read_manifest(old).definition.files)
    except AddonError:
        package = {}
    package.pop(MANIFEST_NAME, None)
    all_there = True
    for where, folders, names in os.walk(old):
        for name in list(folders):
            if name == "__pycache__" or _is_link(os.path.join(where, name)):
                folders.remove(name)
                all_there = all_there and name == "__pycache__"
        for name in names:
            path = Path(where, name)
            rel = path.relative_to(old).as_posix()
            if rel == MANIFEST_NAME:
                continue
            target = new / rel
            if rel in package:
                all_there = all_there and digest_file(path) == package[rel]
            elif target.exists():
                all_there = all_there and target.is_file() and digest_file(path) == digest_file(target)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                copied.append(target)
                shutil.copy2(path, target)
    return all_there


class _InUse(OSError):
    """A folder to be replaced could not be moved: one of its files is in use. Nothing has changed."""


def _swap(mod_dir: Path, staged: Path, extension_id: str, olds) -> str:
    """Put `staged` in the Mod folder as ``<id>`` in the place of the folders `olds`. Returns the path of a replaced
    folder that is kept, else "". On a failure (`OSError`) everything is as it was."""
    aside, copied, kept = [], [], []
    mod_dir.mkdir(parents=True, exist_ok=True)
    shelf = Path(tempfile.mkdtemp(prefix=extension_id + "-", dir=_made(mod_dir.parent / KEPT_NAME)))
    try:
        for index, name in enumerate(olds):
            place = shelf / (name if index == 0 else f"{name}-{index}")
            try:
                os.rename(mod_dir / name, place)
            except OSError as exc:
                raise _InUse(str(exc)) from None
            aside.append((place, mod_dir / name))
        for place, old in aside:
            if _is_link(place):  # a working folder that was linked into Mod: only the link goes
                kept.append(os.path.realpath(place))
            elif not _carry_over(place, staged, copied) or old.name.lower() != extension_id:  # or a working copy
                kept.append(str(place))
        os.rename(staged, mod_dir / extension_id)
    except (OSError, ReleaseDataError) as exc:
        for path in copied:
            path.unlink(missing_ok=True)
        stuck = []
        for place, old in reversed(aside):
            try:
                os.rename(place, old)
            except OSError:
                stuck.append(str(place))
        if stuck:
            raise AddonError(f"cannot replace the add-on: {exc}. Its folder could not be put back; it is "
                             f"{', '.join(stuck)}") from None
        _remove_if_empty(shelf, shelf.parent)
        raise
    for place, _old in aside:
        if _is_link(place):
            (os.unlink if os.path.islink(place) else os.rmdir)(place)
        elif str(place) not in kept:
            shutil.rmtree(place, ignore_errors=True)
    _remove_if_empty(shelf, shelf.parent)
    return ", ".join(kept)


def _made(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _remove_if_empty(*folders) -> None:
    for folder in folders:
        try:
            os.rmdir(folder)
        except OSError:
            pass


def install(source, mod_dir, *, params=None, reserved_labels=(), replace=False) -> AddonState:
    """Install the package `source` (a ``.zip`` or a folder) as ``<mod_dir>/<id>``.

    The package is copied beside the Mod folder, checked there and refused with the reasons (`AddonError`) when it fails;
    then it takes its place in one move. `replace` updates an installed add-on of the same id, in whatever folder: the
    files it wrote for itself (a licence key, its settings) go along. A folder whose package files were changed, or that
    has another name than the id (an author's copy), is kept (`AddonState.kept`). When its files are in use, the update
    waits for the next start (`pending_update`). The source is only read, and refused when it is the installed add-on
    itself. No add-on code is run.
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
        extension_id = manifest.extension_id
        installed = installed_manifests(mod_dir)
        olds = [child.name for child in _folders(mod_dir) if child.name.lower() == extension_id
                or child.name in installed and installed[child.name].extension_id == extension_id]
        if source.is_dir() and (_within(mod_dir, source) or any(
                _within(source, mod_dir / name) or _within(mod_dir / name, source) for name in olds)):
            raise AddonError("the chosen folder is the installed add-on itself; choose a copy outside the Mod folder")
        others = [other for name, other in installed.items()
                  if not (replace and other.extension_id == extension_id)]
        # Beside Mod, so on its drive: it takes its place by a rename
        updates = _made(mod_dir.parent / UPDATES_NAME)
        stage = Path(tempfile.mkdtemp(prefix="new-", dir=updates))
        staged = stage / extension_id
        try:
            try:
                shutil.copytree(folder, staged, symlinks=True, ignore=_leave_out(folder, manifest))
            except OSError as exc:
                raise AddonError(f"cannot copy the add-on to {staged}: {exc}") from None
            findings = check_package(staged, reserved_labels=reserved_labels, others=others)
            if olds and not replace and not any("already installed" in item for item in findings):
                findings.append(f"add-on {extension_id!r} is already installed")
            if findings:
                raise AddonError("; ".join(findings))
            kept = ""
            pending = _read_pending(mod_dir)
            remove = [name for name in pending["remove"] if name not in olds and name.lower() != extension_id]
            try:
                kept = _swap(mod_dir, staged, extension_id, olds)
            except _InUse:
                _drop_update(mod_dir, extension_id)
                try:
                    os.rename(staged, updates / extension_id)
                except OSError as exc:
                    raise AddonError(f"cannot copy the add-on to {updates}: {exc}") from None
                _write_pending(mod_dir, remove, _read_pending(mod_dir)["update"] | {extension_id: olds})
            except OSError as exc:
                raise AddonError(f"cannot copy the add-on to {mod_dir / extension_id}: {exc}") from None
            else:
                _write_pending(mod_dir, remove, pending["update"])
                _drop_update(mod_dir, extension_id)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
            _remove_if_empty(updates)
    return dataclass_replace(_state(extension_id, mod_dir, params=params, reserved_labels=reserved_labels), kept=kept)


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


def remove(name: str, mod_dir, *, approvals_path=None) -> str:
    """Remove an installed add-on's folder and take its approval back. ``"removed"``, or ``"scheduled"`` when its files
    are in use: it is then removed at the next start, before its GUI loads (`apply_pending`)."""
    mod_dir = Path(mod_dir)
    folder = next((child.name for child in _folders(mod_dir) if child.name.lower() == str(name).lower()), "")
    if not folder:
        raise AddonError(f"add-on {name!r} is not installed")
    manifest = installed_manifests(mod_dir).get(folder)
    extension_id = manifest.extension_id if manifest else folder.lower()
    gone = _delete(mod_dir, folder)
    _drop_update(mod_dir, extension_id)
    pending = _read_pending(mod_dir)
    _write_pending(mod_dir, [item for item in pending["remove"] if item != folder] + ([] if gone else [folder]),
                   pending["update"])
    ribbon.withdraw(extension_id, approvals_path)
    return "removed" if gone else "scheduled"


def apply_pending(mod_dir) -> tuple[str, ...]:
    """At start (`Init.py`): remove the add-ons scheduled for removal and put the waiting updates in place. Returns the
    folder names to be removed that are still in use; the caller keeps their GUI from loading, and they stay scheduled.
    An add-on whose update cannot be done yet stays as it is."""
    mod_dir = Path(mod_dir)
    pending = _read_pending(mod_dir)
    if not pending["remove"] and not pending["update"]:
        return ()
    left = tuple(name for name in pending["remove"] if not _delete(mod_dir, name))
    waiting = {}
    updates = mod_dir.parent / UPDATES_NAME
    for extension_id, olds in pending["update"].items():
        staged = updates / extension_id
        try:
            if read_manifest(staged).extension_id != extension_id:
                continue
            _swap(mod_dir, staged, extension_id, [name for name in olds if (mod_dir / name).exists()])
        except AddonError as exc:  # the staged package is gone or damaged, or the old folder could not be put back
            print(f"FoamCAD add-ons: the update of {extension_id} was not done: {exc}", file=sys.stderr)
        except OSError:
            waiting[extension_id] = olds
    _write_pending(mod_dir, left, waiting)
    _remove_if_empty(updates)
    return left


def refresh_trust(mod_dir) -> None:
    """Give the ribbon the approvals that hold for the files that are in the user Mod folder now (F-19-2)."""
    ribbon.refresh_approvals(installed=contents(mod_dir, ribbon.approved_contents()))


def approve(name: str, mod_dir, *, params=None, approvals_path=None, reserved_labels=()) -> AddonState:
    """Approve the installed version of an add-on, with the files it has, in the signed approvals file
    (`foamcad.ribbon.approve`).

    Refused for an add-on with findings (changed files, a label clash) or with no known version.
    """
    kwargs = {"params": params, "reserved_labels": reserved_labels, "approvals_path": approvals_path}
    state = _state(name, mod_dir, **kwargs)
    if state.problems:
        raise AddonError("; ".join(state.problems))
    if not state.version:
        raise AddonError(f"add-on {state.name!r} has no manifest and is not loaded, so its version is unknown")
    try:
        ribbon.approve(state.extension_id, state.version, approvals_path,
                       contents(mod_dir, (state.extension_id,)).get(state.extension_id, ""))
    except ribbon.RibbonExtensionError as exc:
        raise AddonError(str(exc)) from None
    return _state(name, mod_dir, **kwargs)


__all__ = [
    "ALLOWED_PERMISSIONS", "ENTRY_POINTS", "FORBIDDEN_PERMISSIONS", "MANIFEST_NAME", "AddonError",
    "AddonState", "Manifest", "apply_pending", "approve", "check_package", "disabled_names", "install",
    "contents", "installed_manifests", "list_installed", "note_start", "pack", "pending_removals", "read_manifest",
    "refresh_trust", "remove", "report", "set_enabled",
]
