# SPDX-License-Identifier: LGPL-2.1-or-later
"""App-level agent endpoint (live-agent-recipes plan 2.5, 2.6).

While "Allow agent sessions automatically" is on, a running FoamCAD publishes
one endpoint for its whole lifetime. It answers exactly ten calls --
``list``, ``create`` (optionally named), ``open``, ``activate``, ``save``
(optionally to a new path), ``close`` (saving or discarding, said explicitly),
``quit`` (close the window, discarding unsaved changes), ``files`` (the recent,
project or sample files), ``project`` (the project folder, or another one) and
``addons`` (the installed add-ons, read only) -- and refuses anything else.
It never touches a document itself: a *host* (the GUI adapter in
``Gui/agent_session.py``) does, on the GUI thread, through the dispatcher.

Transport is SessionServer's: the same local named pipe, token and discovery
file, written to the ``app`` sub-folder so ``list_active_sessions`` (document
sessions) never lists it.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from .errors import CadApiError, ErrorCode
from .session import (SessionClient, SessionServer, _get_discovery_dir, list_active_sessions,
                      pipe_alive)

METHODS = ("list", "create", "open", "activate", "save", "close", "quit", "files", "project", "addons")
_ARGS = {"list": (), "create": (), "open": ("path",), "activate": ("document",), "save": ("document",),
         "close": ("document",), "quit": (), "files": (), "project": (), "addons": ()}
#: Optional arguments and their types (ISSUE-31: named create, save and close).
_OPTIONAL = {"create": {"name": str}, "save": {"path": str}, "close": {"save": bool, "discard_unsaved": bool},
             "files": {"scope": str}, "project": {"path": str}}
#: BUG-4110: how often a waiting ``open`` looks at a stepped open again (the GUI thread is free in between).
OPEN_POLL_S = 0.05


def app_discovery_dir() -> Path:
    directory = _get_discovery_dir() / "app"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def shared_window_note(others: list[str], pid: int) -> str:
    """BUG-3576: a document made or opened in a window that already holds other documents says so. Two clients that
    each 'launched their own window' were in one instance (the launcher focuses a running FoamCAD), their documents
    mixed and one was lost, with no word that the window was shared."""
    if not others:
        return ""
    shown = ", ".join(others[:5]) + (" and %d more" % (len(others) - 5) if len(others) > 5 else "")
    separate = ("ask Erevnaa.AI to open another FoamCAD tab" if os.environ.get("EREVNAA_HOSTED", "").strip()
                else "start a separate window with Launch-FoamCAD.bat -NewInstance")  # BUG-5241
    return ("FoamCAD window %d also holds %s; another client may be working there. Work only in your own document "
            "(session_attach its session_id), or %s." % (pid, shown, separate))


def foammesh_check(app: Any, name: str, path: str) -> dict[str, Any]:
    """BUG-5238: ``{"foammesh_check": {"blocking", "findings"}}`` for a save's reply ({} when there is none): the check
    each save runs for the hand-off to FoamMesh and stores in the file. The save itself succeeded either way."""
    from ..publish.foammesh_handoff import saved_check  # noqa: PLC0415

    try:
        found = saved_check(app.getDocument(name), path)
    except Exception:  # noqa: BLE001 - no FoamCAD (a test host) or a closed document: nothing to report
        found = None
    return {"foammesh_check": found} if found is not None else {}


def missing_parts(path: str) -> dict[str, Any]:
    """BUG-4354: the open reply of an assembly whose part files did not load names them ({} when none), as the
    window's warning does (BUG-3693); the reply said only opened=true and the components drew nothing."""
    try:
        from ..cad.pack_and_go import missing_references  # noqa: PLC0415
        rows = missing_references(str(path))
    except Exception:  # noqa: BLE001 - not a readable FoamCAD file: nothing to report
        return {}
    if not rows:
        return {}
    items = ["%s -> %s" % (row.get("owner") or row.get("name") or "?", row.get("expected_path") or row.get("file"))
             for row in rows]
    return {"missing_parts": [{key: row.get(key) for key in ("owner", "name", "file", "expected_path", "reason")}
                              for row in rows],
            "warning": "%d linked part(s) did not load: %s. Their components show nothing and joints that use them "
                       "do not solve; File > Missing References... re-points them." % (
                           len(rows), "; ".join(items[:6]) + (" and %d more" % (len(items) - 6) if len(items) > 6
                                                               else ""))}


