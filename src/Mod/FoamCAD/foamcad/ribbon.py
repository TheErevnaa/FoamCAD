# SPDX-License-Identifier: LGPL-2.1-or-later
"""Public ribbon extension hook (ADR-EXT-001).

A separately installed add-on describes its own ribbon tabs with the frozen
descriptors below and calls `register`. The FoamCAD GUI appends admitted tabs
after its built-in ones; a headless process renders nothing.

This module is pure: no FoamCAD, Qt or `Gui/` imports. Registering a
description loads no code, approves nothing and dispatches nothing -- the
`operation` field names the add-on's own facade operation for documentation
and search only. Trust is decided by the host (`set_approvals`), never by the
contributor.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from dataclasses import dataclass

RIBBON_API_VERSION = "1"

_ID = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_ICON_SUFFIXES = (".svg", ".png")
#: A stock icon key (BUG-2285): a name from the host's icon map, never a path. The host drops a key it
#: does not know (the button is drawn without an icon); a key that merely looks like a path is rejected.
_ICON_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")


class RibbonExtensionError(ValueError):
    """A contribution was rejected; nothing was registered."""


@dataclass(frozen=True)
class ButtonSpec:
    label: str
    command: str
    icon: str = ""
    large: bool = False
    operation: str = ""
    menu: tuple["ButtonSpec", ...] = ()


@dataclass(frozen=True)
class GroupSpec:
    label: str
    buttons: tuple[ButtonSpec, ...]


@dataclass(frozen=True)
class TabSpec:
    tab_id: str
    label: str
    groups: tuple[GroupSpec, ...]
    workbench: str = ""


@dataclass(frozen=True)
class Contribution:
    extension_id: str
    version: str
    tabs: tuple[TabSpec, ...]
    api_version: str = RIBBON_API_VERSION


def tab_key(extension_id: str, tab_id: str) -> str:
    """Stable GUI identity of an extension tab."""
    return f"ext:{extension_id}/{tab_id}"


_LOCK = threading.Lock()
_REGISTRY: dict[str, Contribution] = {}
_RESERVED: set[str] = set()
_APPROVALS: dict[str, str] = {}
_REVISION = [0]


def _bump() -> None:
    _REVISION[0] += 1


def _validate_button(button, where: str, *, nested: bool) -> None:
    if not isinstance(button, ButtonSpec):
        raise RibbonExtensionError(f"{where}: expected ButtonSpec, got {type(button).__name__}")
    if not button.label or not button.command:
        raise RibbonExtensionError(f"{where}: button needs a label and a command")
    if button.icon and _ICON_KEY.match(button.icon):
        pass  # a stock icon key
    elif button.icon:
        if not os.path.isabs(button.icon) or not button.icon.lower().endswith(_ICON_SUFFIXES):
            raise RibbonExtensionError(
                f"{where}: icon must be a stock icon key or an absolute .svg or .png path: {button.icon!r}"
            )
        if not os.path.isfile(button.icon):
            raise RibbonExtensionError(f"{where}: icon file not found: {button.icon}")
    if button.menu:
        if nested:
            raise RibbonExtensionError(f"{where}: menus are one level deep")
        for index, item in enumerate(button.menu):
            _validate_button(item, f"{where} menu[{index}]", nested=True)


def _validate(contribution, taken_labels: set[str]) -> None:
    if not isinstance(contribution, Contribution):
        raise RibbonExtensionError(f"expected Contribution, got {type(contribution).__name__}")
    ext = contribution.extension_id
    if not isinstance(ext, str) or not _ID.match(ext):
        raise RibbonExtensionError(f"invalid extension_id {ext!r}")
    if contribution.api_version != RIBBON_API_VERSION:
        raise RibbonExtensionError(
            f"{ext}: ribbon API version {contribution.api_version!r} is not supported "
            f"(this host supports {RIBBON_API_VERSION!r})"
        )
    if not contribution.version:
        raise RibbonExtensionError(f"{ext}: version is required")
    if not contribution.tabs:
        raise RibbonExtensionError(f"{ext}: at least one tab is required")
    tab_ids: set[str] = set()
    labels: set[str] = set()
    for tab in contribution.tabs:
        if not isinstance(tab, TabSpec):
            raise RibbonExtensionError(f"{ext}: expected TabSpec, got {type(tab).__name__}")
        where = f"{ext}/{tab.tab_id}"
        if not isinstance(tab.tab_id, str) or not _ID.match(tab.tab_id):
            raise RibbonExtensionError(f"{ext}: invalid tab_id {tab.tab_id!r}")
        if tab.tab_id in tab_ids:
            raise RibbonExtensionError(f"{ext}: duplicate tab_id {tab.tab_id!r}")
        tab_ids.add(tab.tab_id)
        if not tab.label:
            raise RibbonExtensionError(f"{where}: label is required")
        if tab.label in labels or tab.label in taken_labels:
            raise RibbonExtensionError(f"{where}: tab label {tab.label!r} is already in use")
        labels.add(tab.label)
        if not tab.groups:
            raise RibbonExtensionError(f"{where}: at least one group is required")
        for group in tab.groups:
            if not isinstance(group, GroupSpec):
                raise RibbonExtensionError(f"{where}: expected GroupSpec, got {type(group).__name__}")
            if not group.label or not group.buttons:
                raise RibbonExtensionError(f"{where}: a group needs a label and buttons")
            commands: set[str] = set()
            for button in group.buttons:
                _validate_button(button, f"{where}/{group.label}", nested=False)
                if button.command in commands:
                    raise RibbonExtensionError(
                        f"{where}/{group.label}: duplicate command {button.command!r}"
                    )
                commands.add(button.command)


def register(contribution: Contribution) -> bool:
    """Register an extension's tabs atomically.

    Returns True when the registry changed and False for an identical repeat.
    Raises `RibbonExtensionError` (and changes nothing) on any conflict.
    """
    with _LOCK:
        ext = getattr(contribution, "extension_id", None)
        existing = _REGISTRY.get(ext) if isinstance(ext, str) else None
        if existing is not None:
            if existing == contribution:
                return False
            raise RibbonExtensionError(
                f"{ext} is already registered with a different contribution; unregister it first"
            )
        taken = set(_RESERVED)
        for other in _REGISTRY.values():
            taken.update(tab.label for tab in other.tabs)
        _validate(contribution, taken)
        _REGISTRY[ext] = contribution
        _bump()
        return True


def unregister(extension_id: str) -> bool:
    """Remove an extension's tabs. Returns False when it was not registered."""
    with _LOCK:
        if _REGISTRY.pop(extension_id, None) is None:
            return False
        _bump()
        return True


