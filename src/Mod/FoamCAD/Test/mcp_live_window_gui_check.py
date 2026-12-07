# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the FoamCAD MCP builds a part in THIS window, and Publish to FoamMesh run
over the MCP starts FoamMesh (owner request, 2026-12-07).

    python Distribution/gui_evidence.py --script Test/mcp_live_window_gui_check.py

The MCP server is a separate process speaking MCP over stdio, started the way ``.mcp.json`` ends up starting it:
``Host/mcp_entry.py`` with no kernel of its own (``--metadata-only``; the launcher's ``--session`` implies it),
``PYTHONPATH`` = the FoamCAD bin folder as ``Launch-FoamCAD-MCP.ps1`` sets it, and bound to this window
(``FOAMCAD_MCP_BIND_PID`` = this process). It creates a document in this window (``document_create``), attaches
(``session_attach``) and from then on every model change goes through ``session_execute`` (-> ``self.live.execute``),
with the operation ids the ribbon buttons name:

  1. CAD.PRIMITIVE.CREATE (Box)   2. DIRECT.PULL.PLANAR (Pull, top face)   3. CAD.FILLET (Fillet, top edges)

After each step, read in THIS (GUI) process: the live document has the object with a valid solid; its view provider
is visible and its root node is in the 3D view's scene graph; the undo stack grew by exactly one; the model tree has
its row. A view capture per step goes to FOAMCAD_SHOTS (else P24_CHECK_EVIDENCE/<name>, else a temp folder).

The server process is then inspected from outside (its loaded modules): no FoamApp.pyd, FoamCADApp.dll or
TKernel.dll, so it has no CAD kernel and no document; the work happened in the window only.

Publish: every face is named (SEM.SURFACE.CREATE), the document is saved as .foamcad (document_save), and
PUB.FOAMMESH_SECTION (dry run, as the button) then PUB.FOAMMESH_HANDOVER run over session_execute. A stub
FoamMesh.exe is put first on this process's PATH for that step only; it is pip's own script launcher (w64.exe from
pip's vendored distlib, no compiling) with a two-line script that writes its arguments and pid to a JSON file and
exits. Checked: the reply says launched: true, the Qt launcher (Gui foammesh_handover.start_detached, wrapped by a
recorder that calls it) was the launcher used, and the stub ran with ``--import <the saved .foamcad>``.

Contrast: the same PUB.FOAMMESH_HANDOVER on a command-line facade (a headless Facade in this process, as the MCP
server builds one) with LAUNCHER = None returns launched: false and the File > Import message; LAUNCHER is restored.

A 500 ms guard closes and records any modal dialog (fmh-fix2); one recorded modal fails the run. The server is
closed by ending its stdin (EOF), and its exit code is checked.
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
import traceback
import uuid

NAME = "mcp_live_window"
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


class Server:
    """The MCP server as a separate process over stdio, bound to this window, with no kernel of its own."""

    def __init__(self, folder, module, bin_dir, python):
        entry = Path(module) / "Host" / "mcp_entry.py"
        if entry.is_file():
            command = [python, str(entry)]
        else:  # a tree without Host/: the same server module, still without importing FoamApp first
            command = [python, "-c", "import sys,runpy; sys.path.insert(0,%r); "
                       "runpy.run_module('foamcad.agent.mcp', run_name='__main__')" % str(module)]
        command += ["--metadata-only", "--checkpoints", str(Path(folder) / "ckpt")]
        env = dict(os.environ)
        env["FOAMCAD_MCP_BIND_PID"] = str(os.getpid())
        env["PYTHONPATH"] = bin_dir  # as Launch-FoamCAD-MCP.ps1: FoamApp is importable, so not importing it counts
        env["PYTHONNOUSERSITE"] = "1"
        self.command = command
        self.log = (Path(folder) / "server.log").open("w", encoding="utf-8")
        self.process = subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=self.log, text=True, encoding="utf-8",
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.replies = queue.Queue()
        threading.Thread(target=lambda: [self.replies.put(line) for line in self.process.stdout], daemon=True).start()
        self.transcript = []
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": NAME, "version": "1"}})
        self.notify("notifications/initialized")

    def notify(self, method):
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.process.stdin.flush()

    def rpc(self, method, params):
        request = {"jsonrpc": "2.0", "id": len(self.transcript) + 1, "method": method, "params": params}
        self.process.stdin.write(json.dumps(request) + "\n")
        self.process.stdin.flush()
        reply = json.loads(self.replies.get(timeout=300))
        self.transcript.append({"request": request, "response": reply})
        return reply

    def tool(self, name, /, **arguments):
        """(structured result, is_error)."""
        reply = self.rpc("tools/call", {"name": name, "arguments": arguments})
        if "error" in reply:
            return reply["error"], True
        result = reply["result"]
        return result.get("structuredContent", result), result.get("isError", False)

    def close(self, folder):
        """End stdin (EOF ends the serve loop); returns the exit code, or None when it had to be terminated."""
        code = None
        try:
            self.process.stdin.close()
            code = self.process.wait(timeout=60)
        except Exception:  # noqa: BLE001
            self.process.terminate()
        self.log.close()
        (Path(folder) / "transcript.json").write_text(json.dumps(self.transcript, indent=1, default=str)[:4_000_000],
                                                      encoding="utf-8")
        return code


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets
    from pivy import coin

    test = Path(__file__).resolve().parent
    module = test.parent
    sys.path.insert(0, str(test))
    sys.path.insert(0, str(module))
    from _interpreter import python_interpreter
    from p24_live import Lane, foamcad_bin, jobs, on_gui
    from Gui.input_tools import pump
    from foamcad.publish import foammesh_handover as handover

    root = os.environ.get("P24_CHECK_EVIDENCE")
    folder = Path(root) / NAME if root else Path(tempfile.mkdtemp(prefix=NAME + "-"))
    folder.mkdir(parents=True, exist_ok=True)
    shots = Path(os.environ["FOAMCAD_SHOTS"]) if os.environ.get("FOAMCAD_SHOTS") else folder / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    lane = Lane(NAME)
    check, note = (lambda ok, label, detail="": lane.check(ok, label, detail)), lane.note
    window = FoamGui.getMainWindow()
    python = python_interpreter()
    note("evidence: %s; captures: %s; interpreter: %s" % (folder, shots, python))

    # ---- modal guard (fmh-fix2): any modal dialog is recorded, closed, and fails the run
    modals = []

    def close_modal():
        widget = QtWidgets.QApplication.activeModalWidget()
        if widget is None:
            return
        texts = [label.text() for label in widget.findChildren(QtWidgets.QLabel) if label.text()]
        modals.append("%s: %s" % (widget.windowTitle(), " | ".join(texts)[:200]))
        print("[INFO] closed an unexpected modal dialog: %s" % modals[-1], flush=True)
        if isinstance(widget, QtWidgets.QDialog):
            widget.reject()
        else:
            widget.close()

    modal_guard = QtCore.QTimer()
    modal_guard.setInterval(500)
    modal_guard.timeout.connect(close_modal)
    modal_guard.start()

    # ---- GUI-side reads (run on the GUI thread through on_gui)
    def doc_of(name):
        return FoamApp.getDocument(name) if name in FoamApp.listDocuments() else None

    def undo_count(name):
        doc = doc_of(name)
        return doc.UndoCount if doc is not None else None

    def in_scene(docname, objname):
        gui_doc = FoamGui.getDocument(docname)
        view = gui_doc.activeView() if gui_doc is not None else None
        vo = getattr(doc_of(docname).getObject(objname), "ViewObject", None)
        if view is None or vo is None or not hasattr(view, "getSceneGraph"):
            return False, False
        search = coin.SoSearchAction()
        search.setNode(vo.RootNode)
        search.setInterest(coin.SoSearchAction.FIRST)
        search.apply(view.getSceneGraph())
        return bool(vo.Visibility), search.getPath() is not None

    def in_tree(label):
        trees = [t for t in window.findChildren(QtWidgets.QTreeWidget) if t.inherits("Gui::TreeWidget")]
        return any(t.findItems(label, QtCore.Qt.MatchExactly | QtCore.Qt.MatchRecursive, 0) for t in trees)

    def capture(docname, filename):
        gui_doc = FoamGui.getDocument(docname)
        view = gui_doc.activeView()
        view.fitAll()
        path = shots / filename
        view.saveImage(str(path), 1200, 800, "Current")
        return str(path) if path.is_file() and path.stat().st_size > 0 else ""

    def top_face(docname, objname):
        shape = doc_of(docname).getObject(objname).Shape
        best = max(range(len(shape.Faces)), key=lambda i: shape.Faces[i].CenterOfMass.z)
        return best + 1

    def top_edges(docname, objname):
        shape = doc_of(docname).getObject(objname).Shape
        z = shape.BoundBox.ZMax
        return [i + 1 for i, e in enumerate(shape.Edges)
                if abs(e.Vertexes[0].Point.z - z) < 1e-6 and abs(e.Vertexes[-1].Point.z - z) < 1e-6]

    captures = []

    def created_name(reply, fallback):
        made = (reply or {}).get("created") or []
        return str(made[0].get("identifier") or made[0].get("name") or fallback) if made else fallback

    def wait_undo(docname, target, seconds=60.0):
        end = time.monotonic() + seconds
        value = on_gui(lambda: undo_count(docname))
        while time.monotonic() < end and (value is None or value < target):
            time.sleep(0.25)
            value = on_gui(lambda: undo_count(docname))
        time.sleep(0.5)  # one more read: a second commit would show now
        return on_gui(lambda: undo_count(docname))

    def step_checks(step, docname, objname, before, reply):
        after = wait_undo(docname, before + 1)
        check(after == before + 1, "%s: the window's undo stack grew by exactly one (%s -> %s)" % (step, before, after))
        info = on_gui(lambda: (lambda o: None if o is None else {
            "label": o.Label, "valid": bool(o.Shape.isValid()), "volume": float(o.Shape.Volume)})(
            doc_of(docname).getObject(objname)))
        check(info is not None and info["valid"] and info["volume"] > 0,
              "%s: the live document has %s with a valid solid" % (step, objname), info)
        visible, scene = on_gui(lambda: in_scene(docname, objname)) if info else (False, False)
        check(visible and scene, "%s: %s is visible and in the 3D view's scene graph (visible %s, in scene %s)"
              % (step, objname, visible, scene))
        check(info is not None and on_gui(lambda: in_tree(info["label"])),
              "%s: the model tree has the row %r" % (step, info and info["label"]))
        path = on_gui(lambda: capture(docname, "%02d-%s.png" % (len(captures) + 1, step.lower().replace(" ", "-"))))
        captures.append(path)
        check(bool(path), "%s: view capture saved (%s)" % (step, path))

    tmp = Path(tempfile.mkdtemp(prefix=NAME + "-doc-"))
    state = {"server": None, "doc": None}

    def worker():
        server = None
        try:
            server = state["server"] = Server(folder, module, foamcad_bin(), python)
            note("server: pid %d, %s" % (server.process.pid, server.command))
            made, err = server.tool("document_create", name="McpLive", pid=os.getpid())
            if not check(not err and isinstance(made, dict) and made.get("session_id"),
                         "document_create made a document in this window", made):
                return
            attached, err = server.tool("session_attach", session_id=made["session_id"])
            check(not err, "session_attach to the new document's live session", attached)
            docname = made.get("document") or on_gui(lambda: FoamApp.ActiveDocument.Name)
            state["doc"] = docname
            check(on_gui(lambda: doc_of(docname) is not None), "the document %r is open in this window" % docname)

            def ex(op, **params):
                status, _e = server.tool("session_status")
                reply, err = server.tool("session_execute", operation_id=op, params=params,
                                         expected_revision=(status or {}).get("revision", ""))
                ok = not err and isinstance(reply, dict) and str(reply.get("status", "")).upper() == "COMMITTED"
                return ok, reply

            # ---- 1. Box
            before = on_gui(lambda: undo_count(docname))
            ok, reply = ex("CAD.PRIMITIVE.CREATE", kind="box", name="McpBox", length="20 mm", width="20 mm",
                           height="10 mm")
            check(ok, "Box: CAD.PRIMITIVE.CREATE committed over session_execute", reply)
            box = created_name(reply, "McpBox")
            step_checks("Box", docname, box, before, reply)

            # ---- 2. Pull the top face up 5 mm
            face = on_gui(lambda: top_face(docname, box))
            before = on_gui(lambda: undo_count(docname))
            ok, reply = ex("DIRECT.PULL.PLANAR", base=box, faces=[face], distance="5 mm", name="McpPull")
            check(ok, "Pull: DIRECT.PULL.PLANAR (Face%d) committed over session_execute" % face, reply)
            pulled = created_name(reply, box)
            step_checks("Pull", docname, pulled, before, reply)
            height = on_gui(lambda: doc_of(docname).getObject(pulled).Shape.BoundBox.ZLength)
            check(abs(height - 15.0) < 1e-6, "Pull: the part is 15 mm tall in the window (%.6g)" % height)

            # ---- 3. Fillet the top edges
            edges = on_gui(lambda: top_edges(docname, pulled))
            before = on_gui(lambda: undo_count(docname))
            ok, reply = ex("CAD.FILLET", base=pulled, edges=edges, radius="2 mm", name="McpRound")
            check(ok, "Fillet: CAD.FILLET (edges %s) committed over session_execute" % edges, reply)
            rounded = created_name(reply, "McpRound")
            step_checks("Fillet", docname, rounded, before, reply)

            # ---- no kernel in the server process
            names = process_modules(server.process.pid)
            check(names is not None and any(n.startswith("python3") for n in names),
                  "the server process's modules can be read (%d)" % len(names or []))
            loaded = sorted(n for n in names or () if n in KERNEL_MODULES)
            check(names is not None and not loaded, "the MCP server process has no CAD kernel loaded %s" % loaded)
            gui_names = process_modules(os.getpid()) or []
            check(any(n in KERNEL_MODULES for n in gui_names), "the window process has the kernel (control)")

            # ---- Publish over the MCP
            faces = on_gui(lambda: len(doc_of(docname).getObject(rounded).Shape.Faces))
            ok, reply = ex("SEM.SURFACE.CREATE", name="part", role="wall",
                           members=["%s.Face%d" % (rounded, i) for i in range(1, faces + 1)])
            check(ok, "Publish prep: every face named over session_execute", reply)
            saved = str(tmp / "McpLive.foamcad")
            done, err = server.tool("document_save", path=saved)
            check(not err and os.path.isfile(saved), "document_save wrote %s" % saved, done)
            ok_s, reply = ex("PUB.FOAMMESH_SECTION", dry_run=True)
            payload = next((a.get("payload") for a in (reply or {}).get("artifacts") or []
                            if isinstance(a.get("payload"), dict) and "validation" in a["payload"]), {}) or {}
            validation = (payload or {}).get("validation") or {}
            note("section validation: status %s, findings %s" % (
                validation.get("status"), [f.get("code") for f in validation.get("findings") or []][:20]))
            check(not (reply or {}).get("errors") and payload, "PUB.FOAMMESH_SECTION (dry run) answered over the MCP",
                  (reply or {}).get("message"))

            from foammesh_stub import make_stub, read_record  # shared with foammesh_gui_check
            record = tmp / "foammesh-stub-record.json"
            stub = make_stub(tmp / "stubbin", python, record)
            calls = []

            def install():
                original = handover.LAUNCHER
                state["launcher"] = original
                name = "%s.%s" % (getattr(original, "__module__", ""), getattr(original, "__qualname__", ""))
                state["launcher_name"] = name

                def recorder(args, cwd):
                    calls.append((list(args), cwd))
                    return original(args, cwd)

                handover.LAUNCHER = recorder
                state["path"] = os.environ.get("PATH", "")
                os.environ["PATH"] = str(stub.parent) + os.pathsep + state["path"]  # test-hygiene-ok: restored below
                return name, handover.find_foammesh()

            def restore():
                handover.LAUNCHER = state.pop("launcher")
                os.environ["PATH"] = state.pop("path")  # test-hygiene-ok: puts back the PATH install() changed
                return True

            name, found = on_gui(install)
            try:
                check(name.endswith("foammesh_handover.start_detached") and not name.startswith("foamcad."),
                      "the registered launcher is the GUI's Qt start_detached (%s)" % name)
                check(found and os.path.normcase(found) == os.path.normcase(str(stub)),
                      "find_foammesh finds the stub FoamMesh.exe (%s)" % found)
                ok_h, reply = ex("PUB.FOAMMESH_HANDOVER", path=saved)
                result = next((a.get("payload") for a in (reply or {}).get("artifacts") or []
                               if a.get("kind") == "foammesh_handover"), {}) or {}
                note("handover reply status %s (read-only op)" % (reply or {}).get("status"))
                check(result.get("launched") is True,
                      "PUB.FOAMMESH_HANDOVER over the MCP says launched: true (%s)" % result.get("message"), reply)
                check(len(calls) == 1 and calls[0][0][1:] == ["--import", os.path.abspath(saved)],
                      "the Qt launcher was called once with FoamMesh.exe --import <saved file>", calls)
                ran = read_record(record, 30)
                argv = ran.get("argv") or []
                check(argv[-2:] == ["--import", os.path.abspath(saved)],
                      "the stub FoamMesh.exe ran with --import <saved .foamcad> (pid %s)" % ran.get("pid"), ran)
                check(ran.get("pid") not in (None, os.getpid(), server.process.pid),
                      "the stub ran as its own process, started from the window")
            finally:
                on_gui(restore)

            # ---- contrast: a command-line facade (no GUI launcher) gets launched: false
            def headless():
                from foamcad.capability import CapabilityRegistry
                from foamcad.facade import Actor, Command, Facade, Source
                from foamcad.revision import OperationJournal, RevisionGraph
                from foamcad.semantic import RegionTable
                from foamcad.publish.handlers import register_all  # the publish family only: no other side effects
                facade = Facade(graph=RevisionGraph(root_actor="agent"), journal=OperationJournal(),
                                regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(), document=None)
                register_all(facade)
                kept = handover.LAUNCHER
                handover.LAUNCHER = None
                try:
                    outcome = facade.execute(Command(command_id="PUB.FOAMMESH_HANDOVER", actor=Actor.AGENT,
                                                     source=Source.API, expected_revision=facade.head,
                                                     idempotency_key=str(uuid.uuid4()), params={"path": saved}))
                finally:
                    handover.LAUNCHER = kept
                payload = next((a.payload for a in outcome.artifacts if a.kind == "foammesh_handover"), {}) or {}
                return payload, kept is handover.LAUNCHER

            payload, restored = on_gui(headless)
            check(payload.get("launched") is False and "Import" in str(payload.get("message")),
                  "a command-line facade (LAUNCHER None) gets launched: false and File > Import (%s)"
                  % payload.get("message"), payload)
            check(restored and on_gui(lambda: handover.LAUNCHER is not None), "LAUNCHER is restored afterwards")
        except BaseException as exc:  # noqa: BLE001 - a crash is a failed check, never a pass
            check(False, "the scenario ran to its end", "%s: %s" % (type(exc).__name__, exc))
            traceback.print_exc()
        finally:
            if server is not None:
                if state["doc"]:
                    try:
                        server.tool("document_close", document=state["doc"])
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    server.tool("session_detach")
                except Exception:  # noqa: BLE001
                    pass
                code = server.close(folder)
                check(code == 0, "the MCP server closed cleanly on end of input (exit code %s)" % code)

    from Gui import agent_session

    FoamGui.activateWorkbench("FoamCADModel")
    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    end = time.monotonic() + 800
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
    if thread.is_alive():
        check(False, "the scenario finished within 800 s")
    modal_guard.stop()
    check(not modals, "no modal dialog opened (%s)" % modals)
    for path in captures:
        note("capture: %s" % path)
    lane.finish(folder)
    return 1 if lane.failed else 0


if __name__ in ("__main__", "mcp_live_window_gui_check"):
    sys.exit(main())