def save_failure_text(document: str, path: str, exc: BaseException) -> str:
    """BUG-3748: a failed save names the file; a read-only one says how to save the model anyway."""
    text = f"Saving {document!r} to '{path}' failed: {str(exc).rstrip('. ')}."
    if path and os.path.isfile(path) and not os.access(path, os.W_OK):
        text += " The file is read-only: save under a new name with document_save path=<new .foamcad file>."
    elif "read-only" in str(exc):
        text += (" The file is writable, so another program held it open; nothing was written, and the save can be "
                 "tried again.")
    return text


class AppEndpoint:
    """The ten app calls over a host; SessionServer serves it as its "service".

    A host provides ``documents()`` (dicts with ``document``, ``file_path``,
    ``active``, ``session_id``), ``start_session(name) -> session_id``,
    ``new_document() -> name``, ``open_document(path) -> name``,
    ``activate(name)``, ``save_document(name, path) -> file path``,
    ``close_document(name)`` (no prompt) and ``quit()`` (close every document
    unsaved, then exit once this reply has gone out). ``new_document`` takes
    an optional ``name``; an optional ``revision(name)`` gives the document's
    agent-session revision, reported by save and close (SM-52); an optional ``refuse_beside_dialog()`` raises
    BUSY_DOCUMENT while a dialog of the user must not lose its change (F-29-1): then nothing is saved or closed.
    """

    owner_mode = "app"
    document_id = ""
    revision = ""

    def __init__(self, host: Any, dispatch: Callable[[Callable[[], Any]], Any] | None = None,
                 *, endpoint_id: str | None = None) -> None:
        self.host = host
        # Unique per start: a stopped listener's pipe name lingers until its accept returns.
        self.session_id = endpoint_id or f"app-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self._dispatch = dispatch or (lambda callback: callback())

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any]:
        method = message.get("method") if message.get("type") == "app" else None
        if method not in METHODS:
            asked = method if message.get("type") == "app" else message.get("type", "execute")
            return _refusal(CadApiError(
                ErrorCode.UNSUPPORTED_OPERATION,
                f"The FoamCAD app endpoint answers only {', '.join(METHODS)}; refused {asked!r}",
                details={"allowed": list(METHODS)}))
        args = message.get("args") or {}
        expected, optional = _ARGS[method], _OPTIONAL.get(method, {})
        if not isinstance(args, dict) or not set(expected) <= set(args) <= set(expected) | set(optional) \
                or not all(isinstance(args[key], str) and args[key] for key in expected) \
                or not all(type(args[key]) is kind and (kind is bool or args[key])
                           for key, kind in optional.items() if key in args):
            return _refusal(CadApiError(
                ErrorCode.INVALID_INPUT, f"{method} takes exactly {list(expected) or 'no arguments'}"
                + (f" plus optional {sorted(optional)}" if optional else "")))
        try:
            if method == "open" and self._can_step():
                result = self._open_stepped(**args)
            elif method == "files":  # PLAN-032 F2: the folder is read off the GUI thread
                opened = [d["file_path"] for d in self._dispatch(self.host.documents)]
                result = file_list(getattr(self.host, "app", None), args.get("scope"), opened)
            else:
                result = self._dispatch(lambda: getattr(self, "_" + method)(**args))
        except CadApiError as err:
            return _refusal(err)
        return {"ok": True, "result": result}

    def _entry(self, name: str, path: str | None = None, **extra: Any) -> dict[str, Any]:
        session_id = self.host.start_session(name)
        documents = list(self.host.documents())
        entry = next(d for d in documents if d["document"] == name)
        # BUG-5241: an untouched start document (Design_00) is nobody's work
        untouched = getattr(type(self.host), "untouched_documents", None)  # a class method, not a Mock attribute
        skip = {name, *(untouched(self.host) if untouched is not None else ())}
        note = shared_window_note([d["document"] for d in documents if d["document"] not in skip], os.getpid())
        if extra.get("opened") and note:
            extra["shared_window"] = note  # BUG-3576
        if extra.get("opened") and path:
            extra.update(missing_parts(path))  # BUG-4354
        return {**entry, "session_id": session_id, **extra}

    def _list(self) -> dict[str, Any]:
        return {"documents": list(self.host.documents())}

    def _create(self, name: str | None = None) -> dict[str, Any]:
        return self._entry(self.host.new_document(name) if name else self.host.new_document(), opened=True)

    def _can_step(self) -> bool:
        """BUG-4110: an open can run in time slices when the host can step one and this call waits off the GUI
        thread (the endpoint's pipe thread), so the dispatcher hands the GUI thread back between looks."""
        return (callable(getattr(type(self.host), "begin_open", None))  # a class method, not a Mock attribute
                and threading.current_thread() is not threading.main_thread())

    def _open_stepped(self, path: str) -> dict[str, Any]:
        """BUG-4110: ``open`` as File > Open runs it, in time slices: one blocking openDocument held the window
        5 s and more on a large file (hang dumps in restoreDocFileStep / updateVisual). Waits here, not on the GUI
        thread, and answers as the blocking open did once the document is open."""
        value = self._dispatch(lambda: self._open(path, step=True))
        while not isinstance(value, dict):
            opening = value
            time.sleep(OPEN_POLL_S)
            value = self._dispatch(lambda: self._opened(opening, path))
        return value

    def _opened(self, opening: Any, path: str) -> Any:
        """The entry of a finished stepped open, `opening` itself while it runs; a failed open is refused."""
        state, name, reason = self.host.open_state(opening)
        if state in ("running", "fallback"):
            # BUG-4357: "fallback" (a file that links other documents) is the stepped open handing over to the
            # blocking open, whose progress loop lets this poll in before it ends; it was refused as "could not be
            # opened (the file links other documents)" while the assembly went on to open.
            return opening
        if state == "done" and name:
            return self._entry(name, opened=True, path=path)
        raise CadApiError(ErrorCode.INVALID_INPUT,
                          f"{path} could not be opened as a FoamCAD document ({reason or state}); "
                          "give a .foamcad or .FCStd file, or import other formats with their operation")

    def _open(self, path: str, step: bool = False) -> Any:
        for document in self.host.documents():
            if document["file_path"] and _same_path(document["file_path"], path):
                self.host.activate(document["document"])  # BUG-3755: bring the open document to the front
                return self._entry(document["document"], opened=False)
        if not os.path.isfile(path):
            from ..support.interrupted_save import scan
            found = scan(path) if path.lower().endswith((".foamcad", ".fcstd")) else None
            if found is not None:  # BUG-240: say how to get the file back
                raise CadApiError(ErrorCode.MISSING_REFERENCE,
                                  f"No such document file: {path}. {found.describe()}",
                                  details={"interrupted_save": found.to_dict()})
            raise CadApiError(ErrorCode.MISSING_REFERENCE, f"No such document file: {path}")
        try:
            opening = self.host.begin_open(os.path.abspath(path)) if step else None
            if opening is not None:
                return opening  # BUG-4110: _open_stepped waits for it
            name = self.host.open_document(os.path.abspath(path))
        except CadApiError:
            raise
        except Exception as exc:  # noqa: BLE001 - BUG-3003: a file the reader refuses is the caller's input
            raise CadApiError(ErrorCode.INVALID_INPUT,
                              f"{path} could not be opened as a FoamCAD document ({exc}); "
                              "give a .foamcad or .FCStd file, or import other formats with their operation") from exc
        return self._entry(name, opened=True, path=path)

    def _activate(self, document: str) -> dict[str, Any]:
        if not any(d["document"] == document for d in self.host.documents()):
            raise CadApiError(ErrorCode.MISSING_REFERENCE, f"No open document named {document!r}")
        self.host.activate(document)
        return self._entry(document)

    def _document(self, document: str) -> dict[str, Any]:
        found = next((d for d in self.host.documents() if d["document"] == document), None)
        if found is None:
            raise CadApiError(ErrorCode.MISSING_REFERENCE, f"No open document named {document!r}")
        return found

    def _refuse_beside_dialog(self) -> None:
        refuse = getattr(type(self.host), "refuse_beside_dialog", None)  # a class method, not a Mock attribute
        if refuse is not None:
            refuse(self.host)

    def _save(self, document: str, path: str | None = None) -> dict[str, Any]:
        """Save ``document``; ``path`` (absolute .foamcad or .FCStd) saves it there and keeps that name."""
        entry = self._document(document)
        self._refuse_beside_dialog()
        if path is not None:
            if not os.path.isabs(path) or not path.lower().endswith((".foamcad", ".fcstd")):
                raise CadApiError(ErrorCode.INVALID_INPUT, "save path must be an absolute .foamcad path")
            if not os.path.isdir(os.path.dirname(path)):
                raise CadApiError(ErrorCode.MISSING_REFERENCE, f"No such folder: {os.path.dirname(path)}")
        elif not entry["file_path"]:
            raise CadApiError(ErrorCode.INVALID_INPUT,
                              f"{document!r} has never been saved; give an absolute .foamcad path")
        if path is not None and entry["file_path"] and _same_path(path, entry["file_path"]):
            path = None  # BUG-2261: saving to the current file is a plain Save, not a Save As
        try:
            file_path = self.host.save_document(document, path)
        except CadApiError:
            raise
        except Exception as exc:  # SM-52: a failed save is a structured refusal; nothing is closed
            raise CadApiError(ErrorCode.EXPORT_FAILURE, save_failure_text(document, path or entry["file_path"], exc),
                              details={"document": document, "path": path or entry["file_path"]}) from exc
        if not file_path or not os.path.isfile(file_path):
            raise CadApiError(ErrorCode.EXPORT_FAILURE, f"Saving {document!r} left no file at {file_path!r}",
                              details={"document": document, "path": file_path})
        if path is not None and not _same_path(file_path, path):
            # BUG-226: core renames a path it does not like (adds .foamcad); a
            # caller asked for one file name and must not get another silently.
            raise CadApiError(ErrorCode.EXPORT_FAILURE,
                              f"Saving {document!r} wrote {file_path!r}, not the requested {path!r}",
                              details={"document": document, "path": path, "written": file_path})
        return {"document": document, "file_path": file_path, "saved": True, "revision": self._revision(document),
                **foammesh_check(getattr(self.host, "app", None), document, file_path)}

    def _revision(self, document: str) -> str:
        revision = getattr(self.host, "revision", None)
        return revision(document) if revision is not None else ""

    def _close(self, document: str, save: bool = False, discard_unsaved: bool = False) -> dict[str, Any]:
        """Close ``document`` with no prompt: ``save=true`` saves it first, ``discard_unsaved=true`` does not.

        BUG-1926: a document that was saved and has no change since closes without either flag (nothing to lose).
        """
        if save and discard_unsaved:
            raise CadApiError(ErrorCode.INVALID_INPUT,
                              "close needs one of save=true or discard_unsaved=true, not both")
        entry = self._document(document)
        self._refuse_beside_dialog()
        if not save and not discard_unsaved and not (entry["file_path"] and entry.get("modified") is False):
            why = ("has never been saved" if not entry["file_path"] else
                   "has unsaved changes" if entry.get("modified") else "may have unsaved changes (not known)")
            raise CadApiError(ErrorCode.INVALID_INPUT,
                              f"{document!r} {why}; close needs save=true to save it first or discard_unsaved=true "
                              f"to throw them away (a saved, unchanged document closes without either)",
                              details={"document": document, "file_path": entry["file_path"],
                                       "modified": entry.get("modified")})
        file_path = self._save(document)["file_path"] if save else entry["file_path"]
        revision = self._revision(document)
        self.host.close_document(document)
        return {"document": document, "closed": True, "saved": save, "file_path": file_path, "revision": revision}

    def _project(self, path: str | None = None) -> dict[str, Any]:
        """PLAN-032 F2: the window's project; with *path*, its file dialogs and lists move to that project."""
        result = project_folder(path)
        changed = getattr(self.host, "project_changed", None)
        if path and changed is not None:
            changed()
        return result

    def _addons(self) -> dict[str, Any]:
        return addon_list(self.host.app)

    def _quit(self) -> dict[str, Any]:
        self._refuse_beside_dialog()
        # BUG-3660: a saved, unchanged document loses nothing, so it is not listed as discarded
        discarded = [d["document"] for d in self.host.documents()
                     if not (d.get("file_path") and d.get("modified") is False)]
        self.host.quit()
        return {"quitting": True, "pid": os.getpid(), "discarded": discarded}


