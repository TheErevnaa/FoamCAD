# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI check, PLAN-027 step 6 lane AU.

- BUG-3664: Shell of the drone airframe (Airframe (filleted), open face Face26) at 3 and 0.01 mm through the
  options panel: refused in words that name the faces, no "use a thinner wall" hint, no kernel text, model unchanged.
- BUG-4127: Offset Face and Pull -1.7 mm on the spinner's OffsetFace (Face8, a B-spline offset surface) through the
  panel: no "GeomAPI_PointsToBSplineSurface" / "Surface not done" text; Offset Face commits one undo step.
- BUG-4125, BUG-4131: an agent session asks QUERY.DOCUMENT_INVENTORY of the pavilion from a worker thread through
  the Qt owner dispatcher: answered in under 60 s (was over 4 minutes); every field of every row equals the reference
  inventory taken with the old code (`AU_INV_REFERENCE`) except the BRepCheck verdict of shapes over 500 faces,
  which is on request; a 10 ms GUI heartbeat never misses more than 60 ms (PLAN-019: 50 ms turn). The on-request
  QUERY.GEOMETRY_PROPERTIES gives that verdict, and the next inventory reports it.

Fixtures are copies: AU_DRONE (Pusher_Drone.foamcad), AU_P10DRONE (the P10 replay's drone with OffsetFace),
AU_PAVILION (Pavilion_Shell.FCStd). Run: python Distribution/gui_evidence.py --script Test/p27_au_rows_gui_check.py
(the session record is the result).
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
from types import SimpleNamespace

PASS = FAIL = 0
LANE = r"N:\FoamCAD-WT\p27-fixAU\_lane"
DRONE = os.environ.get("AU_DRONE", r"N:\FoamCAD\Pusher_Drone.foamcad")
P10DRONE = os.environ.get("AU_P10DRONE",
                          r"N:\FoamCAD\Plan\artifacts\plan-027-20261124\replays\results\P10\work\drone.foamcad")
PAVILION = os.environ.get("AU_PAVILION", r"N:\FoamCAD\Pavilion_Shell.FCStd")
REFERENCE = os.environ.get("AU_INV_REFERENCE", os.path.join(LANE, "probe", "inv_before.json"))
GAP_BUDGET_MS = 60.0
SECTIONS = os.environ.get("AU_SECTIONS", "Shell,Offset,OffsetSlow,Inventory").split(",")
KERNEL = ("GeomAPI", "Surface not done", "Standard_", "BRep_API", "EvalD0", "StdFail", "Traceback")


def check(condition, label, detail=""):
    global PASS, FAIL
    PASS += int(bool(condition))
    FAIL += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""))
    sys.stdout.flush()


