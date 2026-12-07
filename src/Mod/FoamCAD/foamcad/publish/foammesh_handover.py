# SPDX-License-Identifier: LGPL-2.1-or-later
"""PUB.FOAMMESH_HANDOVER: open a saved ``.foamcad`` in FoamMesh (spec F1, "Publish to FoamMesh").

FoamMesh is found in this order: its registry key (``HKCU``/``HKLM`` ``Software\\FoamMesh``, value
``InstallDir`` or the default value), the Windows App Paths entry for ``FoamMesh.exe``, ``PATH``, then the known
install folders. When found it is started detached as ``FoamMesh.exe --import <path>`` and FoamCAD does not wait.
The start itself is the GUI's (`LAUNCHER`, set by ``Gui/commands.register``): the App side never starts a process
(security review, Test/test_security.py), so a session without the GUI gets the File > Import message.
When it is not found nothing fails: the result is ``launched: false`` with the message telling the person to open
the file in FoamMesh with File > Import.
"""

from __future__ import annotations

import os
import shutil
import sys

EXE = "FoamMesh.exe"
REGISTRY_KEYS = (r"Software\FoamMesh", r"Software\FoamCAD\FoamMesh")
APP_PATHS_KEY = r"Software\Microsoft\Windows\CurrentVersion\App Paths\FoamMesh.exe"

#: ``launcher(args, cwd)`` starting a program detached, raising OSError when it cannot; set by the GUI. None: this
#: session cannot start programs.
LAUNCHER = None


def known_dirs(environ=os.environ) -> list[str]:
    """The folders the FoamMesh installer uses (per-user first)."""
    out = []
    for var, tail in (("LOCALAPPDATA", ("Programs", "FoamMesh")), ("ProgramFiles", ("FoamMesh",)),
                      ("ProgramW6432", ("FoamMesh",)), ("ProgramFiles(x86)", ("FoamMesh",))):
        base = environ.get(var)
        if base:
            for sub in ("", "bin"):
                path = os.path.join(base, *tail, sub) if sub else os.path.join(base, *tail)
                if path not in out:
                    out.append(path)
    return out


def _registry_candidates() -> list[str]:
    if sys.platform != "win32":
        return []
    import winreg  # noqa: PLC0415

    out = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for key in REGISTRY_KEYS:
            try:
                with winreg.OpenKey(hive, key) as handle:
                    for value in ("InstallDir", "InstallLocation", ""):
                        try:
                            folder = str(winreg.QueryValueEx(handle, value)[0])
                        except OSError:
                            continue
                        out.extend([os.path.join(folder, EXE), os.path.join(folder, "bin", EXE)])
            except OSError:
                continue
        try:
            with winreg.OpenKey(hive, APP_PATHS_KEY) as handle:
                out.append(str(winreg.QueryValueEx(handle, "")[0]).strip('"'))
        except OSError:
            pass
    return out


def find_foammesh(environ=os.environ, registry=None) -> str | None:
    """Path of FoamMesh.exe, or None. *registry* replaces the registry lookup (tests)."""
    candidates = list(registry if registry is not None else _registry_candidates())
    on_path = shutil.which(EXE, path=environ.get("PATH"))
    if on_path:
        candidates.append(on_path)
    candidates.extend(os.path.join(folder, EXE) for folder in known_dirs(environ))
    for path in candidates:
        if path and os.path.isfile(path):
            return os.path.abspath(path)
    return None


def not_found_message(path: str) -> str:
    return f"Saved. Open {os.path.basename(path)} in FoamMesh with File → Import."


def launch(path: str, exe: str | None = None, launcher=None) -> dict:
    """Start FoamMesh on *path*, detached, with *launcher* (default `LAUNCHER`). Returns
    ``{launched, message, executable}``."""
    exe = exe or find_foammesh()
    if not exe:
        return {"launched": False, "message": not_found_message(path), "executable": None}
    launcher = launcher or LAUNCHER
    if launcher is None:
        return {"launched": False, "message": not_found_message(path), "executable": exe}
    try:
        launcher([exe, "--import", os.path.abspath(path)], os.path.dirname(exe))
    except OSError as exc:
        return {"launched": False, "executable": exe,
                "message": f"{not_found_message(path)} (FoamMesh could not be started: {exc.strerror or exc})"}
    return {"launched": True, "executable": exe,
            "message": f"Opening {os.path.basename(path)} in FoamMesh."}


def foammesh_handover(ctx) -> None:
    """PUB.FOAMMESH_HANDOVER ``{path}`` -> ``{launched, message}``. Read-only for the model."""
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415
    from .handlers import PublishError  # noqa: PLC0415

    path = ctx.command.params.get("path") or str(getattr(ctx.document, "FileName", "") or "")
    if not path:
        raise PublishError(f"{ctx.command.command_id}: save the document first (no path given)")
    if not str(path).lower().endswith(".foamcad") or not os.path.isfile(path):
        raise PublishError(f"{ctx.command.command_id}: {os.path.basename(str(path))!r} is not a saved .foamcad file")
    result = launch(str(path))
    ctx.artifacts.append(OperationArtifact(kind="foammesh_handover", path=str(path), payload={
        "launched": result["launched"], "message": result["message"]}))


__all__ = ["find_foammesh", "launch", "not_found_message", "foammesh_handover"]