def addon_list(app: Any) -> dict[str, Any]:
    """PLAN-034 R3b: the add-ons installed for *app* (a FoamApp) and their state."""
    from .. import addons
    return {"addons": addons.report(os.path.join(app.getUserAppDataDir(), "Mod"), app.ParamGet(addons.DISABLED_GROUP))}


def file_list(app: Any, scope: str | None = None, opened: Any = ()) -> dict[str, Any]:
    """``document_list``, here or in a window (*app*: its FoamApp): the files of *scope*, as the File tab has them."""
    from ..support import project_files
    if scope is not None and scope not in project_files.SCOPES:
        raise CadApiError(ErrorCode.INVALID_INPUT,
                          f"scope must be one of {', '.join(project_files.SCOPES)}; got {scope!r}")
    if scope == "project" and not project_files.models_folder():
        raise CadApiError(ErrorCode.MISSING_REFERENCE,
                          "No project folder is known here; give one with project_folder path=<project folder>, or ask "
                          "for scope \"all\" (the files used last)")
    return project_files.listing(app, scope, opened)


def project_folder(path: str | None = None) -> dict[str, Any]:
    from ..support import project_files
    if path:
        try:
            project_files.set_project(path)
        except FileNotFoundError as exc:
            raise CadApiError(ErrorCode.MISSING_REFERENCE, str(exc)) from exc
    return project_files.where()