def contributions() -> tuple[Contribution, ...]:
    """Registered contributions, in registration order."""
    with _LOCK:
        return tuple(_REGISTRY.values())


def revision() -> int:
    """Changes whenever the registered set, reservations or approvals change."""
    with _LOCK:
        return _REVISION[0]


def reserve_labels(labels) -> None:
    """Host only: labels extension tabs may not use (the built-in tabs)."""
    with _LOCK:
        _RESERVED.update(labels)


def set_approvals(approvals: dict[str, str]) -> None:
    """Host only: `{extension_id: version}` pairs the host has approved."""
    with _LOCK:
        _APPROVALS.clear()
        _APPROVALS.update(approvals)
        _bump()


def is_approved(contribution: Contribution) -> bool:
    with _LOCK:
        return _APPROVALS.get(contribution.extension_id) == contribution.version


# -- the host's approval store (BUG-2286) -------------------------------------------------------------
#
# {"approvals": {extension_id: version}, "signature": hex} in the user's data folder. "contents" beside them (with a
# signature of its own, so 1.1.6 reads the rest as before) holds the digest of the files that were approved (F-19-2);
# an approval of an add-on in the user Mod folder holds only for those files (`refresh_approvals`). The signature is
# an HMAC-SHA256 over the canonical approvals JSON with a per-user key file kept beside it, so a hand edit
# or a copied file is not honoured. An add-on registering its tab never touches this; the user approves an
# add-on once (`approve`) and the ribbon reads the file (`refresh_approvals`). Like the rest of this hook
# it is trust labelling, not a sandbox (ISSUE-27).

_STORE_NAME = "ext-approvals.json"
_KEY_NAME = "ext-approvals.key"
_STORE_STAMP: list = [None]


def approvals_path() -> str:
    """The approvals file: `FOAMCAD_APPROVALS_FILE`, else `<user data>/FoamCAD/ext-approvals.json`.

    The user data folder is the custom profile's when one is set (`FOAMCAD_USER_DATA`, else `FOAMCAD_USER_HOME`,
    as `ApplicationDirectories::getCustomPaths`), so a portable or scratch profile keeps its approvals to itself."""
    given = os.environ.get("FOAMCAD_APPROVALS_FILE")
    if given:
        return given
    base = (os.environ.get("FOAMCAD_USER_DATA") or os.environ.get("FOAMCAD_USER_HOME")
            or os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config"))
    return os.path.join(base, "FoamCAD", _STORE_NAME)


def _key_path(path: str) -> str:
    return os.path.join(os.path.dirname(path) or ".", _KEY_NAME)


def _sign(approvals, key: bytes) -> str:
    payload = json.dumps(approvals, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def _read_store(path: str | None = None) -> tuple[dict, dict] | None:
    """`(approvals, contents)` of a signed file; None when it is missing, unsigned, altered or unreadable."""
    path = path or approvals_path()
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        with open(_key_path(path), "rb") as handle:
            key = handle.read()
        approvals = data["approvals"]
        contents = data.get("contents", {})
        if not all(isinstance(table, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in table.items())
                   for table in (approvals, contents)):
            return None
        if not hmac.compare_digest(str(data.get("signature", "")), _sign(approvals, key)):
            return None
        if not hmac.compare_digest(str(data.get("contents_signature", "")), _sign([approvals, contents], key)):
            contents = {}
        return dict(approvals), dict(contents)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def read_approvals(path: str | None = None) -> dict[str, str]:
    """The approvals in a signed file; `{}` when it is missing, unsigned, altered or unreadable."""
    return (_read_store(path) or ({}, {}))[0]


def approved_contents(path: str | None = None) -> dict[str, str]:
    """`{extension_id: digest of the files that were approved}` for the approvals that name them (F-19-2)."""
    return (_read_store(path) or ({}, {}))[1]


def write_approvals(approvals: dict[str, str], path: str | None = None, contents: dict[str, str] | None = None) -> str:
    """Host only: write the signed file (creating the key on first use); returns its path."""
    path = path or approvals_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    key_file = _key_path(path)
    if not os.path.isfile(key_file):
        with open(key_file, "wb") as handle:
            handle.write(secrets.token_bytes(32))
    with open(key_file, "rb") as handle:
        key = handle.read()
    ordered, contents = dict(sorted(approvals.items())), dict(sorted((contents or {}).items()))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"approvals": ordered, "signature": _sign(ordered, key), "contents": contents,
                   "contents_signature": _sign([ordered, contents], key)}, handle, indent=2)
    return path


