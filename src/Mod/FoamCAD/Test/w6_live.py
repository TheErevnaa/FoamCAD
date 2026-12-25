# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-026 wave 6: live helpers shared by ``w6_screen_rules_gui_check.py`` and ``w6_grid_replay_gui_check.py``
(not a check itself).

Built on ``p24_live``: the GUI is driven through the MCP input tools of a private stdio server; ``on_gui`` only
builds fixtures, undoes back to a baseline and reads state the input tools do not report (geometry, the widget
under a view pixel, the text of a canvas label). ``run`` is ``p24_live.run`` with one addition: it can attach a
copy of a saved document (the grid fixture) instead of a new empty one.

Tool selection: ``FOAMCAD_W6_TOOLS`` = '' (all), 'i/n' (round-robin shard) or a comma list of ribbon actions or
labels, so the checks can be run in shards of one ``gui_evidence.py`` session each.
"""
import os
from pathlib import Path
import queue
import shutil
import sys
import tempfile
import threading
import time
import traceback

TEST = Path(__file__).resolve().parent
sys.path.insert(0, str(TEST))
import p24_live as L  # noqa: E402
import w6_rules as R  # noqa: E402

import FoamApp as App  # noqa: E402

on_gui = L.on_gui
TOOLS_ENV = "FOAMCAD_W6_TOOLS"


def tools_wanted(default=""):
    from Gui import ribbon_spec
    rows = list(ribbon_spec.iter_buttons())
    return R.select_shard(R.value_tools(rows), os.environ.get(TOOLS_ENV) or default), R.not_covered(rows)


def evidence_folder(name):
    root = os.environ.get("P24_CHECK_EVIDENCE")
    folder = Path(root) / name if root else Path(tempfile.mkdtemp(prefix=name + "-"))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def run(scenario, name, timeout=850, open_path=None):
    """p24_live.run, optionally attaching a temporary copy of *open_path* instead of a new document."""
    folder = evidence_folder(name)
    lane = L.Lane(name)
    from Gui.input_tools import pump

    def worker():
        client = None
        try:
            client = L.Client(folder)
            if open_path:
                copy = folder / Path(open_path).name
                shutil.copyfile(open_path, copy)
                made, err = client.tool("document_open", path=str(copy).replace("\\", "/"), pid=os.getpid())
                if not err and "document" not in made:
                    made = dict(made, document=made.get("document_name") or made.get("name") or Path(copy).stem)
            else:
                made, err = client.tool("document_create", name="W6", pid=os.getpid())
            if err:
                lane.check(False, "fixture document opened in this window", made)
                return
            client.tool("session_attach", session_id=made["session_id"])
            caps = client.tool("capabilities")[0].get("input_tools")
            if not lane.check(isinstance(caps, dict) and caps.get("enabled"), "input tools enabled", caps):
                return
            scenario(L.Live(client, made, folder), lane)
        except BaseException as exc:  # noqa: BLE001 - a crash in the scenario is a failed check, not a pass
            lane.check(False, "scenario ran to its end", "%s: %s" % (type(exc).__name__, exc))
            traceback.print_exc()
        finally:
            if client is not None:
                try:
                    client.tool("session_detach")
                except Exception:  # noqa: BLE001
                    pass
                client.close()
            lane.finish(folder)

    from Gui import agent_session
    os.environ[L.ENV] = "1"  # test-hygiene-ok: runs only in the FoamCAD window process; the window side reads it
    import FoamGui
    FoamGui.activateWorkbench("FoamCADModel")
    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    end = time.monotonic() + timeout
    while thread.is_alive() and time.monotonic() < end:
        try:
            fn, done = L.jobs.get_nowait()
            try:
                done.put((True, fn()))
            except BaseException as exc:  # noqa: BLE001
                done.put((False, exc))
        except queue.Empty:
            pass
        pump(20)
    if thread.is_alive():
        print("[FAIL] %s: the scenario did not finish within %d s" % (name, timeout), flush=True)
        print("SUMMARY %s: timed out" % name, flush=True)
    return lane


def session_document(live):
    """The App document the session is attached to (document_open replies name it differently)."""
    made = live.made
    for key in ("document", "document_name", "name"):
        name = made.get(key)
        if name:
            try:
                return App.getDocument(name)
            except Exception:  # noqa: BLE001
                pass
    st = live.ui()
    return App.getDocument((st.get("document") or {}).get("session"))


def commit(live, undo0, seconds=20.0):
    """Click Done and read the status texts as soon as the step lands (before Esc clears them): (state, texts
    seen at any read until then, in order)."""
    live.commit("Done", wait_ms=3000)
    end = time.monotonic() + seconds
    seen = []
    while True:
        st = live.ui()
        for t in R.status_texts(st):
            if t not in seen:
                seen.append(t)
        if ((st.get("document") or {}).get("undo") or 0) > undo0:
            break
        if time.monotonic() > end:
            # a background job (Shell) started and no outcome ('... applied' / 'Not applied') has been shown yet
            started = [i for i, t in enumerate(seen) if t.startswith("Working in the background")]
            busy = bool(started) and not any("applied" in t.lower() or "could not" in t.lower()
                                             for t in seen[started[-1] + 1:])
            if not busy or time.monotonic() > end + 120.0:  # a background job (Shell) still runs: wait for it
                break
        time.sleep(0.3)
    time.sleep(0.5)
    st = live.ui()
    for t in R.status_texts(st):
        if t not in seen:
            seen.append(t)
    return st, seen


# ------------------------------------------------------------------------------------------ GUI-thread reads

def undo_to(live, count):
    """Undo (on the GUI thread, fixture reset) until the document's undo count is *count*; returns it."""
    def back():
        doc = session_document(live)
        for _ in range(50):
            if doc.UndoCount <= count:
                break
            doc.undo()
        doc.recompute()
        return doc.UndoCount
    return on_gui(back)