def tell_project(client: Any) -> None:
    """PLAN-032 E: the window an agent connects to follows the project the agent was started from."""
    from ..support import project_files
    folder = project_files.models_folder()
    if folder:
        try:
            client.call("project", path=folder)
        except (CadApiError, OSError):  # an older FoamCAD has no project call; it works as before
            pass


def _refusal(err: CadApiError) -> dict[str, Any]:
    return {"ok": False, "error": err.to_dict()}


class AppEndpointServer(SessionServer):
    """SessionServer publishing an AppEndpoint under the ``app`` discovery kind."""

    record_extra = {"kind": "app"}
    #: BUG-5111: False while Windows refuses the record; the endpoint serves, and its owner calls publish() again.
    published = False

    def __init__(self, endpoint: AppEndpoint, **kwargs: Any) -> None:
        super().__init__(endpoint, **kwargs)
        self.discovery_file = app_discovery_dir() / f"{endpoint.session_id}.json"

    def publish(self, attempts: int = 5) -> bool:
        try:
            super().publish(attempts)
        except OSError:
            self.published = False
        else:
            self.published = True
        return self.published


class AppClient:
    """Calls one running FoamCAD's app endpoint."""

    def __init__(self, meta: dict[str, Any]) -> None:
        self._client = SessionClient(meta["session_id"], meta["auth_token"])

    def call(self, method: str, **args: Any) -> dict[str, Any]:
        reply = self._client._request({"type": "app", "method": method, "args": args})
        if not reply.get("ok"):
            error = reply.get("error") or {}
            raise CadApiError(error.get("code", ErrorCode.INTERNAL_FAILURE.value), error.get("message", ""))
        return reply["result"]

    def close(self) -> None:
        self._client.close()


