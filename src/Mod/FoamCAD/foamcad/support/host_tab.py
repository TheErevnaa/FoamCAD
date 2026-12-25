# SPDX-License-Identifier: LGPL-2.1-or-later
"""The files between a tab of Erevnaa.AI and the app in it, version 1 (BUG-4907, sections 4 and 5 of
Handover_for_Foam_Apps_Inside_Erevnaa.md). Formats only; the window's part is ``Gui/host_tab.py``.

``<EREVNAA_TAB_DIR>/open/<id>.request.json``  Erevnaa.AI asks this window to open a file
``<EREVNAA_TAB_DIR>/open/<id>.answer.json``   this window's answer
``<EREVNAA_TAB_DIR>/state.json``              what this window holds
"""

from __future__ import annotations

import datetime
import json
import os
import re

from .open_files import TAB_ENV

DIR_ENV = "EREVNAA_TAB_DIR"
VERSION = 1
#: The files FoamCAD opens as a document of its own.
SUFFIXES = (".foamcad", ".fcstd")
_ID = re.compile(r"[0-9a-f]{32}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_REQUEST = ".request.json"


def tab_dir(environ=os.environ) -> str | None:
    """The tab's folder; None when it is not set or does not exist (the same rule as EREVNAA_OPEN_REQUESTS)."""
    folder = str(environ.get(DIR_ENV) or "").strip()
    return folder if os.path.isabs(folder) and os.path.isdir(folder) else None


def tab_id(environ=os.environ) -> str | None:
    return str(environ.get(TAB_ENV) or "").strip() or None


def utc(seconds: float) -> str:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write(path: str, body: dict) -> None:
    draft = path[:-len(".json")] + ".tmp"
    with open(draft, "w", encoding="utf-8") as handle:
        json.dump(body, handle, ensure_ascii=False)
    os.replace(draft, path)


def requests(folder: str) -> list[str]:
    """The ids of the requests waiting in *folder*, oldest first."""
    found = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                name = entry.name[:-len(_REQUEST)]
                if entry.name.endswith(_REQUEST) and _ID.fullmatch(name):
                    found.append((entry.stat().st_mtime_ns, name))
    except OSError:
        return []
    return [name for _when, name in sorted(found)]


def read_request(folder: str, request: str) -> tuple[str, str]:
    """``(file, problem)``: *problem* is "" when the file can be opened here, else "malformed", "import", "action",
    "suffix" or "unreadable". "later": the request itself cannot be read yet (just renamed, the
    system still holds it)."""
    try:
        with open(os.path.join(folder, request + _REQUEST), encoding="utf-8-sig") as handle:
            body = json.load(handle)
    except OSError:
        return "", "later"
    except ValueError:
        return "", "malformed"
    if not isinstance(body, dict) or body.get("version") != VERSION:
        return "", "malformed"
    if body.get("id") and str(body["id"]).replace("-", "").lower() != request.replace("-", ""):
        return "", "malformed"
    path = body.get("file")
    if not isinstance(path, str) or not os.path.isabs(path):
        return "", "malformed"
    path = os.path.abspath(path)
    if body.get("action") != "open":
        return path, "import" if body.get("action") == "import" else "action"
    if os.path.splitext(path)[1].lower() not in SUFFIXES:
        return path, "suffix"
    try:
        with open(path, "rb") as handle:
            readable = bool(handle.read(1))
    except OSError:
        readable = False
    return path, "" if readable else "unreadable"


def answer(folder: str, request: str, code: str = "", message: str = "") -> None:
    """Answer *request* (no *code*: taken) and remove it. Raises OSError when the answer cannot be written."""
    body = {"version": VERSION, "id": request, "ok": not code, "message": message}
    if code:
        body["code"] = code
    _write(os.path.join(folder, request + ".answer.json"), body)
    try:
        os.remove(os.path.join(folder, request + _REQUEST))
    except OSError:
        pass


IDLE = {"state": "idle", "kind": "other", "label": "", "percent": None, "cores": 0, "started": None}


def state(files, active, title, unsaved, work, environ=os.environ) -> dict:
    """What ``state.json`` says, without ``updated`` (`write_state` adds it)."""
    return {"version": VERSION, "app": "foamcad", "pid": os.getpid(), "tab": tab_id(environ),
            "file": os.path.abspath(active) if active else None, "files": [os.path.abspath(path) for path in files],
            "title": title, "unsaved": bool(unsaved), "work": work}


def write_state(folder: str, body: dict, now: float) -> None:
    _write(os.path.join(folder, "state.json"), {**body, "updated": utc(now)})


__all__ = ["DIR_ENV", "IDLE", "SUFFIXES", "answer", "read_request", "requests", "state", "tab_dir", "tab_id", "utc",
           "write_state"]