def fit(live, name=None):
    def go():
        import FoamGui
        doc = session_document(live)
        view = FoamGui.getDocument(doc.Name).ActiveView
        view.viewIsometric()
        if name:
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, name)
            FoamGui.SendMsgToActiveView("ViewSelection")
            FoamGui.Selection.clearSelection()
        else:
            view.fitAll()
        return True
    return on_gui(go)


def select(live, *subs):
    def sel():
        import FoamGui
        doc = session_document(live)
        FoamGui.Selection.clearSelection()
        for s in subs:
            obj, _, sub = s.partition(".")
            FoamGui.Selection.addSelection(doc.Name, obj, sub)
        return [x.ObjectName + ":" + ",".join(x.SubElementNames) for x in FoamGui.Selection.getSelectionEx(doc.Name)]
    return on_gui(sel)


def element_points(live, sub):
    """(vertex points, centre) in world mm of 'Obj.Sub' (or a whole 'Obj': its bounding-box corners)."""
    def read():
        doc = session_document(live)
        name, _, el = sub.partition(".")
        shape = doc.getObject(name).Shape
        part = shape.getElement(el) if el else shape
        if el:
            pts = [tuple(v.Point) for v in part.Vertexes]
            # a closed circle edge or a curved face (the two corners of a cylinder's wall both lie on its seam): its
            # bounding-box corners
            if len(pts) < 2 or (part.ShapeType == "Face" and type(part.Surface).__name__ != "Plane"):
                b = part.BoundBox
                pts = [(x, y, z) for x in (b.XMin, b.XMax) for y in (b.YMin, b.YMax) for z in (b.ZMin, b.ZMax)]
        else:
            b = part.BoundBox
            pts = [(x, y, z) for x in (b.XMin, b.XMax) for y in (b.YMin, b.YMax) for z in (b.ZMin, b.ZMax)]
        try:
            c = tuple(part.CenterOfMass)
        except Exception:  # noqa: BLE001 - a wire or a compound has no centre of mass
            c = tuple(part.BoundBox.Center)
        return pts, c
    return on_gui(read)


def project(live, point):
    """The view pixel of world *point* (input_probe), or None."""
    out, err = live.c.tool("input_probe", point=[float(v) for v in point])
    if err:
        return None
    return ((out or {}).get("view") or {}).get("pixel")


def widget_text(name):
    """The shown text of the visible widget named *name* (a line edit, spin box or label inside it), or None."""
    def read():
        from PySide6 import QtWidgets
        for w in QtWidgets.QApplication.allWidgets():
            if w.objectName() != name or not w.isVisible():
                continue
            for cls in (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox, QtWidgets.QLabel):
                if isinstance(w, cls):
                    return w.text()
            for cls in (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox, QtWidgets.QLabel):
                for child in w.findChildren(cls):
                    if child.isVisible() and child.text():
                        return child.text()
        return None
    return on_gui(read)


#: Widgets that must never sit over the picked geometry or the handle (rule R2).
COVERERS = ("FoamCADOptions", "FoamCADMiniBar", "FoamCADFloatingPill")


def covering(live, pixels):
    """[(pixel, chain)] for each view pixel whose top widget is (inside) one of ``COVERERS`` or any dock or tool
    bar, i.e. not the 3D view; pixels outside the view are reported with chain ['outside the view']."""
    def read():
        from PySide6 import QtCore, QtWidgets
        from Gui import input_tools
        doc = session_document(live)
        _view, viewport = input_tools._view_widgets(doc, front=False)
        out = []
        for p in pixels:
            if p is None:
                continue
            if not (0 <= p[0] < viewport.width() and 0 <= p[1] < viewport.height()):
                out.append((p, ["outside the view"]))
                continue
            w = QtWidgets.QApplication.widgetAt(viewport.mapToGlobal(QtCore.QPoint(int(p[0]), int(p[1]))))
            chain, bad = [], False
            while w is not None:
                chain.append(w.objectName() or w.metaObject().className())
                if w.objectName() in COVERERS or isinstance(w, (QtWidgets.QDockWidget, QtWidgets.QToolBar)):
                    bad = True
                if w is viewport:
                    break
                w = w.parentWidget()
            if bad:
                out.append((p, chain[:6]))
        return out
    return on_gui(read)