def find_app_endpoints() -> list[dict[str, Any]]:
    """Discovery records of every running app endpoint; stale records are removed."""
    found = []
    for file in sorted(app_discovery_dir().glob("*.json")):
        try:
            meta = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not pipe_alive(meta.get("pipe_name", "")):
            try:
                file.unlink(missing_ok=True)
            except OSError:  # BUG-5110: Windows refuses while another process reads it; the next look removes it
                pass
        elif meta.get("kind") == "app":  # BUG-3995: a starting server's first write has no kind yet; keep it
            found.append(meta)
    return found


def find_app_endpoint(pid: int | None = None) -> dict[str, Any] | None:
    """The app endpoint of FoamCAD process ``pid`` (any one when ``pid`` is None)."""
    return next((m for m in find_app_endpoints() if pid is None or m.get("pid") == pid), None)


def _ambiguous(pids: list[Any]) -> dict[str, Any]:
    listed = ", ".join(str(p) for p in sorted(set(pids), key=str))
    return {"action": "refuse", "pids": sorted(set(pids), key=str), "message": (
        f"Several FoamCAD windows are open (processes {listed}). Close the ones you do not "
        "need, or name one with -ProcessId.")}


def active_session(client: Any) -> dict[str, Any] | None:
    """The document in front in *client*'s window, when it has an agent session."""
    return next((d for d in client.call("list")["documents"] if d["active"] and d["session_id"]), None)


