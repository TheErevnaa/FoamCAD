# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4912, run in Distribution/gui_evidence.py: ``document_list`` of an MCP server that finds no FoamCAD window is
the list this window gives (PLAN-032 F2 and D8), and that server loads no CAD kernel.

Two servers run as their own processes, both ``--metadata-only``: one is bound to this window, the other cannot find a
window (its LOCALAPPDATA, where windows announce themselves, is an empty folder) and shares only the user folder.
"""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time

NAME = "bug4912_files_without_window"
KERNEL_MODULES = ("foamapp.pyd", "foamcadapp.dll", "tkernel.dll")


def process_modules(pid):
    """Lower-case base names of the modules loaded in process *pid* (Windows), or None when it cannot be read."""
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    k32, psapi = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("psapi", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    psapi.EnumProcessModulesEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.HMODULE), wintypes.DWORD,
                                           ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
    psapi.GetModuleBaseNameW.argtypes = [wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    handle = k32.OpenProcess(0x0400 | 0x0010, False, int(pid))  # QUERY_INFORMATION | VM_READ
    if not handle:
        return None
    try:
        mods, need = (wintypes.HMODULE * 4096)(), wintypes.DWORD()
        if not psapi.EnumProcessModulesEx(handle, mods, ctypes.sizeof(mods), ctypes.byref(need), 3):
            return None
        names = []
        for h in mods[:need.value // ctypes.sizeof(wintypes.HMODULE)]:
            buf = ctypes.create_unicode_buffer(260)
            psapi.GetModuleBaseNameW(handle, h, buf, 260)
            names.append(buf.value.lower())
        return names
    finally:
        k32.CloseHandle(handle)


def main():
    import FoamApp

    test = Path(__file__).resolve().parent
    module = Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD"  # as installed: the samples are beside it
    sys.path[:0] = [str(module), str(test)]
    from _interpreter import python_interpreter
    from p24_live import Lane, foamcad_bin, jobs, on_gui
    from Gui import agent_session
    from Gui.input_tools import pump

    lane = Lane(NAME)
    check, note = (lambda ok, label, detail="": lane.check(ok, label, detail)), lane.note
    folder = Path(tempfile.mkdtemp(prefix=NAME + "-"))
    files = [folder / name for name in ("first & last.foamcad", "Größe 1.FCStd", "part.step")]
    for path in files:
        path.write_bytes(b"x" * 10)
    stored = [str(files[1]), str(folder / "gone.foamcad"), files[1].as_posix(), str(files[0]), str(files[2]),
              str(folder / "past the count.foamcad")]

    def fill():
        group = FoamApp.ParamGet("User parameter:BaseApp/Preferences/RecentFiles")
        group.SetInt("RecentFiles", len(stored) - 1)
        for i, path in enumerate(stored):
            group.SetString("MRU%d" % i, path)
        FoamApp.saveParameter()
        return FoamApp.ConfigGet("UserConfigPath")

    def ask(label, hidden=True, **environment):
        """The document_list answers of a new server, by scope: (value, refused)."""
        at = folder / label
        (at / "empty").mkdir(parents=True)
        env = {**os.environ, "PYTHONPATH": foamcad_bin(), "PYTHONNOUSERSITE": "1", "PYTHONIOENCODING": "utf-8",
               **environment, **({"LOCALAPPDATA": str(at / "empty")} if hidden else
                                 {"FOAMCAD_MCP_BIND_PID": str(os.getpid())})}
        env.pop("FOAMCAD_PROJECT_DIR", None)
        if hidden:
            env.pop("FOAMCAD_MCP_BIND_PID", None)  # a FoamCAD window binds the programs it starts to itself
        scopes = (None, "all", "samples")
        requests = [{"method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                        "clientInfo": {"name": NAME, "version": "1"}}}]
        requests += [{"method": "tools/call", "params": {"name": "document_list",
                                                         "arguments": {"scope": scope} if scope else {}}}
                     for scope in scopes]
        with (at / "server.log").open("wb") as log:
            server = subprocess.Popen(
                [python_interpreter(), str(module / "Host" / "mcp_entry.py"), "--metadata-only", "--checkpoints",
                 str(at / "ckpt")], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            replies = []
            for number, request in enumerate(requests, 1):
                server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": number, **request}) + "\n")
                server.stdin.flush()
                replies.append(json.loads(server.stdout.readline()))
            names = process_modules(server.pid)
            server.stdin.close()
            code = server.wait(timeout=60)
        loaded = sorted(set(names or ()) & set(KERNEL_MODULES))
        check(names and not loaded and code == 0, "%s: the server loaded no CAD kernel" % label, (loaded, code))
        results = [reply.get("result") or {"isError": True, **reply} for reply in replies[1:]]
        return {scope or "none": (result.get("structuredContent", result), result.get("isError", False))
                for scope, result in zip(scopes, results)}

    def worker():
        config = on_gui(fill)
        note("the window's user folder: %s" % config)
        window, alone = ask("window", hidden=False), ask("alone")
        for scope in window:
            check(not window[scope][1], "%s: the window answers" % scope, window[scope])
            check(alone[scope] == window[scope], "%s: the same answer without a window" % scope,
                  "" if alone[scope] == window[scope] else [p for p in zip(alone[scope][0].get("files", ()),
                                                                             window[scope][0]["files"]) if p[0] != p[1]][:1])
        names = [row["name"] for row in window["all"][0].get("files", ())]
        check(names == [Path(p).name for p in (stored[0], stored[1], stored[3], stored[4])],
              "all: newest first, one stored twice listed once, no more than the count", names)
        check(len(window["samples"][0].get("files", ())) == 4, "samples: the window lists four", window["samples"])

        whole = (Path(config) / "user.cfg").read_bytes()
        for label, content in (("missing", None), ("cut off", whole[:len(whole) // 2])):
            home = folder / ("home " + label)
            home.mkdir()
            if content is not None:
                (home / "user.cfg").write_bytes(content)
            answers = ask(label, FOAMCAD_USER_HOME=str(home))
            value, refused = answers["all"]
            check(not refused and value.get("files") == [] and "user.cfg" in str(value.get("note")),
                  "%s user.cfg: an empty list with a note" % label, value)
            check(answers["samples"] == window["samples"], "%s user.cfg: the samples are still listed" % label)
            left = sorted(p.name for p in home.iterdir())
            check(left == ([] if content is None else ["user.cfg"]), "%s user.cfg: nothing written there" % label, left)

    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    thread = threading.Thread(target=lane_guard(check, worker), daemon=True)
    thread.start()
    end = time.monotonic() + 240
    while thread.is_alive() and time.monotonic() < end:
        try:
            fn, done = jobs.get_nowait()
            try:
                done.put((True, fn()))
            except BaseException as exc:  # noqa: BLE001
                done.put((False, exc))
        except queue.Empty:
            pass
        pump(20)
    check(not thread.is_alive(), "the scenario finished within 240 s")
    lane.finish(folder)
    return 1 if lane.failed else 0


def lane_guard(check, worker):
    def run():
        try:
            worker()
        except Exception as exc:  # noqa: BLE001
            check(False, "the scenario ran to its end", repr(exc))
    return run


if __name__ in ("__main__", "bug4912_files_without_window_gui_check"):
    sys.exit(main())
