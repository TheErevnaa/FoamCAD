# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: first live agent command latency (BUG-114).

A fresh GUI process, a document built with native FoamCAD objects (so no
FoamCAD command has run yet), the document's live agent session, a pause the
length of an agent attaching, then three agent commands through the real
live-session dispatch, sent from a worker thread as an MCP client's request
arrives (BUG-3528). For each command it prints the wall time, the modules
first imported inside it, the time spent importing them, and the time PySide's
post-import hook spent reading their source (``_mod_uses_pyside`` ->
``inspect.getsource``).

FOAMCAD_B114_IDLE sets the pause in seconds (default 5). FOAMCAD_B114_MODEL
names a COPY of a model to open instead of the native-box fixture.
"""
import os
import sys
import time
import traceback
import uuid

from job_wait import agent_execute  # noqa: E402 - BUG-3528: the request comes from a worker thread, as over MCP


def main():
    import importlib._bootstrap as bootstrap

    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    # Instrumentation: outermost import time and PySide's source scan.
    spent = {"import": 0.0, "scan": 0.0, "scans": 0, "scanned": []}
    depth = [0]
    find_and_load = bootstrap._find_and_load

    def timed_find_and_load(*args, **kwargs):
        depth[0] += 1
        start = time.perf_counter()
        try:
            return find_and_load(*args, **kwargs)
        finally:
            depth[0] -= 1
            if not depth[0]:
                spent["import"] += time.perf_counter() - start

    feature = sys.modules.get("shibokensupport.feature")
    scan = getattr(feature, "_mod_uses_pyside", None)

    def timed_scan(module):
        start = time.perf_counter()
        try:
            return scan(module)
        finally:
            spent["scan"] += time.perf_counter() - start
            spent["scans"] += 1
            spent["scanned"].append(getattr(module, "__name__", "?"))

    bootstrap._find_and_load = timed_find_and_load
    if scan is not None:
        feature._mod_uses_pyside = timed_scan
    doc = None
    try:
        from Gui.agent_session import _LIVE, start_live_agent_session
        from Gui.commands import session
        from foamcad.agent.protocol import ApiRequest
        from foamcad.facade import Quantity

        model = os.environ.get("FOAMCAD_B114_MODEL", "")
        if model:
            start = time.perf_counter()
            doc = FoamApp.openDocument(model)
            print("opened %s: %d objects in %.1f s" % (os.path.basename(model), len(doc.Objects),
                                                       time.perf_counter() - start), flush=True)
        else:
            doc = FoamApp.newDocument("FirstCommandLatency")
            for k in range(3):
                box = doc.addObject("Part::Box", "Block%d" % k)
                box.Placement.Base = FoamApp.Vector(20 * k, 0, 0)
            doc.recompute()
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle(1.0)
        live = _LIVE.get(doc.Name)
        automatic = live is not None
        if live is None:
            live = start_live_agent_session(session(doc))
        service = live.service
        idle = float(os.environ.get("FOAMCAD_B114_IDLE", "5"))
        settle(idle)
        print("session %s (%s), idle %.1f s before the first command"
              % (service.session_id[:8], "automatic" if automatic else "started here", idle), flush=True)

        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
        times = []

        def run(label, op, **params):
            request = ApiRequest(operation_id=op, params=params, expected_revision=service.revision,
                                 request_id=str(uuid.uuid4()), note="first command latency", group="Perf")
            before = set(sys.modules)
            spent.update({"import": 0.0, "scan": 0.0, "scans": 0, "scanned": []})
            start = time.perf_counter()
            result = agent_execute(service, request)
            total = time.perf_counter() - start
            new = sorted(set(sys.modules) - before)
            foamcad = [n for n in new if n.startswith(("foamcad", "Gui"))]
            times.append(total)
            print("B114 %s %s: %s in %.3f s; %d modules first imported (%d FoamCAD) costing %.3f s, "
                  "PySide source scan %d modules %.3f s"
                  % (label, op, result.status, total, len(new), len(foamcad), spent["import"],
                     spent["scans"], spent["scan"]), flush=True)
            if new:
                print("    imported: %s" % ", ".join(new[:60]) + (" ..." if len(new) > 60 else ""), flush=True)
            if spent["scanned"]:
                print("    source-scanned: %s" % ", ".join(spent["scanned"]), flush=True)
            return result

        first = run("first", "CAD.SKETCH.CREATE", name="LatA", plane="XY",
                    position=[mm(0), mm(0), mm(50)])
        check("first command commits (%s)" % first.status, first.ok)
        second = run("second", "CAD.SKETCH.GEOMETRY.CREATE", sketch="LatA", geometry="line",
                     start=[mm(0), mm(0)], end=[mm(10), mm(0)])
        check("second command commits (%s)" % second.status, second.ok)
        third = run("third", "CAD.SKETCH.GEOMETRY.CREATE", sketch="LatA", geometry="line",
                    start=[mm(10), mm(0)], end=[mm(10), mm(10)])
        check("third command commits (%s)" % third.status, third.ok)
        print("B114 SUMMARY first %.3f s, second %.3f s, third %.3f s" % tuple(times), flush=True)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        bootstrap._find_and_load = find_and_load
        if scan is not None:
            feature._mod_uses_pyside = scan
        try:
            if doc is not None and FoamApp.getDocument(doc.Name):
                FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001 - already closed
            pass
    print("FIRST COMMAND LATENCY GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "first_command_latency_gui_check"):
    sys.exit(main())