#: Erevnaa.AI hosting (Handover_for_FoamCAD 2026-12-18): set when the agent runs under a host that shows FoamCAD
#: in a tab of its own. Under the host the launcher never starts a FoamCAD window.
HOSTED_ENV = "FOAMCAD_HOSTED"
#: A JSON file the host keeps current: ``{"pid": <FoamCAD.exe it started, or null>, "project": ..., "updated": ...}``.
HOST_WINDOW_FILE_ENV = "FOAMCAD_HOST_WINDOW_FILE"
HOSTED_REFUSAL = ("FoamCAD is not open in Erevnaa.AI. Open the FoamCAD tab (the `open_app` tool, app `foamcad`) "
                  "and call this tool again.")


#: BUG-4907: several FoamCAD tabs are open in Erevnaa.AI and none is chosen (its own sentence).
CHOOSE_REFUSAL = "Several FoamCAD tabs are open. Call `open_app` with app `foamcad` to choose one."


def hosted() -> bool:
    return os.environ.get(HOSTED_ENV) == "1"


def host_window() -> tuple[int | None, bool]:
    """``(pid, choose)`` of the host's file, read now: the process it started for the FoamCAD tab the agent works in
    (None: no file, no pid or an unreadable file), and whether several tabs are open with none chosen (BUG-4907)."""
    path = os.environ.get(HOST_WINDOW_FILE_ENV)
    if not path:
        return None, False
    try:
        found = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        pid, choose = found.get("pid"), found.get("choose") is True
    except (OSError, ValueError, AttributeError):
        return None, False
    pid = pid if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 else None
    return pid, choose and pid is None


def host_window_pid() -> int | None:
    """The process the host started for its FoamCAD tab; None when no file, no pid or an unreadable file."""
    return host_window()[0]


def agent_work() -> tuple[bool, bool]:
    """BUG-5246: ``(held, show_steps)`` of ``agent-work.json`` beside the host's file, read now: whether the person's
    own Assistant is changing FoamCAD, and whether the person watches the steps of the agent at work. Without the
    variable or a readable file: not held, shown. Erevnaa.AI renews a hold while it lasts; one whose time has passed
    is none."""
    path = os.environ.get(HOST_WINDOW_FILE_ENV)
    if not path:
        return False, True
    for _attempt in range(3):
        try:
            found = json.loads((Path(path).parent / "agent-work.json").read_text(encoding="utf-8-sig"))
            until = (found.get("holds") or {}).get("foamcad")
            held = isinstance(until, (int, float)) and not isinstance(until, bool) and until > time.time() * 1000
            return held, found.get("showSteps") is not False
        except PermissionError:  # Windows, while it is being replaced
            time.sleep(0.02)
        except (OSError, ValueError, AttributeError):
            break
    return False, True


