# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI check, fix lane R1 (open rows BUG-3951, BUG-4223, BUG-4179). Run under Distribution/gui_evidence.py;
the session record is the result.

- BUG-3951: Pull on the side faces of two cylinders (two bodies). Pre-selected, and armed first then the second face
  added: both routes open one Pull form, and Done with Distance 3 grows both radii by 3 in one undo step.
- BUG-4223: Move Body with "Move a copy" ticked on W3d-M7-ch3's Body (the audit's file): the copy commits, the
  source keeps its place and volume.
- BUG-4179: Circular Pattern (defaults) of CP11's K08_shell_tilt: the result's QUERY.DOCUMENT_INVENTORY row reads
  is_valid_shape true or false, never null.

The two audit files are read from Plan/artifacts (N:\\FoamCAD or ERE-3's C:\\N mirror, or R1_PLAN_ROOT); a missing file is
reported as SKIP with its path, never as a pass.
"""
import math
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

PASS = FAIL = SKIP = 0
AUDIT8 = Path("Plan") / "artifacts" / "plan-027-20261124" / "AUDIT-8" / "results"
W3D = AUDIT8 / "W3d" / "work" / "W3d-M7-ch3.foamcad"
CP11 = AUDIT8 / "CP11" / "work" / "CP11-bodies-p27.foamcad"


def check(condition, label, detail=""):
    global PASS, FAIL
    PASS += int(bool(condition))
    FAIL += int(not condition)
    print("[%s] %s %s" % ("PASS" if condition else "FAIL", label, detail), flush=True)


def skip(label, detail):
    global SKIP
    SKIP += 1
    print("[SKIP] %s %s" % (label, detail), flush=True)


def plan_file(relative):
    roots = [os.environ.get("R1_PLAN_ROOT", ""), r"N:\FoamCAD", r"C:\N\FoamCAD"]
    for root in filter(None, roots):
        path = Path(root) / relative
        if path.exists():
            return path
    return None


def main():
    import FoamApp
    import FoamGui as Gui
    from PySide6 import QtCore, QtWidgets
    from job_wait import resolve, wait_idle

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke, session
    from Gui.history_observer import install as install_history
    from foamcad.facade import Quantity

    app = QtWidgets.QApplication.instance()
    window = Gui.getMainWindow()
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def settle(ms=300):
        end = time.time() + ms / 1000.0
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    modals = []
    guard_on = [True]

    def guard():
        """500 ms modal guard: any modal is logged and dismissed, so a dialog never hangs the session."""
        if not guard_on[0]:
            return
        modal = QtWidgets.QApplication.activeModalWidget()
        if modal is not None and modal.isVisible():
            label = modal.findChild(QtWidgets.QLabel)
            modals.append((type(modal).__name__, modal.windowTitle(), label.text()[:200] if label else ""))
            print("  modal dismissed: %s" % (modals[-1],), flush=True)
            modal.reject() if hasattr(modal, "reject") else modal.close()
        QtCore.QTimer.singleShot(500, guard)

    QtCore.QTimer.singleShot(500, guard)

    def options():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock if dock is not None and dock.isVisible() and hasattr(dock, "_foamcad_fields") else None

    def wait_options(tool_id, seconds=10.0, want=None):
        end = time.time() + seconds
        while time.time() < end:
            dock = options()
            if dock is not None and dock._foamcad_tool_id == tool_id and (want is None or want(dock)):
                return dock
            settle(50)
        return options()

    def close_tool():
        dock = options()
        if dock is not None:
            dock._foamcad_close()
        Gui.Selection.clearSelection()
        settle()

    def open_doc(path, name):
        folder = Path(tempfile.mkdtemp(prefix="r1-%s-" % name))
        copy = folder / path.name
        shutil.copy2(path, copy)
        doc = FoamApp.openDocument(str(copy))
        FoamApp.setActiveDocument(doc.Name)
        Gui.setActiveDocument(doc.Name)
        session(doc)
        settle(1500)
        return doc

    # ---- BUG-3951: Pull on faces of two bodies, both routes ----
    doc = FoamApp.newDocument("R1Pull3951")
    try:
        FoamApp.setActiveDocument(doc.Name)
        Gui.setActiveDocument(doc.Name)
        session(doc)
        install_history().reconcile(doc, "r1 pull 3951")
        made = []
        for radius, height, x in ((15.0, 40.0, 0.0), (10.0, 30.0, 60.0)):
            result = resolve(invoke("CAD.PRIMITIVE.CREATE", kind="cylinder", radius=mm(radius), height=mm(height),
                                    position=(mm(x), mm(0), mm(0))))
            made.append((doc.getObject(result.created[0].identifier), radius, height))
        wait_idle()
        Gui.activeDocument().activeView().fitAll()
        settle(500)

        def side(obj):
            return next(i for i, f in enumerate(obj.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder")

        def visible_results():
            """The current solid of each of the two bodies (a Pull may replace a body by its result)."""
            return [o for o in doc.Objects if getattr(o, "Visibility", False) and hasattr(o, "Shape")
                    and o.Shape.Solids and o.TypeId != "App::Part"]

        def expected():
            return sorted(round(math.pi * h * (r + 3.0) ** 2, 1) for _o, r, h in made)

        def volumes():
            return sorted(round(o.Shape.Volume, 1) for o in visible_results())

        def apply_three(dock, route):
            check(dock is not None and dock._foamcad_tool_id == "Pull" and set(dock._foamcad_fields) == {"distance"},
                  "BUG-3951 %s: one Pull form for faces on two bodies" % route,
                  "%s" % (sorted(dock._foamcad_fields) if dock is not None else "no form"))
            if dock is None or "distance" not in dock._foamcad_fields:
                return
            undo0 = doc.UndoCount
            dock._foamcad_fields["distance"][0].setValue(3.0)
            settle()
            result = resolve(dock._foamcad_apply())
            wait_idle()
            settle(800)
            check(getattr(result, "succeeded", False), "BUG-3951 %s: Done commits" % route,
                  getattr(result, "message", repr(result))[:200])
            check(volumes() == expected(), "BUG-3951 %s: both radii grew by 3" % route,
                  "volumes %s, want %s" % (volumes(), expected()))
            check(doc.UndoCount == undo0 + 1, "BUG-3951 %s: one undo step" % route,
                  "undo %d -> %d" % (undo0, doc.UndoCount))
            close_tool()
            Gui.runCommand("Std_Undo")
            wait_idle()
            settle(800)
            first = sorted(round(math.pi * h * r ** 2, 1) for _o, r, h in made)
            check(volumes() == first, "BUG-3951 %s: one undo restores both bodies" % route,
                  "volumes %s, want %s" % (volumes(), first))

        (a, _ra, _ha), (b, _rb, _hb) = made
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, a.Name, "Face%d" % side(a))
        Gui.Selection.addSelection(doc.Name, b.Name, "Face%d" % side(b))
        settle()
        Gui.runCommand("FoamCAD_Pull")
        apply_three(wait_options("Pull"), "pre-selected")

        Gui.Selection.clearSelection()
        settle()
        Gui.runCommand("FoamCAD_Pull")  # nothing selected: Pull arms
        settle(500)
        Gui.Selection.addSelection(doc.Name, a.Name, "Face%d" % side(a))
        first = wait_options("Pull")
        check(first is not None, "BUG-3951 armed: the first face opens Pull")
        Gui.Selection.addSelection(doc.Name, b.Name, "Face%d" % side(b))  # the Ctrl+click on the second body
        settle(800)
        apply_three(wait_options("Pull", want=lambda d: set(d._foamcad_fields) == {"distance"}),
                    "armed then Ctrl-picked")
    finally:
        close_tool()
        FoamApp.closeDocument(doc.Name)
        settle()

    # ---- BUG-4223: Move a copy of W3d-M7-ch3's Body ----
    path = plan_file(W3D)
    if path is None:
        skip("BUG-4223", "fixture not found: %s" % W3D)
    else:
        doc = open_doc(path, "w3d")
        try:
            body = doc.getObject("Body")
            volume, place = body.Shape.Volume, body.Placement.Base.x
            names = {o.Name for o in doc.Objects}
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(doc.Name, body.Name)
            Gui.runCommand("FoamCAD_DirectMoveBody")
            dock = wait_options("Move")
            check(dock is not None and "copy" in dock._foamcad_fields, "BUG-4223: Move Body opens with Move a copy")
            if dock is not None and "copy" in dock._foamcad_fields:
                dock._foamcad_fields["copy"][0].setChecked(True)
                dock._foamcad_fields["position_x"][0].setValue(place + 50.0)
                settle()
                result = resolve(dock._foamcad_apply())
                wait_idle()
                settle(1000)
                check(getattr(result, "succeeded", False), "BUG-4223: Move a copy commits",
                      getattr(result, "message", repr(result))[:300])
                print("  warnings: %s" % (getattr(result, "warnings", None),), flush=True)
                copies = [o for o in doc.Objects if o.Name not in names and hasattr(o, "Shape") and o.Shape.Solids]
                check(any(abs(o.Shape.Volume - volume) < 1e-3 * volume for o in copies),
                      "BUG-4223: the copy has the source's volume",
                      "%s, source %.3f" % ([(o.Name, round(o.Shape.Volume, 3)) for o in copies], volume))
                check(abs(body.Placement.Base.x - place) < 1e-6 and abs(body.Shape.Volume - volume) < 1e-6,
                      "BUG-4223: the source keeps its place and volume",
                      "x %.4f -> %.4f, V %.3f -> %.3f" % (place, body.Placement.Base.x, volume, body.Shape.Volume))
                check(not [o.Name for o in doc.Objects if "Invalid" in o.State], "BUG-4223: no object is invalid",
                      str([o.Name for o in doc.Objects if "Invalid" in o.State]))
        finally:
            close_tool()
            FoamApp.closeDocument(doc.Name)
            settle()

    # ---- BUG-4179: Circular Pattern of K08_shell_tilt reports its validity ----
    path = plan_file(CP11)
    if path is None:
        skip("BUG-4179", "fixture not found: %s" % CP11)
    else:
        doc = open_doc(path, "cp11")
        try:
            base = doc.getObjectsByLabel("K08_shell_tilt")[0]
            names = {o.Name for o in doc.Objects}
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(doc.Name, base.Name)
            Gui.runCommand("FoamCAD_PatternCircular")
            dock = wait_options("Pattern", seconds=10.0) or options()
            check(dock is not None, "BUG-4179: Circular Pattern opens its form",
                  dock._foamcad_tool_id if dock is not None else "no form")
            if dock is not None:
                result = resolve(dock._foamcad_apply())
                wait_idle()
                settle(1000)
                check(getattr(result, "succeeded", False), "BUG-4179: the pattern commits",
                      getattr(result, "message", repr(result))[:200])
                close_tool()
                made = [o for o in doc.Objects if o.Name not in names and hasattr(o, "Shape") and o.Shape.Solids
                        and not o.isDerivedFrom("App::DocumentObjectGroup")]
                from foamcad.agent.session import SessionService
                from Gui.agent_session import _QtOwnerDispatcher

                service = SessionService(session(doc), owner_mode="live_gui")
                service.set_owner_dispatcher(_QtOwnerDispatcher().call)
                out = {}

                def ask():
                    try:
                        out["answer"] = service.query({"query_id": "QUERY.DOCUMENT_INVENTORY"})
                    except Exception as exc:  # noqa: BLE001
                        out["error"] = exc

                worker = threading.Thread(target=ask, daemon=True)
                worker.start()
                end = time.time() + 600
                while worker.is_alive() and time.time() < end:
                    settle(20)
                payload = (out.get("answer") or {}).get("payload") or {}
                rows = {r["name"]: r for r in payload.get("objects") or []}
                for obj in made:
                    row = rows.get(obj.Name, {})
                    check(row.get("is_valid_shape") in (True, False),
                          "BUG-4179: %s (%s faces) reports is_valid_shape true or false" % (obj.Name,
                                                                                        row.get("face_count")),
                          "is_valid_shape=%r, on_request=%r, error=%r" % (
                              row.get("is_valid_shape"), payload.get("on_request"), out.get("error")))
                check(bool(made), "BUG-4179: the pattern made a solid", str([o.Name for o in made]))
        finally:
            close_tool()
            FoamApp.closeDocument(doc.Name)
            settle()

    guard_on[0] = False
    print("modals dismissed: %s" % (modals,), flush=True)
    print("RESULT %d passed, %d failed, %d skipped" % (PASS, FAIL, SKIP), flush=True)


main()