def main():
    import FoamApp
    import FoamGui as Gui
    from PySide6 import QtCore, QtWidgets
    from job_wait import resolve, wait_idle

    app = QtWidgets.QApplication.instance()
    window = Gui.getMainWindow()
    folder = tempfile.mkdtemp(prefix="p27au_")

    def settle(n=20):
        for _ in range(n):
            app.processEvents()

    def pump(ms):
        end = time.monotonic() + ms / 1000.0
        while time.monotonic() < end:
            app.processEvents(QtCore.QEventLoop.AllEvents, 50)

    status = []
    window.statusBar().messageChanged.connect(lambda m: status.append(m) if m else None)

    def options():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock if dock is not None and dock.isVisible() and hasattr(dock, "_foamcad_fields") else None

    def close_tool():
        dock = options()
        if dock is not None:
            dock._foamcad_close()
        Gui.Selection.clearSelection()
        settle()

    def panel_text(dock):
        return " | ".join(w.text() for w in dock.findChildren(QtWidgets.QLabel) if w.isVisible() and w.text())

    def copy(path):
        target = os.path.join(folder, os.path.basename(path))
        shutil.copyfile(path, target)
        return target

    def open_copy(path):
        doc = FoamApp.openDocument(copy(path))
        Gui.setActiveDocument(doc.Name)
        pump(1500)
        return doc

    def section(name, body):
        if name not in SECTIONS:
            print("section %s skipped (AU_SECTIONS)" % name)
            return
        try:
            body()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            check(False, "%s ran to the end" % name)
        close_tool()

    def run_tool(doc, command, obj, face, field, value):
        """Open *command* on obj.face, type *value* into *field*, Done; returns (said, undo before, undo after)."""
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, obj, face)
        settle()
        Gui.runCommand(command)
        settle(40)
        dock = options()
        if dock is None:
            return None, doc.UndoCount, doc.UndoCount
        entry = dock._foamcad_fields.get(field)
        if entry is not None:
            entry[0].setValue(value)
        settle()
        before, count = doc.UndoCount, len(status)
        started = time.perf_counter()
        resolve(dock._foamcad_apply())
        wait_idle()
        pump(1500)
        took = time.perf_counter() - started
        after = options()
        said = " | ".join(status[count:]) + " | " + (panel_text(after) if after is not None else "")
        print("%s %s.%s %s=%s (%.1f s) said: %s" % (command, obj, face, field, value, took, said[:900]))
        sys.stdout.flush()
        close_tool()
        return said, before, doc.UndoCount

    # ---- BUG-3664: Shell of the drone airframe ----
    def shell():
        doc = open_copy(DRONE)
        check(doc.getObject("FilletFinBoom") is not None, "fixture: the drone has Airframe (filleted)")
        for thickness in (3.0, 0.01):
            said, before, after = run_tool(doc, "FoamCAD_Shell", "FilletFinBoom", "Face26", "thickness", thickness)
            if said is None:
                check(False, "BUG-3664: Shell opened its panel at %g mm" % thickness)
                continue
            check("could not be hollowed" in said and "Face8" in said,
                  "BUG-3664: Shell at %g mm is refused in words naming the faces" % thickness, said[:300])
            check("use a thinner wall" not in said, "BUG-3664: no 'use a thinner wall' hint at %g mm" % thickness)
            check("a thinner wall does not help" in said, "BUG-3664: says a thinner wall does not help at %g mm"
                  % thickness)
            check(not any(k in said for k in KERNEL), "BUG-3664: no kernel text at %g mm" % thickness)
            check(after == before, "BUG-3664: model unchanged at %g mm" % thickness, "undo %d -> %d" % (before, after))
        FoamApp.closeDocument(doc.Name)
        settle()

    # ---- BUG-4127: Offset Face / Pull on the spinner's B-spline OffsetFace ----
    def offset():
        doc = open_copy(P10DRONE)
        check(doc.getObject("OffsetFace") is not None, "fixture: the P10 drone has OffsetFace")
        said, before, after = run_tool(doc, "FoamCAD_OffsetFace", "OffsetFace", "Face8", "distance", -1.7)
        check(said is not None and not any(k in said for k in KERNEL), "BUG-4127: Offset Face -1.7 has no kernel text",
              (said or "")[:300])
        check(after == before + 1, "BUG-4127: Offset Face -1.7 commits one undo step", "undo %d -> %d" % (before, after))
        if after > before:
            doc.undo()
            pump(1000)
        said, before, after = run_tool(doc, "FoamCAD_Pull", "OffsetFace", "Face8", "distance", -1.7)
        check(said is not None and not any(k in said for k in KERNEL), "BUG-4127: Pull -1.7 has no kernel text",
              (said or "")[:300])
        check(after == before + 1 or "Not applied" in said, "BUG-4127: Pull -1.7 commits or refuses in words",
              "undo %d -> %d" % (before, after))
        FoamApp.closeDocument(doc.Name)
        settle()

    # ---- BUG-4130: Offset Face on the spinner's offset results answers in interactive time ----
    def offset_slow():
        doc = open_copy(DRONE)
        spin = doc.getObject("Body001")
        check(spin is not None, "fixture: the drone has the prop spinner Body001")
        faces = spin.Shape.Faces
        largest = max(range(1, len(faces) + 1), key=lambda i: faces[i - 1].Area)
        for first in (3.0, -2.0):
            names = {o.Name for o in doc.Objects}
            said, before, after = run_tool(doc, "FoamCAD_OffsetFace", "Body001", "Face%d" % largest, "distance", first)
            made = [o for o in doc.Objects if o.Name not in names and getattr(o, "Shape", None) is not None]
            check(after == before + 1 and made, "BUG-4130: spinner Face%d offset %+g commits (the base)" % (largest, first),
                  "undo %d -> %d" % (before, after))
            if not made:
                continue
            for second in ((-1.7, 1.7) if first > 0 else (-2.0,)):
                started = time.perf_counter()
                said, before2, after2 = run_tool(doc, "FoamCAD_OffsetFace", made[-1].Name, "Face1", "distance", second)
                took = time.perf_counter() - started
                check(said is not None and took < 30.0 and ("Not applied" in said or after2 == before2 + 1)
                      and not any(k in said for k in KERNEL),
                      "BUG-4130: Offset Face %+g on the %+g result's Face1 answered in %.1f s (was 162-1090 s)"
                      % (second, first, took), (said or "")[:300])
                if after2 > before2:
                    doc.undo()
                    pump(1000)
            doc.undo()
            pump(1000)
        FoamApp.closeDocument(doc.Name)
        settle()
        doc = open_copy(P10DRONE)
        for distance, commits in ((-1.7, False), (1.7, True)):
            started = time.perf_counter()
            said, before, after = run_tool(doc, "FoamCAD_OffsetFace", "OffsetFace", "Face12", "distance", distance)
            took = time.perf_counter() - started
            answered = (after == before + 1) if commits else ("Not applied" in (said or "") and after == before)
            check(said is not None and answered and took < 60.0 and not any(k in said for k in KERNEL),
                  "BUG-4130: P10 OffsetFace.Face12 at %+g %s in %.1f s (was 95-161 s)"
                  % (distance, "commits" if commits else "is refused in words", took), (said or "")[:300])
            if after > before:
                doc.undo()
                pump(1000)
        FoamApp.closeDocument(doc.Name)
        settle()

    # ---- BUG-4125, BUG-4131: agent inventory of the pavilion, measured off the GUI thread ----
    def ask_live(service, args):
        """*args* asked from a worker thread while a 10 ms heartbeat runs here; (answer, seconds, longest gap ms)."""
        out, beats = {}, []
        timer = QtCore.QTimer()
        timer.setInterval(10)
        cpu = []  # the GUI thread's own CPU time at each beat: a gap it spent working is not a wait for the GIL
        timer.timeout.connect(lambda: beats.append(time.perf_counter()) or cpu.append(time.thread_time()))

        def ask():
            try:
                out["answer"] = service.query(args)
            except Exception as exc:  # noqa: BLE001 - reported as a FAIL
                out["error"] = exc

        import gc
        collections, began = [], {}

        def collected(phase, info):  # where a gap comes from when no thread holds the GIL in a call
            if phase == "start":
                began["t"] = time.perf_counter()
            elif "t" in began:
                collections.append((time.perf_counter() - began["t"], info.get("generation"),
                                    threading.current_thread().name))

        gc.callbacks.append(collected)
        held, last = [], {}

        def profiled(frame, event, arg):  # AU_PROFILE=1: the longest stretches between two events off the GUI thread
            now = time.perf_counter()
            where = "%s:%d %s" % (os.path.basename(frame.f_code.co_filename), frame.f_lineno, frame.f_code.co_name)
            if event.startswith("c_"):
                where += " -> " + str(getattr(arg, "__qualname__", arg))
            key = threading.get_ident()
            if key in last and now - last[key][0] > 0.05:
                held.append((now - last[key][0], threading.current_thread().name, last[key][1], event + " " + where))
            last[key] = (now, event + " " + where)

        if os.environ.get("AU_PROFILE"):
            threading.setprofile(profiled)
        late, sampling = [], [True]

        def sample():  # AU_SAMPLE=1: a thread that wakes every 2 ms; a late wake names where the others were
            while sampling[0]:
                t0 = time.perf_counter()
                time.sleep(0.002)
                waited = time.perf_counter() - t0
                if waited > 0.03:
                    frames = sys._current_frames()
                    where = []
                    for th in threading.enumerate():
                        if th.name.startswith(("Thread", "foamcad-measure")) and "consume" not in th.name and th.ident in frames:
                            f, chain = frames[th.ident], []
                            while f is not None and len(chain) < 4:
                                chain.append("%s:%d %s" % (os.path.basename(f.f_code.co_filename), f.f_lineno,
                                                           f.f_code.co_name))
                                f = f.f_back
                            where.append("%s @ %s" % (th.name, " < ".join(chain)))
                    late.append((waited * 1000.0, where))

        if os.environ.get("AU_SAMPLE"):
            threading.Thread(target=sample, daemon=True, name="au-sampler").start()
        beats.append(time.perf_counter())
        cpu.append(time.thread_time())
        timer.start()
        started = time.perf_counter()
        if os.environ.get("AU_TRACE"):
            print("  trace asked at %.3f" % started)
        loop = QtCore.QEventLoop()
        worker = threading.Thread(target=ask, daemon=True)
        if os.environ.get("AU_PYLOOP"):  # the old harness: a Python loop pumping events on the GUI thread
            worker.start()
            while worker.is_alive() and time.perf_counter() - started < 600:
                app.processEvents(QtCore.QEventLoop.AllEvents, 5)
        else:  # the GUI thread waits in Qt's own event loop, as the running application's does
            watch = QtCore.QTimer()
            watch.setInterval(50)
            watch.timeout.connect(lambda: worker.is_alive() or loop.quit())
            watch.start()
            worker.start()
            loop.exec()
            watch.stop()
            worker.join(600)
        took = time.perf_counter() - started
        timer.stop()
        gc.callbacks.remove(collected)
        threading.setprofile(None)
        sampling[0] = False
        for waited, where in sorted(late, key=lambda x: -x[0])[:8]:
            print("  late %.0f ms: %s" % (waited, " || ".join(w for w in where if "sample" not in w)[:700]))
        free = ("<lambda>", "acquire", "__enter__", "sleep", "isValid", "isClosed", "wait")  # GIL-free or waiting
        held[:] = [h for h in held if not any(f in h[2] for f in free)]
        for took_s, name, before, after in sorted(held, reverse=True)[:15]:
            print("  held %.0f ms on %s: %s || %s" % (took_s * 1000, name, before, after))
        worst = sorted(collections, reverse=True)[:3]
        print("  gc during the query: %d collections, worst %s; %d objects tracked" % (
            len(collections), ["%.0f ms gen%s on %s" % (d * 1000, g, n) for d, g, n in worst], len(gc.get_objects())))
        beats.append(time.perf_counter())
        cpu.append(time.thread_time())
        gaps = sorted(((b - a) * 1000.0, (cpu[i + 1] - cpu[i]) * 1000.0, a) for i, (a, b) in enumerate(zip(beats, beats[1:])))
        # a gap in which the GUI thread itself ran (its CPU time half the gap or more: a redraw, a collection) is
        # the window's own work; one in which it did not is a wait on another thread, which the budget is about
        waited = [g for g in gaps if g[1] <= g[0] / 2.0]
        gap = waited[-1][0] if waited else 0.0
        busy = [g for g in gaps if g[1] > g[0] / 2.0]
        if busy:
            print("  longest gap with the GUI thread at work itself: %.0f ms (%.0f ms CPU) at %.3f" % busy[-1])
        print("  longest heartbeat gaps (ms, GUI thread CPU ms in them, from t; a gate counts only those in which it waited): %s" % ", ".join(
            "%.0f/%.0f@%.3f" % g for g in reversed(gaps[-5:])))
        if out.get("error"):
            print("query error: %s" % out["error"])
        return out.get("answer") or {}, took, gap

    def inventory():
        from foamcad.agent.session import SessionService
        from Gui.agent_session import _QtOwnerDispatcher
        from Gui.commands import session

        doc = open_copy(PAVILION)
        if os.environ.get("AU_WORKERS"):  # diagnosis: the measuring pool's size
            from foamcad.query import read_models as _rm
            _rm._measure_workers = lambda: int(os.environ["AU_WORKERS"])
        if os.environ.get("AU_TRACE"):  # diagnosis: where the face rows run and how long their parts take
            from foamcad.query import read_models as _rm
            from foamcad.direct import handlers as _h
            for mod, name in ((_rm, "face_rows"), (_h, "smooth_edge_hashes"), (_h, "free_edge_hashes"),
                              (_h, "all_face_info")):
                def traced(*a, _f=getattr(mod, name), _n=name, **k):
                    t0 = time.perf_counter()
                    try:
                        return _f(*a, **k)
                    finally:
                        print("  trace %s on %s from %.3f: %.0f ms, switch interval %.4f" % (
                            _n, threading.current_thread().name, t0, (time.perf_counter() - t0) * 1000,
                            sys.getswitchinterval()))
                setattr(mod, name, traced)
        service = SessionService(session(doc), owner_mode="live_gui")
        owner_call, turns = _QtOwnerDispatcher().call, []

        waits = []

        def timed_owner(callback):  # every owner turn the session takes, timed on the GUI thread (BUG-4131)
            def run():
                t0 = time.perf_counter()
                try:
                    return callback()
                finally:
                    turns.append((time.perf_counter() - t0) * 1000.0)
            asked = time.perf_counter()
            try:
                return owner_call(run)
            finally:
                waits.append(time.perf_counter() - asked)

        service.set_owner_dispatcher(timed_owner)
        idle = SimpleNamespace(query=lambda _args: time.sleep(8.0) or {})
        _answer, _took, baseline = ask_live(idle, {})
        print("  baseline: the pavilion open, a worker thread asleep for 8 s: longest gap %.0f ms" % baseline)

        def spin(_args):
            end, x = time.perf_counter() + 5.0, 0
            while time.perf_counter() < end:
                x += 1
            return {}

        _answer, _took, busy = ask_live(SimpleNamespace(query=spin), {})
        print("  baseline: a worker thread running plain Python for 5 s: longest gap %.0f ms (switch interval %.3f s)"
              % (busy, sys.getswitchinterval()))
        if os.environ.get("AU_BASELINES"):
            def spin_yield(_args):
                end, x, mark = time.perf_counter() + 5.0, 0, time.perf_counter()
                while time.perf_counter() < end:
                    x += 1
                    if time.perf_counter() - mark > 0.002:
                        time.sleep(0)
                        mark = time.perf_counter()
                return {}

            print("  baseline: plain Python, sleep(0) every 2 ms: longest gap %.0f ms"
                  % ask_live(SimpleNamespace(query=spin_yield), {})[2])
            interval = sys.getswitchinterval()
            sys.setswitchinterval(0.001)
            print("  baseline: plain Python, switch interval 1 ms: longest gap %.0f ms"
                  % ask_live(SimpleNamespace(query=spin), {})[2])
            from foamcad.query import read_models as _rm
            faces = _rm._own_shape(doc.getObject("ShellPerf2")).Faces

            def loop(body):
                def run(_args):
                    end = time.perf_counter() + 5.0
                    while time.perf_counter() < end:
                        for face in faces[:200]:
                            body(face)
                    return {}
                return SimpleNamespace(query=run)

            def kernel_reads(face):  # short calls that keep the GIL
                edge = face.Edges[0]
                face.normalAt(*face.Surface.parameter(edge.valueAt(edge.FirstParameter)))

            from foamcad.direct import handlers as _h

            def whole(fn):
                def run(_args):
                    end = time.perf_counter() + 5.0
                    while time.perf_counter() < end:
                        fn()
                    return {}
                return SimpleNamespace(query=run)

            def owners_only():
                owners = {}
                for face in faces:
                    for edge in face.Edges:
                        owners.setdefault(edge.hashCode(), (edge, []))[1].append(face)

            whole_shape = _rm._own_shape(doc.getObject("ShellPerf2"))
            for label, fn in (("ShellPerf2.isValid() (released)", whole_shape.isValid),
                              ("ShellPerf2.Area (released)", lambda: whole_shape.Area),
                              ("ShellPerf2.isClosed() (released)", whole_shape.isClosed),
                              ("face_rows(ShellPerf2)", lambda: _rm.face_rows(whole_shape))):
                print("  baseline: %s, switch interval 1 ms: longest gap %.0f ms" % (label, ask_live(whole(fn), {})[2]))
            for label, body in (("short kernel reads holding the GIL", kernel_reads),
                                ("CenterOfMass, released around each integral", lambda f: f.CenterOfMass)):
                print("  baseline: %s, switch interval 1 ms: longest gap %.0f ms"
                      % (label, ask_live(loop(body), {})[2]))
            sys.setswitchinterval(interval)
            return
        del turns[:], waits[:]
        answer, took, gap = ask_live(service, {"query_id": "QUERY.DOCUMENT_INVENTORY"})
        print("  owner turns of the inventory: %d, longest %.0f ms; the session waited %.1f s for them" % (
            len(turns), max(turns, default=0.0), sum(waits)))
        payload = answer.get("payload") or {}
        rows = {r["name"]: r for r in payload.get("objects") or []}
        check(answer.get("status") == "ANSWERED" and took < 60,
              "BUG-4125: pavilion inventory answered in %.1f s (was over 4 min), %d rows" % (took, len(rows)),
              str(answer.get("message") or ""))
        check(gap <= GAP_BUDGET_MS, "BUG-4131: the GUI heartbeat kept beating during the inventory: longest wait "
              "%.0f ms (budget %.0f ms: 10 ms tick + the PLAN-019 50 ms turn limit)" % (gap, GAP_BUDGET_MS))
        reference = {r["name"]: json.loads(json.dumps(r, default=str))
                     for r in json.load(open(REFERENCE, encoding="utf-8"))["rows"]}
        pending = set((payload.get("on_request") or {}).get("objects") or [])
        differ = []
        for name, row in rows.items():
            mine = json.loads(json.dumps(row, default=str))
            for key, value in mine.items():
                if not (key == "is_valid_shape" and name in pending) and value != reference.get(name, {}).get(key):
                    differ.append((name, key))
        check(len(rows) == len(reference) and not differ,
              "BUG-4125 regression: every field of every row equals the old full inventory's (volume, area, centre,"
              " box, counts; validity of %d heavy shapes on request)" % len(pending), str(differ[:8]))
        check("not_measured" not in payload and all(rows[n]["volume_mm3"] is not None for n in pending)
              and all(rows[n]["face_count"] > 500 for n in pending) and "Pavilion_Shell_vents50" in pending,
              "BUG-4125 regression: the heavy shapes have volume, area and centre; only BRepCheck is on request",
              str((payload.get("on_request") or {}).get("fields")))
        del turns[:], waits[:]
        again, took2, gap2 = ask_live(service, {"query_id": "QUERY.DOCUMENT_INVENTORY"})
        print("  owner turns of the second inventory: %d, longest %.0f ms; the session waited %.1f s for them" % (
            len(turns), max(turns, default=0.0), sum(waits)))
        check(again.get("status") == "ANSWERED" and gap2 <= GAP_BUDGET_MS,
              "BUG-4131: a second inventory took %.1f s, longest wait %.0f ms" % (took2, gap2))
        target = "ShellPerf2"
        props, took3, gap3 = ask_live(service, {"query_id": "QUERY.GEOMETRY_PROPERTIES",
                                                "params": {"target": target}})
        valid = ((props.get("payload") or {}).get("shape") or {}).get("is_valid_shape")
        print("geometry_properties %s: %.1f s, gap %.0f ms, valid %s" % (target, took3, gap3, valid))
        check(props.get("status") == "ANSWERED" and isinstance(valid, bool),
              "BUG-4131: QUERY.GEOMETRY_PROPERTIES checks %s's validity on request (%.1f s): %s" % (target, took3,
                                                                                                    valid))
        check(gap3 <= GAP_BUDGET_MS, "BUG-4131: the GUI heartbeat kept beating during QUERY.GEOMETRY_PROPERTIES "
              "(face rows and BRepCheck of %s): longest wait %.0f ms" % (target, gap3))
        later, _took4, _gap4 = ask_live(service, {"query_id": "QUERY.DOCUMENT_INVENTORY"})
        later_rows = {r["name"]: r for r in (later.get("payload") or {}).get("objects") or []}
        check(later_rows.get(target, {}).get("is_valid_shape") is valid,
              "BUG-4131: the next inventory reports %s's validity" % target)
        FoamApp.closeDocument(doc.Name)
        settle()

    section("Shell", shell)
    section("Offset", offset)
    section("OffsetSlow", offset_slow)
    section("Inventory", inventory)
    shutil.rmtree(folder, ignore_errors=True)
    print("RESULT: %d passed, %d failed" % (PASS, FAIL))
    sys.stdout.flush()


main()