def process_tree(pid: int) -> set[int]:
    """*pid* and every process descended from it; empty when *pid* is not running."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except PermissionError:
            return {pid}
        except OSError:
            return set()
        return {pid}
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, wintypes.HANDLE(-1).value):
        return {pid}  # cannot list processes: the named one only
    parents: dict[int, int] = {}
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            parents[entry.th32ProcessID] = entry.th32ParentProcessID
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    if pid not in parents:
        return set()
    tree, grown = {pid}, True
    while grown:
        grown = False
        for child, parent in parents.items():
            if parent in tree and child not in tree and child != parent:
                tree.add(child)
                grown = True
    return tree


def _host_choice(document: str | None, running: bool, pid: int | None) -> dict[str, Any] | None:
    """Erevnaa.AI hosting: the host's window only, and never a start under the host (None: no host rule applies)."""
    if pid is not None or not os.environ.get(HOST_WINDOW_FILE_ENV):
        return None  # -ProcessId names the window itself; without the file nothing changes
    host, choose = host_window()
    if choose:
        return {"action": "refuse", "hosted": True, "message": CHOOSE_REFUSAL}
    if host is None:  # the FoamCAD tab is closed
        return {"action": "refuse", "hosted": True, "message": HOSTED_REFUSAL} if hosted() else None
    tree = process_tree(host)
    if not tree:  # the host's window has died
        return {"action": "refuse", "hosted": True, "message": HOSTED_REFUSAL} if hosted() else None
    endpoints = [m for m in find_app_endpoints() if m.get("pid") in tree]
    if len(endpoints) == 1:
        return launcher_choice(document, running=running, pid=endpoints[0]["pid"])
    if len(endpoints) > 1:
        return _ambiguous([m.get("pid") for m in endpoints])
    owners = {s.get("pid") for s in list_active_sessions() if s.get("pid") in tree}
    if len(owners) == 1:
        return launcher_choice(document, running=True, pid=owners.pop())
    if len(owners) > 1:
        return _ambiguous(list(owners))
    return {"action": "refuse", "hosted": True, "retryable": True, "message": (
        f"The FoamCAD in the Erevnaa.AI tab (process {host}) has no agent endpoint yet: it is still starting "
        "(call this tool again), or Edit > Preferences > FoamCAD > Allow agent sessions automatically is off "
        "in it.")}


def launcher_choice(document: str | None = None, *, running: bool = False,
                    pid: int | None = None) -> dict[str, Any]:
    """What ``Launch-FoamCAD-MCP.ps1 -Gui`` does: attach, start FoamCAD, or refuse.

    PLAN-032: in a window with no model open it names the window (``action`` "window"); connecting an agent opens
    nothing. The server makes a document when a tool first needs one.

    ``running`` says a FoamCAD process exists. Without an endpoint it is either
    not running (start one) or has the setting off: then only a session the
    person started by hand can be used, and only when no document was named.
    With several FoamCAD windows the launcher never guesses (BUG-072): ``pid``
    names the window, otherwise the choice is refused.

    Under Erevnaa.AI (``FOAMCAD_HOST_WINDOW_FILE``, ``FOAMCAD_HOSTED``) the host's window wins over any other, and
    a choice that would start FoamCAD is refused instead.
    """
    host = _host_choice(document, running, pid)
    if host is not None:
        return host
    endpoints = [m for m in find_app_endpoints() if pid is None or m.get("pid") == pid]
    if len(endpoints) > 1:
        return _ambiguous([m.get("pid") for m in endpoints])
    meta = endpoints[0] if endpoints else None
    if meta is not None:
        client = AppClient(meta)
        try:
            tell_project(client)
            if document:
                chosen = client.call("open", path=document)
            else:
                chosen = active_session(client)
                if chosen is None:
                    return {"action": "window", "pid": meta["pid"]}
        finally:
            client.close()
        return {"action": "attach", "session_id": chosen["session_id"], "document": chosen["document"]}
    if not running:
        return {"action": "refuse", "hosted": True, "message": HOSTED_REFUSAL} if hosted() else {"action": "start"}
    sessions = sorted((s for s in list_active_sessions() if pid is None or s.get("pid") == pid),
                      key=lambda s: s.get("started_at", 0))
    if len({s.get("pid") for s in sessions}) > 1:
        return _ambiguous([s.get("pid") for s in sessions])
    if sessions and not document:
        return {"action": "attach", "session_id": sessions[-1]["session_id"],
                "document": sessions[-1].get("document_id", "")}
    which = f"FoamCAD process {pid}" if pid is not None else "The running FoamCAD process"
    if sessions:  # ISSUE-28: a hand-started session, but a document was named
        return {"action": "refuse", "message": (
            f"{which} has a manually started agent session but cannot open {document!r} for an "
            "agent: Allow agent sessions automatically is off there. Open the document in "
            "FoamCAD and click Start Agent Session, run the launcher without a document to "
            "attach to the open session, or turn on Edit > Preferences > FoamCAD > Allow "
            "agent sessions automatically.")}
    # ISSUE-28: no endpoint and no session says nothing about a window to click in.
    return {"action": "refuse", "message": (
        f"{which} publishes no agent endpoint. Either Allow agent sessions automatically "
        "is off in it, or it cannot offer one: a build older than live agent sessions, or a "
        "run with no window. If it has a FoamCAD window, click Start Agent Session there or "
        "turn on Edit > Preferences > FoamCAD > Allow agent sessions automatically and try "
        "again. Otherwise close that process (or name another FoamCAD window with "
        "-ProcessId) and run the launcher again to start FoamCAD.")}


