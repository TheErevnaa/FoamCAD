# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2570/2585 (test only): a deliberate 3 s GUI-thread block under gui_evidence.py carries its Python stack.

Run: python Distribution/gui_evidence.py --script Test/bug2570_stall_stack_gui_check.py

Expected: the always-on watcher process (InitGui start_watchdog -> Gui/native_stacks.py --watch --py-after 2) reads
every thread's Python stack from outside FoamCAD while the GUI thread sleeps, writes it to the .pystacks.jsonl record
and to fault.log, and the evidence stall monitor's event for the block carries the GUI thread's stack, naming the
sleeping function. A 3 s block is under the 5 s hang: no hang dump. The block is a deliberate ``time.sleep`` on the
GUI thread, which the product forbids.
"""
import glob
import json
import os
import time


def deliberate_three_second_block():
    time.sleep(3.0)


def main():
    from PySide6 import QtTest

    from Gui import stall_monitor

    results = []

    def check(label, ok, detail=""):
        print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)
        results.append(ok)

    pid = os.getpid()
    shared = stall_monitor._SHARED
    monitor = stall_monitor.active()
    check("the watcher process is running", shared["proc"] is not None and shared["proc"].poll() is None,
          "beat=%s" % shared["beat"])
    check("Python stacks are on (FOAMCAD_PY_STACK_S)", stall_monitor.py_stack_s() == stall_monitor.PY_STACK_S,
          "py_out=%s" % shared["py_out"])
    check("the evidence stall monitor runs", monitor is not None)
    diag = stall_monitor.diagnostics_dir()
    dumps_before = set(glob.glob(os.path.join(diag, "hang-%d-*.dmp" % pid)))
    QtTest.QTest.qWait(1500)  # a healthy beat first

    started = time.perf_counter()
    deliberate_three_second_block()
    print("blocked the GUI thread for %.2f s" % (time.perf_counter() - started), flush=True)
    QtTest.QTest.qWait(1500)

    events = [e for e in (monitor.events if monitor else []) if e["blocked_ms"] >= 2000.0]
    event = events[-1] if events else {}
    check("one stall event of at least 2 s", len(events) == 1, str([e["blocked_ms"] for e in events]))
    check("its stack names the sleeping frame", "in deliberate_three_second_block" in event.get("stack", ""),
          repr(event.get("stack", ""))[:300])
    check("it carries every thread's stack", len(event.get("threads") or {}) >= 2, str(sorted(event.get("threads") or {})))
    records = []
    try:
        with open(shared["py_out"], encoding="utf-8") as handle:
            records = [json.loads(line) for line in handle if line.strip()]
    except (OSError, TypeError) as exc:
        print("no record file: %s" % exc)
    record = records[-1] if records else {}
    gui = (record.get("threads") or {}).get(str(record.get("gui")), [])
    check("the watcher's record names the frame on the GUI thread",
          any(frame[2] == "deliberate_three_second_block" for frame in gui),
          "read_ms=%s beat_age_s=%s" % (record.get("read_ms"), record.get("beat_age_s")))
    fault = os.path.join(diag, "fault.log")
    text = open(fault, encoding="utf-8", errors="replace").read()[-200000:] if os.path.exists(fault) else ""
    check("fault.log has the block with the frame", "pid %d: GUI thread blocked" % pid in text
          and "in deliberate_three_second_block" in text, fault)
    dumps = set(glob.glob(os.path.join(diag, "hang-%d-*.dmp" % pid))) - dumps_before
    check("no hang dump for a block under the hang threshold", not dumps, str(sorted(dumps)))
    assert all(results), "stall stack check failed"


if __name__ in ("__main__", "bug2570_stall_stack_gui_check"):
    main()
