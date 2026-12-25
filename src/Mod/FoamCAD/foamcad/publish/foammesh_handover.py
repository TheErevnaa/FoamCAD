# SPDX-License-Identifier: LGPL-2.1-or-later
"""PUB.FOAMMESH_HANDOVER: open a saved ``.foamcad`` in FoamMesh (spec F1, "Publish to FoamMesh").

Inside Erevnaa.AI (``EREVNAA_OPEN_REQUESTS`` names an existing folder, BUG-4887) FoamMesh is another tab of the same
app: a request file is written there and Erevnaa.AI opens the file in that tab, its answer in a file beside it. No
FoamMesh is started outside Erevnaa.AI then. The operation returns as soon as the request is written; the "Publish to
FoamMesh" button waits for the answer (Gui/foammesh_handover.py).

On its own, FoamMesh is found in this order: the FoamMesh.exe the person chose before, its registry key (``HKCU``/``HKLM`` ``Software\\FoamMesh``, value
``InstallDir`` or the default value), the Windows App Paths entry for ``FoamMesh.exe``, ``PATH``, then the known
install folders. When found it is started detached as ``FoamMesh.exe --import <path>`` and FoamCAD does not wait.
The start itself is the GUI's (`LAUNCHER`, set by ``Gui/commands.register``): the App side never starts a process
(security review, Test/test_security.py), so a session without the GUI gets the File > Import message.
When it is not found nothing fails: the result is ``launched: false`` with the message telling the person to open
the file in FoamMesh with File > Import.
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import sys
import time
import uuid

EXE = "FoamMesh.exe"
REGISTRY_KEYS = (r"Software\FoamMesh", r"Software\FoamCAD\FoamMesh")
APP_PATHS_KEY = r"Software\Microsoft\Windows\CurrentVersion\App Paths\FoamMesh.exe"

#: The folder Erevnaa.AI reads open requests from; without it (or when it does not exist) FoamCAD is on its own.
REQUESTS_ENV = "EREVNAA_OPEN_REQUESTS"
REQUEST_VERSION = 1
#: How long the asking side waits for the answer.
ANSWER_LIMIT_S = 10.0
#: An answer nobody read after this long (asked over MCP, or it came too late) is removed with the next request.
STALE_S = 60.0
#: {request id: time.monotonic() when it was written} of this session.
_ASKED: dict[str, float] = {}

#: The FoamMesh.exe the person chose, when none was found.
PREF = "User parameter:BaseApp/Preferences/Mod/FoamCAD"
PREF_KEY = "FoamMeshExe"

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


def _preferences():
    try:
        import FoamApp  # noqa: PLC0415
    except ImportError:  # plain CPython: nothing is remembered
        return None
    param_get = getattr(FoamApp, "ParamGet", None)
    return param_get(PREF) if param_get else None


def is_foammesh(path) -> bool:
    """Whether *path* is an existing file named FoamMesh.exe."""
    return os.path.basename(str(path)).lower() == EXE.lower() and os.path.isfile(path)


def remember_exe(path) -> None:
    """Keep *path* as the person's choice; None forgets it."""
    preferences = _preferences()
    if preferences is None:
        return
    if path:
        preferences.SetString(PREF_KEY, os.path.abspath(path))
    else:
        preferences.RemString(PREF_KEY)


def remembered_exe() -> str | None:
    """The FoamMesh.exe chosen before. One that is gone is forgotten."""
    preferences = _preferences()
    path = str(preferences.GetString(PREF_KEY, "")) if preferences is not None else ""
    if not path:
        return None
    if is_foammesh(path):
        return path
    remember_exe(None)
    return None


def find_foammesh(environ=os.environ, registry=None) -> str | None:
    """Path of FoamMesh.exe, or None. *registry* replaces the registry lookup (tests)."""
    chosen = remembered_exe()
    if chosen:
        return chosen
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
    ``{launched, message, executable}``; ``executable`` is None when FoamMesh was not found."""
    exe = exe or find_foammesh()
    if not exe:
        return {"launched": False, "message": not_found_message(path), "executable": None}
    launcher = launcher or LAUNCHER
    if launcher is None:
        return {"launched": False, "message": not_found_message(path), "executable": exe}
    try:
        launcher([exe, "--import", os.path.abspath(path)], os.path.dirname(exe))
    except OSError as exc:
        if exe == remembered_exe():
            remember_exe(None)  # it does not start: the next Publish looks again, or asks
        return {"launched": False, "executable": exe,
                "message": f"{not_found_message(path)} (FoamMesh could not be started: {exc.strerror or exc})"}
    return {"launched": True, "executable": exe,
            "message": f"Opening {os.path.basename(path)} in FoamMesh."}


def requests_folder(environ=os.environ) -> str | None:
    """The folder of Erevnaa.AI's open requests, or None when FoamCAD is on its own."""
    folder = str(environ.get(REQUESTS_ENV) or "").strip()
    return folder if os.path.isabs(folder) and os.path.isdir(folder) else None