#: A hung FoamCAD keeps its pipe name but never accepts: connecting blocks ~20 s and then fails with
#: WinError 121, longer than an MCP client waits for the server to start (BUG-830: the foamcad MCP server "Connection
#: closed"). The launcher gives the window this long, then refuses with a message naming it.
DEFAULT_CHOICE_TIMEOUT_S = 8.0


def choose_with_timeout(document: str | None, running: bool, pid: int | None,
                        timeout: float = DEFAULT_CHOICE_TIMEOUT_S, choose=None) -> dict[str, Any]:
    """``launcher_choice`` that never blocks longer than *timeout* and never raises."""
    import threading
    box: dict[str, Any] = {}
    choose = choose or launcher_choice

    def work() -> None:
        try:
            box["choice"] = choose(document, running=running, pid=pid)
        except (CadApiError, OSError) as err:
            box["choice"] = {"action": "refuse", "message": f"FoamCAD app endpoint: {err}"}
        except Exception as err:  # noqa: BLE001 - the launcher must always get an answer
            box["choice"] = {"action": "refuse",
                             "message": f"FoamCAD launcher helper failed ({type(err).__name__}: {err})"}

    thread = threading.Thread(target=work, daemon=True, name="FoamCAD-launcher-choice")
    thread.start()
    thread.join(timeout)
    if "choice" in box:
        return box["choice"]
    try:
        endpoints = find_app_endpoints()
    except Exception:  # noqa: BLE001
        endpoints = []
    named = ", ".join(str(m.get("pid")) for m in endpoints if m.get("pid")) or "a FoamCAD window"
    return {"action": "refuse", "hung": True, "message": (
        f"FoamCAD (process {named}) has an agent endpoint but did not answer within {timeout:g} s: "
        "it is hung or busy. Wait for it to finish, close it (File > Exit; do not kill it), or name "
        "another window with -ProcessId, then reconnect the foamcad MCP server.")}


def main(argv: list[str] | None = None) -> None:
    """Print ``launcher_choice`` as one JSON line (for the PowerShell launcher)."""
    import argparse
    parser = argparse.ArgumentParser(description="Choose the FoamCAD session an MCP launcher attaches to")
    parser.add_argument("--document")
    parser.add_argument("--running", action="store_true")
    parser.add_argument("--pid", type=int, help="the FoamCAD process to attach to")
    parser.add_argument("--timeout", type=float, default=DEFAULT_CHOICE_TIMEOUT_S,
                        help="seconds to wait for a FoamCAD window to answer before refusing")
    args = parser.parse_args(argv)
    print(json.dumps(choose_with_timeout(args.document, args.running, args.pid, args.timeout)))


__all__ = ["CHOOSE_REFUSAL", "HOSTED_ENV", "HOSTED_REFUSAL", "HOST_WINDOW_FILE_ENV", "METHODS", "AppClient", "AppEndpoint",
           "AppEndpointServer", "active_session", "app_discovery_dir", "choose_with_timeout", "find_app_endpoint",
           "find_app_endpoints", "host_window", "host_window_pid", "hosted", "launcher_choice", "main", "process_tree"]
