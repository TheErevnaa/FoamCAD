# SPDX-License-Identifier: LGPL-2.1-or-later
"""The recent files and the samples as a FoamCAD window has them, read without one (BUG-4912, PLAN-032 F2 and D8).

An MCP server that only relays to a window has no CAD kernel, so no FoamApp to ask. The recent files are in the
window's ``user.cfg`` and the samples in the release; both are only read here. A window started with ``--user-cfg`` or
in safe mode has its settings elsewhere, which nobody outside it can know.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from xml.etree import ElementTree

APP_NAME = "FoamCAD"  # branding ExeName; AppDataSkipVendor is set, so the vendor is not in the path


def _settings_home() -> str:
    """The system's folder for settings, as ``ApplicationDirectories::getStandardPaths`` asks for it."""
    if sys.platform == "win32":
        import ctypes  # noqa: PLC0415
        found = ctypes.create_unicode_buffer(260)
        # not APPDATA: the window asks the system too, and MCP clients start servers with few variables
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x1A, None, 0, found) == 0 and found.value:
            return found.value
        return os.environ.get("APPDATA", "")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Preferences")
    return os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")


def config_folder(version: str) -> str:
    """The folder of ``user.cfg`` for a FoamCAD of *version*, as ``ApplicationDirectories::configurePaths`` finds it.
    FOAMCAD_USER_DATA and FOAMCAD_USER_TEMP do not move this file."""
    custom = os.environ.get("FOAMCAD_USER_HOME")
    if custom:
        return custom
    base = os.path.join(_settings_home(), APP_NAME)
    current = tuple(int(part) for part in (re.findall(r"\d+", version) + ["0", "0"])[:2])
    found = []
    if os.path.isdir(base):
        for name in os.listdir(base):
            match = re.fullmatch(r"v(\d+)-(\d+)", name)
            if match and os.path.isdir(os.path.join(base, name)):
                found.append((int(match[1]), int(match[2])))
        found = [one for one in found if one <= current]
        if not found:
            return base  # settings from before the folders had versions
    return os.path.join(base, "v%d-%d" % max(found, default=current))


def _open(path: str, access: int, creation: int, flags: int = 0) -> int:
    import _winapi  # noqa: PLC0415
    return _winapi.CreateFile(path, access, 1 | 2 | 4, 0, creation, flags, 0)  # shared: read, write, delete


@contextmanager
def _no_save(path: str, seconds: float = 2.0):
    """Hold off a window's save of *path*: Windows refuses to replace a file while anyone has it open.

    This is the lock ``ParameterManager`` takes (Base/Parameter.cpp, ``getLockFile``): a file in the temp folder,
    here one that the system deletes when this process closes it or ends. It is held for less than a millisecond; a
    window waits up to 5 s. When it stays taken, the file is read without it."""
    lock = os.path.join(os.environ.get("TMP") or os.environ.get("TEMP") or tempfile.gettempdir(),
                        os.path.basename(path) + ".lock")
    handle, end = None, time.monotonic() + seconds
    while handle is None:
        try:
            handle = _open(lock, 0x40010000, 1, 0x04000000)  # write and delete; only a new file; delete on close
        except OSError:
            if time.monotonic() > end:
                break
            time.sleep(0.01)
    try:
        yield
    finally:
        if handle is not None:
            import _winapi  # noqa: PLC0415
            _winapi.CloseHandle(handle)


def _read(path: str) -> bytes:
    if sys.platform != "win32":
        return Path(path).read_bytes()
    import msvcrt  # noqa: PLC0415
    os.stat(path)  # a missing file needs no lock
    with _no_save(path), os.fdopen(msvcrt.open_osfhandle(_open(path, 0x80000000, 3), os.O_RDONLY), "rb") as file:
        return file.read()


def _settings(path: str, tries: int = 5) -> ElementTree.Element:
    """The settings in *path*; asked again for up to 0.4 s while a window may be writing them."""
    for left in range(tries - 1, -1, -1):
        try:
            return ElementTree.fromstring(_read(path))
        except FileNotFoundError:
            raise
        except (OSError, ElementTree.ParseError):
            if not left:
                raise
            time.sleep(0.1)
    raise AssertionError("not reached")


class _Group:
    """One parameter group, read only; None is an empty one."""

    def __init__(self, element: "ElementTree.Element | None") -> None:
        self._element = element

    def _find(self, tag: str, name: str) -> "ElementTree.Element | None":
        rows = () if self._element is None else self._element.findall(tag)
        return next((row for row in rows if row.get("Name") == name), None)

    def group(self, name: str) -> "_Group":
        return _Group(self._find("FCParamGroup", name))

    def GetInt(self, name: str, default: int = 0) -> int:
        row = self._find("FCInt", name)
        try:
            return default if row is None else int(row.get("Value", ""))
        except ValueError:
            return default

    def GetString(self, name: str, default: str = "") -> str:
        row = self._find("FCText", name)
        return default if row is None else row.text or ""


class ClosedWindow:
    """What ``project_files`` asks of a FoamApp, answered from the files. ``note`` says why no settings were found."""

    def __init__(self, version: str) -> None:
        self.version = version
        self.note = ""

    def ParamGet(self, path: str) -> _Group:
        file = os.path.join(config_folder(self.version), "user.cfg")
        try:
            group = _Group(_settings(file)).group("Root")
        except FileNotFoundError:
            self.note = f"No files used last are known: there is no {file} yet"
            return _Group(None)
        except (OSError, ElementTree.ParseError) as exc:
            self.note = f"The files used last are not known: {file} could not be read ({exc})"
            return _Group(None)
        for name in path.partition(":")[2].split("/"):
            group = group.group(name)
        return group

    def getResourceDir(self) -> str:
        # not resolve(): the window names its folder as it was started, links and all
        return os.path.join(str(Path(os.path.abspath(__file__)).parents[4]), "data", "")


__all__ = ["ClosedWindow", "config_folder"]