def _remove(path) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def write_request(path: str, folder: str) -> str:
    """Ask Erevnaa.AI to open *path* in FoamMesh; the request's id. Raises OSError when it cannot be written."""
    now = time.monotonic()
    for old in [key for key, when in _ASKED.items() if now - when > STALE_S]:
        withdraw_request(folder, old)
        del _ASKED[old]
    request = uuid.uuid4().hex
    body = {"version": REQUEST_VERSION, "id": request, "app": "foammesh", "file": os.path.abspath(path), "from": "foamcad",
            "pid": os.getpid(),
            "created": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")}
    draft = os.path.join(folder, request + ".tmp")
    try:
        with open(draft, "w", encoding="utf-8") as handle:
            json.dump(body, handle)
        os.replace(draft, os.path.join(folder, request + ".request.json"))
    except OSError:
        _remove(draft)
        raise
    _ASKED[request] = now
    return request


def read_answer(folder: str, request: str) -> dict | None:
    """Erevnaa.AI's answer ``{ok, code, message}`` to *request*, removed once read; None while there is none.
    ``ok`` means it has taken the request over, not that the file is open. ``code`` is for programs: the person is
    shown ``message``."""
    path = os.path.join(folder, request + ".answer.json")
    try:
        with open(path, encoding="utf-8-sig") as handle:
            answer = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(answer, dict) or answer.get("version") != REQUEST_VERSION:
        return None
    if answer.get("id") and str(answer["id"]).replace("-", "").lower() != request:  # optional; an answer to another
        return None
    _remove(path)
    return {"ok": answer.get("ok") is True, "code": str(answer.get("code") or ""),
            "message": str(answer.get("message") or "")}


def withdraw_request(folder: str, request: str) -> None:
    """Remove *request* and any answer to it."""
    for kind in ("request", "answer"):
        _remove(os.path.join(folder, f"{request}.{kind}.json"))


def ask_host(path: str, folder: str) -> dict:
    """`launch` inside Erevnaa.AI: ``{launched, message, request}``. ``launched`` is False: only asked so far."""
    name = os.path.basename(path)
    try:
        request = write_request(path, folder)
    except OSError as exc:
        return {"launched": False, "request": None, "problem": str(exc.strerror or exc),
                "message": f"Saved as {os.path.abspath(path)}. Erevnaa.AI could not be asked to open {name} ({exc.strerror or exc}). "
                           "Open it in FoamMesh's tab with File \u2192 Import."}
    return {"launched": False, "request": request, "message": f"Asked Erevnaa.AI to open {name} in FoamMesh."}


def foammesh_handover(ctx) -> None:
    """PUB.FOAMMESH_HANDOVER ``{path}`` -> ``{launched, message, not_found, request}``. Read-only for the model.
    ``request`` is the id of the request given to Erevnaa.AI, None on its own."""
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415
    from .handlers import PublishError  # noqa: PLC0415

    path = ctx.command.params.get("path") or str(getattr(ctx.document, "FileName", "") or "")
    if not path:
        raise PublishError(f"{ctx.command.command_id}: save the document first (no path given)")
    if not str(path).lower().endswith(".foamcad") or not os.path.isfile(path):
        raise PublishError(f"{ctx.command.command_id}: {os.path.basename(str(path))!r} is not a saved .foamcad file")
    folder = requests_folder()
    result = ask_host(str(path), folder) if folder else launch(str(path))
    ctx.artifacts.append(OperationArtifact(kind="foammesh_handover", path=str(path), payload={
        "launched": result["launched"], "message": result["message"], "request": result.get("request"),
        "problem": result.get("problem", ""),
        "not_found": not folder and result["executable"] is None}))


__all__ = ["find_foammesh", "launch", "not_found_message", "foammesh_handover", "is_foammesh", "remember_exe",
           "remembered_exe", "requests_folder", "write_request", "read_answer", "withdraw_request", "ask_host"]