def approve(extension_id: str, version: str, path: str | None = None, content: str = "") -> str:
    """Host only: approve one add-on version in the store (replacing an earlier version of it). `content` is the digest
    of its files; without it the approval does not hold for an add-on of the user Mod folder."""
    if not _ID.match(extension_id or "") or not version:
        raise RibbonExtensionError(f"cannot approve {extension_id!r} {version!r}")
    approvals, contents = _read_store(path) or ({}, {})
    approvals[extension_id] = version
    contents.pop(extension_id, None)
    if content:
        contents[extension_id] = content
    stored = write_approvals(approvals, path, contents)
    refresh_approvals(path)
    return stored


def withdraw(extension_id: str, path: str | None = None) -> None:
    """Host only: take the approval of an add-on back."""
    approvals, contents = _read_store(path) or ({}, {})
    if approvals.pop(extension_id, None) is not None:
        contents.pop(extension_id, None)
        write_approvals(approvals, path, contents)
        refresh_approvals(path)


def holds(extension_id: str, installed: dict[str, str], contents: dict[str, str]) -> bool:
    """Whether an approval of `extension_id` is for the files that are there. `installed` is `{extension_id: digest of
    its files, "" when they are not whole}` for the user Mod folder; an add-on registered from elsewhere is not in it."""
    return extension_id not in installed or bool(contents.get(extension_id)) \
        and contents[extension_id] == installed[extension_id]


def refresh_approvals(path: str | None = None, installed: dict[str, str] | None = None) -> bool:
    """Host only: load the approvals that hold (`holds`) into `set_approvals` when the file or `installed` changed. True
    when it did.

    A missing or invalid file leaves the approvals exactly as the host last set them.
    """
    path = path or approvals_path()
    installed = installed or {}
    try:
        stamp = (path, os.stat(path).st_mtime_ns, os.stat(_key_path(path)).st_mtime_ns,
                 tuple(sorted(installed.items())))
    except OSError:
        return False
    if _STORE_STAMP[0] == stamp:
        return False
    store = _read_store(path)
    _STORE_STAMP[0] = stamp
    if store is None:
        return False
    approvals, contents = store
    set_approvals({key: version for key, version in approvals.items() if holds(key, installed, contents)})
    return True


def admit(contribution: Contribution, policy=None):
    """Host only: decide whether a registered contribution may be shown.

    Trust comes from the host approvals, never from the contribution: APPROVED
    when the approved version matches, DECLARED otherwise. Admission is the
    existing `ModePolicy.may_load`; an admitted extension is recorded once in
    the policy's provenance. Returns `(admitted, reason, Extension)`.
    """
    from foamcad.capability.modes import Extension, ExtensionTrust

    trust = ExtensionTrust.APPROVED if is_approved(contribution) else ExtensionTrust.DECLARED
    extension = Extension(contribution.extension_id, contribution.version, trust, origin="ribbon")
    if policy is None:
        return True, "no mode policy is active", extension
    admitted, reason = policy.may_load(extension)
    if admitted:
        key = (extension.name, extension.version, extension.trust.value)
        recorded = {(e.name, e.version, e.trust.value) for e in policy.extensions}
        if key not in recorded:
            policy.register(extension)
    return admitted, reason, extension


def _reset_for_tests() -> None:
    with _LOCK:
        _REGISTRY.clear()
        _RESERVED.clear()
        _APPROVALS.clear()
        _STORE_STAMP[0] = None
        _bump()


__all__ = [
    "RIBBON_API_VERSION", "ButtonSpec", "Contribution", "GroupSpec", "admit",
    "RibbonExtensionError", "TabSpec", "contributions", "is_approved",
    "register", "reserve_labels", "revision", "set_approvals", "tab_key",
    "unregister", "approvals_path", "approve", "read_approvals", "refresh_approvals",
    "write_approvals", "approved_contents", "holds", "withdraw",
]
